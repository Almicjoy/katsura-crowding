#!/usr/bin/env python3
"""Post-training LSTM-1 vs LSTM-2 analysis for Katsura cafeteria sensors.

Run from backend project root:
 python experiments/05_ltsm/analyze.py \
   --predictions-root outputs/ltsm/v1 \
   --calendar-cache data/experiments/daily_mlr/day_info_2_cache.json \
   --profile-cache-dir data/cache/historical_profiles \
   --output-dir outputs/ltsm/v1/analysis

Only existing held-out predictions are used; no model is retrained.
Profile-based analyses require --profile-cache-file, or an unambiguous
matching profiles_*.pkl in --profile-cache-dir. Profiles must have been
built without including the evaluated day or future days.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

MODELS = ('LSTM-1', 'LSTM-2')
SENSORS = ('kj011', 'kj016')
HORIZONS = (5, 10, 15, 20)
DAY_TYPES = ('class_weekday', 'non_class_weekday', 'weekend', 'holiday')
LUNCH_START, LUNCH_END = 10 * 12, 14 * 12  # 10:00 <= time < 14:00
MORNING_START, MORNING_END = 6 * 12, 10 * 12


def save_plot(path):
    plt.tight_layout()
    plt.savefig(path, dpi=170)
    plt.close()


def get_predictions(root, sensor, model):
    path = root / sensor / model / 'predictions.csv'
    if not path.is_file():
        print(f'SKIP missing {path}')
        return None
    df = pd.read_csv(path, dtype={'date': str})
    required = {'date', 'origin_period'} | {f'{kind}_{h}min' for h in HORIZONS for kind in ('actual', 'predicted')}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f'{path}: missing {sorted(missing)}')
    df['date'] = pd.to_datetime(df.date, errors='raise').dt.strftime('%Y-%m-%d')
    df['origin_period'] = pd.to_numeric(df.origin_period, errors='raise').astype(int)
    rows = []
    for h in HORIZONS:
        sub = df[['date', 'origin_period', f'actual_{h}min', f'predicted_{h}min']].copy()
        sub.columns = ['date', 'origin_period', 'actual', 'predicted']
        sub['horizon'] = h
        sub['target_period'] = sub.origin_period + h // 5
        sub['sensor'] = sensor
        sub['model'] = model
        rows.append(sub)
    out = pd.concat(rows, ignore_index=True)
    out[['actual', 'predicted']] = out[['actual', 'predicted']].apply(pd.to_numeric, errors='coerce')
    out = out.replace([np.inf, -np.inf], np.nan).dropna(subset=['actual', 'predicted'])
    out['abs_error'] = (out.actual - out.predicted).abs()
    out['signed_error'] = out.predicted - out.actual
    out['origin_hour'] = out.origin_period // 12
    return out


def load_calendar(path):
    if not path.is_file():
        print(f'Calendar not found: {path}; day-type charts skipped')
        return None
    raw = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(raw, dict):
        raise ValueError('Calendar must be a JSON object keyed by YYYY-MM-DD')
    return {k: v.get('day_type') for k, v in raw.items() if isinstance(v, dict)}


def profile_file(args):
    if args.profile_cache_file:
        if not args.profile_cache_file.is_file():
            raise FileNotFoundError(args.profile_cache_file)
        return args.profile_cache_file
    candidates = sorted(args.profile_cache_dir.glob('profiles_*.pkl'))
    if len(candidates) == 1:
        return candidates[0]
    if candidates:
        print(f'{len(candidates)} profile caches found; pass --profile-cache-file to choose one. Profile analyses skipped.')
    else:
        print('No historical profile cache found; profile analyses skipped.')
    return None


def plot_grouped(frame, x, out, title, ylabel='MAE (Wi-Fi counts)', order=None, hue='model'):
    if frame.empty:
        return
    table = frame.pivot(index=x, columns=hue, values='mae')
    if order:
        table = table.reindex([v for v in order if v in table.index])
    table.plot.bar(figsize=(max(8, len(table)*1.4), 4.5), rot=25)
    plt.title(title); plt.ylabel(ylabel); plt.xlabel(x.replace('_', ' '))
    save_plot(out)


def daily_curves(data, sensor, outdir, max_days):
    # Plot one unambiguous prediction for each target timestamp: horizon +5 only.
    one = data[(data.sensor == sensor) & (data.horizon == 5)]
    if one.empty: return
    days = one[(one.target_period >= LUNCH_START) & (one.target_period < LUNCH_END)].groupby('date').abs_error.mean().sort_values(ascending=False).head(max_days).index
    for date in days:
        day = one[(one.date == date) & (one.target_period >= LUNCH_START) & (one.target_period < LUNCH_END)]
        fig, ax = plt.subplots(figsize=(10, 4.5))
        for model in MODELS:
            s = day[day.model == model].sort_values('target_period')
            if s.empty: continue
            if model == MODELS[0]: ax.plot(s.target_period / 12, s.actual, color='black', lw=2, label='Actual')
            ax.plot(s.target_period / 12, s.predicted, label=model, alpha=.85)
        ax.set(xlabel='Target time (hour)', ylabel='Wi-Fi count', title=f'{sensor} {date}: lunch predictions (+5 min)')
        ax.legend(); save_plot(outdir / f'lunch_curve_{date}.png')


def peak_features(one, sensor):
    """Derive unique observed time series from +5min targets, not duplicated horizons."""
    base = one[(one.sensor == sensor) & (one.model == MODELS[0]) & (one.horizon == 5)].copy()
    base = base.drop_duplicates(['date', 'target_period'])
    features = []
    for date, g in base.groupby('date'):
        m = g[(g.target_period >= MORNING_START) & (g.target_period < MORNING_END)].sort_values('target_period')
        l = g[(g.target_period >= LUNCH_START) & (g.target_period < LUNCH_END)].sort_values('target_period')
        if len(m) < 12 or len(l) < 12: continue
        # Peak timing uses a centered three-bin smoothing to reduce single-bin spikes.
        smooth = l.actual.rolling(3, center=True, min_periods=1).mean()
        peak_idx = smooth.idxmax()
        peak_time = int(l.loc[peak_idx, 'target_period'])
        last = m.tail(6)
        morning_slope = float(np.polyfit(np.arange(len(last)), last.actual.to_numpy(), 1)[0]) if len(last) > 1 else np.nan
        features.append({'date': date, 'sensor': sensor, 'morning_mean': m.actual.mean(),
                         'morning_total': m.actual.sum(), 'morning_last_30min_slope_per_5min': morning_slope,
                         'lunch_mean': l.actual.mean(), 'lunch_total': l.actual.sum(),
                         'lunch_peak_count_smoothed': float(smooth.max()), 'lunch_peak_period': peak_time,
                         'lunch_peak_hour': peak_time / 12, 'lunch_n_slots': len(l)})
    return pd.DataFrame(features)


def scatter(data, x, y, title, path, hue=None):
    if data.empty: return
    fig, ax = plt.subplots(figsize=(7, 5))
    if hue and hue in data:
        for key, group in data.groupby(hue): ax.scatter(group[x], group[y], label=str(key), alpha=.65)
        ax.legend(fontsize=8)
    else: ax.scatter(data[x], data[y], alpha=.65)
    ax.set(xlabel=x.replace('_', ' '), ylabel=y.replace('_', ' '), title=title)
    save_plot(path)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--predictions-root', type=Path, default=Path('outputs/ltsm/v1'))
    p.add_argument('--calendar-cache', type=Path, default=Path('data/experiments/daily_mlr/day_info_2_cache.json'))
    p.add_argument('--profile-cache-dir', type=Path, default=Path('data/cache/historical_profiles'))
    p.add_argument('--profile-cache-file', type=Path)
    p.add_argument('--output-dir', type=Path, default=Path('outputs/ltsm/v1/analysis'))
    p.add_argument('--sensors', nargs='+', default=list(SENSORS))
    p.add_argument('--lunch-example-days', type=int, default=5)
    args = p.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    frames = [get_predictions(args.predictions_root, sensor, model) for sensor in args.sensors for model in MODELS]
    frames = [f for f in frames if f is not None]
    if not frames: raise SystemExit('No prediction files found; check --predictions-root')
    data = pd.concat(frames, ignore_index=True)
    calendar = load_calendar(args.calendar_cache)
    if calendar: data['day_type'] = data.date.map(calendar)
    data.to_csv(args.output_dir / 'all_predictions_long.csv', index=False)
    pf = profile_file(args)
    profiles = None
    if pf:
        profiles = pd.read_pickle(pf)
        needed = {'sensor', 'date', '5_min_period', 'historical_profile'}
        if not needed.issubset(profiles.columns):
            print(f'Profile file {pf} lacks {needed - set(profiles.columns)}; skipping profile analysis')
            profiles = None
        else:
            profiles = profiles[list(needed)].copy()
            profiles['sensor'] = profiles.sensor.astype(str).str.extract(r'(kj\d+)', flags=2, expand=False).str.lower()
            profiles['date'] = pd.to_datetime(profiles.date).dt.strftime('%Y-%m-%d')
            profiles = profiles.rename(columns={'5_min_period': 'target_period'})
            profiles = profiles.drop_duplicates(['sensor', 'date', 'target_period'])
            print(f'Using profile cache: {pf}')

    for sensor in args.sensors:
        s = data[data.sensor == sensor].copy()
        if s.empty: continue
        dest = args.output_dir / sensor; dest.mkdir(parents=True, exist_ok=True)
        # General error summaries
        for label, keys in [('daily_mae', ['date', 'model']),
                            ('mae_by_horizon', ['horizon', 'model']),
                            ('mae_by_hour', ['origin_hour', 'model'])]:
            agg = s.groupby(keys, as_index=False).agg(mae=('abs_error', 'mean'), bias=('signed_error', 'mean'), n=('abs_error', 'size'))
            agg.to_csv(dest / f'{label}.csv', index=False)
            if label == 'daily_mae':
                wide = agg.pivot(index='date', columns='model', values='mae').sort_index()
                wide.plot(figsize=(12, 4), marker='.', markersize=3)
                plt.title(f'{sensor}: daily held-out MAE'); plt.ylabel('MAE'); save_plot(dest / 'daily_mae.png')
                if all(m in wide for m in MODELS):
                    diff = (wide[MODELS[1]] - wide[MODELS[0]]).dropna()
                    diff.to_frame('lstm2_minus_lstm1_mae').to_csv(dest / 'daily_mae_difference.csv')
                    diff.plot.bar(figsize=(max(10, len(diff)*.18), 4))
                    plt.axhline(0, color='black', lw=.8)
                    plt.title(f'{sensor}: LSTM-2 minus LSTM-1 daily MAE (negative = LSTM-2 better)')
                    plt.ylabel('MAE difference'); save_plot(dest / 'daily_mae_difference.png')
            else:
                plot_grouped(agg, keys[0], dest / f'{label}.png', f'{sensor}: {label.replace("_", " ")}')

        if 'day_type' in s:
            valid = s.dropna(subset=['day_type'])
            for label, keys in [('mae_by_day_type', ['day_type', 'model']),
                                ('mae_by_day_type_horizon', ['day_type', 'horizon', 'model']),
                                ('mae_by_day_type_hour', ['day_type', 'origin_hour', 'model'])]:
                agg = valid.groupby(keys, as_index=False).agg(mae=('abs_error', 'mean'), bias=('signed_error', 'mean'), n=('abs_error', 'size'))
                agg.to_csv(dest / f'{label}.csv', index=False)
                if label == 'mae_by_day_type':
                    plot_grouped(agg, 'day_type', dest / f'{label}.png', f'{sensor}: MAE by day type', order=DAY_TYPES)
                if label == 'mae_by_day_type_hour' and not agg.empty:
                    for kind in DAY_TYPES:
                        z = agg[agg.day_type == kind]
                        if z.empty: continue
                        for model, group in z.groupby('model'):
                            plt.plot(group.origin_hour, group.mae, marker='o', label=model)
                        plt.xlabel('Origin hour'); plt.ylabel('MAE'); plt.title(f'{sensor}: {kind} MAE by hour')
                        plt.legend(); save_plot(dest / f'mae_hour_{kind}.png')

        # Error magnitude and bias: equal-width count bands (not quantile bands)
        s['count_band'] = pd.cut(s.actual, bins=[-np.inf, 10, 25, 50, 100, 200, np.inf],
                                 labels=['0–10', '10–25', '25–50', '50–100', '100–200', '200+'])
        mag = s.groupby(['count_band', 'model'], observed=True, as_index=False).agg(
            mae=('abs_error', 'mean'), bias=('signed_error', 'mean'), n=('abs_error', 'size'))
        mag.to_csv(dest / 'error_by_actual_count.csv', index=False)
        plot_grouped(mag, 'count_band', dest / 'error_by_actual_count.png', f'{sensor}: error by observed crowding')
        daily_curves(s, sensor, dest, args.lunch_example_days)

        daily = peak_features(s, sensor)
        if daily.empty: continue
        if calendar: daily['day_type'] = daily.date.map(calendar)
        daily.to_csv(dest / 'daily_lunch_features.csv', index=False)
        for x, y in [('morning_total', 'lunch_total'),
                     ('morning_last_30min_slope_per_5min', 'lunch_peak_count_smoothed'),
                     ('morning_total', 'lunch_peak_hour')]:
            scatter(daily, x, y, f'{sensor}: {x} vs {y}', dest / f'{x}_vs_{y}.png',
                    hue='day_type' if 'day_type' in daily else None)

        # Retrospective daily error differences conditioned on peak magnitude and timing
        lunch_errors = s[(s.target_period >= LUNCH_START) & (s.target_period < LUNCH_END)].groupby(
            ['date', 'model'], as_index=False).agg(lunch_mae=('abs_error', 'mean'), n=('abs_error', 'size'))
        lunch_errors = lunch_errors.merge(daily, on='date', how='inner', validate='many_to_one')
        lunch_errors.to_csv(dest / 'lunch_mae_by_date.csv', index=False)
        for model, group in lunch_errors.groupby('model'):
            plt.scatter(group.lunch_peak_count_smoothed, group.lunch_mae, alpha=.6, label=model)
        plt.xlabel('Observed lunch peak (smoothed count)'); plt.ylabel('Lunch MAE')
        plt.title(f'{sensor}: lunch MAE vs peak magnitude'); plt.legend()
        save_plot(dest / 'lunch_mae_vs_peak.png')

        if profiles is None: continue
        # Join profile for each actual target period; only +5 target per timestamp for daily labels.
        observed = s[(s.model == MODELS[0]) & (s.horizon == 5)][['date', 'target_period', 'actual']].drop_duplicates(['date', 'target_period'])
        expected = profiles[profiles.sensor == sensor][['date', 'target_period', 'historical_profile']]
        observed = observed.merge(expected, on=['date', 'target_period'], how='left', validate='one_to_one')
        lunch = observed[(observed.target_period >= LUNCH_START) & (observed.target_period < LUNCH_END)].copy()
        lunch = lunch[np.isfinite(lunch.historical_profile) & (lunch.historical_profile >= 0)]
        day_stats = lunch.groupby('date', as_index=False).agg(
            actual_lunch_total=('actual', 'sum'), expected_lunch_total=('historical_profile', 'sum'),
            available_profile_slots=('historical_profile', 'size'))
        # Exclude incomplete profile coverage and zero denominators.
        total_slots = observed[(observed.target_period >= LUNCH_START) & (observed.target_period < LUNCH_END)].groupby('date').size().rename('observed_lunch_slots')
        day_stats = day_stats.join(total_slots, on='date')
        day_stats = day_stats[(day_stats.available_profile_slots == day_stats.observed_lunch_slots) &
                              (day_stats.observed_lunch_slots >= 12) & (day_stats.expected_lunch_total > 0)].copy()
        day_stats['lunch_ratio'] = day_stats.actual_lunch_total / day_stats.expected_lunch_total
        day_stats['lunch_category'] = np.where(day_stats.lunch_ratio >= 1, 'above_average', 'below_average')
        day_stats.to_csv(dest / 'lunch_above_below_days.csv', index=False)
        if day_stats.empty:
            print(f'{sensor}: no days with usable lunch profile coverage')
            continue
        conditioned = lunch_errors.merge(day_stats[['date', 'lunch_ratio', 'lunch_category']], on='date', how='inner')
        group_keys = ['lunch_category', 'model']
        if 'day_type' in conditioned: group_keys.insert(0, 'day_type')
        conditioned.groupby(group_keys, as_index=False).agg(mae=('lunch_mae', 'mean'), days=('date', 'nunique')).to_csv(
            dest / 'lunch_mae_by_category.csv', index=False)
        # Important: per-day MAE averaged across days, not pooled across all windows.
        agg = conditioned.groupby(['lunch_category', 'model'], as_index=False).agg(mae=('lunch_mae', 'mean'), days=('date', 'nunique'))
        agg.to_csv(dest / 'lunch_mae_above_below.csv', index=False)
        plot_grouped(agg, 'lunch_category', dest / 'lunch_mae_above_below.png', f'{sensor}: lunch MAE above/below historical average')
        scatter(conditioned, 'lunch_ratio', 'lunch_mae', f'{sensor}: lunch MAE vs observed / historical activity',
                dest / 'lunch_mae_vs_historical_ratio.png', hue='model')
        # Peak timing shift relative to a smoothed historical lunch peak.
        peaks = []
        for date, group in lunch.groupby('date'):
            if date not in set(day_stats.date): continue
            z = group.sort_values('target_period')
            hist_smooth = z.historical_profile.rolling(3, center=True, min_periods=1).mean()
            peaks.append({'date': date, 'historical_peak_period': int(z.loc[hist_smooth.idxmax(), 'target_period'])})
        peak_compare = daily.merge(pd.DataFrame(peaks), on='date', how='inner') if peaks else pd.DataFrame()
        if not peak_compare.empty:
            peak_compare = peak_compare.merge(day_stats[['date', 'lunch_category', 'lunch_ratio']], on='date')
            peak_compare['peak_shift_minutes'] = (peak_compare.lunch_peak_period - peak_compare.historical_peak_period) * 5
            peak_compare.to_csv(dest / 'lunch_peak_shift.csv', index=False)
            peak_compare.peak_shift_minutes.hist(bins=25)
            plt.xlabel('Actual minus historical peak time (minutes)'); plt.ylabel('Days')
            plt.title(f'{sensor}: lunch peak timing shift'); save_plot(dest / 'lunch_peak_shift.png')
            shifted = lunch_errors.merge(peak_compare[['date', 'peak_shift_minutes']], on='date', how='inner')
            scatter(shifted, 'peak_shift_minutes', 'lunch_mae', f'{sensor}: MAE vs lunch peak shift',
                    dest / 'lunch_mae_vs_peak_shift.png', hue='model')
    print(f'Analysis saved to {args.output_dir.resolve()}')

if __name__ == '__main__':
    main()
