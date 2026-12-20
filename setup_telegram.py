"""Pair one private Telegram account without exposing its bot token."""
import getpass
import secrets
import time
import keyring
from jarvis_telegram import TelegramAPI, TelegramError, SERVICE


def main():
    print('JARVIS Telegram setup. Close JARVIS before running this.')
    token = getpass.getpass('Paste your BotFather token here (hidden), then press Enter: ').strip()
    try:
        api = TelegramAPI(token)
        bot = api.call('getMe')
        if api.call('getWebhookInfo').get('url'):
            raise TelegramError('This bot is configured with a webhook. Create a separate bot for JARVIS.')
        code = secrets.token_hex(8)
        print('Open @' + bot['username'] + ' in Telegram, press Start, then send this exact pairing message:')
        print('/pair ' + code)
        print('Keep this pairing message private. Waiting up to five minutes...')
        started, deadline, offset = time.time(), time.monotonic() + 300, None
        while time.monotonic() < deadline:
            for update in api.call('getUpdates', offset=offset, timeout=20, allowed_updates=['message']):
                offset = update['update_id'] + 1
                msg = update.get('message', {})
                user, chat = msg.get('from', {}), msg.get('chat', {})
                if (msg.get('text', '').strip() == '/pair ' + code
                        and msg.get('date', 0) >= int(started)
                        and chat.get('type') == 'private'
                        and user.get('id') == chat.get('id')
                        and not user.get('is_bot', False)):
                    keyring.set_password(SERVICE, 'bot-token', token)
                    keyring.set_password(SERVICE, 'owner-id', str(user['id']))
                    api.call('getUpdates', offset=offset, timeout=0, allowed_updates=['message'])
                    api.send(chat['id'], 'Pairing complete. Your Telegram account is the only account allowed. Start JARVIS on your computer, then send /status.')
                    print('Telegram paired. Token and owner ID saved in Windows Credential Manager.')
                    print('Start your normal JARVIS desktop launcher. No extra server is needed.')
                    return
        print('Pairing timed out. Run this setup again.')
    except TelegramError as error:
        print('Setup did not complete:', str(error))
    except (KeyboardInterrupt, EOFError):
        print('\nSetup cancelled.')
    except Exception:
        print('Setup did not complete. Check keyring installation and internet access; no secrets displayed.')


if __name__ == '__main__':
    main()
