"""Compare exported NumPy LSTM inference with the original Keras models."""
from pathlib import Path
import sys

import joblib
import numpy as np
import tensorflow as tf

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from src.numpy_lstm import NumpyLSTM

MODEL_ROOT = ROOT / 'backend' / 'models' / 'lstm'
RTOL = 1e-4
ATOL = 1e-4
MAX_COUNT_ERROR = 0.1


def verify(folder):
    keras_model = tf.keras.models.load_model(folder / 'model.keras', compile=False)
    numpy_model = NumpyLSTM(folder / 'weights.npz')
    prep = joblib.load(folder / 'preprocessing.joblib')
    rng = np.random.default_rng(42)
    max_error = 0.0
    max_count_error = 0.0
    for scale in (0.1, 1.0, 3.0):
        inputs = [rng.normal(0, scale, size=(128, *[int(v) for v in tensor.shape[1:]])).astype(np.float32)
                  for tensor in keras_model.inputs]
        if len(inputs) == 1:
            inputs = inputs[0]
        expected = np.asarray(keras_model(inputs, training=False))
        actual = np.asarray(numpy_model.predict(inputs))
        if expected.shape != actual.shape:
            raise AssertionError(f'Output shape mismatch: {expected.shape} vs {actual.shape}')
        if not (np.isfinite(expected).all() and np.isfinite(actual).all()):
            raise AssertionError('Non-finite model output')
        error = float(np.max(np.abs(expected - actual)))
        max_error = max(max_error, error)
        expected_counts = prep['scaler_y'].inverse_transform(expected.reshape(-1, 1))
        actual_counts = prep['scaler_y'].inverse_transform(actual.reshape(-1, 1))
        count_error = float(np.max(np.abs(expected_counts - actual_counts)))
        max_count_error = max(max_count_error, count_error)
        print(f'  Scale {scale}: scaled error={error:.8f}, count error={count_error:.6f}')
        np.testing.assert_allclose(actual, expected, rtol=RTOL, atol=ATOL, equal_nan=False)
        if not np.isfinite(count_error) or count_error >= MAX_COUNT_ERROR:
            raise AssertionError(f'Count error {count_error:.6f} exceeds acceptance threshold ({MAX_COUNT_ERROR})')
    print(f'PASS {folder.parent.name}/{folder.name} | Scaled error: {max_error:.8f} | WiFi count error: {max_count_error:.6f}')


def main():
    failures = []
    for sensor in ('kj011', 'kj016'):
        for variant in ('LSTM-1', 'LSTM-2', 'LSTM-3'):
            print(f'\nTesting {sensor}/{variant}')
            try:
                verify(MODEL_ROOT / sensor / variant)
            except Exception as exc:
                failures.append(f'{sensor}/{variant}')
                print(f'FAIL: {exc}')
    if failures:
        print('\nFailed models: ' + ', '.join(failures))
        raise SystemExit(1)
    print('\nAll six models passed verification (2,304 synthetic windows).')


if __name__ == '__main__':
    main()
