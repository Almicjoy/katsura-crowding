#!/usr/bin/env python3
"""Experiment 3: compare historical H1, LightGBM without H1, and LightGBM with H1.

Chronological split by unique date PER SENSOR. Same dates and examples for all
three approaches. LightGBM models predict changes from the last observed count at the forecast cutoff.
Historical H1 remains an unchanged baseline. No data regeneration is required.

python experiments/03_lightgbm/train_weighted.py \
  --input data/experiments/lightgbm/lightgbm_forecast_examples.csv \
  --output-dir outputs/lightgbm --seed 42

python experiments/03_lightgbm/train_weighted.py \
  --input data/experiments/lightgbm/lightgbm_forecast_examples.csv \
  --output-dir outputs/lightgbm --seed 42 --crowding-weights

pip install lightgbm pandas numpy scikit-learn matplotlib joblib
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import joblib
import lightgbm as lgb
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error, mean_squared_error

SENSORS = ('AMPM18-KJ011', 'AMPM18-KJ016')
CAT = ['weekday', 'lecture_day', 'day_type']
# IMPORTANT: no-H1 model must not see any feature derived from H1.
H1_DERIVED = ['historical_profile', 'recent_vs_h1_ratio',
              'recent_vs_h1_difference', 'morning_vs_h1_ratio',
              'morning_vs_h1_difference']
META = ['sensor_id', 'date', 'cutoff', 'target_time', 'actual']
# Derived training target, NEVER supplied as an input feature.
TARGET_DELTA = 'target_change_from_last'
EXCLUDED = set(META + H1_DERIVED + [TARGET_DELTA])


def scores(y, pred):
    y = np.asarray(y, dtype=float)
    pred = np.asarray(pred, dtype=float)
    return {'mae': float(mean_absolute_error(y, pred)),
            'rmse': float(np.sqrt(mean_squared_error(y, pred))),
            'bias': float(np.mean(pred - y))}


def crowding_weights(frame):
    """Piecewise training weights based ONLY on the actual training target."""
    y = frame['actual'].to_numpy(dtype=float)
    w = np.select([y < 100, y < 200, y < 300], [1., 2., 3.], default=5.)
    # Preserve average weight=1 to keep loss/regularization scales comparable.
    return w / w.mean()


def weights_for(frame, strategy):
    if strategy == 'none':
        return None
    if strategy == 'target':
        count = frame.groupby(['date', 'target_time'], sort=False)['actual'].transform('size')
    elif strategy == 'origin':
        count = frame.groupby(['date', 'cutoff'], sort=False)['actual'].transform('size')
    else:
        raise ValueError(strategy)
    w = (1.0 / count.to_numpy(dtype=float))
    return w / w.mean()  # keep effective regularization comparable


def get_model(args):
    return lgb.LGBMRegressor(
        objective='regression', n_estimators=args.trees,
        learning_rate=args.learning_rate, num_leaves=args.num_leaves,
        max_depth=args.max_depth, min_child_samples=args.min_child_samples,
        colsample_bytree=args.feature_fraction,
        subsample=args.bagging_fraction,
        subsample_freq=1 if args.bagging_fraction < 1 else 0,
        reg_lambda=args.reg_lambda, random_state=args.seed,
        n_jobs=args.jobs, verbosity=-1)


def add_eval_columns(frame, pred_no, pred_h1):
    frame = frame.copy()
    frame['predicted_no_h1'] = np.maximum(0, frame['last_count'].to_numpy() + pred_no)
    frame['predicted_with_h1'] = np.maximum(0, frame['last_count'].to_numpy() + pred_h1)
    frame['predicted_h1'] = frame['historical_profile'].clip(lower=0)
    for name in ['h1', 'no_h1', 'with_h1']:
        frame[f'ae_{name}'] = (frame['actual'] - frame[f'predicted_{name}']).abs()
    return frame


def gradient_metrics(frame):
    """Compare consecutive five-minute predictions for EACH forecast origin."""
    rows = []
    for (date, cutoff), g in frame.groupby(['date', 'cutoff'], sort=False):
        g = g.sort_values('target_period')
        p = g.target_period.to_numpy()
        valid = np.diff(p) == 1
        if not valid.any():
            continue
        actual_grad = np.diff(g.actual.to_numpy())[valid]
        for name in ['h1', 'no_h1', 'with_h1']:
            predicted_grad = np.diff(g[f'predicted_{name}'].to_numpy())[valid]
            rows.append({'date': date, 'cutoff': cutoff, 'model': name,
                         'n': len(actual_grad),
                         'gradient_mae': float(np.mean(np.abs(predicted_grad - actual_grad))),
                         'gradient_bias': float(np.mean(predicted_grad - actual_grad))})
    return pd.DataFrame(rows)


def plot_day(frame, folder, sid):
    date = str(frame.date.max())
    d = frame[frame.date == date]
    if d.empty:
        return
    actual = d.sort_values('target_period').drop_duplicates('target_period')
    fig, ax = plt.subplots(figsize=(14, 5.5))
    ax.plot(actual.target_period, actual.actual, 'k-', lw=2, label='Actual')
    ax.plot(actual.target_period, actual.predicted_h1, 'r--', lw=1.8, label='Historical H1')
    colors = ['#1f77b4', '#ff7f0e', '#2ca02c']
    for cutoff, color in zip(['10:00', '11:00', '12:00'], colors):
        sub = d[d.cutoff == cutoff].sort_values('target_period')
        if sub.empty:
            continue
        ax.plot(sub.target_period, sub.predicted_no_h1, color=color,
                linestyle='-', alpha=.85, label=f'LightGBM no H1 at {cutoff}')
        ax.plot(sub.target_period, sub.predicted_with_h1, color=color,
                linestyle=':', alpha=.9, lw=2, label=f'LightGBM + H1 at {cutoff}')
    ax.set_xlim(120, 288)
    ticks = np.arange(120, 289, 12)
    ax.set_xticks(ticks)
    ax.set_xticklabels([f'{int(x//12):02d}:00' for x in ticks], rotation=55)
    ax.set(xlabel='Target time', ylabel='Wi-Fi count',
           title=f'{sid}: {date}, forecasts at 10:00, 11:00, 12:00')
    ax.grid(alpha=.2)
    ax.legend(fontsize=8, ncol=2)
    fig.tight_layout()
    fig.savefig(folder/'example_day.png', dpi=170)
    plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--input', type=Path, default=Path('data/experiments/lightgbm/lightgbm_forecast_examples.csv'))
    p.add_argument('--output-dir', type=Path, default=Path('outputs/lightgbm'))
    p.add_argument('--train-fraction', type=float, default=.7)
    p.add_argument('--val-fraction', type=float, default=.15)
    p.add_argument('--trees', type=int, default=1200)
    p.add_argument('--early-stopping', type=int, default=60)
    p.add_argument('--learning-rate', type=float, default=.04)
    p.add_argument('--num-leaves', type=int, default=31)
    p.add_argument('--max-depth', type=int, default=-1)
    p.add_argument('--min-child-samples', type=int, default=100)
    p.add_argument('--feature-fraction', type=float, default=.9)
    p.add_argument('--bagging-fraction', type=float, default=.9)
    p.add_argument('--reg-lambda', type=float, default=5.0)
    p.add_argument('--weighting', choices=['none', 'target', 'origin'], default='none')
    p.add_argument('--crowding-weights', action='store_true',
                   help='Upweight training examples by ACTUAL count: <100:1, 100-199:2, 200-299:3, >=300:5')
    p.add_argument('--jobs', type=int, default=4)
    p.add_argument('--seed', type=int, default=42)
    args = p.parse_args()
    if not (0 < args.train_fraction < 1 and 0 < args.val_fraction < 1 and args.train_fraction + args.val_fraction < 1):
        p.error('Invalid train/validation fractions')
    if args.early_stopping < 1:
        p.error('--early-stopping must be >= 1')

    # Lower memory than reading all columns as object strings.
    df = pd.read_csv(args.input, low_memory=False)
    required = set(META + ['historical_profile', 'target_period', 'horizon_minutes', 'last_count'] + CAT + ['lag_1', 'gradient_lag_1'])
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f'Missing columns {sorted(missing)}. Regenerate with prepare_lightgbm.py.')
    df = df[df.sensor_id.isin(SENSORS)].copy()
    for c in CAT:
        df[c] = df[c].fillna('unknown').astype(str).astype('category')
    numeric = [c for c in df.columns if c not in META and c not in CAT]
    for c in numeric:
        df[c] = pd.to_numeric(df[c], errors='coerce').astype('float32')
    df = df.dropna(subset=['actual', 'historical_profile', 'last_count'])
    # Each forecast origin has a fixed anchor: its last OBSERVED count (before cutoff).
    # Train a direct multi-horizon change model, not recursive five-minute steps.
    df[TARGET_DELTA] = df['actual'] - df['last_count']
    if df.empty:
        raise ValueError('No usable examples')
    base_features = [c for c in df.columns if c not in EXCLUDED and c not in CAT]
    no_h1_features = base_features + CAT
    with_h1_features = base_features + H1_DERIVED + CAT
    missing_h1 = set(with_h1_features) - set(df.columns)
    if missing_h1:
        raise ValueError(f'Missing H1-dependent features: {sorted(missing_h1)}')
    print(f'No-H1 model: {len(no_h1_features)} features. With-H1 model: {len(with_h1_features)} features.')
    print('No-H1 features exclude ALL H1-derived variables, including observed-vs-H1 ratios.')
    args.output_dir.mkdir(parents=True, exist_ok=True)
    summary = []
    for sid in SENSORS:
        d = df[df.sensor_id == sid].copy()
        dates = sorted(d.date.unique())
        if len(dates) < 12:
            raise ValueError(f'{sid}: {len(dates)} days; need at least 12')
        i = max(1, int(len(dates) * args.train_fraction))
        j = max(i + 1, int(len(dates) * (args.train_fraction + args.val_fraction)))
        j = min(j, len(dates) - 1)
        train = d[d.date.isin(dates[:i])]
        val = d[d.date.isin(dates[i:j])]
        test = d[d.date.isin(dates[j:])]
        folder = args.output_dir / sid.split('-')[-1].lower()
        folder.mkdir(parents=True, exist_ok=True)
        print(f'{sid}: train={train.date.nunique()} days, validation={val.date.nunique()}, test={test.date.nunique()}')
        if args.crowding_weights:
            bins = pd.cut(train.actual, [-np.inf, 100, 200, 300, np.inf],
                          right=False, labels=['<100', '100-199', '200-299', '>=300'])
            counts = bins.value_counts(sort=False).rename_axis('actual_range').reset_index(name='training_rows')
            counts['raw_weight'] = [1, 2, 3, 5]
            counts.to_csv(folder / 'training_weight_distribution.csv', index=False)
            print(counts.to_string(index=False))
        models = {}
        for name, features in [('no_h1', no_h1_features), ('with_h1', with_h1_features)]:
            model = get_model(args)
            fit_kw = dict(
                X=train[features], y=train[TARGET_DELTA],
                eval_set=[(val[features], val[TARGET_DELTA])],
                eval_metric='l1',
                categorical_feature=CAT,
                callbacks=[lgb.early_stopping(args.early_stopping, first_metric_only=True, verbose=False)])
            # Ensure early stopping uses MAE, not default L2 metric.
            model.set_params(metric='l1')
            w_train = weights_for(train, args.weighting)
            if args.crowding_weights:
                cw = crowding_weights(train)
                w_train = cw if w_train is None else w_train * cw
                w_train = w_train / w_train.mean()
            if w_train is not None:
                fit_kw['sample_weight'] = w_train
            # Validation remains UNWEIGHTED: early stopping selects the model
            # with best ordinary validation MAE, not the weighted training loss.
            # Actual test counts are never used to construct training weights.
            model.fit(**fit_kw)
            models[name] = model
            joblib.dump({'model': model, 'features': features, 'sensor_id': sid,
                         'weighting': args.weighting,
                         'crowding_weights': args.crowding_weights,
                         'crowding_weight_bins': {'<100': 1, '100-199': 2, '200-299': 3, '>=300': 5},
                         'target': 'change_from_last_observed',
                         'prediction_rule': 'clip(last_count + model.predict(features), lower=0)'},
                        folder / f'model_{name}.joblib')
            fi = pd.DataFrame({'feature': features,
                               'gain': model.booster_.feature_importance(importance_type='gain'),
                               'splits': model.booster_.feature_importance(importance_type='split')})
            fi.sort_values('gain', ascending=False).to_csv(folder / f'feature_importance_{name}.csv', index=False)
            print(f'  {name}: best iteration={model.best_iteration_}')
        for split_name, part in [('train', train), ('validation', val), ('test', test)]:
            anchor = part.last_count.to_numpy(dtype=float)
            preds = {'h1': part.historical_profile.to_numpy(),
                     'no_h1': anchor + models['no_h1'].predict(part[no_h1_features]),
                     'with_h1': anchor + models['with_h1'].predict(part[with_h1_features])}
            for name, pred in preds.items():
                summary.append({'sensor': sid, 'split': split_name, 'model': name,
                                'days': part.date.nunique(), 'rows': len(part),
                                **scores(part.actual, np.maximum(0, pred))})
        result = add_eval_columns(test, models['no_h1'].predict(test[no_h1_features]),
                                  models['with_h1'].predict(test[with_h1_features]))
        # Do not save every feature column in test output: keeps outputs manageable.
        cols = ['sensor_id', 'date', 'cutoff', 'target_time', 'target_period',
                'last_count',
                'horizon_minutes', 'day_type', 'actual', 'historical_profile',
                'predicted_h1', 'predicted_no_h1', 'predicted_with_h1',
                'ae_h1', 'ae_no_h1', 'ae_with_h1']
        result[cols].to_csv(folder/'test_predictions.csv', index=False)
        by_cutoff = result.groupby('cutoff').agg(n_days=('date', 'nunique'),
            mae_h1=('ae_h1', 'mean'), mae_no_h1=('ae_no_h1', 'mean'),
            mae_with_h1=('ae_with_h1', 'mean')).reset_index()
        by_cutoff.to_csv(folder/'mae_by_cutoff.csv', index=False)
        result['horizon_bin'] = pd.cut(result.horizon_minutes,
            [-1, 30, 60, 120, 240, 480, 1080],
            labels=['0-30m', '30-60m', '1-2h', '2-4h', '4-8h', '8h+'])
        result.groupby('horizon_bin', observed=True).agg(n=('actual', 'size'),
            mae_h1=('ae_h1', 'mean'), mae_no_h1=('ae_no_h1', 'mean'),
            mae_with_h1=('ae_with_h1', 'mean')).to_csv(folder/'mae_by_horizon.csv')
        result.groupby(['date', 'cutoff']).agg(n=('actual', 'size'),
            mae_h1=('ae_h1', 'mean'), mae_no_h1=('ae_no_h1', 'mean'),
            mae_with_h1=('ae_with_h1', 'mean')).reset_index().to_csv(folder/'mae_by_date_and_cutoff.csv', index=False)
        result.groupby(['cutoff', 'target_time']).agg(n=('actual', 'size'),
            mae_h1=('ae_h1', 'mean'), mae_no_h1=('ae_no_h1', 'mean'),
            mae_with_h1=('ae_with_h1', 'mean')).reset_index().to_csv(folder/'mae_by_target_interval.csv', index=False)
        gm = gradient_metrics(result)
        gm.to_csv(folder/'gradient_by_date_cutoff.csv', index=False)
        gm.groupby('model').apply(lambda g: pd.Series({
            'gradient_mae': np.average(g.gradient_mae, weights=g.n),
            'n_pairs': int(g.n.sum())}), include_groups=False).to_csv(folder/'gradient_summary.csv')
        # Compare only peak windows; these are evaluation categories, NOT detection from target-day truth.
        hour = result.target_period / 12
        result['time_window'] = np.select([(hour >= 11) & (hour < 14),
                                           (hour >= 17) & (hour < 20)],
                                          ['lunch', 'dinner'], default='other')
        result.groupby('time_window').agg(n=('actual', 'size'),
            mae_h1=('ae_h1', 'mean'), mae_no_h1=('ae_no_h1', 'mean'),
            mae_with_h1=('ae_with_h1', 'mean')).to_csv(folder/'mae_by_meal_window.csv')
        plot_day(result, folder, sid)
        fig, ax = plt.subplots(figsize=(9, 4))
        for name, label in [('h1', 'Historical H1'), ('no_h1', 'LightGBM no H1'),
                            ('with_h1', 'LightGBM + H1')]:
            ax.plot(by_cutoff.cutoff, by_cutoff[f'mae_{name}'], label=label)
        ax.set(xlabel='Forecast cutoff', ylabel='Test MAE (Wi-Fi counts)',
               title=f'{sid}: test MAE by cutoff')
        ax.tick_params(axis='x', rotation=65)
        ax.legend()
        fig.tight_layout()
        fig.savefig(folder/'mae_by_cutoff.png', dpi=160)
        plt.close(fig)
        (folder/'split_dates.json').write_text(json.dumps({
            'train': list(map(str, dates[:i])), 'validation': list(map(str, dates[i:j])),
            'test': list(map(str, dates[j:]))}, indent=2))
    summary_df = pd.DataFrame(summary)
    summary_df.to_csv(args.output_dir/'summary.csv', index=False)
    print(summary_df.round(3).to_string(index=False))
    print('NOTE: crowding weighting applied to TRAINING ONLY; validation/test metrics are unweighted.')
    print('NOTE: LightGBM predictions are last_count + predicted change; H1 remains raw baseline.')
    print('NOTE: target-hour weather in prepared CSV is observed historical weather, not archived forecasts.')
    print('NOTE: H1 is a strictly-prior-day rolling baseline; test-period H1 can use earlier test days.')
    print('NOTE: predictions at multiple cutoffs share targets; evaluate at the day level too.')


if __name__ == '__main__':
    main()
