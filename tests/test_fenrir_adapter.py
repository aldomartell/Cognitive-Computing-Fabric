from support import APP_DIR
import json
from pathlib import Path
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import numpy as np
from jarvis_fenrir import FenrirVoice

class FenrirAdapterTests(unittest.TestCase):
    def test_segments_preserve_words_and_bound_request_size(self):
        text = ' '.join(['hello'] * 200) + '. Another sentence.'
        parts = list(FenrirVoice.segments(text))
        self.assertTrue(all(0 < len(part) <= 240 for part in parts))
        self.assertEqual(' '.join(parts), text)

    def test_cancel_during_generation_discards_audio_and_closes_worker(self):
        voice = FenrirVoice.__new__(FenrirVoice)
        voice.lock = threading.Lock()
        voice.disabled = False
        voice.process = Mock()
        voice.close = Mock()
        voice.cancelled = lambda: False
        voice._receive = Mock(side_effect=InterruptedError('cancelled'))
        self.assertEqual(list(voice.synthesize('Hello.')), [])
        voice.close.assert_called_once()

    def test_failure_before_audio_falls_back_at_ryan_sample_rate(self):
        voice = FenrirVoice.__new__(FenrirVoice)
        voice.lock = threading.Lock()
        voice.disabled = False
        voice.process = Mock()
        voice.close = Mock()
        voice.cancelled = lambda: False
        voice._receive = Mock(side_effect=RuntimeError('worker failed'))
        voice.fallback = SimpleNamespace(config=SimpleNamespace(sample_rate=22050), synthesize=lambda text: iter(['ryan-chunk']))
        self.assertEqual(list(voice.synthesize('Hello.')), ['ryan-chunk'])
        self.assertEqual(voice.config.sample_rate, 22050)
        self.assertTrue(voice.disabled)

    def test_mid_reply_failure_does_not_replay_already_spoken_text(self):
        import base64
        voice = FenrirVoice.__new__(FenrirVoice)
        voice.lock = threading.Lock()
        voice.disabled = False
        voice.process = Mock()
        voice.close = Mock()
        voice.cancelled = lambda: False
        voice._receive = Mock(side_effect=[{'pcm': base64.b64encode(np.array([1, 2], dtype='<i2').tobytes()).decode(), 'sample_rate': 24000}, RuntimeError('worker failed')])
        voice.fallback = Mock()
        stream = voice.synthesize('Hello. Again.')
        self.assertEqual(next(stream).audio_int16_array.dtype, np.dtype('int16'))
        with self.assertRaises(RuntimeError):
            next(stream)
        voice.fallback.synthesize.assert_not_called()
        self.assertTrue(voice.disabled)

    def test_next_segment_is_generated_while_current_chunk_is_playing(self):
        voice = FenrirVoice.__new__(FenrirVoice)
        voice.lock = threading.Lock()
        voice.disabled = False
        voice.process = Mock()
        voice.cancelled = lambda: False
        second_ready = threading.Event()
        def render(text, abort):
            if text == 'Second.':
                second_ready.set()
            return text
        voice._render_segment = render
        stream = voice.synthesize('First. Second.')
        self.assertEqual(next(stream), 'First.')
        self.assertTrue(second_ready.wait(1), 'Next segment waited until playback finished')
        self.assertEqual(next(stream), 'Second.')
        self.assertEqual(list(stream), [])

    def test_closing_playback_discards_inflight_prefetch_and_allows_new_turn(self):
        voice = FenrirVoice.__new__(FenrirVoice)
        voice.lock = threading.Lock()
        voice.disabled = False
        voice.process = Mock()
        voice.cancelled = lambda: False
        voice.close = Mock()
        second_started = threading.Event()
        def render(text, abort):
            if text == 'Second.':
                second_started.set()
                if not abort.wait(2):
                    raise AssertionError('Prefetch kept running after playback closed')
                raise InterruptedError('Cancelled')
            return text
        voice._render_segment = render
        stream = voice.synthesize('First. Second.')
        self.assertEqual(next(stream), 'First.')
        self.assertTrue(second_started.wait(1))
        stream.close()
        self.assertFalse(voice.disabled)
        self.assertEqual(list(voice.synthesize('New turn.')), ['New turn.'])

    def test_worker_initialization_failure_cleans_up(self):
        with patch.object(FenrirVoice, '_start', side_effect=RuntimeError('load failed')), patch.object(FenrirVoice, 'close') as close:
            with self.assertRaises(RuntimeError):
                FenrirVoice({}, Mock(), lambda: False)
            close.assert_called_once()

if __name__ == '__main__':
    unittest.main()
