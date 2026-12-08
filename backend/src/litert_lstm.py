"""LiteRT inference adapter for the exported fixed-length LSTM models."""
from threading import Lock
import numpy as np

class LiteRTLSTM:
    def __init__(self, path):
        from ai_edge_litert.interpreter import Interpreter
        self.interpreter = Interpreter(model_path=str(path), num_threads=1)
        self.lock = Lock()

    def predict(self, inputs, verbose=0):
        arrays = list(inputs) if isinstance(inputs, (list, tuple)) else [inputs]
        arrays = [np.asarray(x, dtype=np.float32) for x in arrays]
        with self.lock:
            details = self.interpreter.get_input_details()
            ordered = sorted(details, key=lambda d: len(d['shape']), reverse=True)
            if len(ordered) != len(arrays):
                raise ValueError('Incorrect number of model inputs')
            for d, x in zip(ordered, arrays):
                self.interpreter.resize_tensor_input(d['index'], x.shape, strict=True)
            self.interpreter.allocate_tensors()
            for d, x in zip(ordered, arrays):
                self.interpreter.set_tensor(d['index'], x)
            self.interpreter.invoke()
            outputs = self.interpreter.get_output_details()
            if len(outputs) != 1:
                raise RuntimeError('Expected one model output')
            result = self.interpreter.get_tensor(outputs[0]['index'])
            if not np.isfinite(result).all():
                raise RuntimeError('Non-finite LiteRT output')
            return result
