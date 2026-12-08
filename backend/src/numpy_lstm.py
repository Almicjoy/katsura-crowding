"""NumPy inference for exported Keras LSTM weights, with selectable precision."""
import numpy as np


def sigmoid(x):
    out = np.empty_like(x)
    positive = x >= 0
    out[positive] = 1 / (1 + np.exp(-x[positive]))
    e = np.exp(x[~positive])
    out[~positive] = e / (1 + e)
    return out


def activate(x, name):
    if name == 'relu':
        return np.maximum(x, 0)
    if name == 'tanh':
        return np.tanh(x)
    if name == 'linear':
        return x
    raise ValueError(f'Unsupported activation: {name}')


class NumpyLSTM:
    def __init__(self, path, dtype=np.float64):
        self.dtype = np.dtype(dtype)
        with np.load(path, allow_pickle=False) as w:
            self.kernel = w['lstm_kernel'].astype(self.dtype)
            self.recurrent_kernel = w['lstm_recurrent_kernel'].astype(self.dtype)
            self.bias = w['lstm_bias'].astype(self.dtype)
            self.dense_kernel = w['dense_kernel'].astype(self.dtype)
            self.dense_bias = w['dense_bias'].astype(self.dtype)
            self.lstm_activation = str(w['lstm_activation'].item())
            self.dense_activation = str(w['dense_activation'].item())
        self.units = self.recurrent_kernel.shape[0]

    def predict(self, inputs, verbose=0):
        if isinstance(inputs, (list, tuple)):
            sequence, context = inputs
            context = np.asarray(context, dtype=self.dtype)
        else:
            sequence, context = inputs, None
        sequence = np.asarray(sequence, dtype=self.dtype)
        batch, steps, features = sequence.shape
        if features != self.kernel.shape[0]:
            raise ValueError('Incorrect sequence feature count')
        h = np.zeros((batch, self.units), dtype=self.dtype)
        cell = np.zeros_like(h)
        for t in range(steps):
            z = sequence[:, t, :] @ self.kernel + h @ self.recurrent_kernel + self.bias
            zi, zf, zg, zo = np.split(z, 4, axis=-1)
            cell = sigmoid(zf) * cell + sigmoid(zi) * activate(zg, self.lstm_activation)
            h = sigmoid(zo) * activate(cell, self.lstm_activation)
        if context is not None:
            h = np.concatenate([h, context], axis=-1)
        if h.shape[-1] != self.dense_kernel.shape[0]:
            raise ValueError('Incorrect dense input dimensions')
        output = activate(h @ self.dense_kernel + self.dense_bias, self.dense_activation)
        if not np.isfinite(output).all():
            raise FloatingPointError('Non-finite LSTM output')
        return output.astype(np.float32).reshape(batch, -1, 1)
