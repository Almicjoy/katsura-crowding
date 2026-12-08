#!/usr/bin/env python3
"""Prepare five-minute Wi-Fi LSTM observations and refresh day_info_2 metadata.

Run from project root:
 python experiments/05_ltsm/prepare_data.py --api-base https://localhost:3000

 python experiments/05_ltsm/prepare_data.py \
  --cache-root data/cache/wifi \
  --calendar-cache data/experiments/daily_mlr/day_info_2_cache.json \
  --sensor-history src/sensor_history.py \
  --api-base http://localhost:3000 \
  --output data/experiments/ltsm/prepared_5min.csv

Outputs a flat, sorted CSV and a refreshed calendar JSON. The existing train.py
currently reads the raw Wi-Fi cache and calendar JSON directly; the CSV is an
inspectable prepared artifact, not yet a replacement for train.py's loader.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[2] if Path(__file__).resolve().parent.name == '05_ltsm' else Path.cwd()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.historical_profile_utils import eligibility, iter_rows

SENSORS = ['AMPM18-KJ011', 'AMPM18-KJ016']
PHASES = {'adjustment', 'classes', 'exams', 'summer_break', 'winter_break', 'spring_break', 'other'}
DAY_TYPES = {'class_weekday', 'non_class_weekday', 'weekend', 'holiday'}


def calendar_ok(info):
    return (isinstance(info, dict)
            and info.get('day_type') in DAY_TYPES
            and info.get('academic_phase') in PHASES
            and info.get('term') in (1, 2)
            and isinstance(info.get('semester_week'), int)
            and info['semester_week'] >= 1)


def dates_in_cache(cache_root, sensors, start, end):
    found = set()
    for sensor in sensors:
        for path in (cache_root / sensor).glob('*.json'):
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', path.stem):
                continue
            try:
                date.fromisoformat(path.stem)
            except ValueError:
                continue
            if (not start or path.stem >= start) and (not end or path.stem <= end):
                found.add(path.stem)
    return sorted(found)


def refresh_calendar(dates, cache_file, api_base, timeout, force, offline):
    cache = {}
    if cache_file.exists():
        cache = json.loads(cache_file.read_text(encoding='utf-8'))
        if not isinstance(cache, dict):
            raise ValueError('Calendar cache must be a JSON object keyed by YYYY-MM-DD')
    session = requests.Session()
    failed = []
    updated = 0
    for d in dates:
        if not force and calendar_ok(cache.get(d)):
            continue
        if offline:
            failed.append(d)
            continue
        try:
            response = session.get(f'{api_base.rstrip("/")}/api/day_info_2',
                                   params={'date': d}, timeout=timeout)
            response.raise_for_status()
            payload = response.json()
            if not calendar_ok(payload) or payload.get('date') != d:
                raise ValueError('API response missing valid day_type, academic_phase, term, or semester_week')
            cache[d] = payload
            updated += 1
        except (requests.RequestException, ValueError) as exc:
            print(f'WARNING: {d}: {exc}', file=sys.stderr)
            failed.append(d)
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Calendar: {updated} refreshed, {len(failed)} unresolved')
    if failed:
        raise SystemExit('Calendar incomplete. Deploy updated day_info_2 first, or provide a complete --calendar-cache. '
                         f'First unresolved dates: {failed[:8]}')
    return cache


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cache-root', type=Path, default=Path('data/cache/wifi'))
    p.add_argument('--calendar-cache', type=Path, default=Path('data/experiments/daily_mlr/day_info_2_cache.json'))
    p.add_argument('--sensor-history', type=Path, default=Path('src/sensor_history.py'))
    p.add_argument('--api-base', default='http://localhost:3000')
    p.add_argument('--output', type=Path, default=Path('data/experiments/ltsm/prepared_5min.csv'))
    p.add_argument('--start', help='Inclusive YYYY-MM-DD')
    p.add_argument('--end', help='Inclusive YYYY-MM-DD')
    p.add_argument('--force-refresh-calendar', action='store_true')
    p.add_argument('--offline', action='store_true', help='Use existing calendar cache only')
    p.add_argument('--timeout', type=int, default=20)
    a = p.parse_args()
    for value in (a.start, a.end):
        if value:
            date.fromisoformat(value)
    if a.start and a.end and a.start > a.end:
        p.error('--start must not exceed --end')
    dates = dates_in_cache(a.cache_root, SENSORS, a.start, a.end)
    if not dates:
        raise SystemExit(f'No sensor JSON days found under {a.cache_root}')
    calendar = refresh_calendar(dates, a.calendar_cache, a.api_base, a.timeout,
                                a.force_refresh_calendar, a.offline)
    stats = Counter()
    eligible = eligibility(a.sensor_history)
    rows = (r for r in iter_rows(a.cache_root, calendar, eligible, SENSORS, stats)
            if (not a.start or r['date'] >= a.start) and (not a.end or r['date'] <= a.end))
    df = pd.DataFrame.from_records(rows)
    if df.empty:
        raise SystemExit(f'No eligible observations; loader statistics: {dict(stats)}')
    df['academic_phase'] = df['date'].map(lambda d: calendar[d]['academic_phase'])
    df['term'] = df['date'].map(lambda d: calendar[d]['term']).astype('int8')
    # Do not create artificial counts or fill missing weather here: train-only
    # preprocessing handles missing weather without leaking test-set statistics.
    if df.duplicated(['sensor', 'date', '5_min_period']).any():
        raise SystemExit('Duplicate sensor/date/5_min_period rows')
    df = df.sort_values(['sensor', 'date', '5_min_period']).reset_index(drop=True)
    df['timestamp_jst'] = (pd.to_datetime(df['date'])
                           + pd.to_timedelta(df['5_min_period'] * 5, unit='min'))
    columns = ['timestamp_jst', 'date', 'sensor', '5_min_period', 'users',
               'temperature', 'rainfall', 'day_of_week', 'day_type',
               'academic_phase', 'semester_week', 'term']
    a.output.parent.mkdir(parents=True, exist_ok=True)
    df[columns].to_csv(a.output, index=False)
    print(f'Saved {len(df):,} observations across {df.date.nunique()} dates to {a.output}')
    print('Sensor rows:', df.groupby('sensor').size().to_dict())
    print('Academic phases:', df.groupby('academic_phase').size().to_dict())
    print('Loader stats:', dict(stats))
    print('Note: current train.py does not yet read this CSV; update its loader before using it directly.')


if __name__ == '__main__':
    main()
