#!/usr/bin/env python3
"""Compare original MLR forecasts with actual counts and original M=4, P=2 historical profile.

Historical matching: same sensor, weekday and lecture_day; strictly earlier dates;
4 most recent eligible days, each contributing 5 neighboring five-minute slots.

Examples:
 python experiments/01_mlr/plot_vs_historic.py --predictions reports/v1_0/individual_predictions.csv --history data/processed/crowding_nov_2025_oct_2026.csv --test-data data/processed/november_test.csv --date 2026-11-05
 python experiments/01_mlr/plot_vs_historic.py --predictions reports/v1_0/individual_predictions.csv --history data/processed/crowding_nov_2025_oct_2026.csv --all-days --sensors AMPM18-KJ011 AMPM18-KJ016
"""

from __future__ import annotations
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--predictions', '--input', dest='predictions', type=Path, required=True)
    p.add_argument('--history', type=Path, required=True, help='Training historical observations CSV')
    p.add_argument('--test-data', type=Path, required=True, help='Separate test observations CSV with target-day weekday and lecture_day')
    p.add_argument('--date', help='Target date YYYY-MM-DD; default latest in predictions')
    p.add_argument('--all-days', action='store_true')
    p.add_argument('--sensors', nargs='+', default=None)
    p.add_argument('--horizon', type=int, default=None, help='Optional fixed forecast horizon (minutes)')
    p.add_argument('--output-dir', type=Path, default=None)
    p.add_argument('--m', type=int, default=4, help='Number of most recent matching days')
    p.add_argument('--p', type=int, default=2, help='Neighboring five-minute periods each side')
    a = p.parse_args()
    if a.date and a.all_days: p.error('Use either --date or --all-days')
    if a.m < 1 or a.p < 0: p.error('--m must be positive and --p nonnegative')
    for path in (a.predictions, a.history, a.test_data):
        if not path.is_file(): p.error(f'File not found: {path}')

    preds = pd.read_csv(a.predictions)
    required = {'sensor_id', 'timestamp', 'horizon_min', 'actual_count', 'predicted_count'}
    if not required.issubset(preds.columns): p.error(f'Prediction CSV missing {sorted(required-set(preds.columns))}')
    preds['timestamp'] = pd.to_datetime(preds['timestamp'], errors='coerce')
    if preds['timestamp'].dt.tz is not None: preds['timestamp'] = preds['timestamp'].dt.tz_convert('Asia/Tokyo').dt.tz_localize(None)
    for c in ('horizon_min','actual_count','predicted_count'): preds[c] = pd.to_numeric(preds[c],errors='coerce')
    preds = preds.dropna(subset=['sensor_id','timestamp','horizon_min','actual_count','predicted_count']).copy()
    if a.horizon is not None: preds = preds[preds.horizon_min == a.horizon]
    if a.sensors: preds = preds[preds.sensor_id.isin(a.sensors)]
    preds = preds.sort_values(['sensor_id','timestamp','horizon_min']).drop_duplicates(['sensor_id','timestamp'])
    preds['date'] = preds.timestamp.dt.strftime('%Y-%m-%d')
    dates = sorted(preds.date.unique())
    if not dates: p.error('No prediction rows after filtering')
    if a.date and a.date not in dates: p.error(f'No predictions for {a.date}')
    selected = dates if a.all_days else [a.date or dates[-1]]

    history = pd.read_csv(a.history)
    needed = {'timestamp','sensor_id','count','lecture_day'}
    if not needed.issubset(history.columns): p.error(f'History CSV missing {sorted(needed-set(history.columns))}')
    history['timestamp'] = pd.to_datetime(history.timestamp,errors='coerce')
    if history['timestamp'].dt.tz is not None: history['timestamp'] = history['timestamp'].dt.tz_convert('Asia/Tokyo').dt.tz_localize(None)
    history['count'] = pd.to_numeric(history['count'],errors='coerce')
    history['lecture_day'] = pd.to_numeric(history['lecture_day'],errors='coerce')
    history = history.dropna(subset=['timestamp','sensor_id','lecture_day']).copy()
    history.loc[history['count'] < 0,'count'] = np.nan
    history['date'] = history.timestamp.dt.strftime('%Y-%m-%d')
    history['weekday'] = history.timestamp.dt.weekday
    history['period'] = history.timestamp.dt.hour*12 + history.timestamp.dt.minute//5
    history = history[history.period.between(0,287)]
    if a.sensors: history = history[history.sensor_id.isin(a.sensors)]
    # One row per sensor/day/period, and a day-level lecture flag.
    if history.duplicated(['sensor_id','date','period']).any():
        p.error('History has duplicate sensor/date/period rows; resolve duplicates before plotting')
    day_meta = history.groupby(['sensor_id','date'],sort=False).agg(weekday=('weekday','first'),lecture_day=('lecture_day','first')).reset_index()
    series = {(sid,day): g.set_index('period')['count'].reindex(range(288)).to_numpy(float)
              for (sid,day),g in history.groupby(['sensor_id','date'],sort=False)}
    test = pd.read_csv(a.test_data)
    test_needed = {'timestamp', 'sensor_id', 'lecture_day'}
    if not test_needed.issubset(test.columns):
        p.error(f'Test CSV missing {sorted(test_needed-set(test.columns))}')
    test['timestamp'] = pd.to_datetime(test['timestamp'], errors='coerce')
    if test['timestamp'].dt.tz is not None:
        test['timestamp'] = test['timestamp'].dt.tz_convert('Asia/Tokyo').dt.tz_localize(None)
    test['lecture_day'] = pd.to_numeric(test['lecture_day'], errors='coerce')
    test = test.dropna(subset=['timestamp', 'sensor_id', 'lecture_day']).copy()
    test['date'] = test.timestamp.dt.strftime('%Y-%m-%d')
    test['weekday'] = test.timestamp.dt.weekday
    test_meta = test.groupby(['sensor_id', 'date'], sort=False).agg(
        weekday=('weekday', 'first'), lecture_day=('lecture_day', 'first')
    ).reset_index()
    out = a.output_dir or a.predictions.parent/'historical_comparisons' 
    out.mkdir(parents=True,exist_ok=True)
    results=[]
    for day in selected:
        for sid,g in preds[preds.date==day].groupby('sensor_id'):
            meta = test_meta[(test_meta.sensor_id==sid)&(test_meta.date==day)]
            if meta.empty:
                print(f'Skipping {sid} {day}: no target-day calendar metadata in test data'); continue
            weekday,lecture = meta.iloc[0][['weekday','lecture_day']]
            eligible = day_meta[(day_meta.sensor_id==sid)&(day_meta.date<day)&
                                (day_meta.weekday==weekday)&(day_meta.lecture_day==lecture)]
            matching = sorted(eligible.date.unique(),reverse=True)[:a.m]
            if not matching:
                print(f'Skipping {sid} {day}: no matching historical days'); continue
            historical = np.full(288,np.nan)
            for t in range(288):
                vals=[]
                for prev_day in matching:
                    obs = series[(sid,prev_day)]
                    # Use only available slots, without wrapping around midnight.
                    vals.extend(obs[max(0,t-a.p):min(288,t+a.p+1)].tolist())
                vals=np.asarray(vals,float)
                if np.isfinite(vals).any(): historical[t]=np.nanmean(vals)
            g=g.copy();g['period']=g.timestamp.dt.hour*12+g.timestamp.dt.minute//5
            g=g.set_index('period').reindex(range(288))
            actual=g.actual_count.to_numpy(float)
            predicted=g.predicted_count.to_numpy(float)
            valid=np.isfinite(actual)&np.isfinite(predicted)
            valid_h=valid&np.isfinite(historical)
            model_mae=np.mean(np.abs(actual[valid]-predicted[valid])) if valid.any() else np.nan
            hist_mae=np.mean(np.abs(actual[valid_h]-historical[valid_h])) if valid_h.any() else np.nan
            results.append({'sensor_id':sid,'date':day,'model_mae':model_mae,'historical_mae':hist_mae,
                            'model_n':int(valid.sum()),'historical_n':int(valid_h.sum()),'matching_days':';'.join(matching)})
            x=np.arange(288)
            fig,ax=plt.subplots(figsize=(16,6))
            ax.plot(x,actual,color='black',lw=1.7,label='Actual',zorder=4)
            ax.plot(x,predicted,color='#2563eb',lw=1.6,label='Original MLR',zorder=3)
            ax.plot(x,historical,color='#dc2626',lw=1.6,ls='--',label=f'Historical (M={a.m}, P={a.p})',zorder=2)
            ax.set(xlim=(0,287),ylim=(0,None),xlabel='Target time',ylabel='Wi-Fi count',
                   title=f'{sid} — {day} | MLR MAE {model_mae:.2f} | Historical MAE {hist_mae:.2f}')
            ax.set_xticks(np.arange(0,288,12),[f'{h:02d}:00' for h in range(24)],rotation=45)
            ax.grid(alpha=.2);ax.legend();fig.tight_layout()
            suffix=f'h{a.horizon}' if a.horizon is not None else 'all_horizons'
            filename=f'{day}_{sid.replace("AMPM18-", "")}_{suffix}.png'
            fig.savefig(out/filename,dpi=180,bbox_inches='tight');plt.close(fig)
            print(f'Saved {out/filename}; historical matching days: {matching}')
    if results:
        summary=out/'comparison_mae.csv';pd.DataFrame(results).to_csv(summary,index=False)
        print(f'Saved {summary}')
    else:
        print('No plots generated; verify historical calendar data and date coverage.')

if __name__=='__main__': main()
