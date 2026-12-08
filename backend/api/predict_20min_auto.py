"""POST /api/predict_20min_auto — automatic source-data retrieval."""
from http.server import BaseHTTPRequestHandler
import json
from src.lstm_inference import InputError, predict
from src.lstm_data_adapter import build_request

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
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if size < 1 or size > 4096:
                return self._send(413, {'error': 'Request body must be 1–4096 bytes'})
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise InputError('Expected a JSON object')
            request = build_request(body.get('sensor_id'), body.get('variant'),
                                    origin_timestamp=body.get('origin_timestamp'),
                                    date=body.get('date'), period=body.get('period'),
                                    include_actuals=body.get('include_actuals', False))
            actuals = request.pop('_actual_counts', None)
            result = predict(request)
            if actuals is not None:
                for item in result['predictions']:
                    actual = actuals.get(item['timestamp'])
                    item['actual_count'] = actual
                    item['absolute_error'] = (None if actual is None else
                                              round(abs(item['predicted_count'] - actual), 3))
            return self._send(200, result)
        except (InputError, json.JSONDecodeError) as exc:
            return self._send(400, {'error': str(exc)})
        except FileNotFoundError:
            return self._send(503, {'error': 'Model artifacts not deployed'})
        except Exception:
            import traceback
            traceback.print_exc()
            return self._send(503, {'error': 'Prediction service or upstream data unavailable'})

    def do_GET(self):
        return self._send(405, {'error': 'Use POST with JSON body'})
