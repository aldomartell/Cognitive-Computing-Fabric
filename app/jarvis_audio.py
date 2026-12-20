"""One microphone stream, serialized capture/playback and local stop recognition."""
import jarvis_desktop as desktop
import queue
import os
import re
import threading
import time
from collections import deque
from contextlib import contextmanager, nullcontext

import numpy as np
import sounddevice as sd


def is_stop_command(text):
    normalized = re.sub(r"[^a-z ]", "", text.lower()).strip()
    normalized = re.sub(r"^(?:hey |okay |ok )?(?:jarvis )?", "", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    normalized = re.sub(r"^(?:um|uh)\s+", "", normalized)
    normalized = re.sub(r"\s+jarvis$", "", normalized)
    if re.fullmatch(r"stop(?: stop){1,2}", normalized):
        return True
    return normalized in {"stop", "stop please", "please stop", "stop talking", "be quiet", "cancel", "cancel that", "stop now", "please stop talking"}


class AudioCoordinator:
    def __init__(self, device, rate, transcribe, state):
        self.rate = rate
        self.transcribe = transcribe
        self.state = state
        self.turn_lock = threading.RLock()
        self.model_lock = threading.Lock()
        self.frames = queue.Queue(maxsize=300)
        self.recent = deque(maxlen=64)
        self.recent_lock = threading.Lock()
        self.cancel = threading.Event()
        self.closed = threading.Event()
        self.speaking = threading.Event()
        self.task_active = threading.Event()
        self.output = None
        self.output_lock = threading.Lock()
        self.synthesis_lock = threading.Lock()
        self.interrupted = False
        self.speech_id = 0
        self.stream = sd.InputStream(device=device, samplerate=rate, channels=1,
                                     dtype="int16", blocksize=512, callback=self._capture)
        self.stream.start()
        self.worker = threading.Thread(target=self._stop_listener, daemon=True)
        self.worker.start()

    def _capture(self, data, frames, timing, status):
        if not desktop.microphone_enabled.is_set():
            return
        copied = data.copy()
        try:
            self.frames.put_nowait(copied)
        except queue.Full:
            try:
                self.frames.get_nowait()
            except queue.Empty:
                pass
        # Keep this callback short; recognition runs in the worker.
        with self.recent_lock:
            self.recent.append(copied)

    def clear_capture(self):
        with self.recent_lock:
            self.recent.clear()
        while True:
            try:
                self.frames.get_nowait()
            except queue.Empty:
                break

    def stop_speech(self):
        self.interrupted = True
        self.cancel.set()
        # Only the playback owner touches PortAudio. A second-thread abort can
        # race a write/close; the owner observes cancellation between short writes.

    def _stop_listener(self):
        diagnostics = os.environ.get('JARVIS_STOP_DIAGNOSTICS') == '1'
        last_report = 0.0
        short_window = True
        while not self.closed.wait(0.15):
            if not (self.speaking.is_set() or self.task_active.is_set()) or desktop.cancel_turn.is_set():
                continue
            speech_id = self.speech_id
            with self.recent_lock:
                samples = np.concatenate(list(self.recent), axis=0).flatten() if self.recent else np.array([])
            if len(samples) < int(self.rate * 0.35):
                continue
            samples = samples[-int(self.rate * 2.0):].astype(np.float32) / 32768.0
            # A short, quiet word should not disappear when averaged over two seconds.
            frame = max(1, int(self.rate * 0.05))
            levels = [float(np.sqrt(np.mean(samples[i:i + frame] ** 2)))
                      for i in range(0, len(samples), frame)]
            peak = max(levels, default=0.0)
            if peak < 0.003:
                if diagnostics and time.monotonic() - last_report > 2:
                    print(f'[Stop] microphone level too low: peak={peak:.4f}', flush=True)
                    last_report = time.monotonic()
                continue
            # Alternate a short command window with a longer one, one inference at a time.
            window = samples[-int(self.rate * 0.9):] if short_window else samples
            short_window = not short_window
            try:
                with self.model_lock:
                    text, confidence = self.transcribe(window, True)
                matches = is_stop_command(text)
                if diagnostics and (matches or time.monotonic() - last_report > 2):
                    print(f'[Stop] heard={text[:80]!r} confidence={confidence:.2f} command={matches} peak={peak:.4f}', flush=True)
                    last_report = time.monotonic()
                if (self.speaking.is_set() or self.task_active.is_set()) and self.speech_id == speech_id and confidence > -1.3 and matches:
                    desktop.request_stop()
                    self.stop_speech()
                    print('[Stop] recognized; cancellation requested.', flush=True)
            except Exception as error:
                print(f'Stop recognition: {error}', flush=True)

    @contextmanager
    def reader(self, exclusive=True):
        with self.turn_lock if exclusive else nullcontext():
            while True:
                try:
                    self.frames.get_nowait()
                except queue.Empty:
                    break
            self.pending = np.empty((0, 1), dtype=np.int16)
            yield self

    def read(self, count):
        deadline = time.monotonic() + 2.0
        while len(self.pending) < count:
            if self.closed.is_set():
                raise RuntimeError("Microphone closed")
            if desktop.shutdown.is_set() or desktop.capture_cancel.is_set() or not desktop.microphone_enabled.is_set() or not desktop.commands.empty():
                raise desktop.CaptureInterrupted()
            try:
                chunk = self.frames.get(timeout=0.15)
            except queue.Empty:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Microphone stopped providing audio")
                continue
            self.pending = np.concatenate((self.pending, chunk), axis=0)
        result, self.pending = self.pending[:count], self.pending[count:]
        return result, False

    def speak(self, text, voice):
        with self.turn_lock:
            if desktop.cancel_turn.is_set():
                return
            self.cancel.clear()
            self.interrupted = False
            self.speech_id = getattr(self, 'speech_id', 0) + 1
            with self.recent_lock:
                self.recent.clear()
            self.speaking.set()
            self.state['state'] = 'speaking'
            output = None
            try:
                # Use one synthesis/playback owner. Open playback only once a
                # real chunk exists, avoiding startup silence underruns.
                for chunk in voice.synthesize(text):
                    if self.cancel.is_set() or desktop.cancel_turn.is_set():
                        break
                    samples = chunk.audio_int16_array.copy()
                    if not len(samples):
                        continue
                    if output is None:
                        output = sd.OutputStream(samplerate=voice.config.sample_rate,
                                                 channels=1, dtype='int16', latency=0.06)
                        with self.output_lock:
                            self.output = output
                        output.start()
                    size = max(1, int(voice.config.sample_rate * 0.02))
                    for offset in range(0, len(samples), size):
                        if self.cancel.is_set() or desktop.cancel_turn.is_set():
                            break
                        piece = samples[offset:offset + size]
                        self.state['amplitude'] = min(1.0, float(np.sqrt(np.mean((piece.astype(np.float32) / 32768.0) ** 2))) * 5)
                        desktop.emit('amplitude', value=self.state['amplitude'])
                        output.write(piece)
                if output is not None:
                    if self.cancel.is_set() or desktop.cancel_turn.is_set():
                        output.abort()
                    else:
                        output.stop()
            except Exception:
                if not (self.cancel.is_set() or desktop.cancel_turn.is_set()):
                    raise
            finally:
                self.speaking.clear()
                self.state['amplitude'] = 0.0
                desktop.emit('amplitude', value=0.0)
                with self.output_lock:
                    self.output = None
                if output is not None:
                    try:
                        output.close()
                    except Exception as error:
                        print(f'Audio cleanup: {error}', flush=True)
                self.state['state'] = 'listening'

    def close(self):
        self.closed.set()
        self.stop_speech()
        self.stream.stop()
        self.stream.close()
