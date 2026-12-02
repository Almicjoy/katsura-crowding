#!/usr/bin/env python3
"""Experiment 2B: separate residual Ridge models with time-dependent interactions.

Uses Experiment 2's daily_forecast_examples.csv unchanged. Fits both the original
raw-count Ridge and an interaction residual Ridge on identical chronological splits.
H1 is assumed leakage-safe and computed only from dates before each target day.

Example:
 python experiments/02_mlr/train_3.py \
   --input data/experiments/daily_mlr/daily_forecast_examples.csv \
   --output-dir outputs/daily_mlr_residual_2 --alpha 100
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import joblib
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from scipy.signal import find_peaks, peak_prominences, peak_widths

SENSORS = ['AMPM18-KJ011', 'AMPM18-KJ016']
CATEGORICAL = ['weekday', 'lecture_day', 'day_type']
BASE_NUMERIC = [
    'historical_profile', 'session', 'temperature', 'rainfall', 'horizon_minutes',
    'target_sin', 'target_cos', 'cutoff_sin', 'cutoff_cos',
    'observed_slots', 'observed_mean', 'observed_std', 'observed_max',
    'observed_sum', 'last_count', 'recent_30m_mean', 'recent_30m_std',
    'recent_change', 'recent_vs_h1_ratio', 'recent_vs_h1_difference',
]
# Interaction columns are derived exclusively from information available at cutoff,
# target time, and the strictly historical H1 profile.
INTERACTIONS = [
    'recent_diff_x_h1', 'recent_diff_x_horizon',
    'recent_diff_x_target_sin', 'recent_diff_x_target_cos',
    'recent_diff_x_lunch', 'recent_diff_x_evening',
    'recent_ratio_delta_x_h1',
    'morning_diff_x_h1', 'morning_diff_x_horizon',
    'morning_diff_x_target_sin', 'morning_diff_x_target_cos',
    'morning_diff_x_lunch', 'morning_diff_x_evening',
    'morning_ratio_delta_x_h1',
    'recent_diff_x_lunch_peak', 'recent_diff_x_dinner_peak',
    'morning_diff_x_lunch_peak', 'morning_diff_x_dinner_peak',
    'recent_ratio_x_lunch_peak', 'recent_ratio_x_dinner_peak',
]
EXTRA = ['morning_vs_h1_difference', 'morning_vs_h1_ratio',
         'target_lunch', 'target_evening',
]
RESIDUAL_NUMERIC = BASE_NUMERIC + EXTRA + INTERACTIONS

# Columns are shuffled as groups for permutation importance. Interactions are
# recomputed after shuffling their parent inputs, to preserve mathematical consistency.
PERMUTATION_GROUPS = {
    'historical_H1': ['historical_profile'],
    'calendar': ['weekday', 'lecture_day', 'day_type', 'session'],
    'weather': ['temperature', 'rainfall'],
    'time_and_horizon': ['horizon_minutes', 'target_sin', 'target_cos',
                         'cutoff_sin', 'cutoff_cos', 'target_period'],
    'today_observed': ['observed_slots', 'observed_mean', 'observed_std',
                       'observed_max', 'observed_sum', 'last_count',
                       'recent_30m_mean', 'recent_30m_std', 'recent_change',
                       'recent_vs_h1_ratio', 'recent_vs_h1_difference',
                       'morning_vs_h1_difference', 'morning_vs_h1_ratio'],
}


# Automatically detected peaks use the methodology of analyze_cafeteria_peaks_auto.py:
# smoothed full-day H1, prominence-ranked local maxima, minimum separation,
# half-prominence width, statistics from unsmoothed H1 within detected intervals.
# H1 in the forecast CSV starts at 10:00, so detection is limited to 10:00-23:55.
PEAK_NUMERIC = [
    'h1_gradient_5m', 'h1_gradient_15m', 'h1_curvature_5m',
    'peak_early_weight', 'peak_late_weight',
    'peak_early_gradient', 'peak_late_gradient',
    'peak_early_height', 'peak_late_height',
    'peak_early_prominence', 'peak_late_prominence',
    'peak_early_duration', 'peak_late_duration',
    'peak_early_range_mean', 'peak_late_range_mean',
    'peak_early_temporal_cv', 'peak_late_temporal_cv',
    'recent_diff_x_h1_gradient', 'morning_diff_x_h1_gradient',
    'recent_ratio_x_h1_gradient',
    'recent_diff_x_peak_early_gradient', 'recent_diff_x_peak_late_gradient',
    'morning_diff_x_peak_early_gradient', 'morning_diff_x_peak_late_gradient',
    'recent_diff_x_peak_early_weight', 'recent_diff_x_peak_late_weight',
    'morning_diff_x_peak_early_weight', 'morning_diff_x_peak_late_weight',
    'recent_ratio_x_peak_early_height', 'recent_ratio_x_peak_late_height',
]
GRADIENT_EXTRA = ['h1_gradient_5m', 'h1_gradient_15m', 'h1_curvature_5m',
                  'peak_early_gradient', 'peak_late_gradient',
                  'peak_early_weight', 'peak_late_weight']


def detect_profile_peaks(full, smooth_slots=7, min_separation_minutes=180,
                         min_prominence_fraction=0.05):
    """Up to two full-profile peaks, no fixed lunch/dinner search windows.

    Returns peak descriptions and smoothed curve. No current-day target actuals.
    Only the available 10:00+ H1 curve is observed in this experiment's CSV.
    """
    full = np.asarray(full, dtype=float)
    smooth = pd.Series(full).rolling(smooth_slots, center=True,
        min_periods=max(1, (smooth_slots + 1)//2)).mean().to_numpy()
    smooth = smooth.copy()
    smooth[~np.isfinite(full)] = np.nan
    finite = np.flatnonzero(np.isfinite(smooth))
    if len(finite) < 10:
        return [], smooth
    candidates = []
    for run in np.split(finite, np.where(np.diff(finite) > 1)[0] + 1):
        if len(run) < max(5, smooth_slots):
            continue
        locs, props = find_peaks(smooth[run], prominence=0, plateau_size=1)
        for loc, prominence in zip(locs, props['prominences']):
            candidates.append((int(run[loc]), float(prominence)))
    amplitude = float(np.nanmax(smooth) - np.nanmin(smooth))
    candidates = sorted((x for x in candidates if x[1] > 0 and
                         x[1] >= min_prominence_fraction * amplitude),
                        key=lambda x: x[1], reverse=True)
    chosen = []
    separation = max(1, int(np.ceil(min_separation_minutes / 5)))
    for candidate in candidates:
        if all(abs(candidate[0] - other[0]) >= separation for other in chosen):
            chosen.append(candidate)
        if len(chosen) == 2:
            break
    chosen.sort()
    boundary = (chosen[0][0] + chosen[1][0]) // 2 if len(chosen) == 2 else None
    result = []
    for idx, (peak, prominence) in enumerate(chosen):
        left = right = peak
        while left > 0 and np.isfinite(smooth[left-1]): left -= 1
        while right < 287 and np.isfinite(smooth[right+1]): right += 1
        values = smooth[left:right+1]
        lp = peak - left
        _, _, ips_l, ips_r = peak_widths(values, [lp], rel_height=0.5,
            prominence_data=peak_prominences(values, [lp]))
        lo = max(left, int(np.ceil(left + ips_l[0])))
        hi = min(right, int(np.floor(left + ips_r[0])))
        if boundary is not None:
            if idx == 0: hi = min(hi, boundary)
            else: lo = max(lo, boundary + 1)
        lo, hi = min(lo, peak), max(hi, peak)
        segment = full[lo:hi+1]
        mean = float(np.nanmean(segment))
        # This CV is variability *across 5-minute slots of H1*, NOT the
        # cross-day SD/CV from the user's earlier historical profile CSV.
        cv = float(np.nanstd(segment)/mean) if mean > 0 else 0.0
        result.append(dict(period=peak, start=lo, end=hi,
                           prominence=prominence, height=float(full[peak]),
                           duration=(hi-lo+1)*5, range_mean=mean,
                           temporal_cv=cv,
                           label=('lunch' if idx == 0 else 'dinner')
                                 if len(chosen) == 2 else 'peak_1'))
    return result, smooth


def add_historical_peak_features(df, smooth_slots=7, min_separation_minutes=180,
                                 min_prominence_fraction=0.05):
    """Reconstruct each date's prior-only H1 from its repeated target rows."""
    x = df.copy()
    columns = ['h1_gradient_5m', 'h1_gradient_15m', 'h1_curvature_5m']
    for label in ['early', 'late']:
        columns += [f'peak_{label}_{name}' for name in
            ['weight', 'gradient', 'height', 'prominence', 'duration',
             'range_mean', 'temporal_cv']]
    for col in columns:
        x[col] = 0.0
    records = []
    for (sid, day), part in x.groupby(['sensor_id', 'date'], sort=False):
        profile = part.groupby('target_period')['historical_profile'].first()
        full = np.full(288, np.nan)
        full[profile.index.to_numpy(dtype=int)] = profile.to_numpy(dtype=float)
        peaks, smooth = detect_profile_peaks(full, smooth_slots,
                                             min_separation_minutes,
                                             min_prominence_fraction)
        # Historical gradients are strictly from H1; missing earlier slots
        # get 0 rather than interpolating across a missing-data gap.
        slope = np.zeros(288)
        slope15 = np.zeros(288)
        curvature = np.zeros(288)
        for k in range(120, 288):
            if k >= 121 and np.isfinite(full[k]) and np.isfinite(full[k-1]):
                slope[k] = full[k] - full[k-1]
            if k >= 123 and np.isfinite(full[k]) and np.isfinite(full[k-3]):
                slope15[k] = (full[k] - full[k-3]) / 3
            if k >= 122 and np.all(np.isfinite(full[k-2:k+1])):
                curvature[k] = full[k] - 2*full[k-1] + full[k-2]
        targets = part.target_period.to_numpy(dtype=int)
        x.loc[part.index, 'h1_gradient_5m'] = slope[targets]
        x.loc[part.index, 'h1_gradient_15m'] = slope15[targets]
        x.loc[part.index, 'h1_curvature_5m'] = curvature[targets]
        for index, peak in enumerate(peaks):
            label = 'early' if index == 0 else 'late'
            # Gaussian localized to half-prominence interval: its width
            # adapts to the detected peak instead of fixed 30-minute sigma.
            sigma = max(2.0, peak['duration'] / 5 / 2.355)
            weight = np.exp(-0.5*((targets-peak['period'])/sigma)**2)
            # Zero outside the half-prominence interval, making the feature
            # specific to the detected peak range.
            weight *= (targets >= peak['start']) & (targets <= peak['end'])
            x.loc[part.index, f'peak_{label}_weight'] = weight
            x.loc[part.index, f'peak_{label}_gradient'] = weight*slope[targets]
            for field in ['height','prominence','duration','range_mean','temporal_cv']:
                x.loc[part.index, f'peak_{label}_{field}'] = peak[field]
            records.append(dict(sensor_id=sid, date=day, peak_order=index+1,
                                **peak))
    return x, pd.DataFrame(records, columns=['sensor_id', 'date', 'peak_order', 'period', 'start', 'end', 'prominence', 'height', 'duration', 'range_mean', 'temporal_cv', 'label'])


def add_features(df: pd.DataFrame) -> pd.DataFrame:
    """Derive interaction features; no use of actual/target observation."""
    x = df.copy()
    h1 = pd.to_numeric(x['historical_profile'], errors='coerce')
    recent_diff = pd.to_numeric(x['recent_vs_h1_difference'], errors='coerce')
    recent_ratio = pd.to_numeric(x['recent_vs_h1_ratio'], errors='coerce') - 1.0
    morning_diff = pd.to_numeric(x['morning_vs_h1_difference'], errors='coerce')
    morning_ratio = pd.to_numeric(x['morning_vs_h1_ratio'], errors='coerce') - 1.0
    # The previous data preparation script does not store the full 06:00-cutoff
    # H1 mean. Morning deviations cannot be reconstructed reliably from
    # observed_mean alone. Missing values are imputed, and the new morning
    # interactions are inactive until these columns are supplied upstream.
    horizon_hours = pd.to_numeric(x['horizon_minutes'], errors='coerce') / 60.0
    period = pd.to_numeric(x['target_period'], errors='coerce')
    x['target_lunch'] = ((period >= 132) & (period < 168)).astype(float)  # 11:00-14:00
    x['target_evening'] = ((period >= 204) & (period < 240)).astype(float)  # 17:00-20:00
    x['recent_diff_x_h1'] = recent_diff * h1
    x['recent_diff_x_horizon'] = recent_diff * horizon_hours
    x['recent_diff_x_target_sin'] = recent_diff * x['target_sin']
    x['recent_diff_x_target_cos'] = recent_diff * x['target_cos']
    x['recent_diff_x_lunch'] = recent_diff * x['target_lunch']
    x['recent_diff_x_evening'] = recent_diff * x['target_evening']
    x['recent_ratio_delta_x_h1'] = recent_ratio * h1
    x['morning_diff_x_h1'] = morning_diff * h1
    x['morning_diff_x_horizon'] = morning_diff * horizon_hours
    x['morning_diff_x_target_sin'] = morning_diff * x['target_sin']
    x['morning_diff_x_target_cos'] = morning_diff * x['target_cos']
    x['morning_diff_x_lunch'] = morning_diff * x['target_lunch']
    x['morning_diff_x_evening'] = morning_diff * x['target_evening']
    x['morning_ratio_delta_x_h1'] = morning_ratio * h1
    x['recent_diff_x_lunch_peak'] = recent_diff * x['peak_early_weight']
    x['recent_diff_x_dinner_peak'] = recent_diff * x['peak_late_weight']
    x['morning_diff_x_lunch_peak'] = morning_diff * x['peak_early_weight']
    x['morning_diff_x_dinner_peak'] = morning_diff * x['peak_late_weight']
    x['recent_ratio_x_lunch_peak'] = recent_ratio * x['peak_early_weight'] * x['peak_early_height']
    x['recent_ratio_x_dinner_peak'] = recent_ratio * x['peak_late_weight'] * x['peak_late_height']
    x['recent_diff_x_h1_gradient'] = recent_diff * x['h1_gradient_5m']
    x['morning_diff_x_h1_gradient'] = morning_diff * x['h1_gradient_5m']
    x['recent_ratio_x_h1_gradient'] = recent_ratio * x['h1_gradient_5m']
    for label in ['early', 'late']:
        x[f'recent_diff_x_peak_{label}_gradient'] = recent_diff * x[f'peak_{label}_gradient']
        x[f'morning_diff_x_peak_{label}_gradient'] = morning_diff * x[f'peak_{label}_gradient']
        x[f'recent_diff_x_peak_{label}_weight'] = recent_diff * x[f'peak_{label}_weight']
        x[f'morning_diff_x_peak_{label}_weight'] = morning_diff * x[f'peak_{label}_weight']
        x[f'recent_ratio_x_peak_{label}_height'] = (recent_ratio * x[f'peak_{label}_weight']
                                                    * x[f'peak_{label}_height'])
    return x


# Extra features used in the shape-aware residual and gradient regressions.
RESIDUAL_NUMERIC = RESIDUAL_NUMERIC + PEAK_NUMERIC


def make_model(alpha, numeric):
    pre = ColumnTransformer([
        ('num', Pipeline([
            ('impute', SimpleImputer(strategy='constant' if numeric == RESIDUAL_NUMERIC else 'median',
                                      fill_value=0, keep_empty_features=True)),
            ('scale', StandardScaler()),
        ]), numeric),
        ('cat', Pipeline([
            ('impute', SimpleImputer(strategy='most_frequent')),
            ('onehot', OneHotEncoder(handle_unknown='ignore')),
        ]), CATEGORICAL),
    ])
    return Pipeline([('preprocess', pre), ('regression', Ridge(alpha=alpha))])


def evaluate(y, prediction):
    return {
        'mae': float(mean_absolute_error(y, prediction)),
        'rmse': float(np.sqrt(mean_squared_error(y, prediction))),
        'bias': float(np.mean(prediction - y)),
    }


def forecast(model, frame, kind):
    x = add_features(frame) if kind == 'residual' else frame
    output = model.predict(x[RESIDUAL_NUMERIC + CATEGORICAL] if kind == 'residual'
                           else x[BASE_NUMERIC + CATEGORICAL])
    if kind == 'residual':
        output = frame['historical_profile'].to_numpy(dtype=float) + output
    return np.maximum(0.0, output)


def save_coefficients(model, target):
    names = model.named_steps['preprocess'].get_feature_names_out()
    coef = model.named_steps['regression'].coef_
    pd.DataFrame({'feature': names, 'coefficient': coef,
                  'absolute_coefficient': np.abs(coef)}).sort_values(
                      'absolute_coefficient', ascending=False).to_csv(target, index=False)


def permutation_importance(model, sample, seed, repeats=3):
    rng = np.random.default_rng(seed)
    y = sample['actual'].to_numpy(dtype=float)
    original = forecast(model, sample, 'residual')
    base_mae = mean_absolute_error(y, original)
    results = []
    for group, cols in PERMUTATION_GROUPS.items():
        changes = []
        for _ in range(repeats):
            altered = sample.copy()
            permutation = rng.permutation(len(altered))
            altered.loc[:, cols] = sample.iloc[permutation][cols].to_numpy()
            # This is a diagnostic of model dependence, not causal importance.
            # For historical_H1 the reference baseline itself changes; report
            # separately because its result is not comparable to other groups.
            if group == 'historical_H1':
                continue
            prediction = forecast(model, altered, 'residual')
            changes.append(mean_absolute_error(y, prediction) - base_mae)
        if changes:
            results.append({'group': group, 'mae_increase': float(np.mean(changes)),
                            'mae_increase_std': float(np.std(changes)),
                            'baseline_model_mae': float(base_mae)})
    return pd.DataFrame(results).sort_values('mae_increase', ascending=False)


def plot_cutoffs(frame, folder, sensor):
    summary = frame.groupby('cutoff', sort=True).agg(
        n_days=('date', 'nunique'),
        mae_H1=('err_H1', 'mean'),
        mae_original=('err_original', 'mean'),
        mae_residual=('err_residual', 'mean'),
        mae_gradient=('err_gradient', 'mean'),
    ).reset_index()
    summary['improvement_vs_H1_pct'] = 100 * (
        summary.mae_H1 - summary.mae_residual) / summary.mae_H1.replace(0, np.nan)
    summary['improvement_vs_original_pct'] = 100 * (
        summary.mae_original - summary.mae_residual) / summary.mae_original.replace(0, np.nan)
    summary.to_csv(folder / 'mae_by_cutoff.csv', index=False)
    fig, ax = plt.subplots(figsize=(11, 4.5))
    for col, label in [('mae_H1', 'Historical H1'),
                       ('mae_original', 'Original Ridge'),
                       ('mae_residual', 'Residual + interactions'),
                       ('mae_gradient', 'Peak + gradient hybrid')]:
        ax.plot(summary.cutoff, summary[col], label=label, linewidth=1.8)
    ax.set(title=f'{sensor}: MAE by forecast cutoff (test)', xlabel='Forecast cutoff',
           ylabel='MAE (Wi-Fi counts)')
    ax.tick_params(axis='x', rotation=70)
    ax.grid(alpha=.2)
    ax.legend()
    fig.tight_layout()
    fig.savefig(folder / 'mae_by_cutoff.png', dpi=170)
    plt.close(fig)


def plot_day(frame, folder, sensor):
    day = frame.date.max()
    subset = frame[frame.date == day]
    cutoffs = sorted(subset.cutoff.unique())
    chosen = [c for c in ['10:00', '11:00', '12:00'] if c in cutoffs]
    if not chosen:
        raise ValueError('No 10:00, 11:00, or 12:00 cutoff found in example day')
    fig, ax = plt.subplots(figsize=(13, 5.5))
    actual = subset.sort_values('target_period').drop_duplicates('target_period')
    ax.plot(actual.target_period, actual.actual, color='black', lw=2, label='Actual')
    ax.plot(actual.target_period, actual.historical_profile, color='red',
            ls='--', lw=1.7, label='Historical H1')
    for cutoff in chosen:
        chunk = subset[subset.cutoff == cutoff].sort_values('target_period')
        ax.plot(chunk.target_period, chunk.predicted_residual, lw=1.5,
                label=f'Residual model at {cutoff}', alpha=.55)
        ax.plot(chunk.target_period, chunk.predicted_peak_gradient, lw=1.7,
                label=f'Peak-gradient hybrid at {cutoff}')
    # Show only the forecastable portion of the day, starting at 10:00.
    ax.set_xticks(np.arange(120, 289, 12))
    ax.set_xticklabels([f'{h:02d}:00' for h in range(10, 25)], rotation=45, ha='right')
    ax.set_xlim(120, 288)
    ax.set(title=f'{sensor}: {day}, remaining-day forecasts', xlabel='Target time',
           ylabel='Wi-Fi counts')
    ax.grid(alpha=.2)
    ax.legend()
    fig.tight_layout()
    fig.savefig(folder / 'example_day.png', dpi=170)
    plt.close(fig)
    # Same target interval for all cutoffs: evening comparison.
    fixed = subset[(subset.target_period >= 204) & (subset.target_period < 228)]
    if not fixed.empty:
        fig, ax = plt.subplots(figsize=(12, 4.8))
        observed = fixed.drop_duplicates('target_period').sort_values('target_period')
        ax.plot(observed.target_period, observed.actual, color='black', lw=2, label='Actual')
        ax.plot(observed.target_period, observed.historical_profile, color='red',
                ls='--', label='H1')
        for cutoff in chosen:
            part = fixed[fixed.cutoff == cutoff].sort_values('target_period')
            if len(part) == len(observed):
                ax.plot(part.target_period, part.predicted_residual, alpha=.5,
                        label=f'Residual at {cutoff}')
                ax.plot(part.target_period, part.predicted_peak_gradient,
                        label=f'Peak-gradient at {cutoff}')
        ax.set_xticks(np.arange(204, 229, 6))
        ax.set_xticklabels(['17:00', '17:30', '18:00', '18:30', '19:00'])
        ax.set_xlim(204, 228)
        ax.set(title=f'{sensor}: {day}, fixed target window 17:00-19:00',
               xlabel='Target time', ylabel='Wi-Fi counts')
        ax.grid(alpha=.2)
        ax.legend()
        fig.tight_layout()
        fig.savefig(folder / 'fixed_evening_window.png', dpi=170)
        plt.close(fig)


def gradient_training_rows(frame):
    """Label: change in (actual-H1) between successive FUTURE targets.

    This uses future actuals only for supervised labels, never as predictors.
    At inference, previous actual future counts are not read.
    """
    x = frame.sort_values(['date', 'cutoff', 'target_period']).copy()
    grp = x.groupby(['date', 'cutoff'], sort=False)
    x['residual_target'] = x.actual - x.historical_profile
    x['residual_gradient_target'] = x.residual_target - grp.residual_target.shift(1)
    x['previous_target_period'] = grp.target_period.shift(1)
    x = x[x.target_period - x.previous_target_period == 1].copy()
    return x


def gradient_hybrid_forecast(direct_model, gradient_model, frame, strength, anchor):
    """Forecast residual increments, integrate recursively, and anchor to direct model.

    r[t] = (1-anchor)*r[t-1] + anchor*r_direct[t] + strength*delta_r[t].
    No future actual crowding is used. With strength=0, return direct model
    exactly (for fair validation selection).
    """
    direct = forecast(direct_model, frame, 'residual')
    if strength == 0:
        return direct
    features = add_features(frame)
    grad = gradient_model.predict(features[RESIDUAL_NUMERIC+CATEGORICAL])
    result = direct.copy()
    h1_array = frame.historical_profile.to_numpy(dtype=float)
    period_array = frame.target_period.to_numpy(dtype=int)
    # Positions, not index labels: works on split dataframes with arbitrary indices.
    positions = pd.DataFrame({'date': frame.date.to_numpy(),
        'cutoff': frame.cutoff.to_numpy(), 'target_period': frame.target_period.to_numpy(),
        'pos': np.arange(len(frame))})
    for _, group in positions.groupby(['date', 'cutoff'], sort=False):
        indices = group.sort_values('target_period').pos.to_numpy(dtype=int)
        prev = None
        last_period = None
        for idx in indices:
            direct_residual = direct[idx] - h1_array[idx]
            current_period = period_array[idx]
            if prev is None or (last_period is not None and current_period != last_period+1):
                value = direct_residual
            else:
                value = ((1-anchor)*prev + anchor*direct_residual +
                         strength*float(grad[idx]))
            result[idx] = max(0.0, h1_array[idx]+value)
            prev, last_period = value, current_period
    return result


def gradient_metrics(frame, predictions, prefix):
    """Evaluate the predicted five-minute change vs actual change, not just levels."""
    d = frame[['date','cutoff','target_period','actual','historical_profile']].copy()
    d['prediction'] = predictions
    d = d.sort_values(['date','cutoff','target_period'])
    g = d.groupby(['date','cutoff'],sort=False)
    previous = g.target_period.shift(1)
    valid = (d.target_period - previous == 1)
    actual_change = d.actual - g.actual.shift(1)
    predicted_change = d.prediction - g.prediction.shift(1)
    historic_change = d.historical_profile - g.historical_profile.shift(1)
    return {'model': prefix, 'n': int(valid.sum()),
            'gradient_mae': float(np.mean(np.abs((predicted_change-actual_change)[valid]))),
            'gradient_H1_mae': float(np.mean(np.abs((historic_change-actual_change)[valid])))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=Path('data/experiments/daily_mlr/daily_forecast_examples.csv'))
    parser.add_argument('--output-dir', type=Path, default=Path('outputs/daily_mlr_residual'))
    parser.add_argument('--train-fraction', type=float, default=.7)
    parser.add_argument('--val-fraction', type=float, default=.15)
    parser.add_argument('--alpha', type=float, default=100.)
    parser.add_argument('--importance-sample', type=int, default=15000)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--peak-smooth', type=int, default=7)
    parser.add_argument('--peak-min-separation', type=int, default=180)
    parser.add_argument('--peak-min-prominence', type=float, default=.05)
    parser.add_argument('--gradient-anchor', type=float, default=.25, help='Pull gradient trajectory toward direct residual forecast each step')
    args = parser.parse_args()
    if not (0 < args.train_fraction < 1 and 0 <= args.val_fraction < 1 and
            args.train_fraction + args.val_fraction < 1):
        parser.error('Invalid split fractions')
    if not (0 < args.gradient_anchor <= 1):
        parser.error('gradient-anchor must be in (0,1]')
    if args.peak_smooth < 1 or args.peak_min_separation < 5 or not (0 <= args.peak_min_prominence < 1):
        parser.error('Invalid peak detection parameters')
    if args.alpha < 0 or args.importance_sample < 1:
        parser.error('alpha must be >= 0 and importance-sample >= 1')
    df = pd.read_csv(args.input, dtype={c: str for c in CATEGORICAL}, keep_default_na=False)
    required = set(BASE_NUMERIC + CATEGORICAL + [
        'sensor_id', 'date', 'cutoff', 'target_time', 'target_period', 'actual'])
    missing = required - set(df.columns)
    if missing:
        parser.error(f'Missing required columns: {sorted(missing)}')
    for col in BASE_NUMERIC + ['actual', 'target_period']:
        df[col] = pd.to_numeric(df[col], errors='coerce')
    for col in CATEGORICAL:
        df[col] = df[col].replace('', 'unspecified')
    df['date'] = pd.to_datetime(df.date, errors='coerce').dt.strftime('%Y-%m-%d')
    df = df.dropna(subset=['date', 'actual', 'historical_profile', 'target_period']).copy()
    df, detected_peaks = add_historical_peak_features(
        df, args.peak_smooth, args.peak_min_separation, args.peak_min_prominence)
    # No fallback estimation of morning H1 is attempted: it requires the actual
    # historical 06:00-cutoff profile and must be calculated during preparation.
    for col in ['morning_vs_h1_difference', 'morning_vs_h1_ratio']:
        if col not in df:
            df[col] = np.nan
        df[col] = pd.to_numeric(df[col], errors='coerce')
    if df['morning_vs_h1_difference'].notna().sum() == 0:
        print('NOTE: Morning-vs-H1 full-window columns absent; morning interactions are inactive. '
              'Recent-30m interactions are active. See preparation note below.')
    args.output_dir.mkdir(parents=True, exist_ok=True)
    summary = []
    for sid in SENSORS:
        data = df[df.sensor_id == sid].copy()
        dates = sorted(data.date.unique())
        if len(dates) < 12:
            raise ValueError(f'{sid}: only {len(dates)} usable dates; need at least 12')
        i = max(1, int(len(dates) * args.train_fraction))
        j = max(i+1, int(len(dates) * (args.train_fraction + args.val_fraction)))
        j = min(j, len(dates)-1)
        train = data[data.date.isin(dates[:i])].copy()
        val = data[data.date.isin(dates[i:j])].copy()
        test = data[data.date.isin(dates[j:])].copy()
        folder = args.output_dir / sid.split('-')[-1].lower()
        folder.mkdir(parents=True, exist_ok=True)
        original = make_model(args.alpha, BASE_NUMERIC)
        residual = make_model(args.alpha, RESIDUAL_NUMERIC)
        original.fit(train[BASE_NUMERIC + CATEGORICAL], train.actual)
        x_train = add_features(train)
        residual.fit(x_train[RESIDUAL_NUMERIC + CATEGORICAL],
                     train.actual - train.historical_profile)
        gradient = make_model(args.alpha, RESIDUAL_NUMERIC)
        gradient_train = gradient_training_rows(train)
        gradient.fit(add_features(gradient_train)[RESIDUAL_NUMERIC+CATEGORICAL],
                     gradient_train.residual_gradient_target)
        # Validation-only selection: the test set is never used to choose strength.
        candidates = [0.0, .25, .5, 1.0, 1.5]
        validation_scores = []
        for strength in candidates:
            pp = gradient_hybrid_forecast(residual, gradient, val,
                                          strength, args.gradient_anchor)
            validation_scores.append({'strength': strength,
                'validation_mae': mean_absolute_error(val.actual, pp)})
        pd.DataFrame(validation_scores).to_csv(folder/'gradient_validation_selection.csv',index=False)
        best_strength = min(validation_scores, key=lambda v:v['validation_mae'])['strength']
        print(f'{sid}: gradient strength selected on validation = {best_strength}')
        print(f'{sid}: train={len(dates[:i])}, validation={len(dates[i:j])}, test={len(dates[j:])} days')
        for name, part in [('train', train), ('validation', val), ('test', test)]:
            y = part.actual.to_numpy(dtype=float)
            predictions = {
                'H1': part.historical_profile.to_numpy(dtype=float),
                'original_ridge': forecast(original, part, 'original'),
                'residual_interactions': forecast(residual, part, 'residual'),
                'peak_gradient_hybrid': gradient_hybrid_forecast(
                    residual, gradient, part, best_strength, args.gradient_anchor),
            }
            for model_name, prediction in predictions.items():
                summary.append({'sensor': sid, 'split': name, 'model': model_name,
                                'days': part.date.nunique(), 'rows': len(part),
                                **evaluate(y, prediction)})
            if name == 'test':
                test['predicted_original'] = predictions['original_ridge']
                test['predicted_residual'] = predictions['residual_interactions']
                test['predicted_H1'] = predictions['H1']
                test['predicted_peak_gradient'] = predictions['peak_gradient_hybrid']
        for model_name, pred_col in [('H1', 'predicted_H1'),
                                     ('original', 'predicted_original'),
                                     ('residual', 'predicted_residual'),
                                     ('gradient', 'predicted_peak_gradient')]:
            test[f'err_{model_name}'] = np.abs(test.actual - test[pred_col])
        test.to_csv(folder / 'test_predictions.csv', index=False)
        detected_peaks[detected_peaks.sensor_id == sid].to_csv(
            folder / 'detected_historical_peaks.csv', index=False)
        pd.DataFrame([gradient_metrics(test, test.predicted_H1.to_numpy(), 'H1'),
            gradient_metrics(test, test.predicted_residual.to_numpy(), 'residual'),
            gradient_metrics(test, test.predicted_peak_gradient.to_numpy(), 'peak_gradient_hybrid')
        ]).to_csv(folder/'five_minute_gradient_metrics.csv',index=False)
        plot_cutoffs(test, folder, sid)
        test['horizon_bin'] = pd.cut(test.horizon_minutes,
            bins=[-1,30,60,120,240,480,1080],
            labels=['0-30m','30-60m','1-2h','2-4h','4-8h','8h+'])
        test.groupby('horizon_bin', observed=True).agg(
            mae_H1=('err_H1','mean'), mae_original=('err_original','mean'),
            mae_residual=('err_residual','mean'),
            mae_gradient=('err_gradient','mean'), n=('actual','size')
        ).to_csv(folder / 'mae_by_horizon.csv')
        test.groupby(['cutoff', 'target_time']).agg(
            mae_H1=('err_H1','mean'), mae_original=('err_original','mean'),
            mae_residual=('err_residual','mean'),
            mae_gradient=('err_gradient','mean'), n_days=('date','nunique')
        ).reset_index().to_csv(folder / 'mae_by_target_interval.csv', index=False)
        test.groupby(['day_type', 'cutoff']).agg(
            mae_H1=('err_H1','mean'), mae_original=('err_original','mean'),
            mae_residual=('err_residual','mean'),
            mae_gradient=('err_gradient','mean'), n_days=('date','nunique')
        ).reset_index().to_csv(folder / 'mae_by_day_type_and_cutoff.csv', index=False)
        test.groupby(['date', 'cutoff']).agg(
            mae_H1=('err_H1','mean'), mae_original=('err_original','mean'),
            mae_residual=('err_residual','mean'),
            mae_gradient=('err_gradient','mean'), n=('actual','size')
        ).reset_index().to_csv(folder / 'mae_by_date_and_cutoff.csv', index=False)
        joblib.dump({'original_model': original, 'residual_model': residual,
                     'base_features': BASE_NUMERIC + CATEGORICAL,
                     'residual_features': RESIDUAL_NUMERIC + CATEGORICAL,
                     'gradient_model': gradient, 'gradient_strength': best_strength,
                     'gradient_anchor': args.gradient_anchor,
                     'sensor_id': sid, 'alpha': args.alpha,
                     'residual_definition': 'actual - historical_profile'},
                    folder / 'models.joblib')
        save_coefficients(original, folder / 'coefficients_original.csv')
        save_coefficients(residual, folder / 'coefficients_residual.csv')
        save_coefficients(gradient, folder / 'coefficients_gradient.csv')
        sample = test.sample(n=min(len(test), args.importance_sample),
                             random_state=args.seed)
        permutation_importance(residual, sample, args.seed).to_csv(
            folder / 'feature_group_importance.csv', index=False)
        plot_day(test, folder, sid)
        (folder / 'split_dates.json').write_text(json.dumps({
            'train': dates[:i], 'validation': dates[i:j], 'test': dates[j:]}, indent=2))
    report = pd.DataFrame(summary)
    report.to_csv(args.output_dir / 'summary.csv', index=False)
    print(report.to_string(index=False, float_format=lambda x: f'{x:.3f}'))
    print('Caution: historical H1 must be strictly prior-date; future weather uses recorded values.')
    print('For model selection, choose alpha using validation MAE, not test MAE.')
    print('Peaks: prominence-ranked on historical H1 only, with half-prominence widths.')
    print('Gradient hybrid: residual 5-minute changes, recursive with validation-selected strength.')
    print('NOTE: Peak temporal_cv is variability across H1 slots, not cross-day SD/CV.')
    print('NOTE: Peaks before 10:00 are not recoverable from remaining-day CSV.')


if __name__ == '__main__':
    main()
