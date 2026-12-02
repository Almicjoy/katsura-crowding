"""GET /api/historical_daytype_profile?sensor=AMPM18-KJ016&day_type=class_weekday&weekday=0

288-bin historical mean profile. Only completed days strictly before today (JST).
weekday: 0..4 for class/non-class weekdays; 5 or 6 for weekends;
not used for holidays. Progressive cache filling through existing JRISS/Upstash helpers.
"""
import json
import os
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import requests
from requests.auth import HTTPBasicAuth
from api._common import load_days, fill_days
from api.day_info_2 import build_day_info

JST = ZoneInfo('Asia/Tokyo')
FIRST = date.fromisoformat(os.environ.get('HISTORY_FIRST_DATE', '2026-04-01'))
KINDS = {'class_weekday', 'non_class_weekday', 'weekend', 'holiday'}


def make_profile(sensor, day_type, weekday=None, lookback_days=365, max_days=365):
    if day_type not in KINDS:
        raise ValueError('Invalid day_type')
    if day_type == 'holiday':
        weekday = None
    elif weekday is None or weekday not in (range(5) if day_type.endswith('weekday') else (5, 6)):
        raise ValueError('weekday must be 0..4 for weekdays, or 5/6 for weekends')
    if not (1 <= lookback_days <= 1460 and 1 <= max_days <= 1460):
        raise ValueError('lookback_days and max_days must be between 1 and 1460')

    today = datetime.now(JST).date()
    first = max(FIRST, today - timedelta(days=lookback_days))
    candidates = []
    d = today - timedelta(days=1)
    while d >= first and len(candidates) < max_days:
        info = build_day_info(d)
        if info.get('day_type') == day_type and (weekday is None or d.weekday() == weekday):
            candidates.append(d)
        d -= timedelta(days=1)

    states = {}
    for i in range(0, len(candidates), 40):
        states.update(load_days(sensor, candidates[i:i+40]))
    unknown = [d for d in candidates if states[d]['state'] == 'unknown']
    if unknown and all(os.environ.get(k) for k in ('JRISS_DAILY_URL', 'JRISS_USERNAME', 'JRISS_PASSWORD')):
        auth = HTTPBasicAuth(os.environ['JRISS_USERNAME'], os.environ['JRISS_PASSWORD'])
        fill_days(unknown, os.environ['JRISS_DAILY_URL'].rstrip('/'), auth, budget_s=5, workers=4)
        for i in range(0, len(unknown), 40):
            states.update(load_days(sensor, unknown[i:i+40]))

    sums = [0.0] * 288
    ns = [0] * 288
    used = []
    for d in candidates:
        state = states[d]
        counts = state.get('counts')
        if state['state'] != 'ready' or not isinstance(counts, list) or len(counts) != 288:
            continue
        used.append(d.isoformat())
        for i, value in enumerate(counts):
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                sums[i] += value
                ns[i] += 1
    means = [round(sums[i] / ns[i], 2) if ns[i] else None for i in range(288)]
    valid = [(i, v) for i, v in enumerate(means) if v is not None]
    peak_i, peak_v = max(valid, key=lambda x: x[1]) if valid else (None, None)
    return {
        'sensor': sensor, 'day_type': day_type, 'weekday': weekday,
        'cutoff_exclusive': today.isoformat(), 'lookback_days': lookback_days,
        'sample_days': len(used), 'eligible_days': len(candidates),
        'pending_days': sum(states[d]['state'] == 'unknown' for d in candidates),
        'slot_counts': means, 'slot_sample_counts': ns,
        'peak_slot': peak_i, 'peak_count': peak_v,
        'historical_dates': used,
    }


class handler(BaseHTTPRequestHandler):
    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Cache-Control', 'public, max-age=30')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_json(204, {})

    def do_GET(self):
        try:
            q = parse_qs(urlparse(self.path).query)
            sensor = (q.get('sensor') or [''])[0]
            if not sensor.startswith('AMPM18-KJ') or not sensor[9:].isdigit():
                raise ValueError('Invalid sensor ID')
            kind = (q.get('day_type') or ['class_weekday'])[0]
            wd = (q.get('weekday') or [None])[0]
            wd = int(wd) if wd is not None else None
            lookback = int((q.get('lookback_days') or ['365'])[0])
            max_days = int((q.get('max_days') or ['365'])[0])
            self.send_json(200, make_profile(sensor, kind, wd, lookback, max_days))
        except ValueError as exc:
            self.send_json(400, {'error': str(exc)})
        except requests.RequestException as exc:
            self.send_json(502, {'error': 'Historical data service unavailable', 'detail': str(exc)})
        except Exception as exc:
            import traceback
            traceback.print_exc()
            self.send_json(500, {'error': type(exc).__name__, 'detail': str(exc)})
