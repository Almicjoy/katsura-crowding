#!/usr/bin/env python3
"""Prepare leakage-aware, cutoff-based cafeteria classification datasets.

Input: data/cache/wifi/AMPM18-KJ008/YYYY-MM-DD.json (and other sensors).
Calendar: GET /api/day_info_2?date=YYYY-MM-DD
Output: one row per date, target cafeteria and cutoff, with labels calculated
from *strictly earlier* dates matching day_type and weekday.

Requires: pip install pandas numpy requests

Example:
 python prepare_cafeteria_classification.py --cache-root data/cache/wifi \
   --api-base http://localhost:3000 --output-dir data/prepared_cafeteria

No future observations, including weather for an unfinished hour, enter features.
The labels use a fixed target interval (default 11:30-14:00) shared by all
cutoffs; adjust this interval based on training-only historical peak analysis.
"""
from __future__ import annotations
import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import requests

# KJ010 is redundant; KJ017 is a cafeteria EXIT/queue sensor, not an input or target.
SENSORS = [f'AMPM18-KJ{x:03d}' for x in (8, 9, 11, 12, 13, 14, 15, 16)]
TARGETS = ['AMPM18-KJ011', 'AMPM18-KJ016']
DAY_TYPES = {'class_weekday','non_class_weekday'}
WEATHER = ['temp_c','humidity_pct','precipitation_mm','rain_mm','cloud_cover_pct','wind_kmh']


def parse_time(s):
    h,m=map(int,s.split(':'))
    if h<0 or h>24 or m<0 or m>=60 or (h==24 and m):
        raise argparse.ArgumentTypeError(f'Invalid time: {s}')
    if (h*60+m)%5:
        raise argparse.ArgumentTypeError('Times must be on a 5-minute boundary')
    return h*60+m


def cli():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--cache-root',type=Path,default=Path('data/cache/wifi'))
    p.add_argument('--api-base',default='http://localhost:3000')
    p.add_argument('--output-dir',type=Path,default=Path('data/prepared_cafeteria'))
    p.add_argument('--calendar-cache',type=Path,default=None)
    p.add_argument('--start',default=None,help='Inclusive YYYY-MM-DD')
    p.add_argument('--end',default=None,help='Inclusive YYYY-MM-DD')
    p.add_argument('--cutoffs',nargs='+',default=['10:00','11:00','11:30'])
    p.add_argument('--morning-start',default='06:00')
    p.add_argument('--target-start',default='11:30')
    p.add_argument('--target-end',default='14:00')
    p.add_argument('--min-history-days',type=int,default=5)
    p.add_argument('--min-target-coverage',type=float,default=0.95)
    p.add_argument('--min-feature-coverage',type=float,default=0.75)
    p.add_argument('--timeout',type=int,default=15)
    return p.parse_args()


def numeric(x):
    if x is None or isinstance(x,bool):return np.nan
    try:
        v=float(x)
        return v if np.isfinite(v) and v>=0 else np.nan
    except (TypeError,ValueError):return np.nan


def load_sensor(path):
    try:
        with path.open(encoding='utf-8') as f: obj=json.load(f)
        if not isinstance(obj,dict) or not isinstance(obj.get('hours'),list):raise ValueError('Missing hours list')
        counts=np.full(288,np.nan)
        weather={k:np.full(24,np.nan) for k in WEATHER}
        for hour in obj['hours']:
            if not isinstance(hour,dict):continue
            h=hour.get('hour')
            if not isinstance(h,int) or not 0<=h<24:continue
            slots=hour.get('slot_counts')
            if isinstance(slots,list):
                for j,v in enumerate(slots[:12]):counts[h*12+j]=numeric(v)
            w=hour.get('weather') or {}
            if isinstance(w,dict):
                for k in WEATHER:weather[k][h]=numeric(w.get(k))
        return counts,weather
    except (OSError,ValueError,TypeError,json.JSONDecodeError) as exc:
        print(f'WARNING: skipped {path}: {exc}',file=sys.stderr)
        return None


def get_calendar(dates,api,cache_path,timeout):
    cache={}
    if cache_path.exists():
        try:cache=json.loads(cache_path.read_text(encoding='utf-8'))
        except (ValueError,OSError):pass
    session=requests.Session()
    failures=[]
    for d in dates:
        if d in cache and isinstance(cache[d],dict) and 'day_type' in cache[d]:continue
        try:
            r=session.get(f'{api.rstrip("/")}/api/day_info_2',params={'date':d},timeout=timeout)
            r.raise_for_status(); payload=r.json()
            if not isinstance(payload,dict) or not payload.get('day_type'):
                raise ValueError('Missing day_type in API response')
            cache[d]=payload
        except (requests.RequestException,ValueError) as exc:
            failures.append(d);print(f'WARNING: calendar lookup failed for {d}: {exc}',file=sys.stderr)
    cache_path.parent.mkdir(parents=True,exist_ok=True)
    cache_path.write_text(json.dumps(cache,indent=2,ensure_ascii=False),encoding='utf-8')
    if failures:print(f'WARNING: {len(failures)} dates without calendar metadata were skipped',file=sys.stderr)
    return cache


def stats(v,prefix):
    finite=v[np.isfinite(v)]
    out={f'{prefix}_coverage':len(finite)/len(v) if len(v) else np.nan,
         f'{prefix}_mean':float(np.mean(finite)) if len(finite) else np.nan,
         f'{prefix}_sum':float(np.sum(finite)) if len(finite) else np.nan,
         f'{prefix}_max':float(np.max(finite)) if len(finite) else np.nan,
         f'{prefix}_std':float(np.std(finite)) if len(finite)>1 else np.nan}
    return out


def safe_div(a,b):
    return float(a/b) if np.isfinite(a) and np.isfinite(b) and b>0 else np.nan


def main():
    a=cli()
    cutoffs=[parse_time(t) for t in a.cutoffs]
    morning=parse_time(a.morning_start)
    target_start=parse_time(a.target_start);target_end=parse_time(a.target_end)
    if not (0<=morning<min(cutoffs) and max(cutoffs)<=target_start<target_end<=1440):
        raise SystemExit('Require morning-start < all cutoffs <= target-start < target-end')
    if a.min_history_days<1 or not 0<=a.min_target_coverage<=1 or not 0<=a.min_feature_coverage<=1:
        raise SystemExit('Invalid minimum history or coverage')
    if not a.cache_root.is_dir():raise SystemExit(f'Cache root does not exist: {a.cache_root}')
    a.output_dir.mkdir(parents=True,exist_ok=True)
    calendar_path=a.calendar_cache or (a.output_dir/'day_info_2_cache.json')
    # Scan filenames, rather than assuming a date range or complete sensor coverage.
    paths=defaultdict(dict)
    for sensor in SENSORS:
        folder=a.cache_root/sensor
        if not folder.is_dir():continue
        for p in folder.glob('*.json'):
            d=p.stem
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',d):continue
            try:date.fromisoformat(d)
            except ValueError:continue
            if a.start and d<a.start:continue
            if a.end and d>a.end:continue
            paths[d][sensor]=p
    dates=sorted(paths)
    if not dates:raise SystemExit('No sensor day JSON files found')
    calendar=get_calendar(dates,a.api_base,calendar_path,a.timeout)
    # Load only selected non-holiday weekdays; do not trust embedded legacy date classification.
    daily={}
    skipped=defaultdict(int)
    for d in dates:
        info=calendar.get(d,{})
        day_type=info.get('day_type')
        if day_type not in DAY_TYPES or date.fromisoformat(d).weekday()>=5:
            skipped['other_day_type_or_missing_calendar']+=1;continue
        records={}
        for sensor,p in paths[d].items():
            result=load_sensor(p)
            if result is not None:records[sensor]=result
        if not records:skipped['no_valid_sensor_data']+=1;continue
        daily[d]={'info':info,'records':records,'weekday':date.fromisoformat(d).weekday(),'day_type':day_type}
    # Running historical sums per (sensor, day_type, weekday, slot). Each day's
    # baselines are computed BEFORE today's counts are added to these accumulators.
    historical=defaultdict(lambda:[np.zeros(288,dtype=float),np.zeros(288,dtype=int)])
    history_days=defaultdict(int)
    rows=[]; diagnostics=[]
    for d,day in sorted(daily.items()):
        typ=day['day_type']; wd=day['weekday']; records=day['records']
        base={}
        for sensor in SENSORS:
            key=(sensor,typ,wd)
            sums,ns=historical[key]
            b=np.full(288,np.nan)
            ok=ns>=a.min_history_days
            b[ok]=sums[ok]/ns[ok]
            base[sensor]=b
        # Weather is campus-wide: take one available hourly weather series per date,
        # preferring KJ008. Never duplicate weather features per sensor.
        campus_weather = None
        weather_source_sensor = None
        for sensor in SENSORS:
            if sensor in records:
                candidate = records[sensor][1]
                if any(np.isfinite(v).any() for v in candidate.values()):
                    campus_weather = candidate
                    weather_source_sensor = sensor
                    break
        for target in TARGETS:
            if target not in records:
                skipped['missing_target_sensor']+=1;continue
            observed=records[target][0]
            i0=target_start//5;i1=target_end//5
            actual=observed[i0:i1]
            expected=base[target][i0:i1]
            valid=np.isfinite(actual)&np.isfinite(expected)
            coverage=float(np.mean(valid))
            target_history_days=history_days[(target,typ,wd)]
            if coverage<a.min_target_coverage:
                skipped['insufficient_target_or_baseline_coverage']+=1;continue
            actual_sum=float(actual[valid].sum())
            expected_sum=float(expected[valid].sum())
            if expected_sum<=0:
                skipped['zero_expected_activity']+=1;continue
            deviation=(actual_sum-expected_sum)/expected_sum
            for cutoff,cutoff_text in zip(cutoffs,a.cutoffs):
                ix0=morning//5;ix1=cutoff//5
                row={'date':d,'target_sensor':target,'cutoff':cutoff_text,
                     'day_type':typ,'weekday':wd,'weekday_name':date.fromisoformat(d).strftime('%A'),
                     'semester_week':day['info'].get('semester_week'),
                     'lecture_number':day['info'].get('lecture_number'),
                     'term':day['info'].get('term'),
                     'target_start':a.target_start,'target_end':a.target_end,
                     'target_history_days':target_history_days,
                     'target_coverage':coverage,'target_actual_sum':actual_sum,
                     'target_expected_sum':expected_sum,'target_deviation_pct':deviation*100,
                     'above_average':int(deviation>0),
                     'above_5pct':int(deviation>0.05),
                     'below_minus_5pct':int(deviation< -0.05)}
                n_sensor_ok=0
                for sensor in SENSORS:
                    short=sensor.split('-')[-1].lower()
                    prefix=f'{short}'
                    if sensor not in records:
                        row[f'{prefix}_available']=0
                        continue
                    counts,_=records[sensor]
                    row[f'{prefix}_available']=1
                    morning_counts=counts[ix0:ix1]
                    morning_baseline=base[sensor][ix0:ix1]
                    row.update(stats(morning_counts,f'{prefix}_morning'))
                    if row[f'{prefix}_morning_coverage']>=a.min_feature_coverage:n_sensor_ok+=1
                    common=np.isfinite(morning_counts)&np.isfinite(morning_baseline)
                    if common.any():
                        residual=morning_counts[common]-morning_baseline[common]
                        row[f'{prefix}_morning_residual_mean']=float(residual.mean())
                        row[f'{prefix}_morning_residual_sum']=float(residual.sum())
                        row[f'{prefix}_morning_ratio']=safe_div(float(morning_counts[common].sum()),float(morning_baseline[common].sum()))
                        row[f'{prefix}_morning_baseline_coverage']=float(common.mean())
                    for minutes in (15,30,60):
                        k=minutes//5
                        recent=counts[max(ix0,ix1-k):ix1]
                        row.update(stats(recent,f'{prefix}_last_{minutes}m'))
                        earlier=counts[max(ix0,ix1-2*k):max(ix0,ix1-k)]
                        if np.isfinite(recent).any() and np.isfinite(earlier).any():
                            row[f'{prefix}_change_{minutes}m']=float(np.nanmean(recent)-np.nanmean(earlier))
                        else:row[f'{prefix}_change_{minutes}m']=np.nan
                # Weather is a single campus-wide feature group, not one per sensor.
                # Only fully completed hours are eligible at each cutoff.
                row['weather_source_sensor'] = weather_source_sensor
                full_hours = range(morning // 60, cutoff // 60)
                for field in WEATHER:
                    vals = (np.array([campus_weather[field][h] for h in full_hours], dtype=float)
                            if campus_weather is not None else np.array([], dtype=float))
                    vals = vals[np.isfinite(vals)]
                    row[f'weather_{field}_mean'] = float(vals.mean()) if len(vals) else np.nan
                    if field in ('precipitation_mm', 'rain_mm'):
                        row[f'weather_{field}_sum'] = float(vals.sum()) if len(vals) else np.nan
                row['sensors_with_adequate_morning_coverage']=n_sensor_ok
                rows.append(row)
        # Update past-only historical baselines after emitting this day's rows.
        for sensor,(counts,_) in records.items():
            key=(sensor,typ,wd)
            sums,ns=historical[key]
            valid=np.isfinite(counts)
            sums[valid]+=counts[valid];ns[valid]+=1
            history_days[key]+=1
    if not rows:
        print('No labeled rows. Likely insufficient prior matching dates, missing target data, or missing calendar classification.',file=sys.stderr)
        print('Skip reasons:',dict(skipped),file=sys.stderr)
        raise SystemExit(2)
    frame=pd.DataFrame(rows).sort_values(['date','target_sensor','cutoff']).reset_index(drop=True)
    # No missing observations are fabricated as zeros; leave NaN for ML imputation.
    out=a.output_dir/'cafeteria_cutoff_training.csv'
    frame.to_csv(out,index=False)
    for cutoff in a.cutoffs:
        frame.loc[frame.cutoff==cutoff].to_csv(a.output_dir/f'cafeteria_cutoff_{cutoff.replace(":", "")}.csv',index=False)
    summary=frame.groupby(['target_sensor','day_type','cutoff'],dropna=False).agg(
        n_rows=('above_average','size'),above_average_rate=('above_average','mean'),
        mean_deviation_pct=('target_deviation_pct','mean'),
        avg_target_coverage=('target_coverage','mean'),
        avg_sensors_with_coverage=('sensors_with_adequate_morning_coverage','mean')).reset_index()
    summary.to_csv(a.output_dir/'dataset_summary.csv',index=False)
    metadata={'cache_root':str(a.cache_root),'api_base':a.api_base,
              'date_range':[min(daily),max(daily)] if daily else None,
              'cutoffs':a.cutoffs,'morning_start':a.morning_start,
              'target_interval':[a.target_start,a.target_end],
              'day_types':sorted(DAY_TYPES),'sensors':SENSORS,'target_sensors':TARGETS,
              'excluded_sensors':['AMPM18-KJ010','AMPM18-KJ017'],
              'min_history_days':a.min_history_days,
              'min_target_coverage':a.min_target_coverage,
              'min_feature_coverage':a.min_feature_coverage,
              'historical_baseline':'strictly earlier dates, same sensor + day_type + weekday + 5-minute slot',
              'target':'sum of Wi-Fi 5-minute counts in fixed lunch interval compared with past-only historical expected sum',
              'missing_values':'NaN; never zero-filled',
              'weather':'one campus-wide hourly weather series per date, completed hours only; source sensor in weather_source_sensor',
              'skipped':dict(skipped),'labeled_rows':len(frame),'selected_dates':len(daily)}
    (a.output_dir/'dataset_metadata.json').write_text(json.dumps(metadata,indent=2),encoding='utf-8')
    print(f'Saved {len(frame)} rows across {frame.date.nunique()} dates to {out}')
    print(summary.to_string(index=False))
    print('Skipped:',dict(skipped))
    print('NOTE: Remove target_actual_sum, target_expected_sum, target_deviation_pct, and labels from model input.')

if __name__=='__main__':main()
