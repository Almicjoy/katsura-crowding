"""Plot actual vs predicted Wi-Fi counts for all 288 daily five-minute slots.

By default, uses ALL forecast horizons (5..60 minutes), so an evaluation
with --origin-every 12 can still show the twelve predictions per hourly origin.

Examples:
  python plot_daily_prediction_comparison.py --input reports/november/individual_predictions.csv --date 2026-11-05
  python plot_daily_prediction_comparison.py --input reports/november/individual_predictions.csv --all-days
  python plot_daily_prediction_comparison.py --input reports/november/individual_predictions.csv --date 2026-11-05 --horizon 5
"""
from __future__ import annotations
import argparse
import re
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
import numpy as np
import pandas as pd


def main():
    p = argparse.ArgumentParser(description='Plot actual/predicted daily 5-minute values and signed error gaps')
    p.add_argument('--input', default='reports/november/individual_predictions.csv')
    p.add_argument('--date', help='Target date YYYY-MM-DD (default: latest available)')
    p.add_argument('--all-days', action='store_true')
    p.add_argument('--horizon', type=int, default=None,
                   help='Optional: show only a specific forecast horizon, e.g. 5. Default: all 12 horizons')
    p.add_argument('--output-dir', help='Default: <input directory>/daily_comparisons')
    args = p.parse_args()
    if args.date and args.all_days:
        p.error('Use either --date or --all-days, not both')
    path = Path(args.input)
    if not path.is_file():
        p.error(f'Input CSV not found: {path}')
    df = pd.read_csv(path)
    needed = {'sensor_id', 'timestamp', 'horizon_min', 'actual_count', 'predicted_count'}
    if not needed.issubset(df.columns):
        p.error(f'Missing columns: {sorted(needed - set(df.columns))}; found: {list(df.columns)}')
    df['timestamp'] = pd.to_datetime(df['timestamp'], errors='coerce')
    for col in ('horizon_min', 'actual_count', 'predicted_count'):
        df[col] = pd.to_numeric(df[col], errors='coerce')
    df = df.dropna(subset=['sensor_id', 'timestamp', 'horizon_min', 'actual_count', 'predicted_count']).copy()
    if args.horizon is not None:
        df = df[df['horizon_min'] == args.horizon]
    if df.empty:
        p.error('No matching prediction rows. Check the input and --horizon option.')

    # A target timestamp can have multiple forecasts when origins overlap.
    # Keep the forecast issued most recently (shortest horizon) for each target.
    # With hourly origins and 12-step forecasts, timestamps normally occur once.
    df = df.sort_values(['sensor_id', 'timestamp', 'horizon_min'])
    duplicates = int(df.duplicated(['sensor_id', 'timestamp']).sum())
    if duplicates:
        print(f'NOTE: {duplicates} overlapping target predictions; selecting shortest-horizon forecast for each target.')
    df = df.drop_duplicates(['sensor_id', 'timestamp'], keep='first')
    df['date'] = df['timestamp'].dt.strftime('%Y-%m-%d')
    dates = sorted(df['date'].unique())
    if args.date and args.date not in dates:
        p.error(f'Date {args.date} unavailable; dates found: {", ".join(dates)}')
    selected_dates = dates if args.all_days else [args.date or dates[-1]]
    output = Path(args.output_dir) if args.output_dir else path.parent / 'daily_comparisons'
    output.mkdir(parents=True, exist_ok=True)

    x = np.arange(288)
    for day in selected_dates:
        for sensor, group in df[df['date'] == day].groupby('sensor_id', sort=True):
            group = group[group['timestamp'].dt.minute.mod(5).eq(0)].copy()
            group['period'] = group['timestamp'].dt.hour * 12 + group['timestamp'].dt.minute // 5
            group = group.set_index('period').reindex(x)
            actual = group['actual_count'].to_numpy(dtype=float)
            predicted = group['predicted_count'].to_numpy(dtype=float)
            valid = np.isfinite(actual) & np.isfinite(predicted)
            under = valid & (actual > predicted)   # red: observed greater than forecast
            over = valid & (predicted > actual)    # blue: forecast greater than observed
            abs_error = np.abs(predicted - actual)
            mae = float(np.mean(abs_error[valid])) if valid.any() else float('nan')

            fig, ax = plt.subplots(figsize=(20, 7))
            # Actual count bars; use a neutral color so signed errors stand out.
            ax.bar(x[valid], actual[valid], width=0.92, color='#cbd5e1', alpha=0.75,
                   edgecolor='none', zorder=1)
            # Each colored vertical segment occupies exactly the gap between actual and predicted.
            ax.bar(x[under], (actual - predicted)[under], bottom=predicted[under],
                   width=0.92, color='#e05252', alpha=0.85, edgecolor='none', zorder=3)
            ax.bar(x[over], (predicted - actual)[over], bottom=actual[over],
                   width=0.92, color='#3b82c4', alpha=0.85, edgecolor='none', zorder=3)
            ax.plot(x, actual, color='#334155', lw=1.1, label='Actual', zorder=4)
            ax.plot(x, predicted, color='#0f766e', lw=1.4, label='Predicted', zorder=5)
            ax.set_xlim(-1, 288)
            ax.set_ylim(bottom=0)
            ax.set_xticks(np.arange(0, 288, 12))
            ax.set_xticklabels([f'{h:02d}:00' for h in range(24)], rotation=45, ha='right')
            ax.set_xlabel('Time of day (288 five-minute periods)')
            ax.set_ylabel('Wi-Fi count')
            short = str(sensor).replace('AMPM18-', '')
            mode = f'{args.horizon}-minute-ahead' if args.horizon is not None else 'All 12 forecast horizons'
            ax.set_title(f'{short} — {day} — {mode} — MAE {mae:.2f} — {valid.sum()}/288 periods')
            ax.grid(axis='y', alpha=0.2)
            ax.set_axisbelow(True)
            handles = [Patch(facecolor='#cbd5e1', label='Actual count (bars)'),
                       Line2D([0], [0], color='#334155', lw=1.2, label='Actual (line)'),
                       Line2D([0], [0], color='#0f766e', lw=1.5, label='Predicted (line)'),
                       Patch(facecolor='#e05252', label='Underprediction: actual > predicted'),
                       Patch(facecolor='#3b82c4', label='Overprediction: predicted > actual')]
            ax.legend(handles=handles, ncol=3, loc='upper center', bbox_to_anchor=(0.5, -0.16))
            fig.tight_layout()
            safe = re.sub(r'[^A-Za-z0-9_-]', '_', short)
            suffix = f'h{args.horizon:02d}' if args.horizon is not None else 'all_horizons'
            target = output / f'{day}_{safe}_{suffix}.png'
            fig.savefig(target, dpi=180, bbox_inches='tight')
            plt.close(fig)
            print(f'Saved {target} ({valid.sum()}/288 five-minute slots)')
            if valid.sum() < 200 and args.horizon is not None:
                print('  NOTE: A single horizon with hourly forecast origins gives ~24 points/day. Omit --horizon to plot all 12 predictions per origin.')
    print(f'Done. Charts in {output}')


if __name__ == '__main__':
    main()
