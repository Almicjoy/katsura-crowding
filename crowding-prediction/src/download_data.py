# ============================================================
# DOWNLOAD KATSURA CAMPUS HISTORICAL WI-FI DATA
# ============================================================
#
# Run from the project root with the backend API running.
#
# Dependencies:
#   pip install requests
#
# Default run (2026-04-01 to 2026-10-31, all sensors):
#   python src/download_data.py
#
# Download historical data from 2021 through 2026:
#   python src/download_data.py --start 2021-01-01 --end 2026-11-24
#
# Download only cafeteria entrance sensors:
#   python src/download_data.py --start 2021-01-01 --end 2026-11-24 \
#       --sensors AMPM18-KJ011 AMPM18-KJ016
#
# Download all relevant sensors, excluding KJ010 and KJ017:
#   python src/download_data.py --start 2021-01-01 --end 2026-11-24 \
#       --sensors AMPM18-KJ008 AMPM18-KJ009 AMPM18-KJ011 \
#                 AMPM18-KJ012 AMPM18-KJ013 AMPM18-KJ014 \
#                 AMPM18-KJ015 AMPM18-KJ016
#
# Adjust request delay:
#   python src/download_data.py --start 2021-01-01 --end 2026-11-24 \
#       --delay 0.5
#
# Cache location:
#   ./data/cache/wifi/<sensor_id>/<YYYY-MM-DD>.json
#
# IMPORTANT:
# - Existing valid cache files are automatically skipped.
# - Missing or invalid files are downloaded again.
# - Running the same command again resumes missing downloads.
# - HTTP 404 responses are reported as unavailable.
# - The script does not delete existing cached data.
# ============================================================
from __future__ import annotations

import argparse
import json
import os
import random
import time
from datetime import date, timedelta
from pathlib import Path

import requests

START = date(2026, 4, 1)
END = date(2026, 10, 31)
SENSORS = [f"AMPM18-KJ{x:03d}" for x in (8, 9, 10, 11, 12, 13, 14, 15, 16, 17)]
BASE_URL = os.environ.get('CROWDING_API_URL', 'http://localhost:3000').rstrip('/')
CACHE = Path('./data/cache')


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    tmp.replace(path)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def get_json(session, url, params, attempts=4, timeout=45):
    for attempt in range(attempts):
        try:
            response = session.get(url, params=params, timeout=timeout)
            if response.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f'HTTP {response.status_code}', response=response)
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            if attempt == attempts - 1:
                raise
            delay = min(30, 2 ** attempt + random.uniform(0, 0.5))
            print(f'  Retry {attempt + 1}/{attempts - 1} after {delay:.1f}s: {exc}', flush=True)
            time.sleep(delay)


def days_between(start, end):
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def wifi_path(sensor, day):
    return CACHE / 'wifi' / sensor / f'{day.isoformat()}.json'


def valid_day(payload, sensor, day):
    if not isinstance(payload, dict) or payload.get('sensor') != sensor:
        return False
    info = payload.get('date')
    reported_date = info.get('date') if isinstance(info, dict) else info
    if reported_date != day.isoformat():
        return False
    hours = payload.get('hours')
    return (isinstance(hours, list) and len(hours) == 24 and
            all(isinstance(h, dict) and isinstance(h.get('slot_counts'), list)
                and len(h['slot_counts']) == 12 for h in hours))


def download_wifi(session, start, end, sensors, delay, refresh=False):
    total = (end - start).days * len(sensors) + len(sensors)
    done = skipped = missing = failed = 0
    for day in days_between(start, end):
        for sensor in sensors:
            path = wifi_path(sensor, day)
            if path.exists() and not refresh:
                try:
                    cached = read_json(path)
                    if valid_day(cached, sensor, day):
                        skipped += 1
                        continue
                    print(f'Invalid cached response, refetching: {path}', flush=True)
                except (OSError, ValueError):
                    print(f'Unreadable cached response, refetching: {path}', flush=True)
            try:
                data = get_json(session, f'{BASE_URL}/api/history_day_cache',
                                {'sensor': sensor, 'date': day.isoformat()})
                if not valid_day(data, sensor, day):
                    raise ValueError('Endpoint response missing matching sensor/date or five-minute slot_counts')
                write_json(path, data)
                done += 1
            except requests.HTTPError as exc:
                if exc.response is not None and exc.response.status_code == 404:
                    missing += 1
                    print(f'No data: {sensor} {day}', flush=True)
                else:
                    failed += 1
                    print(f'Wi-Fi error {sensor} {day}: {exc}', flush=True)
            except (requests.RequestException, ValueError, OSError) as exc:
                failed += 1
                print(f'Wi-Fi error {sensor} {day}: {exc}', flush=True)
            if delay:
                time.sleep(delay)
        print(f'Wi-Fi through {day}: saved={done}, cached={skipped}, unavailable={missing}, errors={failed} / {total}', flush=True)
    return done, skipped, missing, failed



def main():
    global CACHE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start', type=date.fromisoformat, default=START)
    parser.add_argument('--end', type=date.fromisoformat, default=END)
    parser.add_argument('--sensors', nargs='+', default=SENSORS)
    parser.add_argument('--cache-dir', type=Path, default=CACHE)
    parser.add_argument('--delay', type=float, default=0.35,
                        help='Seconds between attempted requests')
    args = parser.parse_args()
    if args.end < args.start or args.delay < 0:
        parser.error('Invalid date range or negative delay')
    CACHE = args.cache_dir
    with requests.Session() as session:
        downloaded, skipped, missing, failed = download_wifi(
            session, args.start, args.end, args.sensors, args.delay
        )
    print(f'\nFinished. Downloaded: {downloaded}; already cached: {skipped}; '
          f'not found (404): {missing}; failed: {failed}.')
    print(f'Cache directory: {CACHE / "wifi"}')


if __name__ == '__main__':
    main()
