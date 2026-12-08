"""Compare original Keras and LiteRT predictions on synthetic inputs."""
from pathlib import Path
import sys
import numpy as np
import joblib
import tensorflow as tf
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from src.litert_lstm import LiteRTLSTM

def main():
    failed = []
    for sensor in ('kj011', 'kj016'):
        for variant in ('LSTM-1', 'LSTM-2', 'LSTM-3'):
            name = f'{sensor}/{variant}'
            print(f'\nTesting {name}')
            try:
                folder = ROOT / 'backend/models/lstm' / sensor / variant
                keras = tf.keras.models.load_model(folder / 'model.keras', compile=False)
                lite = LiteRTLSTM(folder / 'model.tflite')
                scaler = joblib.load(folder / 'preprocessing.joblib')['scaler_y']
                rng = np.random.default_rng(42)
                passed = True
                for scale in (0.1, 1.0, 3.0):
                    inputs = [rng.normal(0, scale, (128, *map(int, t.shape[1:]))).astype(np.float32) for t in keras.inputs]
                    inputs = inputs[0] if len(inputs) == 1 else inputs
                    expected = np.asarray(keras(inputs, training=False))
                    actual = lite.predict(inputs)
                    if expected.shape != actual.shape:
                        raise ValueError('Output shape mismatch')
                    a = scaler.inverse_transform(actual.reshape(-1, 1))
                    b = scaler.inverse_transform(expected.reshape(-1, 1))
                    error = float(np.max(np.abs(a-b)))
                    clipped = np.abs(np.maximum(a,0)-np.maximum(b,0))
                    ok = np.allclose(actual, expected, rtol=1e-4, atol=1e-4) and error <= 0.1
                    passed &= ok
                    print(f'  Scale {scale}: scaled max={np.max(np.abs(actual-expected)):.8f}, count max={error:.6f}, clipped max={clipped.max():.6f}, clipped MAE={clipped.mean():.6f} | {"PASS" if ok else "FAIL"}')
                if not passed:
                    failed.append(name)
            except Exception as exc:
                print(f'FAIL: {exc}')
                failed.append(name)
    print('\nFailed models: ' + ', '.join(failed) if failed else '\nAll six models passed.')
    return int(bool(failed))

if __name__ == '__main__':
    raise SystemExit(main())
