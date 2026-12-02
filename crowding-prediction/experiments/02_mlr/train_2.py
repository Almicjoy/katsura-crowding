#!/usr/bin/env python3
"""Experiment 2B: separate residual Ridge models with time-dependent interactions.

Uses Experiment 2's daily_forecast_examples.csv unchanged. Fits both the original
raw-count Ridge and an interaction residual Ridge on identical chronological splits.
H1 is assumed leakage-safe and computed only from dates before each target day.

Example:
 python experiments/02_mlr/train_2.py \
   --input data/experiments/daily_mlr/daily_forecast_examples.csv \
   --output-dir outputs/daily_mlr_residual --alpha 100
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
]
EXTRA = ['morning_vs_h1_difference', 'morning_vs_h1_ratio',
         'target_lunch', 'target_evening']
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
    return x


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
    ).reset_index()
    summary['improvement_vs_H1_pct'] = 100 * (
        summary.mae_H1 - summary.mae_residual) / summary.mae_H1.replace(0, np.nan)
    summary['improvement_vs_original_pct'] = 100 * (
        summary.mae_original - summary.mae_residual) / summary.mae_original.replace(0, np.nan)
    summary.to_csv(folder / 'mae_by_cutoff.csv', index=False)
    fig, ax = plt.subplots(figsize=(11, 4.5))
    for col, label in [('mae_H1', 'Historical H1'),
                       ('mae_original', 'Original Ridge'),
                       ('mae_residual', 'Residual + interactions')]:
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
    chosen = [cutoffs[k] for k in sorted({0, len(cutoffs)//2, len(cutoffs)-1})]
    fig, ax = plt.subplots(figsize=(13, 5.5))
    actual = subset.sort_values('target_period').drop_duplicates('target_period')
    ax.plot(actual.target_period, actual.actual, color='black', lw=2, label='Actual')
    ax.plot(actual.target_period, actual.historical_profile, color='red',
            ls='--', lw=1.7, label='Historical H1')
    for cutoff in chosen:
        chunk = subset[subset.cutoff == cutoff].sort_values('target_period')
        ax.plot(chunk.target_period, chunk.predicted_residual, lw=1.5,
                label=f'Residual model at {cutoff}')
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
                ax.plot(part.target_period, part.predicted_residual,
                        label=f'Residual at {cutoff}')
        ax.set_xticks(np.arange(204, 229, 6))
        ax.set_xticklabels(['17:00', '17:30', '18:00', '18:30', '19:00'])
        ax.set_xlim(204, 228)
        ax.set(title=f'{sensor}: {day}, fixed target window 17:00-19:00',
               xlabel='Five-minute period', ylabel='Wi-Fi counts')
        ax.grid(alpha=.2)
        ax.legend()
        fig.tight_layout()
        fig.savefig(folder / 'fixed_evening_window.png', dpi=170)
        plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=Path('data/experiments/daily_mlr/daily_forecast_examples.csv'))
    parser.add_argument('--output-dir', type=Path, default=Path('outputs/daily_mlr_residual'))
    parser.add_argument('--train-fraction', type=float, default=.7)
    parser.add_argument('--val-fraction', type=float, default=.15)
    parser.add_argument('--alpha', type=float, default=100.)
    parser.add_argument('--importance-sample', type=int, default=15000)
    parser.add_argument('--seed', type=int, default=42)
    args = parser.parse_args()
    if not (0 < args.train_fraction < 1 and 0 <= args.val_fraction < 1 and
            args.train_fraction + args.val_fraction < 1):
        parser.error('Invalid split fractions')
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
        print(f'{sid}: train={len(dates[:i])}, validation={len(dates[i:j])}, test={len(dates[j:])} days')
        for name, part in [('train', train), ('validation', val), ('test', test)]:
            y = part.actual.to_numpy(dtype=float)
            predictions = {
                'H1': part.historical_profile.to_numpy(dtype=float),
                'original_ridge': forecast(original, part, 'original'),
                'residual_interactions': forecast(residual, part, 'residual'),
            }
            for model_name, prediction in predictions.items():
                summary.append({'sensor': sid, 'split': name, 'model': model_name,
                                'days': part.date.nunique(), 'rows': len(part),
                                **evaluate(y, prediction)})
            if name == 'test':
                test['predicted_original'] = predictions['original_ridge']
                test['predicted_residual'] = predictions['residual_interactions']
                test['predicted_H1'] = predictions['H1']
        for model_name, pred_col in [('H1', 'predicted_H1'),
                                     ('original', 'predicted_original'),
                                     ('residual', 'predicted_residual')]:
            test[f'err_{model_name}'] = np.abs(test.actual - test[pred_col])
        test.to_csv(folder / 'test_predictions.csv', index=False)
        plot_cutoffs(test, folder, sid)
        test['horizon_bin'] = pd.cut(test.horizon_minutes,
            bins=[-1,30,60,120,240,480,1080],
            labels=['0-30m','30-60m','1-2h','2-4h','4-8h','8h+'])
        test.groupby('horizon_bin', observed=True).agg(
            mae_H1=('err_H1','mean'), mae_original=('err_original','mean'),
            mae_residual=('err_residual','mean'), n=('actual','size')
        ).to_csv(folder / 'mae_by_horizon.csv')
        test.groupby(['cutoff', 'target_time']).agg(
            mae_H1=('err_H1','mean'), mae_original=('err_original','mean'),
            mae_residual=('err_residual','mean'), n_days=('date','nunique')
        ).reset_index().to_csv(folder / 'mae_by_target_interval.csv', index=False)
        test.groupby(['day_type', 'cutoff']).agg(
            mae_H1=('err_H1','mean'), mae_original=('err_original','mean'),
            mae_residual=('err_residual','mean'), n_days=('date','nunique')
        ).reset_index().to_csv(folder / 'mae_by_day_type_and_cutoff.csv', index=False)
        test.groupby(['date', 'cutoff']).agg(
            mae_H1=('err_H1','mean'), mae_original=('err_original','mean'),
            mae_residual=('err_residual','mean'), n=('actual','size')
        ).reset_index().to_csv(folder / 'mae_by_date_and_cutoff.csv', index=False)
        joblib.dump({'original_model': original, 'residual_model': residual,
                     'base_features': BASE_NUMERIC + CATEGORICAL,
                     'residual_features': RESIDUAL_NUMERIC + CATEGORICAL,
                     'sensor_id': sid, 'alpha': args.alpha,
                     'residual_definition': 'actual - historical_profile'},
                    folder / 'models.joblib')
        save_coefficients(original, folder / 'coefficients_original.csv')
        save_coefficients(residual, folder / 'coefficients_residual.csv')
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


if __name__ == '__main__':
    main()
