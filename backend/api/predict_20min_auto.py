"""POST /api/predict_20min_auto — automatic source-data retrieval."""

from http.server import BaseHTTPRequestHandler
import json
import os
import time
import traceback

from src.lstm_inference import InputError, predict
from src.lstm_data_adapter import build_request


def log(message):
    print(f'[LSTM API] {message}', flush=True)


class handler(BaseHTTPRequestHandler):

    def _cors(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Access-Control-Max-Age', '600')

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _send(self, status, payload):
        body = json.dumps(payload, allow_nan=False).encode('utf-8')

        self.send_response(status)
        self._cors()
        self.send_header(
            'Content-Type',
            'application/json; charset=utf-8'
        )
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        started = time.perf_counter()
        stage = 'initialization'

        try:
            log('Request received')

            # -----------------------------------------
            # Environment configuration
            # -----------------------------------------
            log(f'Runtime: {os.getenv("LSTM_RUNTIME", "litert")}')
            log(f'Working directory: {os.getcwd()}')
            log(f'Model root: {os.getenv("LSTM_MODEL_ROOT", "models/lstm")}')
            log(
                'Source API configured: '
                f'{bool(os.getenv("LSTM_SOURCE_API_BASE"))}'
            )

            # -----------------------------------------
            # Validate request
            # -----------------------------------------
            stage = 'request validation'

            size = int(self.headers.get('Content-Length', '0'))

            if size < 1 or size > 4096:
                return self._send(
                    413,
                    {'error': 'Request body must be 1–4096 bytes'}
                )

            body = json.loads(self.rfile.read(size))

            if not isinstance(body, dict):
                raise InputError('Expected a JSON object')

            log(f'Sensor: {body.get("sensor_id")}')
            log(f'Variant: {body.get("variant")}')
            log(f'Origin: {body.get("origin_timestamp")}')
            log(f'Date: {body.get("date")}')
            log(f'Period: {body.get("period")}')

            # -----------------------------------------
            # Retrieve source data
            # -----------------------------------------
            stage = 'source data retrieval'
            step_started = time.perf_counter()

            log('Building prediction request...')

            request = build_request(
                body.get('sensor_id'),
                body.get('variant'),
                origin_timestamp=body.get('origin_timestamp'),
                date=body.get('date'),
                period=body.get('period'),
                include_actuals=body.get('include_actuals', False)
            )

            log(
                f'Source data retrieved in '
                f'{time.perf_counter() - step_started:.3f}s'
            )

            log(
                f'Observation count: '
                f'{len(request.get("observations", []))}'
            )

            log(f'Resolved origin: {request.get("origin_timestamp")}')

            actuals = request.pop('_actual_counts', None)

            # -----------------------------------------
            # Model inference
            # -----------------------------------------
            stage = 'model loading and inference'
            step_started = time.perf_counter()

            log('Starting model inference...')

            result = predict(request)

            log(
                f'Inference completed in '
                f'{time.perf_counter() - step_started:.3f}s'
            )

            log(
                f'Generated {len(result["predictions"])} predictions'
            )

            # -----------------------------------------
            # Attach actual observations
            # -----------------------------------------
            stage = 'actual count comparison'

            if actuals is not None:
                for item in result['predictions']:
                    actual = actuals.get(item['timestamp'])

                    item['actual_count'] = actual

                    item['absolute_error'] = (
                        None if actual is None
                        else round(
                            abs(item['predicted_count'] - actual),
                            3
                        )
                    )

            # -----------------------------------------
            # Return successful response
            # -----------------------------------------
            stage = 'response serialization'

            log(
                f'Prediction successful. Total time: '
                f'{time.perf_counter() - started:.3f}s'
            )

            return self._send(200, result)

        except (InputError, json.JSONDecodeError) as exc:
            log(f'INPUT ERROR at {stage}: {exc}')

            return self._send(400, {'error': str(exc)})

        except FileNotFoundError as exc:
            log(f'FILE ERROR at {stage}: {exc}')
            traceback.print_exc()

            return self._send(
                503,
                {'error': 'Model artifacts not deployed'}
            )

        except Exception as exc:
            log(f'FAILED at stage: {stage}')
            log(f'Exception type: {type(exc).__name__}')
            log(f'Exception message: {exc}')
            log(
                f'Elapsed time: '
                f'{time.perf_counter() - started:.3f}s'
            )

            traceback.print_exc()

            return self._send(
                503,
                {
                    'error':
                    'Prediction service or upstream data unavailable'
                }
            )

    def do_GET(self):
        return self._send(
            405,
            {'error': 'Use POST with JSON body'}
        )