#!/usr/bin/env python3
"""
Independently build historical profiles from cached Wi-Fi data and day-info JSON.

python src/build_historical_profiles.py \
  --cache-root data/cache/wifi \
  --calendar-cache data/experiments/daily_mlr/day_info_2_cache.json \
  --sensor-history src/sensor_history.py
"""
from __future__ import annotations
import argparse
import os
from collections import Counter
from pathlib import Path
import pandas as pd
from historical_profile_utils import eligibility, load_calendar, iter_rows, add_profiles, profile_cache_signature


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache-root', type=Path, default=Path('data/cache/wifi'))
    parser.add_argument('--calendar-cache', type=Path, default=Path('data/experiments/daily_mlr/day_info_2_cache.json'))
    parser.add_argument('--sensor-history', type=Path, default=Path('src/sensor_history.py'))
    parser.add_argument('--profile-cache-dir', type=Path, default=Path('data/cache/historical_profiles'))
    parser.add_argument('--profile-days', type=int, default=8)
    parser.add_argument('--other-sensors', nargs='*', default=['AMPM18-KJ008','AMPM18-KJ009','AMPM18-KJ012','AMPM18-KJ013','AMPM18-KJ014','AMPM18-KJ015'])
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args()
    if args.profile_days < 1:
        parser.error('--profile-days must be positive')
    sensors = list(dict.fromkeys(['AMPM18-KJ011','AMPM18-KJ016'] + args.other_sensors))
    signature = profile_cache_signature(args.cache_root,args.calendar_cache,args.sensor_history,args.profile_days,sensors)
    cache_file = args.profile_cache_dir / f'profiles_{signature[:20]}.pkl'
    if cache_file.exists() and not args.force:
        print('Existing up-to-date cache:',cache_file)
        return
    eligible = eligibility(args.sensor_history)
    calendar = load_calendar(args.calendar_cache)
    raw = pd.DataFrame.from_records(iter_rows(args.cache_root,calendar,eligible,sensors,Counter()))
    if raw.empty:
        raise SystemExit('No eligible sensor data found')
    print(f'Computing profiles for {len(raw):,} rows...',flush=True)
    profiles = add_profiles(raw,args.profile_days)
    columns = ['sensor','date','5_min_period','historical_profile','profile_n_days']
    args.profile_cache_dir.mkdir(parents=True,exist_ok=True)
    tmp = cache_file.with_suffix('.tmp')
    profiles[columns].to_pickle(tmp)
    os.replace(tmp,cache_file)
    print('Saved:',cache_file)
    print(f'Rows: {len(profiles):,}; profiles with history: {profiles.historical_profile.notna().sum():,}')

if __name__ == '__main__':
    main()
