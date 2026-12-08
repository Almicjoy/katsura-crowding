
"""Lightweight inference for exported Keras LSTM models."""

import numpy as np


def sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -80, 80)))


def activate(x, name):
    if name == "relu":
        return np.maximum(x, 0)

    if name == "tanh":
        return np.tanh(x)

    if name == "linear":
        return x

    raise ValueError(f"Unsupported activation: {name}")


class NumpyLSTM:

    def __init__(self, path):
        with np.load(path, allow_pickle=False) as weights:
            self.kernel = weights["lstm_kernel"]
            self.recurrent_kernel = weights[
                "lstm_recurrent_kernel"
            ]
            self.bias = weights["lstm_bias"]

            self.lstm_activation = str(
                weights["lstm_activation"].item()
            )

            self.dense_kernel = weights["dense_kernel"]
            self.dense_bias = weights["dense_bias"]

            self.dense_activation = str(
                weights["dense_activation"].item()
            )

        self.units = self.recurrent_kernel.shape[0]

    def predict(self, inputs, verbose=0):
        if isinstance(inputs, (list, tuple)):
            sequence, context = inputs
            context = np.asarray(context, dtype=np.float32)
        else:
            sequence = inputs
            context = None

        sequence = np.asarray(sequence, dtype=np.float32)

        batch_size, timesteps, features = sequence.shape

        if features != self.kernel.shape[0]:
            raise ValueError("Incorrect sequence feature count")

        h = np.zeros(
            (batch_size, self.units),
            dtype=np.float32,
        )

        cell = np.zeros_like(h)

        # Process each timestep.
        for t in range(timesteps):
            z = (
                sequence[:, t, :] @ self.kernel
                + h @ self.recurrent_kernel
                + self.bias
            )

            # Keras gate order:
            # input, forget, candidate, output
            zi, zf, zg, zo = np.split(z, 4, axis=-1)

            i = sigmoid(zi)
            f = sigmoid(zf)
            g = activate(zg, self.lstm_activation)
            o = sigmoid(zo)

            cell = f * cell + i * g

            h = o * activate(
                cell,
                self.lstm_activation,
            )

        # Add future/context features for LSTM-2 and LSTM-3.
        if context is not None:
            h = np.concatenate([h, context], axis=-1)

        if h.shape[-1] != self.dense_kernel.shape[0]:
            raise ValueError("Incorrect dense input dimensions")

        output = h @ self.dense_kernel + self.dense_bias

        output = activate(
            output,
            self.dense_activation,
        )

        return output.reshape(batch_size, -1, 1)
