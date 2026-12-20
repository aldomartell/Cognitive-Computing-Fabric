import sys
"""Owner-only Telegram transport. No inbound server and no model calls here."""
import json
import hashlib
import os
import queue
import re
import tempfile
import threading
import time
from pathlib import Path

import requests
import keyring

SERVICE = 'JARVIS_TELEGRAM'
MAX_BYTES = 10 * 1024 * 1024
MAX_AGE = 120
DOCUMENT_TYPES = {'.pdf', '.docx', '.txt', '.md', '.csv', '.png', '.jpg', '.jpeg', '.webp'}


class TelegramError(Exception):
    pass


class TelegramAPI:
    def __init__(self, token):
        if not re.fullmatch(r'\d+:[A-Za-z0-9_-]+', token):
            raise TelegramError('The bot token format is invalid.')
        self._token = token
        self._base = 'https://api.telegram.org/bot' + token + '/'
        self.fingerprint = hashlib.sha256(token.encode('utf-8')).hexdigest()

    def call(self, method, **params):
        try:
            response = requests.post(self._base + method,
                                     json={key: value for key, value in params.items() if value is not None},
                                     timeout=getattr(self,'request_timeout',(10,40)), allow_redirects=False)
            data = response.json()
        except Exception:
            # Request exceptions contain URLs with the secret token: never expose them.
            raise TelegramError('Telegram could not be reached. Check your internet connection.') from None
        if not response.ok or not data.get('ok'):
            code = data.get('error_code', response.status_code)
            if code == 409:
                raise TelegramError('Another bot connection is running, or a webhook is configured. Close the other connection.')
            if code == 401:
                raise TelegramError('Telegram rejected the token. Run setup_telegram.py again.')
            raise TelegramError('Telegram request failed (code %s).' % code)
        return data['result']

    def send(self, chat_id, text):
        # Plain text avoids accidentally interpreting model output as Telegram markup.
        text = str(text).replace(self._token, '[redacted]')
        # Telegram counts UTF-16 code units; 1900 Python characters stays below 4096.
        for start in range(0, len(text), 1900):
            self.call('sendMessage', chat_id=chat_id, text=text[start:start + 1900])

    def download(self, file_id, destination):
        metadata = self.call('getFile', file_id=file_id)
        if metadata.get('file_size', 0) > MAX_BYTES:
            raise TelegramError('Upload limit: 10 MB per file.')
        remote = metadata.get('file_path', '')
        if not remote or '..' in remote or remote.startswith('/'):
            raise TelegramError('Telegram returned an invalid file path.')
        try:
            with requests.get('https://api.telegram.org/file/bot' + self._token + '/' + remote,
                              stream=True, timeout=(10, 40), allow_redirects=False) as response:
                if response.status_code != 200:
                    raise ValueError('download failed')
                size = 0
                with Path(destination).open('wb') as output:
                    for chunk in response.iter_content(65536):
                        size += len(chunk)
                        if size > MAX_BYTES:
                            raise TelegramError('Upload limit: 10 MB per file.')
                        output.write(chunk)
        except TelegramError:
            raise
        except Exception:
            raise TelegramError('The Telegram file could not be downloaded.') from None


def authorized(message, owner):
    if not isinstance(message,dict) or type(owner) is not int or owner<=0:return False
    sender=message.get('from');chat=message.get('chat')
    return (isinstance(sender,dict) and isinstance(chat,dict) and chat.get('type')=='private'
            and type(sender.get('id')) is int and type(chat.get('id')) is int
            and sender['id']==owner and chat['id']==owner and not sender.get('is_bot',False))


class TelegramBridge:
    def __init__(self, api, owner, base_dir, desktop, core_chat=None):
        self.api, self.owner, self.desktop = api, owner, desktop
        self.base = Path(base_dir)
        self.cursor = self.base / '.jarvis_telegram_cursor.json'
        self.offset = None
        self.started_at = int(time.time())
        self._lock_file = None
        self.generation = 0
        self.active = False
        self.next_model = 'auto'
        self.state_lock = threading.RLock()
        self.camera_only = False;self.core_chat=core_chat;self.connection_status='starting';self.poll_timeout=25
        self.remote_camera=None
        if core_chat is None:
            from jarvis_remote_camera import RemoteCamera
            self.remote_camera=RemoteCamera(self)

    def _claim(self):
        # Windows byte-range lock prevents two local copies polling the same bot.
        import msvcrt
        from jarvis_paths import SETTINGS_DIR
        self._lock_file = (SETTINGS_DIR / '.jarvis_telegram.lock').open('a+b')
        self._lock_file.seek(0)
        if not self._lock_file.read(1):
            self._lock_file.write(b'0')
            self._lock_file.flush()
        self._lock_file.seek(0)
        try:
            msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self._lock_file.close()
            self._lock_file = None
            raise TelegramError('Telegram is already connected in another local JARVIS process.') from None

    def _remember(self, offset):
        # Persist before enqueue: a crash can drop a message, but cannot replay its action.
        temporary = self.cursor.with_suffix('.tmp')
        temporary.write_text(json.dumps({'owner': self.owner, 'bot': self.api.fingerprint,
                                         'offset': offset}), encoding='utf-8')
        os.replace(temporary, self.cursor)
        self.offset = offset

    def send(self, text):
        try:
            self.api.send(self.owner, text)
        except TelegramError as error:
            print('Telegram reply not delivered:', str(error))

    def valid(self, command):
        with self.state_lock:
            return (command.get('telegram_generation') == self.generation
                    and time.time() - command['received_at'] <= MAX_AGE)

    def handle(self, update):
        message = update.get('message', {})
        if not authorized(message, self.owner):
            return
        if self.core_chat is not None:
            self.core_chat.accept(self,update,message)
            return
        if time.time() - message.get('date', 0) > MAX_AGE:
            self.send('That message arrived too late. Please send it again; I have not acted on it.')
            return
        if message.get('date', 0) < self.started_at:
            return
        text = str(message.get('text') or message.get('caption') or '').strip()[:8000]
        if self.remote_camera.handle(message, text):
            return
        if self.camera_only and text not in {'/stop', '/status'}:
            self.send('Camera-only trial: use /camera, /camera_status, /camera_cancel or /stop.')
            return
        if text == '/model' or text.startswith('/model '):
            from jarvis_brain import MODES
            mode = text.partition(' ')[2].strip().lower()
            if mode not in MODES:
                self.send('Choose the next request: /model auto, /model haiku, /model sonnet, /model opus, or /model fable. Manual choices return to Auto afterward.')
            else:
                with self.state_lock:
                    self.next_model = mode
                self.send('Next request: ' + mode.title() + '. Afterward: Auto.')
            return
        if text in {'/start', '/help'}:
            self.send('JARVIS connected. Send a question, a voice note (up to 60 seconds), a photo, or a document (up to 10 MB). Replies are text. Say yes or no here to confirm a proposed action. /status checks the connection. /stop cancels Telegram work. /reset clears Telegram conversation context.')
            return
        if text == '/status':
            self.send('JARVIS is online on your computer. Telegram is connected. Desktop tasks need that computer and the relevant apps available.')
            return
        if text == '/stop':
            with self.state_lock:
                self.generation += 1
                self.remote_camera.pending = None
                self.remote_camera.proofs.clear()
                tools = sys.modules.get('jarvis_tools')
                if tools is not None:
                    tools.cancel_origin_pending(origin='telegram')
                if self.active:
                    self.desktop.cancel_turn.set()
            self.send('Telegram cancellation requested. Queued Telegram requests are discarded. An action already started may finish; this does not undo it.')
            return
        directory = None
        try:
            command = {'origin': 'telegram', 'telegram_bridge': self,
                       'telegram_generation': self.generation, 'received_at': message['date'],
                       'text': text, 'attachments': [], 'speak': False}
            media, extension = None, None
            if message.get('voice'):
                media = message['voice']
                if media.get('duration', 0) > 60:
                    raise TelegramError('Keep voice notes under 60 seconds.')
                extension = '.ogg'
            elif message.get('photo'):
                media, extension = message['photo'][-1], '.jpg'
            elif message.get('document'):
                media = message['document']
                extension = Path(media.get('file_name', '')).suffix.lower()
                if extension not in DOCUMENT_TYPES:
                    raise TelegramError('Supported files: PDF, DOCX, TXT, MD, CSV, PNG, JPG and WEBP.')
            elif not text:
                raise TelegramError('Send text, a voice note, a photo or a supported document.')
            if text.startswith('/') and text != '/reset':
                raise TelegramError('Unknown command. Send /help for the available commands.')
            if media:
                if media.get('file_size', 0) > MAX_BYTES:
                    raise TelegramError('Upload limit: 10 MB per file.')
                directory = tempfile.TemporaryDirectory(prefix='jarvis-telegram-', dir=str(self.base))
                file = Path(directory.name) / ('attachment' + extension)
                self.api.download(media['file_id'], file)
                command['temporary_directory'] = directory
                if message.get('voice'):
                    command['voice_path'] = str(file)
                else:
                    command['attachments'] = [str(file)]
                    command['text'] = text or 'Please describe or summarize this attachment.'
            with self.state_lock:
                command['model'] = self.next_model
                self.desktop.commands.put_nowait(command)
                self.next_model = 'auto'
            directory = None  # Main loop owns cleanup after queued work.
        except queue.Full:
            self.send('JARVIS is busy and the queue is full. Please try again shortly.')
        except TelegramError as error:
            self.send(str(error))
        finally:
            if directory is not None:
                directory.cleanup()

    def run(self):
        try:
            self._claim()
            if self.api.call('getWebhookInfo').get('url'):
                raise TelegramError('This bot uses a webhook. Use a separate bot for JARVIS.')
            if self.cursor.exists():
                saved = json.loads(self.cursor.read_text(encoding='utf-8'))
                if saved.get('owner') == self.owner and saved.get('bot') == self.api.fingerprint:
                    self.offset = saved.get('offset')
            self.connection_status='connected'
            print('Telegram connected (owner-only private messages).')
            backoff = 1
            while not self.desktop.shutdown.is_set():
                try:
                    updates = self.api.call('getUpdates', offset=self.offset, timeout=self.poll_timeout,
                                            allowed_updates=['message'])
                    for update in updates:
                        if self.desktop.shutdown.is_set():break
                        update_id = update['update_id']
                        if self.offset is not None and update_id < self.offset:
                            continue
                        self._remember(update_id + 1)
                        self.handle(update)
                    backoff = 1;self.connection_status='connected'
                except TelegramError as error:
                    self.connection_status='reconnecting'
                    print('Telegram connection:', str(error))
                    if 'Another bot connection' in str(error) or 'rejected the token' in str(error):
                        return
                    self.desktop.shutdown.wait(backoff)
                    backoff = min(backoff * 2, 30)
                except Exception:
                    print('Telegram message could not be processed. No technical details displayed.')
                    self.desktop.shutdown.wait(2)
        except TelegramError as error:
            print('Telegram unavailable:', str(error))
        except Exception:
            print('Telegram unavailable. Run setup_telegram.py again.')
        finally:
            self.connection_status='stopped' if self.desktop.shutdown.is_set() else 'unavailable'
            if self._lock_file:
                self._lock_file.close()


def start(base_dir, desktop, camera_only=False):
    try:
        token = keyring.get_password(SERVICE, 'bot-token')
        owner = keyring.get_password(SERVICE, 'owner-id')
        if not token or not owner:
            print('Telegram is not configured. Run py setup_telegram.py when ready.')
            return None
        bridge = TelegramBridge(TelegramAPI(token), int(owner), base_dir, desktop)
        bridge.camera_only = camera_only
        threading.Thread(target=bridge.run, name='telegram-poll', daemon=True).start()
        return bridge
    except Exception:
        print('Telegram setup could not be loaded. Desktop JARVIS will continue.')
        return None


class PairedDocumentSender:
    """No recipient supplied by a model; owner comes from existing saved pairing."""
    def __init__(self,api,owner):
        if type(owner) is not int or owner<=0:raise TelegramError('Invalid paired owner.')
        self.api,self.owner,self.fingerprint=api,owner,api.fingerprint
    def send_photo(self,data):
        if not isinstance(data,bytes) or not 0<len(data)<=1024*1024: raise TelegramError('Invalid camera photo.')
        try:
            response=requests.post(self.api._base+'sendPhoto',data={'chat_id':self.owner},files={'photo':('camera.jpg',data,'image/jpeg')},timeout=getattr(self,'request_timeout',(10,40)),allow_redirects=False)
            body=response.json(); message=body.get('result',{})
            if (not response.ok or body.get('ok') is not True or message.get('chat',{}).get('id')!=self.owner or message.get('chat',{}).get('type')!='private' or type(message.get('message_id')) is not int or message['message_id']<=0 or not message.get('photo')): raise ValueError('Unverified acknowledgement')
            return message['message_id']
        except Exception: raise TelegramError('Photo delivery uncertain; no automatic retry.') from None

    def send_document(self,filename,data):
        if (not isinstance(filename,str) or Path(filename).name!=filename or Path(filename).suffix.lower() not in {'.txt','.docx'}
                or not isinstance(data,bytes) or not 0<len(data)<=1024*1024):raise TelegramError('Invalid report upload.')
        try:
            response=requests.post(self.api._base+'sendDocument',data={'chat_id':self.owner},
                                   files={'document':(filename,data,'application/octet-stream')},timeout=getattr(self,'request_timeout',(10,40)),allow_redirects=False)
            body=response.json();message=body.get('result',{})
            if (not response.ok or body.get('ok') is not True or message.get('chat',{}).get('id')!=self.owner
                    or message.get('chat',{}).get('type')!='private' or type(message.get('message_id')) is not int
                    or message['message_id']<=0 or message.get('document',{}).get('file_size')!=len(data)
                    or message.get('document',{}).get('file_name')!=filename):raise ValueError('Unverified acknowledgement')
            return message['message_id']
        except Exception:
            raise TelegramError('Report upload was not acknowledged reliably. Check Telegram; do not automatically resend.') from None


def paired_document_sender():
    try:
        token=keyring.get_password(SERVICE,'bot-token');owner=keyring.get_password(SERVICE,'owner-id')
        if not token or not owner:raise ValueError('Not paired')
        return PairedDocumentSender(TelegramAPI(token),int(owner))
    except Exception:
        raise TelegramError('Telegram pairing is unavailable. Use the existing setup before sending reports.') from None
