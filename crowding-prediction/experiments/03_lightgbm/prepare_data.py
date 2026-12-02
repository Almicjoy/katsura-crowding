#!/usr/bin/env python3
"""Prepare Experiment 3 LightGBM remaining-day examples from cached /api/history_day_cache JSON.

Uses /api/day_info_2 for day_type, is_class_day, and lecture_number.
H1 matches sensor + weekday + day_type + lecture_day + exact 5-minute slot,
using strictly earlier eligible dates. The output schema matches
train_lightgbm.py. No-H1 features use observed data only; H1 is retained for benchmark/augmented model.

Example:
 python experiments/03_lightgbm/prepare_data.py \
   --cache-root data/cache/wifi --output-dir data/experiments/daily_mlr \
   --sensor-history src/sensor_history.py --start 2025-10-01 \
   --end 2026-11-24 --api-base http://localhost:3000
"""
from __future__ import annotations
import argparse
import importlib.util
import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
import numpy as np
import pandas as pd
import requests

SENSORS = ('AMPM18-KJ011', 'AMPM18-KJ016')
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')

def load_history_helper(path):
    spec = importlib.util.spec_from_file_location('sensor_history', path)
    if spec is None or spec.loader is None:
        raise ValueError(f'Cannot import sensor history from {path}')
    mod = importlib.util.module_from_spec(spec)
    sys.modules['sensor_history'] = mod
    spec.loader.exec_module(mod)
    return mod.sensor_is_eligible

def num(value):
    try:
        n = float(value)
        return n if np.isfinite(n) else np.nan
    except (ValueError, TypeError):
        return np.nan

def read_sensor_day(path):
    """Read 288 slot counts and repeat each hour's weather over its 12 slots."""
    data = json.loads(path.read_text(encoding='utf-8'))
    obs = np.full(288, np.nan)
    temp = np.full(288, np.nan)
    rain = np.full(288, np.nan)
    hours = data.get('hours')
    if not isinstance(hours, list):
        raise ValueError(f'{path}: missing hours array (requires full history_day_cache JSON)')
    weather_hours = {}
    if isinstance(data.get('weather'), dict):
        weather_hours = {int(w['hour']): w for w in data['weather'].get('hours', [])
                         if isinstance(w, dict) and str(w.get('hour', '')).isdigit()}
    for h in hours:
        if not isinstance(h, dict):
            continue
        try:
            hour = int(h['hour'])
        except (ValueError, TypeError, KeyError):
            continue
        if not 0 <= hour < 24:
            continue
        slots = h.get('slot_counts')
        if not isinstance(slots, list):
            raise ValueError(f'{path}: hour {hour} has no slot_counts; full-detail cache required')
        for j, value in enumerate(slots[:12]):
            x = num(value)
            if np.isfinite(x) and x >= 0:
                obs[hour * 12 + j] = x
        weather = h.get('weather') or weather_hours.get(hour) or {}
        if not isinstance(weather, dict):
            weather = {}
        t = num(weather.get('temp_c', weather.get('temperature')))
        r = num(weather.get('precipitation_mm', weather.get('rain_mm', weather.get('rainfall'))))
        temp[hour*12:(hour+1)*12] = t
        rain[hour*12:(hour+1)*12] = r
    return obs, temp, rain

def load_calendar(dates, cache_path, api_base, timeout, offline):
    try:
        cache = json.loads(cache_path.read_text(encoding='utf-8')) if cache_path.exists() else {}
    except (OSError, ValueError):
        cache = {}
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with requests.Session() as session:
        for i, d in enumerate(dates):
            v = cache.get(d)
            if isinstance(v, dict) and 'day_type' in v and 'is_class_day' in v and 'lecture_number' in v:
                continue
            if offline:
                continue
            try:
                response = session.get(api_base.rstrip('/') + '/api/day_info_2',
                                       params={'date': d}, timeout=timeout)
                response.raise_for_status()
                info = response.json()
                if not isinstance(info, dict) or 'day_type' not in info or 'is_class_day' not in info:
                    raise ValueError('Invalid day_info_2 response')
                cache[d] = info
            except (requests.RequestException, ValueError) as exc:
                print(f'WARNING: calendar unavailable {d}: {exc}', file=sys.stderr)
            if i % 50 == 0:
                cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding='utf-8')
    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding='utf-8')
    return cache

def finite(x):
    x = np.asarray(x, dtype=float)
    return x[np.isfinite(x)]

def make_state(obs, base, cutoff):
    arr = obs[72:cutoff]
    valid = finite(arr)
    if len(valid) < 6:
        return None
    recent = finite(obs[max(72, cutoff-6):cutoff])
    if not len(recent):
        return None
    prev = finite(obs[max(72, cutoff-12):max(72, cutoff-6)])
    last = float(arr[np.where(np.isfinite(arr))[0][-1]])
    today = obs[max(72, cutoff-6):cutoff]
    hist = base[max(72, cutoff-6):cutoff]
    both = np.isfinite(today) & np.isfinite(hist)
    total = float(hist[both].sum()) if both.any() else np.nan
    # Full observed-day deviation from H1, using paired, valid slots only.
    morning_today = obs[72:cutoff]
    morning_hist = base[72:cutoff]
    morning_both = np.isfinite(morning_today) & np.isfinite(morning_hist)
    morning_actual_total = float(morning_today[morning_both].sum()) if morning_both.any() else np.nan
    morning_hist_total = float(morning_hist[morning_both].sum()) if morning_both.any() else np.nan
    morning_difference = (float((morning_today[morning_both] - morning_hist[morning_both]).mean())
                          if morning_both.any() else np.nan)
    morning_ratio = (morning_actual_total / morning_hist_total
                     if np.isfinite(morning_hist_total) and morning_hist_total > 0 else np.nan)
    ratio = float(today[both].sum()/total) if np.isfinite(total) and total > 0 else np.nan
    return dict(observed_slots=len(valid), observed_mean=float(valid.mean()),
                observed_std=float(valid.std()), observed_max=float(valid.max()),
                observed_sum=float(valid.sum()), last_count=last,
                recent_30m_mean=float(recent.mean()), recent_30m_std=float(recent.std()),
                recent_change=float(recent.mean()-prev.mean()) if len(prev) else np.nan,
                morning_vs_h1_difference=morning_difference,
                morning_vs_h1_ratio=morning_ratio,
                recent_vs_h1_ratio=ratio,
                recent_vs_h1_difference=float((today[both]-hist[both]).mean()) if both.any() else np.nan)

def recent_trajectory(obs, cutoff, n_lags=24):
    """Raw observed 5-minute counts and successive changes, no future values."""
    result = {}
    for j in range(1, n_lags + 1):
        k = cutoff - j
        result[f'lag_{j}'] = float(obs[k]) if k >= 72 and np.isfinite(obs[k]) else np.nan
    for j in range(1, n_lags):
        a, b = result[f'lag_{j}'], result[f'lag_{j+1}']
        result[f'gradient_lag_{j}'] = a - b if np.isfinite(a) and np.isfinite(b) else np.nan
    for label, start, end in [('early_morning', 72, 108),
                              ('pre_lunch', 108, 132),
                              ('lunch', 132, 168),
                              ('afternoon', 168, 204),
                              ('evening', 204, 240)]:
        segment = finite(obs[start:min(end, cutoff)]) if cutoff > start else np.array([])
        result[f'{label}_mean'] = float(segment.mean()) if len(segment) else np.nan
        result[f'{label}_max'] = float(segment.max()) if len(segment) else np.nan
        result[f'{label}_std'] = float(segment.std()) if len(segment) else np.nan
        result[f'{label}_n'] = int(len(segment))
    return result

def slot(value):
    try:
        h, m = map(int, value.split(':'))
    except (ValueError, AttributeError):
        raise ValueError(f'Invalid time: {value}')
    if not (0 <= h < 24 and 0 <= m < 60 and m % 5 == 0):
        raise ValueError(f'Invalid five-minute time: {value}')
    return (60*h+m)//5

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--cache-root', type=Path, default=Path('data/cache/wifi'))
    p.add_argument('--output-dir', type=Path, default=Path('data/experiments/lightgbm'))
    p.add_argument('--sensor-history', type=Path, default=Path('src/sensor_history.py'))
    p.add_argument('--sensor-version-policy', choices=['latest', 'all'], default='latest')
    p.add_argument('--start', default=None, help='First eligible historical date (YYYY-MM-DD)')
    p.add_argument('--end', default=None, help='Last eligible historical date (YYYY-MM-DD)')
    p.add_argument('--api-base', default='http://localhost:3000')
    p.add_argument('--calendar-cache', type=Path, default=None)
    p.add_argument('--offline-calendar', action='store_true', help='Use cached day_info_2 metadata only')
    p.add_argument('--timeout', type=int, default=15)
    p.add_argument('--cutoff-start', default='10:00')
    p.add_argument('--cutoff-end', default='20:00')
    p.add_argument('--cutoff-step', type=int, default=15)
    p.add_argument('--min-history-days', type=int, default=5)
    p.add_argument('--min-observed-coverage', type=float, default=0.9)
    p.add_argument('--min-future-coverage', type=float, default=0.9)
    a = p.parse_args()
    if a.cutoff_step < 5 or a.cutoff_step % 5:
        p.error('--cutoff-step must be a positive multiple of 5')
    try:
        first, last = slot(a.cutoff_start), slot(a.cutoff_end)
    except ValueError as exc:
        p.error(str(exc))
    if first < 78 or last < first or (last-first)*5 % a.cutoff_step:
        p.error('Cutoffs must start at/after 06:30 and align with cutoff-step')
    if not 0 < a.min_observed_coverage <= 1 or not 0 < a.min_future_coverage <= 1:
        p.error('Coverage fractions must be in (0,1]')
    if a.min_history_days < 1:
        p.error('--min-history-days must be >= 1')
    if a.start:
        date.fromisoformat(a.start)
    if a.end:
        date.fromisoformat(a.end)
    if a.start and a.end and a.start > a.end:
        p.error('--start must be <= --end')
    eligible = load_history_helper(a.sensor_history) if a.sensor_version_policy == 'latest' else None
    paths = defaultdict(dict)
    for sid in SENSORS:
        for path in (a.cache_root / sid).glob('*.json'):
            d = path.stem
            if not DATE_RE.fullmatch(d):
                continue
            try:
                date.fromisoformat(d)
            except ValueError:
                continue
            if (a.start and d < a.start) or (a.end and d > a.end):
                continue
            paths[d][sid] = path
    if not paths:
        raise SystemExit(f'No daily sensor JSON files found in {a.cache_root}')
    calendar = load_calendar(sorted(paths), a.calendar_cache or a.output_dir/'day_info_2_cache.json',
                             a.api_base, a.timeout, a.offline_calendar)
    accum = defaultdict(lambda: (np.zeros(288, dtype=float), np.zeros(288, dtype=np.int32)))
    rows = []
    stats = defaultdict(int)
    for sid in SENSORS:
        for d in sorted(paths):
            path = paths[d].get(sid)
            if path is None:
                continue
            if eligible and not eligible(sid, d):
                stats['excluded_sensor_version_or_outage'] += 1
                continue
            info = calendar.get(d)
            if not isinstance(info, dict) or not info.get('day_type'):
                stats['missing_day_type'] += 1
                continue
            wd = date.fromisoformat(d).weekday()
            typ = str(info['day_type'])
            lecture = int(info.get('is_class_day') or 0)
            session = num(info.get('lecture_number'))
            if not np.isfinite(session):
                session = 0.0
            key = (sid, wd, lecture, typ)
            sums, ns = accum[key]
            base = np.full(288, np.nan)
            good = ns >= a.min_history_days
            base[good] = sums[good] / ns[good]
            try:
                obs, temp, rain = read_sensor_day(path)
            except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                print(f'WARNING: skipping {path}: {exc}', file=sys.stderr)
                stats['invalid_json'] += 1
                continue
            for cutoff in range(first, last+1, a.cutoff_step//5):
                if np.isfinite(obs[72:cutoff]).mean() < a.min_observed_coverage:
                    stats['missing_morning'] += 1
                    continue
                state = make_state(obs, base, cutoff)
                if state is None:
                    continue
                state.update(recent_trajectory(obs, cutoff))
                if np.isfinite(obs[cutoff:]).mean() < a.min_future_coverage:
                    stats['missing_future'] += 1
                    continue
                for t in range(cutoff, 288):
                    if not (np.isfinite(obs[t]) and np.isfinite(base[t])):
                        continue
                    rows.append(dict(sensor_id=sid, date=d,
                                     cutoff=f'{cutoff//12:02d}:{(cutoff%12)*5:02d}',
                                     target_time=f'{t//12:02d}:{(t%12)*5:02d}',
                                     target_period=t, cutoff_period=cutoff,
                                     horizon_minutes=(t-cutoff)*5,
                                     weekday=str(wd), lecture_day=str(lecture),
                                     day_type=typ, session=session,
                                     temperature=temp[t], rainfall=rain[t],
                                     historical_profile=base[t], actual=obs[t],
                                     target_sin=np.sin(2*np.pi*t/288),
                                     target_cos=np.cos(2*np.pi*t/288),
                                     cutoff_sin=np.sin(2*np.pi*cutoff/288),
                                     cutoff_cos=np.cos(2*np.pi*cutoff/288), **state))
                stats['forecast_origins'] += 1
            # Add this day only after generating all its forecast examples.
            valid = np.isfinite(obs)
            sums[valid] += obs[valid]
            ns[valid] += 1
            stats[f'{sid}_eligible_days'] += 1
    if not rows:
        raise SystemExit('No examples generated. Check cache, day_info_2, historical coverage and date range.')
    a.output_dir.mkdir(parents=True, exist_ok=True)
    out = a.output_dir / 'lightgbm_forecast_examples.csv'
    pd.DataFrame.from_records(rows).to_csv(out, index=False)
    print(f'Saved {len(rows):,} examples to {out}')
    print('Summary:', dict(stats))
    prepared = pd.DataFrame.from_records(rows)
    for feature in ('morning_vs_h1_difference', 'morning_vs_h1_ratio'):
        values = pd.to_numeric(prepared[feature], errors='coerce')
        print(f'{feature}: valid={values.notna().sum():,}/{len(values):,}, unique={values.nunique():,}')
    print('NOTE: target-hour weather is historical observed weather; replace with forecasts available at cutoff for real-time deployment.')
    print('NOTE: lecture_number is day-level metadata; session is 0 when no lecture_number is reported.')

if __name__ == '__main__':
    main()
