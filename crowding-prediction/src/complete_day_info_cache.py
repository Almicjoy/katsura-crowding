#!/usr/bin/env python3
"""Fill missing dates in the existing day_info_2 JSON cache using its authoritative API.

Examples:
 python src/complete_day_info_cache.py
 python src/complete_day_info_cache.py --start 2025-10-01 --end 2026-12-02
 python src/complete_day_info_cache.py --api-base https://your-app.vercel.app --end 2026-12-31

Requires: pip install requests
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import requests

TYPES = {'class_weekday', 'non_class_weekday', 'weekend', 'holiday'}
DEFAULT_CACHE = Path('data/experiments/daily_mlr/day_info_2_cache.json')

def valid(value, key):
    if not isinstance(value, dict):
        return False
    class_flag = value.get('is_class_day')
    return (value.get('date', key) == key
            and value.get('day_type') in TYPES
            and (isinstance(class_flag, bool)
                 or (type(class_flag) is int and class_flag in (0, 1))))

def days_between(start, end):
    day = start
    while day <= end:
        yield day.isoformat()
        day += timedelta(days=1)

def atomic_save(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent,
                                     prefix=path.name + '.', suffix='.tmp', delete=False) as f:
        tmp = Path(f.name)
        json.dump(dict(sorted(content.items())), f, ensure_ascii=False, indent=2)
        f.write('\n')
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cache', type=Path, default=DEFAULT_CACHE)
    p.add_argument('--api-base', default='http://localhost:3000')
    p.add_argument('--start', help='Start date YYYY-MM-DD; defaults to earliest cached date, or 2025-10-01')
    p.add_argument('--end', default=date.today().isoformat(), help='End date YYYY-MM-DD (default: today)')
    p.add_argument('--timeout', type=float, default=20)
    p.add_argument('--retries', type=int, default=3)
    p.add_argument('--delay', type=float, default=0.1, help='Seconds between requests')
    p.add_argument('--checkpoint-every', type=int, default=25)
    p.add_argument('--refresh-invalid', action='store_true', help='Refetch malformed cached entries')
    args = p.parse_args()
    if args.retries < 1 or args.checkpoint_every < 1:
        p.error('--retries and --checkpoint-every must be positive')
    if args.cache.exists():
        try:
            data = json.loads(args.cache.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError) as exc:
            p.error(f'Cannot read existing cache safely: {exc}')
        if not isinstance(data, dict):
            p.error('Expected a JSON object keyed by YYYY-MM-DD; refusing to overwrite')
    else:
        data = {}
    try:
        existing_dates = sorted(k for k in data if isinstance(k, str) and len(k) == 10
                                and date.fromisoformat(k).isoformat() == k)
        start = date.fromisoformat(args.start) if args.start else (date.fromisoformat(existing_dates[0]) if existing_dates else date(2025, 10, 1))
        end = date.fromisoformat(args.end)
    except ValueError as exc:
        p.error(f'Invalid date: {exc}')
    if start > end:
        p.error('--start must be <= --end')
    requested = list(days_between(start, end))
    invalid = [d for d in requested if d in data and not valid(data[d], d)]
    if invalid and not args.refresh_invalid:
        print(f'WARNING: {len(invalid)} existing entries are invalid and will be preserved, not overwritten.', file=sys.stderr)
        print('Use --refresh-invalid to repair them from the API.', file=sys.stderr)
    needed = [d for d in requested if d not in data or (args.refresh_invalid and not valid(data[d], d))]
    print(f'Range: {start} through {end} ({len(requested)} days)')
    print(f'Existing entries: {len(data)}; dates to fetch: {len(needed)}')
    if not needed:
        missing = [d for d in requested if not valid(data.get(d), d)]
        print(f'No requests needed. Invalid/missing dates in range: {len(missing)}')
        if missing: print('First problematic dates:', ', '.join(missing[:20]))
        return 1 if missing else 0
    if args.cache.exists():
        backup = args.cache.with_name(args.cache.name + '.bak')
        shutil.copy2(args.cache, backup)
        print(f'Backup: {backup}')
    failed = []
    updated = 0
    with requests.Session() as session:
        for i, d in enumerate(needed, 1):
            error = None
            for attempt in range(args.retries):
                try:
                    resp = session.get(args.api_base.rstrip('/') + '/api/day_info_2',
                                       params={'date': d}, timeout=args.timeout)
                    resp.raise_for_status()
                    item = resp.json()
                    if not valid(item, d):
                        raise ValueError(f'Unexpected day_info_2 response: date={item.get("date") if isinstance(item, dict) else None!r}, day_type={item.get("day_type") if isinstance(item, dict) else None!r}, is_class_day={item.get("is_class_day") if isinstance(item, dict) else None!r}')
                    data[d] = item
                    updated += 1
                    error = None
                    break
                except (requests.RequestException, ValueError) as exc:
                    error = str(exc)
                    if attempt + 1 < args.retries:
                        time.sleep(min(8, 0.5 * (2 ** attempt)))
            if error is not None:
                failed.append(d)
                print(f'FAILED {d}: {error}', file=sys.stderr)
            if i % args.checkpoint_every == 0:
                atomic_save(args.cache, data)
                print(f'Progress: {i}/{len(needed)} fetched; successful={updated}; failed={len(failed)}', flush=True)
            if args.delay and i < len(needed):
                time.sleep(args.delay)
    atomic_save(args.cache, data)
    missing = [d for d in requested if not valid(data.get(d), d)]
    counts = Counter(data[d]['day_type'] for d in requested if valid(data.get(d), d))
    print(f'\nSaved: {args.cache}\nNew/refreshed: {updated}\nFailed fetches: {len(failed)}')
    print('Day types:', dict(sorted(counts.items())))
    print(f'Missing or invalid dates in requested range: {len(missing)}')
    if missing:
        print('First missing/invalid:', ', '.join(missing[:30]))
        print('Rerun this command to retry failures; existing valid entries will be skipped.')
        return 1
    print('COMPLETE: every requested date has valid day_info_2 metadata.')
    return 0

if __name__ == '__main__':
    sys.exit(main())
