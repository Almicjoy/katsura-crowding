"""Convert trained Keras LSTM models to LiteRT."""

from pathlib import Path

import tensorflow as tf


ROOT = Path(__file__).resolve().parents[2]
MODEL_ROOT = ROOT / "backend" / "models" / "lstm"


def export_model(folder):
    model = tf.keras.models.load_model(
        folder / "model.keras",
        compile=False,
    )

    # Rebuild the model with unrolled LSTM operations.
    # Our input sequence has a fixed length of 12.
    def clone_layer(layer):
        config = layer.get_config()

        if isinstance(layer, tf.keras.layers.LSTM):
            config["unroll"] = True

        return layer.__class__.from_config(config)

    export_model = tf.keras.models.clone_model(
        model,
        clone_function=clone_layer,
    )

    export_model.set_weights(model.get_weights())

    converter = tf.lite.TFLiteConverter.from_keras_model(
        export_model
    )

    # Only allow built-in LiteRT operations.
    converter.target_spec.supported_ops = [
        tf.lite.OpsSet.TFLITE_BUILTINS
    ]

    # Preserve floating-point weights.
    converter.optimizations = []

    converted = converter.convert()

    output = folder / "model.tflite"
    output.write_bytes(converted)

    print(f"PASS: {folder.parent.name}/{folder.name}")
    print(f"  Size: {output.stat().st_size / 1024:.2f} KB")


def main():
    failed = []

    for sensor in ("kj011", "kj016"):
        for variant in ("LSTM-1", "LSTM-2", "LSTM-3"):
            folder = MODEL_ROOT / sensor / variant

            try:
                export_model(folder)

            except Exception as exc:
                failed.append(f"{sensor}/{variant}")
                print(f"FAIL: {sensor}/{variant}")
                print(exc)

    if failed:
        print("\nFailed models:", ", ".join(failed))
        raise SystemExit(1)

    print("\nAll six models converted successfully.")


if __name__ == "__main__":
    main()