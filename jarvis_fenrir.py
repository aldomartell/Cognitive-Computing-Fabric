"""Piper-compatible Fenrir trial adapter using the existing playback and Stop path."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
from types import SimpleNamespace
import numpy as np

class FenrirVoice:
    def __init__(self, settings, fallback, cancelled):
        self.settings = settings
        self.fallback = fallback
        self.cancelled = cancelled
        self.config = SimpleNamespace(sample_rate=24000)
        self.process = None
        self.responses = None
        self.disabled = False
        self.lock = threading.Lock()
        self.close_lock = threading.Lock()
        try:
            self._start()
        except Exception:
            self.close()
            raise

    @staticmethod
    def segments(text):
        # Bound generation latency and retain punctuation at sentence boundaries.
        for sentence in re.split(r'(?<=[.!?])\s+|\n+', text.strip()):
            words = sentence.split()
            part = ''
            for word in words:
                if len(word) > 240:
                    raise ValueError('Speech token exceeds limit')
                if len(part) + len(word) + 1 > 240:
                    yield part
                    part = ''
                part = (part + ' ' + word).strip()
            if part:
                yield part

    def _start(self):
        worker = Path(__file__).with_name('jarvis_fenrir_worker.py')
        args = [self.settings['python'], '-I', '-u', str(worker), self.settings['model'], self.settings['voices']]
        for name in ('python', 'model', 'voices'):
            if not Path(self.settings[name]).is_file():
                raise ValueError('Fenrir trial files are missing')
        self.responses = queue.Queue(maxsize=2)
        self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding='utf-8', bufsize=1,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        process, responses = self.process, self.responses
        def read_responses():
            try:
                while line := process.stdout.readline(4 * 1024 * 1024):
                    responses.put(json.loads(line))
            except Exception:
                pass
            finally:
                try: responses.put_nowait({'error': 'WorkerClosed'})
                except queue.Full: pass
        threading.Thread(target=read_responses, name='fenrir-responses', daemon=True).start()
        if not self._receive().get('ready'):
            raise RuntimeError('Fenrir initialization failed')

    def _receive(self, abort=None):
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if self.cancelled() or (abort is not None and abort.is_set()):
                self.close()
                raise InterruptedError('Speech cancelled')
            try:
                response = self.responses.get(timeout=0.05)
            except queue.Empty:
                continue
            if 'error' in response:
                raise RuntimeError('Fenrir worker failed: ' + response['error'])
            return response
        self.close()
        raise TimeoutError('Fenrir generation timed out')

    def _render_segment(self, text, abort):
        if abort.is_set() or self.cancelled():
            raise InterruptedError('Speech cancelled')
        process = self.process
        process.stdin.write(json.dumps({'text': text}) + '\n')
        process.stdin.flush()
        response = self._receive(abort=abort)
        raw = base64.b64decode(response['pcm'], validate=True)
        if response.get('sample_rate') != 24000 or not raw or len(raw) % 2:
            raise ValueError('Invalid Fenrir PCM data')
        return SimpleNamespace(audio_int16_array=np.frombuffer(raw, dtype='<i2').copy())

    def synthesize(self, text):
        with self.lock:
            if self.disabled:
                self.config = self.fallback.config
                yield from self.fallback.synthesize(text)
                return
            emitted = False
            abort = threading.Event()
            executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='fenrir-prefetch')
            future = None
            try:
                if self.cancelled():
                    return
                if self.process is None:
                    self._start()
                parts = iter(self.segments(text))
                part = next(parts, None)
                if part is None:
                    return
                future = executor.submit(self._render_segment, part, abort)
                while future is not None:
                    while not future.done():
                        if self.cancelled():
                            raise InterruptedError('Speech cancelled')
                        abort.wait(0.02)
                    chunk = future.result()
                    if self.cancelled():
                        raise InterruptedError('Speech cancelled')
                    part = next(parts, None)
                    # Generate one segment ahead while AudioCoordinator plays this chunk.
                    future = executor.submit(self._render_segment, part, abort) if part is not None else None
                    emitted = True
                    yield chunk
            except InterruptedError:
                abort.set()
                self.close()
            except Exception:
                abort.set()
                self.close()
                self.disabled = True
                if not emitted:
                    print('[Voice] Fenrir unavailable; using Ryan.', flush=True)
                    self.config = self.fallback.config
                    yield from self.fallback.synthesize(text)
                else:
                    raise
            finally:
                abort.set()
                if future is not None and not future.done():
                    self.close()
                executor.shutdown(wait=True, cancel_futures=True)

    def close(self):
        with self.close_lock:
            process, self.process = self.process, None
            if process is None:
                return
            if process.poll() is None:
                process.terminate()
                try: process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
            for stream in (process.stdin, process.stdout):
                if stream is not None:
                    stream.close()
