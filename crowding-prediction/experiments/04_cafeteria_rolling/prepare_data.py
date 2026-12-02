#!/usr/bin/env python3
"""Build leakage-safe historical lunch forecasts from cached Katsura daily JSON.

Run from project root (backend running for uncached calendar dates):
  pip install numpy pandas requests
  python training/cafeteria_rolling/prepare_data.py --cache-root ./data/cache/wifi \
      --history-start 2025-10-01 --history-end 2026-09-30 \
      --forecast-start 2026-10-01 --forecast-end 2026-11-24 \
      --output-dir ./data/lunch_rolling --profiles H1

H1: sensor + day_type + weekday + 5-min slot
H2: H1 + exact semester ID (within-semester adaptation)
H3: H1 + semester_week (across semester IDs)

Only PRIOR days enter any historical profile. The rolling adjustment uses only
completed 5-min slots since 10:00; forecasts always cover 11:30-14:00.
The adjustment is a fixed, transparent rule, not a fitted ML model.
"""

from __future__ import annotations
import argparse, json, re, sys
from collections import defaultdict
from datetime import date
from pathlib import Path
import numpy as np
import pandas as pd
import requests

SENSORS=['AMPM18-KJ011','AMPM18-KJ016']
DAY_TYPES={'class_weekday','non_class_weekday'}

# Sensor installation/version history from frontend src/config.js.
# Date boundaries are inclusive. A stopped interval overrides an overlapping
# operational interval. Only the most recent operational version is eligible.
SENSOR_HISTORY = {
    'AMPM18-KJ008': [('KJ008-1','2021-09-29','2025-04-14','operational'), ('KJ008-2','2025-04-15',None,'operational')],
    'AMPM18-KJ009': [('KJ009-1','2021-09-29',None,'operational')],
    'AMPM18-KJ010': [('KJ010-1','2021-09-30','2022-11-30','operational'), ('KJ010-2','2022-12-01','2024-12-20','operational'), (None,'2024-12-21','2025-05-20','stopped'), ('KJ010-3','2025-05-21','2025-06-02','operational'), (None,'2025-06-03','2025-06-24','stopped'), ('KJ010-4','2025-06-25',None,'operational')],
    'AMPM18-KJ011': [('KJ011-1','2021-09-29','2025-04-14','operational'), ('KJ011-2','2025-04-15',None,'operational'), (None,'2026-05-01','2026-06-21','stopped')],
    'AMPM18-KJ012': [('KJ012-1','2021-09-29',None,'operational')],
    'AMPM18-KJ013': [('KJ013-1','2021-09-29',None,'operational')],
    'AMPM18-KJ014': [('KJ014-1','2021-09-29','2025-02-22','operational'), (None,'2025-02-23','2025-06-24','stopped'), ('KJ014-2','2025-06-25',None,'operational')],
    'AMPM18-KJ015': [('KJ015-1','2021-09-29',None,'operational')],
    'AMPM18-KJ016': [('KJ016-1','2021-09-29',None,'operational')],
    'AMPM18-KJ017': [('KJ017-1','2021-09-29',None,'operational')],
}

def latest_operational_code(sensor):
    operational=[p for p in SENSOR_HISTORY[sensor] if p[3]=='operational']
    return max(operational,key=lambda p:p[1])[0]

def sensor_period(sensor, day):
    matching=[p for p in SENSOR_HISTORY[sensor] if p[1]<=day and (p[2] is None or day<=p[2])]
    return next((p for p in matching if p[3]=='stopped'),None) or next((p for p in matching if p[3]=='operational'),None)

def sensor_is_current(sensor, day):
    p=sensor_period(sensor,day)
    return p is not None and p[3]=='operational' and p[0]==latest_operational_code(sensor)

def minute(s):
    h,m=map(int,s.split(':'))
    n=60*h+m
    if not (0<=n<=1440 and n%5==0): raise ValueError(f'Bad 5-min time {s}')
    return n

def read_counts(path):
    try:
        o=json.loads(path.read_text(encoding='utf8'))
        arr=np.full(288,np.nan)
        if not isinstance(o.get('hours'),list): return None
        for h in o['hours']:
            if not isinstance(h,dict) or not isinstance(h.get('slot_counts'),list): continue
            hr=h.get('hour')
            if not isinstance(hr,int) or not 0<=hr<24:continue
            for k,v in enumerate(h['slot_counts'][:12]):
                try:
                    x=float(v)
                    if np.isfinite(x) and x>=0:arr[hr*12+k]=x
                except (TypeError,ValueError):pass
        return arr
    except (OSError,ValueError,TypeError) as e:
        print(f'Bad file {path}: {e}',file=sys.stderr);return None

def calendar_info(dates,api,path,timeout):
    try: cache=json.loads(path.read_text(encoding='utf8')) if path.exists() else {}
    except (OSError,ValueError):cache={}
    with requests.Session() as session:
        for i,d in enumerate(dates):
            if isinstance(cache.get(d),dict) and 'day_type' in cache[d]:continue
            try:
                r=session.get(api.rstrip('/')+'/api/day_info_2',params={'date':d},timeout=timeout)
                r.raise_for_status(); v=r.json()
                if not isinstance(v,dict) or 'day_type' not in v:raise ValueError('Missing day_type')
                cache[d]=v
            except (requests.RequestException,ValueError) as e:
                print(f'Calendar unavailable for {d}: {e}',file=sys.stderr)
            if i%50==0:
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text(json.dumps(cache,ensure_ascii=False,indent=2),encoding='utf8')
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(cache,ensure_ascii=False,indent=2),encoding='utf8')
    return cache

def key_for(profile,sensor,typ,wd,info):
    base=(sensor,typ,wd)
    if profile=='H1':return base
    if profile=='H2':
        semester=info.get('semester')
        return (*base,str(semester)) if semester not in (None,'','null') else None
    week=info.get('semester_week')
    return (*base,str(week)) if week not in (None,'','null') else None

def main():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--cache-root',type=Path,default=Path('data/cache/wifi'))
    p.add_argument('--output-dir',type=Path,default=Path('data/lunch_rolling'))
    p.add_argument('--calendar-cache',type=Path,default=None)
    p.add_argument('--api-base',default='http://localhost:3000')
    p.add_argument('--history-start',type=date.fromisoformat,default=None,help='First date eligible to contribute to historical profiles')
    p.add_argument('--history-end',type=date.fromisoformat,default=None,help='Last date eligible to contribute to historical profiles (inclusive)')
    p.add_argument('--forecast-start',type=date.fromisoformat,default=None,help='First date to generate/evaluate forecasts')
    p.add_argument('--forecast-end',type=date.fromisoformat,default=None,help='Last date to generate/evaluate forecasts')
    p.add_argument('--start',type=date.fromisoformat,default=None,help='Deprecated alias for --forecast-start')
    p.add_argument('--end',type=date.fromisoformat,default=None,help='Deprecated alias for --forecast-end')
    p.add_argument('--sensors',nargs='+',default=SENSORS)
    p.add_argument('--profiles',nargs='+',choices=['H1','H2','H3'],default=['H1'])
    p.add_argument('--sensor-version-policy',choices=['latest','all'],default='latest',help='latest: only current operational version (default); all: legacy behavior')
    p.add_argument('--min-history-days',type=int,default=5)
    p.add_argument('--min-target-coverage',type=float,default=1.0)
    p.add_argument('--rolling-minutes',type=int,default=30)
    p.add_argument('--ratio-min',type=float,default=0.5)
    p.add_argument('--ratio-max',type=float,default=1.5)
    p.add_argument('--prior-slots',type=float,default=6.0,help='Shrink ratio toward 1 with this many pseudo-observation slots')
    p.add_argument('--timeout',type=int,default=15)
    a=p.parse_args()
    unknown=[s for s in a.sensors if s not in SENSOR_HISTORY]
    if unknown:p.error(f'Unknown sensor(s) without version history: {unknown}')
    if a.forecast_start is None:a.forecast_start=a.start
    if a.forecast_end is None:a.forecast_end=a.end
    if a.history_start and a.history_end and a.history_end<a.history_start:p.error('--history-end must be >= --history-start')
    if a.forecast_start and a.forecast_end and a.forecast_end<a.forecast_start:p.error('--forecast-end must be >= --forecast-start')
    if a.history_end and a.forecast_start and a.history_end>=a.forecast_start:
        p.error('--history-end must be earlier than --forecast-start to keep a fixed training period')
    if a.min_history_days<1 or a.rolling_minutes<5 or a.rolling_minutes%5 or a.ratio_min<=0 or a.ratio_max<a.ratio_min or a.prior_slots<0: p.error('Invalid rolling/profile parameters')
    if not 0<a.min_target_coverage<=1:p.error('Invalid target coverage')
    start_slot=minute('10:00')//5; end_slot=minute('11:30')//5
    lunch_start=minute('11:30')//5;lunch_end=minute('14:00')//5
    a.output_dir.mkdir(parents=True,exist_ok=True)
    paths={}
    for sensor in a.sensors:
        for path in (a.cache_root/sensor).glob('*.json'):
            d=path.stem
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',d):continue
            try:date.fromisoformat(d)
            except ValueError:continue
            # Read historical dates as well as forecast dates. Do not filter
            # away early days needed to build leakage-safe profiles.
            if a.history_start and d<a.history_start.isoformat():continue
            if a.forecast_end and d>a.forecast_end.isoformat():continue
            paths.setdefault(d,{})[sensor]=path
    dates=sorted(paths)
    if not dates:raise SystemExit('No cached Wi-Fi days found')
    cal=calendar_info(dates,a.api_base,a.calendar_cache or a.output_dir/'day_info_2_cache.json',a.timeout)
    # Each profile key maps to historical sums and counts for each 5-minute slot.
    hist=defaultdict(lambda:(np.zeros(288),np.zeros(288,dtype=int)))
    records=[];skips=defaultdict(int);version_filter=defaultdict(int)
    for ix,d in enumerate(dates):
        info=cal.get(d,{})
        typ=info.get('day_type');wd=date.fromisoformat(d).weekday()
        if typ not in DAY_TYPES or wd>=5:continue
        arrays={}
        for sensor,path in paths[d].items():
            if a.sensor_version_policy=='latest' and not sensor_is_current(sensor,d):
                period=sensor_period(sensor,d)
                reason=('outage' if period and period[3]=='stopped' else 'previous_version' if period else 'outside_documented_period')
                version_filter[f'{sensor}:{reason}']+=1
                continue
            arrays[sensor]=read_counts(path)
        emit_forecast=(a.forecast_start is None or d>=a.forecast_start.isoformat()) and (a.forecast_end is None or d<=a.forecast_end.isoformat())
        for sensor,obs in arrays.items():
            if obs is None or not emit_forecast:continue
            valid_target=np.isfinite(obs[lunch_start:lunch_end]).mean()
            # Forecast FIRST using historical days, THEN add today's observations.
            for profile in a.profiles:
                key=(profile,key_for(profile,sensor,typ,wd,info))
                if key[1] is None:skips[f'{profile}_missing_calendar_key']+=1;continue
                sums,ns=hist[key]
                base=np.full(288,np.nan)
                mask=ns>=a.min_history_days
                base[mask]=sums[mask]/ns[mask]
                future=base[lunch_start:lunch_end]
                if valid_target<a.min_target_coverage or not np.isfinite(future).all():
                    skips[f'{profile}_insufficient_history_or_target']+=1;continue
                if np.nanmax(future)<=0:
                    skips[f'{profile}_zero_baseline']+=1;continue
                for origin in range(start_slot,end_slot+1):
                    # At 10:00 zero observations are available. At 10:05, the
                    # 10:00-10:05 interval is complete and may be used.
                    window_start=max(start_slot,origin-a.rolling_minutes//5)
                    actual_recent=obs[window_start:origin]
                    expected_recent=base[window_start:origin]
                    good=np.isfinite(actual_recent)&np.isfinite(expected_recent)
                    n=int(good.sum())
                    if origin==start_slot:
                        ratio=1.0
                    elif n==0 or n<max(1,int(np.ceil(0.5*(origin-window_start)))):
                        ratio=np.nan
                    else:
                        denominator=float(expected_recent[good].sum())
                        if denominator<=0:ratio=np.nan
                        else:
                            raw=float(actual_recent[good].sum()/denominator)
                            # Shrink toward 1 when few observations are available.
                            shrunk=1+(raw-1)*n/(n+a.prior_slots)
                            ratio=float(np.clip(shrunk,a.ratio_min,a.ratio_max))
                    if not np.isfinite(ratio):
                        skips['rolling_missing_observations']+=1;continue
                    origin_time=f'{origin*5//60:02d}:{origin*5%60:02d}'
                    for slot in range(lunch_start,lunch_end):
                        records.append({'date':d,'target_sensor':sensor.lower().replace('ampm18-',''),
                            'day_type':typ,'weekday':wd,'semester':info.get('semester'),
                            'semester_week':info.get('semester_week'),'profile':profile,
                            'cutoff':origin_time,'slot':slot,'time':f'{slot*5//60:02d}:{slot*5%60:02d}',
                            'actual':obs[slot], 'baseline':base[slot],
                            'rolling':max(0,float(base[slot]*ratio)),
                            'adjustment_ratio':ratio,'recent_observed_slots':n,
                            'history_days_min':int(ns[lunch_start:lunch_end].min())})
        # Update profiles only on eligible history dates, and only AFTER
        # forecasting. Without --history-end, profiles update walk-forward.
        can_train=(a.history_end is None or d<=a.history_end.isoformat())
        for sensor,obs in (arrays.items() if can_train else []):
            if obs is None:continue
            good=np.isfinite(obs)
            for profile in a.profiles:
                k=key_for(profile,sensor,typ,wd,info)
                if k is None:continue
                sums,ns=hist[(profile,k)]
                sums[good]+=obs[good];ns[good]+=1
        if (ix+1)%100==0:print(f'Processed {ix+1}/{len(dates)} dates; forecast rows={len(records):,}',flush=True)
    if not records:raise SystemExit(f'No eligible forecasts. Reasons: {dict(skips)}. Try lowering --min-history-days or check calendar coverage.')
    df=pd.DataFrame(records)
    outfile=a.output_dir/'lunch_forecasts.csv'
    df.to_csv(outfile,index=False)
    (a.output_dir/'preparation_summary.json').write_text(json.dumps({
        'date_range':[dates[0],dates[-1]],
        'history_start':str(a.history_start) if a.history_start else None,
        'history_end':str(a.history_end) if a.history_end else None,
        'forecast_start':str(a.forecast_start) if a.forecast_start else None,
        'forecast_end':str(a.forecast_end) if a.forecast_end else None,
        'sensors':a.sensors,'profiles':a.profiles,
        'forecast_rows':len(df),'eligible_days':int(df[['date','target_sensor']].drop_duplicates().shape[0]),
        'skipped':dict(skips),'sensor_version_policy':a.sensor_version_policy,
        'latest_sensor_versions':{s:latest_operational_code(s) for s in a.sensors},
        'sensor_version_filter_counts':dict(version_filter),
        'parameters':{'min_history_days':a.min_history_days,
        'rolling_minutes':a.rolling_minutes,'ratio_clip':[a.ratio_min,a.ratio_max],
        'prior_slots':a.prior_slots,'target_interval':'11:30-14:00'}},indent=2),encoding='utf8')
    print(f'Saved {len(df):,} forecast rows to {outfile}')
    print('Skip summary:',dict(skips))
    print('Sensor version exclusions:',dict(version_filter))

if __name__=='__main__':main()
