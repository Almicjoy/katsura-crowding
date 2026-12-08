
"""Export trained Keras LSTM models for NumPy-only inference."""

from pathlib import Path

import numpy as np
import tensorflow as tf


ROOT = Path(__file__).resolve().parents[2]
MODEL_ROOT = ROOT / "backend" / "models" / "lstm"


def export_model(folder):
    model = tf.keras.models.load_model(
        folder / "model.keras",
        compile=False,
    )

    lstm = next(
        layer for layer in model.layers
        if isinstance(layer, tf.keras.layers.LSTM)
    )

    dense = next(
        layer for layer in model.layers
        if isinstance(layer, tf.keras.layers.Dense)
    )

    lstm_config = lstm.get_config()
    dense_config = dense.get_config()

    supported = {
        "InputLayer",
        "LSTM",
        "Concatenate",
        "Dense",
        "Reshape",
    }

    for layer in model.layers:
        if type(layer).__name__ not in supported:
            raise ValueError(
                f"Unsupported layer: {type(layer).__name__}"
            )

    if lstm_config["return_sequences"]:
        raise ValueError("Sequence outputs are not supported")

    if lstm_config["go_backwards"]:
        raise ValueError("Backward LSTM is not supported")

    if lstm_config["stateful"]:
        raise ValueError("Stateful LSTM is not supported")

    if lstm_config["return_state"]:
        raise ValueError("Multiple LSTM outputs are not supported")

    if lstm_config["recurrent_activation"] != "sigmoid":
        raise ValueError("Unsupported recurrent activation")

    if lstm_config["activation"] not in ("relu", "tanh"):
        raise ValueError("Unsupported LSTM activation")

    if dense_config["activation"] not in ("linear", "relu"):
        raise ValueError("Unsupported dense activation")

    kernel, recurrent_kernel, bias = lstm.get_weights()
    dense_kernel, dense_bias = dense.get_weights()

    output = folder / "weights.npz"

    np.savez_compressed(
        output,
        lstm_kernel=kernel,
        lstm_recurrent_kernel=recurrent_kernel,
        lstm_bias=bias,
        lstm_activation=lstm_config["activation"],
        dense_kernel=dense_kernel,
        dense_bias=dense_bias,
        dense_activation=dense_config["activation"],
    )

    print(f"Exported: {output.relative_to(ROOT)}")
    print(f"  LSTM activation: {lstm_config['activation']}")
    print(f"  Dense activation: {dense_config['activation']}")
    print(f"  Size: {output.stat().st_size / 1024:.1f} KB")


def main():
    for sensor in ("kj011", "kj016"):
        for variant in ("LSTM-1", "LSTM-2", "LSTM-3"):
            export_model(MODEL_ROOT / sensor / variant)


if __name__ == "__main__":
    main()
