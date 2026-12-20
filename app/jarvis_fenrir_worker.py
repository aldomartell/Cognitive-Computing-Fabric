"""Persistent CPU synthesis worker for the optional Fenrir voice trial."""
import base64
import json
import sys
import numpy as np
import onnxruntime as ort
from kokoro_onnx import Kokoro

class FenrirKokoro(Kokoro):
    def _create_audio(self, phonemes, style_table, speed):
        tokens = self.tokenizer.tokenize(phonemes[:510])
        if not tokens:
            raise ValueError('No speech tokens')
        types = {item.name: item.type for item in self.sess.get_inputs()}
        dtypes = {'tensor(float)': np.float32, 'tensor(double)': np.float64, 'tensor(int64)': np.int64, 'tensor(int32)': np.int32}
        token_name = 'input_ids' if 'input_ids' in types else 'tokens'
        style = style_table[min(len(tokens), len(style_table)) - 1]
        result = self.sess.run(None, {
            token_name: np.asarray([[0, *tokens, 0]], dtype=dtypes[types[token_name]]),
            'style': np.asarray(style, dtype=dtypes[types['style']]),
            'speed': np.asarray([speed], dtype=dtypes[types['speed']]),
        })
        return np.asarray(result[0]).reshape(-1), 24000

def main():
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(sys.argv[1], sess_options=options, providers=['CPUExecutionProvider'])
    voice = FenrirKokoro.from_session(session, sys.argv[2])
    embedded = session.get_modelmeta().custom_metadata_map.get('kokoro_config')
    if embedded:
        from kokoro_onnx.tokenizer import Tokenizer
        voice.tokenizer = Tokenizer(vocab=json.loads(embedded)['vocab'])
    print(json.dumps({'ready': True, 'sample_rate': 24000}), flush=True)
    for line in sys.stdin:
        try:
            request = json.loads(line)
            text = request['text']
            if not isinstance(text, str) or not 1 <= len(text) <= 400:
                raise ValueError('Invalid speech segment')
            samples, rate = voice.create(text, voice='am_fenrir', speed=1.0, lang='en-us')
            samples = np.asarray(samples, dtype=np.float32).reshape(-1)
            if rate != 24000 or not len(samples) or len(samples) > 24000 * 60 or not np.isfinite(samples).all():
                raise ValueError('Invalid speech output')
            peak = float(np.max(np.abs(samples)))
            if peak > 0.9:
                samples *= 0.9 / peak
            pcm = np.rint(samples * 32767).astype('<i2')
            print(json.dumps({'pcm': base64.b64encode(pcm.tobytes()).decode('ascii'), 'sample_rate': rate}), flush=True)
        except Exception as error:
            print(json.dumps({'error': type(error).__name__}), flush=True)

if __name__ == '__main__':
    main()
