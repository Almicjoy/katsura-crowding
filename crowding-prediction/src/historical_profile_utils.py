#!/usr/bin/env python3
"""Shared input loading and leakage-safe historical-profile utilities for Test 3."""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

import hashlib
import importlib.util
import json
import re
import sys
from datetime import date
from pathlib import Path
import numpy as np
import pandas as pd
VALID_DAY_TYPES = {'class_weekday','non_class_weekday','weekend','holiday'}

def eligibility(path):
    if not path.is_file():
        raise FileNotFoundError(f'Sensor history helper not found: {path}; refusing to skip version filtering')
    spec = importlib.util.spec_from_file_location('sensor_history', path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules['sensor_history'] = mod
    spec.loader.exec_module(mod)
    func = getattr(mod, 'sensor_is_eligible', None)
    if not callable(func):
        raise ValueError(f'{path} does not define callable sensor_is_eligible(sensor_id, date)')
    return func

def number(x):
    try:
        v=float(x)
        return v if np.isfinite(v) else np.nan
    except (TypeError, ValueError):
        return np.nan

def load_calendar(path):
    if not path.is_file():
        raise FileNotFoundError(f'Day info cache not found: {path}')
    obj=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(obj,dict):
        raise ValueError('Expected day_info_2_cache JSON object keyed by ISO date')
    return obj

def iter_rows(root, calendar, eligible, sensors, stats):
    for sensor in sensors:
        folder=root/sensor
        if not folder.is_dir():
            stats['missing_sensor_directories']+=1
            print(f'WARNING: no folder {folder}',file=sys.stderr)
            continue
        for path in sorted(folder.glob('*.json')):
            d=path.stem
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',d):
                continue
            try: dt=date.fromisoformat(d)
            except ValueError: continue
            stats['candidate_sensor_days']+=1
            if not eligible(sensor,d):
                stats['excluded_sensor_version_or_outage']+=1
                continue
            info=calendar.get(d)
            if not isinstance(info,dict) or info.get('day_type') is None:
                stats['excluded_missing_day_info']+=1
                continue
            day_type = str(info['day_type']).strip()
            if day_type not in VALID_DAY_TYPES:
                stats['excluded_unrecognized_day_type'] += 1
                print(f'WARNING: {d}: unrecognized day_type={day_type!r}; skipping', file=sys.stderr)
                continue
            try:
                obj=json.loads(path.read_text(encoding='utf-8'))
                hours=obj['hours']
                if not isinstance(hours,list): raise ValueError('hours must be list')
            except (OSError, ValueError, KeyError, TypeError) as exc:
                stats['excluded_invalid_sensor_json']+=1
                print(f'WARNING: {path}: {exc}',file=sys.stderr)
                continue
            wh={}
            if isinstance(obj.get('weather'),dict):
                for w in obj['weather'].get('hours',[]):
                    if isinstance(w,dict) and str(w.get('hour','')).isdigit():
                        wh[int(w['hour'])]=w
            daily=[]
            seen=set()
            for h in hours:
                if not isinstance(h,dict):continue
                try: hour=int(h['hour'])
                except (KeyError,TypeError,ValueError):continue
                if not 0<=hour<24:continue
                slots=h.get('slot_counts')
                if not isinstance(slots,list):continue
                w=h.get('weather') or wh.get(hour) or {}
                if not isinstance(w,dict):w={}
                temp=number(w.get('temp_c',w.get('temperature')))
                rain=number(w.get('precipitation_mm',w.get('rain_mm',w.get('rainfall'))))
                for j,x in enumerate(slots[:12]):
                    y=number(x)
                    if not np.isfinite(y) or y<0:continue
                    period=hour*12+j
                    if period in seen:
                        stats['duplicate_slots_skipped']+=1
                        continue
                    seen.add(period)
                    daily.append(dict(date=d,sensor=sensor,year=dt.year,month=dt.month,
                        day_of_month=dt.day,day_of_week=str(dt.weekday()),
                        **{"5_min_period": period},
                        users=y,day_type=day_type,
                        semester_week=number(info.get('semester_week')),
                        temperature=temp,rainfall=rain))
            if daily:
                stats['eligible_sensor_days']+=1
                stats['observations']+=len(daily)
                yield from daily
            else:stats['excluded_empty_days']+=1

def add_profiles(df, n_days):
    """Vectorized prior-day-only profiles; each sensor/day/type/weekday/slot is unique."""
    keys=['sensor','day_type','day_of_week','5_min_period']
    if df.duplicated(['date','sensor','5_min_period']).any():
        raise ValueError('Duplicate sensor/date/slot rows: cannot safely construct profiles')
    df=df.sort_values(keys+['date']).copy()
    grouped=df.groupby(keys,sort=False,observed=True)['users']
    previous=grouped.shift(1)
    # Rolling is performed per key; no observation from the target day is included.
    temp=df[keys].copy()
    temp['_previous']=previous
    rolled=temp.groupby(keys,sort=False,observed=True)['_previous'].rolling(n_days,min_periods=1)
    df['historical_profile']=rolled.mean().reset_index(level=list(range(len(keys))),drop=True).reindex(df.index)
    df['profile_n_days']=rolled.count().reset_index(level=list(range(len(keys))),drop=True).reindex(df.index).fillna(0).astype('int32')
    return df.sort_values(['date','sensor','5_min_period'])

def profile_cache_signature(cache_root, calendar_cache, sensor_history, n_days, sensors):
    """Invalidate cache when source JSON, calendar, eligibility, or profile settings change."""
    h=hashlib.sha256()
    h.update(f'profile-v2|{n_days}|{sorted(sensors)}'.encode())
    for path in [calendar_cache,sensor_history]:
        st=path.stat()
        h.update(f'{path.resolve()}|{st.st_size}|{st.st_mtime_ns}'.encode())
    for sensor in sorted(sensors):
        folder=cache_root/sensor
        for path in sorted(folder.glob('*.json')):
            st=path.stat()
            h.update(f'{path.resolve()}|{st.st_size}|{st.st_mtime_ns}'.encode())
    return h.hexdigest()

def load_prebuilt_profiles(raw, cache_dir, signature):
    """Read-only profile cache. Build it separately with build_historical_profiles.py."""
    cache_file = cache_dir / f'profiles_{signature[:20]}.pkl'
    if not cache_file.exists():
        raise SystemExit(
            f'Historical profile cache not found: {cache_file}\n'
            'First run build_historical_profiles.py with the same input paths, '
            '--profile-days, and --other-sensors. '
            'The cache is never generated during model training.'
        )
    print(f'Historical profiles: reading {cache_file}', flush=True)
    cached = pd.read_pickle(cache_file)
    expected = ['sensor','date','5_min_period','historical_profile','profile_n_days']
    if not set(expected).issubset(cached.columns):
        raise SystemExit(f'Historical profile cache missing columns: {set(expected)-set(cached.columns)}')
    result = raw.merge(cached[expected], on=['sensor','date','5_min_period'],
                       how='left', validate='one_to_one', indicator=True)
    if (result['_merge'] != 'both').any():
        raise SystemExit('Historical profile cache is incomplete; rebuild it with build_historical_profiles.py')
    return result.drop(columns=['_merge'])

