#!/usr/bin/env python3
"""Backfill missing full-detail daily WiFi cache files without replacing existing data.

Place in src/complete_wifi_cache.py and run from the repository root.
The API must expose /api/history_day_cache?sensor=...&date=...&detail=full.

Example:
 python src/complete_wifi_cache.py --start 2026-11-10 \
   --api-base http://localhost:3000
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DEFAULT_SENSORS = ('AMPM18-KJ011', 'AMPM18-KJ016')


def valid_full_day(payload, sensor, day):
    """Reject summary-only, malformed, wrong-day and incomplete day responses."""
    if not isinstance(payload, dict) or not isinstance(payload.get('hours'), list):
        return False, 'missing hours list'
    if payload.get('sensor') not in (None, sensor):
        return False, 'sensor mismatch'
    response_date = payload.get('date')
    if isinstance(response_date, dict):
        response_date = response_date.get('date')
    if response_date not in (None, day):
        return False, 'date mismatch'
    hours = payload['hours']
    if len(hours) != 24:
        return False, f'expected 24 hours, received {len(hours)}'
    seen = set()
    for hour in hours:
        if not isinstance(hour, dict):
            return False, 'invalid hour object'
        try:
            h = int(hour['hour'])
        except (KeyError, TypeError, ValueError):
            return False, 'invalid hour index'
        if h in seen or not 0 <= h <= 23:
            return False, 'duplicate/out-of-range hour'
        seen.add(h)
        slots = hour.get('slot_counts')
        if not isinstance(slots, list) or len(slots) != 12:
            return False, f'hour {h}: expected 12 slot_counts (request detail=full)'
        if any(v is None for v in slots):
            return False, f'hour {h}: incomplete slot counts'
    return True, ''


def get_session():
    session = requests.Session()
    retry = Retry(total=3, connect=3, read=3, backoff_factor=0.8,
                  status_forcelist=[429, 500, 502, 503, 504],
                  allowed_methods=['GET'])
    adapter = HTTPAdapter(max_retries=retry, pool_connections=8, pool_maxsize=8)
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    return session


def download_one(sensor, day, args):
    dest = args.cache_root / sensor / f'{day}.json'
    if dest.exists() and not args.replace_invalid:
        return sensor, day, 'skipped', 'already cached'
    if dest.exists() and args.replace_invalid:
        try:
            old = json.loads(dest.read_text(encoding='utf-8'))
            ok, _ = valid_full_day(old, sensor, day)
            if ok:
                return sensor, day, 'skipped', 'valid cache'
        except (OSError, ValueError):
            pass
    if args.dry_run:
        return sensor, day, 'planned', str(dest)

    session = get_session()
    try:
        response = session.get(args.api_base.rstrip('/') + '/api/history_day_cache',
                               params={'sensor': sensor, 'date': day, 'detail': 'full'},
                               timeout=args.timeout)
        if response.status_code == 404:
            return sensor, day, 'unavailable', 'HTTP 404'
        response.raise_for_status()
        payload = response.json()
        ok, reason = valid_full_day(payload, sensor, day)
        if not ok:
            return sensor, day, 'invalid', reason
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Atomic create: don't overwrite a cache file created by another process.
        tmp = dest.with_name(dest.name + f'.{os.getpid()}.{random.randrange(1_000_000)}.tmp')
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
            if dest.exists() and not args.replace_invalid:
                return sensor, day, 'skipped', 'created by another process'
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        return sensor, day, 'saved', str(dest)
    except (requests.RequestException, ValueError, OSError) as exc:
        return sensor, day, 'failed', str(exc)
    finally:
        session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--api-base', default='http://localhost:3000')
    parser.add_argument('--cache-root', type=Path, default=Path('data/cache/wifi'))
    parser.add_argument('--sensors', nargs='+', default=list(DEFAULT_SENSORS))
    parser.add_argument('--start', default='2026-11-10', help='Inclusive first date (default: 2026-11-10)')
    parser.add_argument('--end', help='Inclusive last date (default: yesterday in JST)')
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--timeout', type=float, default=35)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--replace-invalid', action='store_true', help='Replace only malformed/incomplete cache files')
    args = parser.parse_args()
    today = datetime.now(ZoneInfo('Asia/Tokyo')).date()
    try:
        start = date.fromisoformat(args.start)
        end = date.fromisoformat(args.end) if args.end else today - timedelta(days=1)
    except ValueError:
        parser.error('--start and --end must be YYYY-MM-DD')
    if end >= today:
        parser.error('End date must be before today in JST; today may be incomplete')
    if start > end:
        parser.error('Start date must not be after end date')
    if not 1 <= args.workers <= 12:
        parser.error('--workers must be between 1 and 12')

    days = [(start + timedelta(days=i)).isoformat() for i in range((end-start).days + 1)]
    jobs = [(sensor, day) for sensor in args.sensors for day in days]
    print(f'Checking {len(jobs)} sensor-days, {start} through {end}; cache={args.cache_root}', flush=True)
    from collections import Counter
    counts = Counter()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(download_one, sensor, day, args) for sensor, day in jobs]
        for future in as_completed(futures):
            sensor, day, status, detail = future.result()
            counts[status] += 1
            if status not in ('skipped',) or args.dry_run:
                print(f'{status.upper():11} {sensor} {day}: {detail}', flush=True)
    print('Summary:', dict(counts))
    if counts['failed'] or counts['invalid']:
        sys.exit(1)


if __name__ == '__main__':
    main()
