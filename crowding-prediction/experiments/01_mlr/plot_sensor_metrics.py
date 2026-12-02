"""Compare hourly regression forecast MAE on a holiday, weekday and weekend.

Reads individual_predictions.csv from evaluate_regression_ols.py.
Examples:
    python experiments/01_mlr/plot_sensor_metrics.py --input ./reports/v1_0/individual_predictions.csv
    python experiments/01_mlr/plot_sensor_metrics.py --input ./reports/november/individual_predictions.csv --hour-horizon 5
    python experiments/01_mlr/plot_sensor_metrics.py --input ./reports/november/individual_predictions.csv --sensors AMPM18-KJ011 AMPM18-KJ016
s
Requires pandas, numpy, matplotlib.
"""
from __future__ import annotations
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

DEFAULT_DATES = ['2026-11-03', '2026-11-05', '2026-11-07']
DEFAULT_LABELS = {'2026-11-03': 'Holiday (Nov 03)', '2026-11-05': 'Regular weekday (Nov 05)', '2026-11-07': 'Weekend (Nov 07)'}

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--input', default='reports/november/individual_predictions.csv', help='Individual prediction CSV')
    p.add_argument('--output-dir', default=None, help='Default: <input folder>/three_day_hourly')
    p.add_argument('--dates', nargs=3, default=DEFAULT_DATES, metavar=('HOLIDAY','WEEKDAY','WEEKEND'), help='Three ISO dates in order: holiday, regular weekday, weekend')
    p.add_argument('--sensors', nargs='+', default=None, help='Optional sensor IDs, e.g. AMPM18-KJ011 AMPM18-KJ016')
    p.add_argument('--hour-horizon', type=int, default=None, help='Only forecasts with this horizon_min, e.g. 5; default all horizons')
    args = p.parse_args()
    path = Path(args.input)
    if not path.is_file():
        p.error(f'File not found: {path}')
    out = Path(args.output_dir) if args.output_dir else path.parent / 'three_day_hourly'
    out.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(path)
    sid = 'sensor_id' if 'sensor_id' in df.columns else 'sensor' if 'sensor' in df.columns else None
    required = ['timestamp','actual_count','predicted_count']
    if sid is None or any(c not in df.columns for c in required):
        p.error(f'CSV must contain sensor_id (or sensor), {required}. Found {list(df.columns)}')
    df['timestamp'] = pd.to_datetime(df['timestamp'], errors='coerce')
    for c in ('actual_count','predicted_count'):
        df[c] = pd.to_numeric(df[c], errors='coerce')
    df = df.dropna(subset=[sid,'timestamp','actual_count','predicted_count']).copy()
    dates = [str(pd.Timestamp(d).date()) for d in args.dates]
    labels = DEFAULT_LABELS if dates == DEFAULT_DATES else dict(zip(dates, ['Holiday','Regular weekday','Weekend']))
    df['date'] = df['timestamp'].dt.strftime('%Y-%m-%d')
    df = df[df['date'].isin(dates)].copy()
    if args.sensors:
        wanted = {s.upper().replace('AMPM18-','') for s in args.sensors}
        df = df[df[sid].astype(str).str.upper().str.replace('AMPM18-','', regex=False).isin(wanted)]
    if args.hour_horizon is not None:
        if 'horizon_min' not in df.columns:
            p.error('--hour-horizon requires horizon_min in predictions CSV')
        df['horizon_min'] = pd.to_numeric(df['horizon_min'], errors='coerce')
        df = df[df['horizon_min'] == args.hour_horizon].copy()
    if df.empty:
        p.error('No matching predictions; check dates, sensors and horizon. Dates must be included in the evaluation output.')
    df['hour'] = df['timestamp'].dt.hour
    df['abs_error'] = (df['predicted_count']-df['actual_count']).abs()
    hourly = df.groupby([sid,'date','hour'],as_index=False).agg(mae=('abs_error','mean'), n_predictions=('abs_error','size'),mean_actual=('actual_count','mean'))
    hourly['day_type'] = hourly['date'].map(labels)
    hourly = hourly[[sid,'date','day_type','hour','mae','n_predictions','mean_actual']]
    hourly.to_csv(out/'hourly_mae_three_days.csv',index=False)
    daily = df.groupby([sid,'date'],as_index=False).agg(mae=('abs_error','mean'),n_predictions=('abs_error','size'))
    daily['day_type'] = daily['date'].map(labels)
    daily.to_csv(out/'daily_mae_three_days.csv',index=False)
    print('Selected dates:')
    for d in dates:
        print(f'  {d}: {len(df[df.date == d])} prediction rows')
    print('\nDaily MAE (note: all horizons can include multiple predictions of the same target):')
    print(daily.to_string(index=False, float_format=lambda x: f'{x:.2f}'))
    colors = ['#d97706','#2563eb','#16a34a']
    sensors = sorted(hourly[sid].unique())
    for sensor in sensors:
        sub = hourly[hourly[sid]==sensor]
        fig,ax = plt.subplots(figsize=(12,5.5))
        for color,d in zip(colors,dates):
            s = sub[sub.date==d].sort_values('hour')
            if not s.empty:
                ax.plot(s.hour,s.mae,marker='o',linewidth=2,markersize=4,color=color,label=f'{labels[d]} (n={int(s.n_predictions.sum())})')
        ax.set(title=f'Hourly forecast MAE — {str(sensor).replace("AMPM18-", "")}',xlabel='Target hour',ylabel='MAE (Wi-Fi counts)')
        ax.set_xticks(range(24)); ax.set_xticklabels([f'{h:02d}' for h in range(24)],rotation=45)
        ax.set_xlim(-.5,23.5);ax.set_ylim(bottom=0);ax.grid(alpha=.2);ax.legend()
        fig.tight_layout()
        name = str(sensor).replace('AMPM18-','').lower()
        fig.savefig(out/f'{name}_hourly_mae_three_days.png',dpi=180)
        plt.close(fig)
    # Comparison of all selected sensors, with a separate subplot for each day.
    fig,axes=plt.subplots(3,1,figsize=(12,11),sharex=True,sharey=True)
    for ax,d in zip(axes,dates):
        for sensor in sensors:
            s=hourly[(hourly.date==d)&(hourly[sid]==sensor)].sort_values('hour')
            if not s.empty:
                ax.plot(s.hour,s.mae,marker='.',linewidth=1.8,label=str(sensor).replace('AMPM18-',''))
        ax.set_title(f'{labels[d]} — {d}');ax.set_ylabel('MAE (counts)');ax.grid(alpha=.2);ax.legend(loc='upper right')
    axes[-1].set_xlabel('Target hour');axes[-1].set_xticks(range(24));axes[-1].set_xticklabels([f'{h:02d}' for h in range(24)],rotation=45)
    fig.tight_layout();fig.savefig(out/'all_sensors_three_day_hourly_mae.png',dpi=180);plt.close(fig)
    print(f'\nSaved CSVs and plots in {out}')
    if args.hour_horizon is None:
        print('Note: all forecast horizons are pooled. Use --hour-horizon 5 for a fixed 5-minute-ahead comparison.')

if __name__=='__main__':
    main()
