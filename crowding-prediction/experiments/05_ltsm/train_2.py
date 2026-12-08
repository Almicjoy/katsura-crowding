#!/usr/bin/env python3
"""Test 4: paper-style direct multi-step cafeteria LSTM (12 -> 4).

python experiments/05_ltsm/train_2.py \
  --prepared-csv data/experiments/ltsm/prepared_5min.csv \
  --profile-cache-dir data/cache/historical_profiles \
  --lookback 12 \
  --horizon 4 \
  --output-dir outputs/ltsm/v2

Run from project root. Requires tensorflow, pandas, numpy, sklearn, matplotlib, joblib.
Uses src.historical_profile_utils for parsing Wi-Fi JSON, eligibility and calendar.
No other-sensor observations enter the training dataset or features.
LSTM-3 excludes historical-profile features entirely.
"""
from __future__ import annotations

import argparse
import json
import joblib
import random
import hashlib
import sys
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import TimeSeriesSplit
from sklearn.preprocessing import MinMaxScaler

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.historical_profile_utils import (eligibility, iter_rows, load_calendar,
                                          profile_cache_signature, load_prebuilt_profiles)

SENSORS = ['AMPM18-KJ011', 'AMPM18-KJ016']
ACADEMIC_PHASES = ('adjustment', 'classes', 'exams', 'summer_break', 'winter_break', 'spring_break', 'other')
DAY_TYPES = ('class_weekday', 'non_class_weekday', 'weekend', 'holiday')
# Historical-profile cache may have been generated with these additional source sensors.
# They are used ONLY to find the existing cache signature, never as model inputs.
DEFAULT_CACHE_SOURCE_SENSORS = SENSORS + [
    'AMPM18-KJ008', 'AMPM18-KJ009', 'AMPM18-KJ012',
    'AMPM18-KJ013', 'AMPM18-KJ014', 'AMPM18-KJ015',
]


def sequences(frame, variant, lookback, horizon):
    """Require consecutive, observed slots; never bridge midnight or missing periods."""
    xs, static, ys, metadata = [], [], [], []
    for day, group in frame.groupby('date', sort=True):
        group = group.sort_values('5_min_period').set_index('5_min_period')
        periods = set(group.index)
        for t in range(lookback - 1, 288 - horizon):
            observed = list(range(t - lookback + 1, t + 1))
            future = list(range(t + 1, t + horizon + 1))
            if not all(p in periods for p in observed + future):
                continue
            past = group.loc[observed]
            target = group.loc[future]
            y = target['users'].to_numpy(dtype='float32')
            if not np.isfinite(y).all():
                continue
            cols = ['users']
            if variant == 'LSTM-2':
                cols += ['historical_profile']
            if variant == 'LSTM-3':
                cols += ['temperature', 'rainfall']
            x = past[cols].to_numpy(dtype='float32')
            # Future historical profile is available at forecast origin (built from prior dates).
            # Missing profile values are handled by train-only imputation downstream.
            context = []
            if variant == 'LSTM-2':
                context.extend(target['historical_profile'].to_numpy(dtype='float32'))
            if variant == 'LSTM-3':
                # Cyclic time representation of target slots, plus calendar context at origin.
                context.extend([np.sin(2*np.pi*p/288) for p in future])
                context.extend([np.cos(2*np.pi*p/288) for p in future])
                context.extend([float(past['semester_week'].iloc[-1])])
                context.extend([float(past['term'].iloc[-1] == term) for term in (1, 2)])
                context.extend([np.sin(2*np.pi*int(past['day_of_week'].iloc[-1])/7),
                                np.cos(2*np.pi*int(past['day_of_week'].iloc[-1])/7)])
                for kind in ('class_weekday', 'non_class_weekday', 'weekend', 'holiday'):
                    context.append(float(past['day_type'].iloc[-1] == kind))
                for phase in ACADEMIC_PHASES:
                    context.append(float(past['academic_phase'].iloc[-1] == phase))
            xs.append(x)
            static.append(context)
            ys.append(y)
            metadata.append((day, t))
    if not xs:
        return None
    return (np.stack(xs), np.array(static, dtype='float32').reshape(len(xs), -1),
            np.stack(ys), pd.DataFrame(metadata, columns=['date', 'origin_period']))


def scale_splits(x_train, x_eval, c_train, c_eval, y_train, return_artifacts=False):
    """Fit imputers and MinMax scalers exclusively on the training span."""
    feature_median = np.nanmedian(x_train.reshape(-1, x_train.shape[-1]), axis=0)
    feature_median = np.where(np.isfinite(feature_median), feature_median, 0)
    def fill_x(arr):
        return np.where(np.isfinite(arr), arr, feature_median)
    scaler_x = MinMaxScaler().fit(fill_x(x_train).reshape(-1, x_train.shape[-1]))
    def scale_x(arr):
        return scaler_x.transform(fill_x(arr).reshape(-1, arr.shape[-1])).reshape(arr.shape).astype('float32')
    cm = np.array([], dtype='float32')
    scaler_c = None
    if c_train.shape[1]:
        cm = np.nanmedian(c_train, axis=0)
        cm = np.where(np.isfinite(cm), cm, 0)
        fill_c = lambda arr: np.where(np.isfinite(arr), arr, cm)
        scaler_c = MinMaxScaler().fit(fill_c(c_train))
        scale_c = lambda arr: scaler_c.transform(fill_c(arr)).astype('float32')
    else:
        scale_c = lambda arr: arr
    scaler_y = MinMaxScaler().fit(y_train.reshape(-1, 1))
    ys = scaler_y.transform(y_train.reshape(-1, 1)).reshape(y_train.shape).astype('float32')
    result = ((scale_x(x_train), scale_x(x_eval)),
              (scale_c(c_train), scale_c(c_eval)), ys, scaler_y)
    if return_artifacts:
        artifacts = {
            'feature_median': feature_median,
            'context_median': cm,
            'scaler_x': scaler_x,
            'scaler_c': scaler_c,
            'scaler_y': scaler_y,
        }
        return (*result, artifacts)
    return result


def build_model(tf, lookback, n_features, n_context, horizon, units, lr):
    seq_in = tf.keras.Input(shape=(lookback, n_features), name='sequence')
    z = tf.keras.layers.LSTM(units, activation='relu')(seq_in)
    if n_context:
        context_in = tf.keras.Input(shape=(n_context,), name='context')
        z = tf.keras.layers.Concatenate()([z, context_in])
        inputs = [seq_in, context_in]
    else:
        inputs = seq_in
    # Single forward pass, four simultaneous scalar target forecasts.
    out = tf.keras.layers.Dense(horizon)(z)
    out = tf.keras.layers.Reshape((horizon, 1), name='forecast')(out)
    model = tf.keras.Model(inputs, out)
    model.compile(optimizer=tf.keras.optimizers.Adam(learning_rate=lr), loss='mse')
    return model


def fit_inputs(x, c):
    return [x, c] if c.shape[1] else x


def run_one(df, sensor, variant, args, tf):
    short = sensor.split('-')[-1].lower()
    folder = args.output_dir / short / variant
    folder.mkdir(parents=True, exist_ok=True)
    sensor_frame = df[df.sensor == sensor].copy()
    if variant == 'LSTM-2':
        # Profile values must be available for all sequence and target slots.
        # Never silently impute a missing historical profile for newly backfilled dates.
        sensor_frame = sensor_frame.dropna(subset=['historical_profile'])
    seq = sequences(sensor_frame, variant, args.lookback, args.horizon)
    if seq is None:
        print(f'{short} {variant}: no valid sequences; skipping')
        return None
    x, c, y, meta = seq
    days = sorted(meta.date.unique())
    if len(days) < 20:
        print(f'{short} {variant}: only {len(days)} dates; skipping')
        return None
    # Hold out the final 20% of dates; no windows cross day boundaries.
    cut = int(len(days) * .8)
    train = meta.date.isin(days[:cut]).to_numpy()
    test = meta.date.isin(days[cut:]).to_numpy()
    if not train.any() or not test.any():
        raise ValueError('Empty train/test split')

    # Paper-style five-fold forward-chaining CV within the first 80%.
    # Split on dates, rather than overlapping windows, to avoid target overlap.
    train_days = np.array(days[:cut])
    splitter = TimeSeriesSplit(n_splits=5)
    fold_results = []
    for fold, (fit_dates_idx, eval_dates_idx) in enumerate(splitter.split(train_days), start=1):
        fit_mask = meta.date.isin(train_days[fit_dates_idx]).to_numpy()
        eval_mask = meta.date.isin(train_days[eval_dates_idx]).to_numpy()
        (xf, xe), (cf, ce), yf, scaler_y = scale_splits(
            x[fit_mask], x[eval_mask], c[fit_mask], c[eval_mask], y[fit_mask])
        tf.keras.backend.clear_session()
        tf.keras.utils.set_random_seed(args.seed + fold)
        model = build_model(tf, args.lookback, x.shape[-1], c.shape[1],
                            args.horizon, args.units, args.lr)
        history_fold = model.fit(
            fit_inputs(xf, cf), yf[..., None], epochs=args.epochs,
            batch_size=args.batch_size, validation_split=.1,
            shuffle=False, verbose=args.verbose)
        predicted = model.predict(fit_inputs(xe, ce), batch_size=args.batch_size,
                                  verbose=0).reshape(-1, args.horizon)
        predicted = scaler_y.inverse_transform(predicted.reshape(-1, 1)).reshape(-1, args.horizon)
        fold_results.append({'fold': fold, 'train_dates': len(fit_dates_idx),
                             'validation_dates': len(eval_dates_idx),
                             'mae': float(mean_absolute_error(y[eval_mask], predicted)),
                             'rmse': float(np.sqrt(mean_squared_error(y[eval_mask], predicted))),
                             'last_training_loss': float(history_fold.history['loss'][-1])})
        print(f'{short} {variant} fold {fold}: MAE={fold_results[-1]["mae"]:.3f}', flush=True)
    pd.DataFrame(fold_results).to_csv(folder / 'cv_metrics.csv', index=False)

    # Final model: fit the first 80% only, reserving the latest 10% of
    # its ordered windows for Keras validation, as described in the paper.
    (xt, xe), (ct, ce), yt, yscaler, preprocessing = scale_splits(
        x[train], x[test], c[train], c[test], y[train], return_artifacts=True)
    tf.keras.backend.clear_session()
    tf.keras.utils.set_random_seed(args.seed)
    model = build_model(tf, args.lookback, x.shape[-1], c.shape[1],
                        args.horizon, args.units, args.lr)
    history = model.fit(fit_inputs(xt, ct), yt[..., None],
                        epochs=args.epochs, batch_size=args.batch_size,
                        validation_split=.1, shuffle=False, verbose=args.verbose)
    pred_scaled = model.predict(fit_inputs(xe, ce), batch_size=args.batch_size,
                                verbose=0).reshape(-1, args.horizon)
    pred = yscaler.inverse_transform(pred_scaled.reshape(-1, 1)).reshape(pred_scaled.shape)
    pred = np.maximum(pred, 0)
    actual = y[test]
    maes = np.mean(np.abs(actual - pred), axis=0)
    rmses = np.sqrt(np.mean((actual - pred)**2, axis=0))
    r2s = [float(r2_score(actual[:, i], pred[:, i])) for i in range(args.horizon)]
    result = {'sensor': short, 'model': variant, 'train_days': cut,
              'test_days': len(days) - cut, 'train_windows': int(train.sum()),
              'test_windows': int(test.sum()), 'overall_mae': float(np.mean(maes)),
              'overall_rmse': float(np.sqrt(np.mean((actual - pred)**2))),
              'overall_r2': float(r2_score(actual.reshape(-1), pred.reshape(-1))),
              'cv_mean_mae': float(np.mean([r['mae'] for r in fold_results])),
              'train_first_date': str(days[0]), 'train_last_date': str(days[cut-1]),
              'test_first_date': str(days[cut]), 'test_last_date': str(days[-1]),
              **{f'mae_{5*(i+1)}min': float(v) for i, v in enumerate(maes)},
              **{f'rmse_{5*(i+1)}min': float(v) for i, v in enumerate(rmses)},
              **{f'r2_{5*(i+1)}min': float(v) for i, v in enumerate(r2s)}}
    (folder / 'metrics.json').write_text(json.dumps(result, indent=2))
    pred_frame = meta[test].reset_index(drop=True).copy()
    for i in range(args.horizon):
        pred_frame[f'actual_{(i+1)*5}min'] = actual[:, i]
        pred_frame[f'predicted_{(i+1)*5}min'] = pred[:, i]
    pred_frame.to_csv(folder / 'predictions.csv', index=False)
    pd.DataFrame(history.history).to_csv(folder / 'training_history.csv', index=False)
    model.save(folder / 'model.keras')
    joblib.dump(preprocessing, folder / 'preprocessing.joblib')
    sequence_features = ['users']
    if variant == 'LSTM-2':
        sequence_features.append('historical_profile')
    if variant == 'LSTM-3':
        sequence_features.extend(['temperature', 'rainfall'])
    context_features = []
    if variant == 'LSTM-2':
        context_features = [f'historical_profile_future_{5*(i+1)}min' for i in range(args.horizon)]
    if variant == 'LSTM-3':
        context_features = (
            [f'target_sin_{i+1}' for i in range(args.horizon)]
            + [f'target_cos_{i+1}' for i in range(args.horizon)]
            + ['semester_week', 'term_spring', 'term_fall', 'weekday_sin', 'weekday_cos']
            + [f'day_type_{v}' for v in DAY_TYPES]
            + [f'academic_phase_{v}' for v in ACADEMIC_PHASES]
        )
    config = {
        'sensor_id': sensor, 'variant': variant, 'lookback': args.lookback,
        'horizon': args.horizon, 'interval_minutes': 5, 'units': args.units,
        'learning_rate': args.lr, 'sequence_features': sequence_features,
        'context_features': context_features, 'preprocessing_file': 'preprocessing.joblib',
        'model_file': 'model.keras', 'seed': args.seed,
        'preprocessing_fit': 'first 80% of eligible dates (training split only)',
        'training_data_file': str(args.prepared_csv),
        'training_data_sha256': args.data_sha256,
        'historical_profile_cache_file': str(args.resolved_profile_cache) if variant == 'LSTM-2' else None,
        'train_first_date': str(days[0]), 'train_last_date': str(days[cut-1]),
        'test_first_date': str(days[cut]), 'test_last_date': str(days[-1]),
        'day_type_categories': list(DAY_TYPES), 'academic_phase_categories': list(ACADEMIC_PHASES),
        'prediction_contract': 'last 12 consecutive completed 5-minute slots, four direct future slots, same local day',
    }
    (folder / 'model_config.json').write_text(json.dumps(config, indent=2))
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.plot(np.arange(1, args.horizon + 1)*5, maes, marker='o')
    ax.set(xlabel='Forecast horizon (minutes)', ylabel='MAE (Wi-Fi counts)',
           title=f'{short} {variant} — held-out MAE by horizon')
    fig.tight_layout()
    fig.savefig(folder / 'mae_by_horizon.png', dpi=160)
    plt.close(fig)
    # Held-out permutation importance: shuffle complete temporal channels across windows.
    # This preserves each shuffled feature's 12-step internal time structure.
    rng = np.random.default_rng(args.seed)
    n_perm = min(len(xe), args.permutation_samples)
    subset = rng.choice(len(xe), size=n_perm, replace=False)
    bx, bc, by = xe[subset].copy(), ce[subset].copy(), actual[subset]
    def predict_mae(xx, cc):
        model_inputs = [xx, cc] if cc.shape[1] else xx
        yp = model.predict(model_inputs, batch_size=args.batch_size, verbose=0).reshape(-1, args.horizon)
        yp = np.maximum(yscaler.inverse_transform(yp.reshape(-1, 1)).reshape(yp.shape), 0)
        return float(np.mean(np.abs(yp - by)))
    baseline = predict_mae(bx, bc)
    sequence_names = ['own_count']
    if variant == 'LSTM-2':
        sequence_names.append('historical_profile_past')
    if variant == 'LSTM-3':
        sequence_names += ['temperature', 'rainfall']
    context_names = []
    if variant == 'LSTM-2':
        context_names += [f'historical_profile_future_{(i+1)*5}min' for i in range(args.horizon)]
    if variant == 'LSTM-3':
        context_names += [f'target_sin_{i+1}' for i in range(args.horizon)]
        context_names += [f'target_cos_{i+1}' for i in range(args.horizon)]
        context_names += ['semester_week', 'term_spring', 'term_fall', 'weekday_sin', 'weekday_cos']
        context_names += [f'day_type_{v}' for v in DAY_TYPES]
        context_names += [f'academic_phase_{v}' for v in ACADEMIC_PHASES]
    rows = []
    for j, name in enumerate(sequence_names):
        increases = []
        for _ in range(args.permutation_repeats):
            xp = bx.copy()
            xp[:, :, j] = bx[rng.permutation(n_perm), :, j]
            increases.append(predict_mae(xp, bc) - baseline)
        rows.append({'feature': name, 'permutation_mae_increase': np.mean(increases),
                     'permutation_std': np.std(increases)})
    for j, name in enumerate(context_names):
        increases = []
        for _ in range(args.permutation_repeats):
            cp = bc.copy()
            cp[:, j] = bc[rng.permutation(n_perm), j]
            increases.append(predict_mae(bx, cp) - baseline)
        rows.append({'feature': name, 'permutation_mae_increase': np.mean(increases),
                     'permutation_std': np.std(increases)})
    ranking = pd.DataFrame(rows).sort_values('permutation_mae_increase', ascending=False)
    ranking.to_csv(folder / 'permutation_importance.csv', index=False)
    fig, ax = plt.subplots(figsize=(9, max(4, len(ranking) * .33)))
    chart = ranking.iloc[::-1]
    ax.barh(chart.feature, chart.permutation_mae_increase)
    ax.axvline(0, color='gray', linewidth=.8)
    ax.set(xlabel='Increase in held-out MAE when feature is shuffled (Wi-Fi counts)',
           title=f'{short} {variant} — permutation importance')
    fig.tight_layout()
    fig.savefig(folder / 'permutation_importance.png', dpi=160)
    plt.close(fig)
    # Evaluate errors by origin hour across all forecast horizons.
    hours = (meta.loc[test, 'origin_period'].to_numpy() // 12).astype(int)
    hourly = pd.DataFrame({'hour': hours, 'abs_error': np.abs(actual - pred).mean(axis=1)})
    hourly = hourly.groupby('hour', as_index=False)['abs_error'].mean()
    hourly.to_csv(folder / 'mae_by_hour.csv', index=False)
    fig, ax = plt.subplots(figsize=(9, 4))
    ax.bar(hourly.hour, hourly.abs_error)
    ax.set(xlabel='Forecast origin hour', ylabel='MAE (Wi-Fi counts)',
           title=f'{short} {variant} — held-out MAE by hour')
    fig.tight_layout()
    fig.savefig(folder / 'mae_by_hour.png', dpi=160)
    plt.close(fig)
    print(f'{short} {variant}: MAE={result["overall_mae"]:.3f} ({result["test_windows"]} test windows)')
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--prepared-csv', type=Path, default=Path('data/experiments/ltsm/prepared_5min.csv'))
    p.add_argument('--cache-root', type=Path, default=Path('data/cache/wifi'), help='Only used to resolve historical profile cache signature')
    p.add_argument('--calendar-cache', type=Path, default=Path('data/experiments/daily_mlr/day_info_2_cache.json'), help='Only used to resolve historical profile cache signature')
    p.add_argument('--sensor-history', type=Path, default=Path('src/sensor_history.py'), help='Only used to resolve historical profile cache signature')
    p.add_argument('--profile-cache-dir', type=Path, default=Path('data/cache/historical_profiles'))
    p.add_argument('--profile-cache-file', type=Path, help='Explicit existing profiles_*.pkl file (overrides signature lookup)')
    p.add_argument('--profile-source-sensors', nargs='+', default=DEFAULT_CACHE_SOURCE_SENSORS,
                   help='Sensors used when profile cache was built; does NOT add other-sensor inputs')
    p.add_argument('--profile-days', type=int, default=8)
    p.add_argument('--variants', nargs='+', choices=['LSTM-1', 'LSTM-2', 'LSTM-3'], default=['LSTM-1', 'LSTM-2', 'LSTM-3'])
    p.add_argument('--output-dir', type=Path, default=Path('outputs/ltsm/v1'))
    p.add_argument('--lookback', type=int, default=12)
    p.add_argument('--horizon', type=int, default=4)
    p.add_argument('--epochs', type=int, default=50)
    p.add_argument('--batch-size', type=int, default=32)
    p.add_argument('--units', type=int, default=64)
    p.add_argument('--lr', type=float, default=.001)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--verbose', type=int, default=0, choices=[0, 1, 2])
    p.add_argument('--permutation-samples', type=int, default=1000)
    p.add_argument('--permutation-repeats', type=int, default=2)
    a = p.parse_args()
    if a.lookback < 1 or a.horizon < 1 or a.lookback + a.horizon > 288:
        p.error('Invalid lookback/horizon')
    try:
        import tensorflow as tf
    except ImportError as exc:
        raise SystemExit('Install TensorFlow first: pip install tensorflow') from exc
    random.seed(a.seed)
    np.random.seed(a.seed)
    tf.keras.utils.set_random_seed(a.seed)
    if not a.prepared_csv.is_file():
        raise SystemExit(f'Prepared CSV not found: {a.prepared_csv}. Run prepare_data.py first.')
    a.data_sha256 = hashlib.sha256(a.prepared_csv.read_bytes()).hexdigest()
    raw = pd.read_csv(a.prepared_csv, dtype={'date': str, 'sensor': str})
    required = {'sensor', 'date', '5_min_period', 'users', 'temperature', 'rainfall',
                'day_of_week', 'day_type', 'academic_phase', 'semester_week', 'term'}
    missing = required - set(raw.columns)
    if missing:
        raise SystemExit(f'Prepared CSV missing required columns: {sorted(missing)}')
    raw = raw[raw.sensor.isin(SENSORS)].copy()
    if raw.empty:
        raise SystemExit('No selected sensor rows in prepared CSV')
    if raw.duplicated(['sensor', 'date', '5_min_period']).any():
        raise SystemExit('Duplicate sensor/date/5_min_period rows in prepared CSV')
    if not raw['day_type'].isin(DAY_TYPES).all():
        raise SystemExit('Unknown or missing day_type in prepared CSV')
    if not raw['academic_phase'].isin(ACADEMIC_PHASES).all():
        raise SystemExit('Unknown or missing academic_phase in prepared CSV')
    if not raw['term'].isin([1, 2]).all():
        raise SystemExit('Missing or invalid term in prepared CSV')
    for col in ['5_min_period', 'users', 'temperature', 'rainfall', 'day_of_week', 'semester_week', 'term']:
        raw[col] = pd.to_numeric(raw[col], errors='coerce')
    if raw[['5_min_period', 'users', 'day_of_week', 'semester_week', 'term']].isna().any().any():
        raise SystemExit('Missing required numeric values in prepared CSV')
    if not raw['5_min_period'].between(0, 287).all():
        raise SystemExit('Invalid five-minute period in prepared CSV')
    raw = raw.sort_values(['sensor', 'date', '5_min_period']).reset_index(drop=True)
    a.resolved_profile_cache = None
    if 'LSTM-2' in a.variants:
        if a.profile_cache_file:
            cache_file = a.profile_cache_file
        else:
            signature = profile_cache_signature(a.cache_root, a.calendar_cache, a.sensor_history,
                                                a.profile_days, a.profile_source_sensors)
            cache_file = a.profile_cache_dir / f'profiles_{signature[:20]}.pkl'
        if not cache_file.is_file():
            raise SystemExit(f'Historical profile cache not found: {cache_file}\n'
                             'Rebuild the historical profile cache to cover new dates, or supply '
                             '--profile-cache-file path/to/profiles_*.pkl')
        profiles = pd.read_pickle(cache_file)
        needed = {'sensor', 'date', '5_min_period', 'historical_profile', 'profile_n_days'}
        if not needed.issubset(profiles.columns):
            raise SystemExit(f'Historical profile cache missing columns: {needed-set(profiles.columns)}')
        if profiles.duplicated(['sensor', 'date', '5_min_period']).any():
            raise SystemExit('Duplicate keys in historical profile cache')
        profiles = profiles[profiles.sensor.isin(SENSORS)].copy()
        raw = raw.merge(profiles[list(needed)], on=['sensor', 'date', '5_min_period'],
                        how='left', validate='one_to_one', indicator=True)
        missing_profiles = raw['_merge'] != 'both'
        if missing_profiles.any():
            examples = raw.loc[missing_profiles, ['sensor', 'date']].drop_duplicates().head(8).values.tolist()
            raise SystemExit(f'Historical profile cache missing {missing_profiles.sum()} prepared rows. '
                             f'Example sensor/dates: {examples}. Rebuild the profile cache before training LSTM-2, '
                             'or train only LSTM-1/LSTM-3 using --variants LSTM-1 LSTM-3.')
        raw = raw.drop(columns=['_merge'])
        a.resolved_profile_cache = cache_file
    print(f'Prepared data: {len(raw):,} rows; {raw.date.nunique()} dates; SHA256={a.data_sha256[:16]}...', flush=True)
    a.output_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for sensor in SENSORS:
        for variant in a.variants:
            r = run_one(raw, sensor, variant, a, tf)
            if r:
                results.append(r)
    pd.DataFrame(results).to_csv(a.output_dir / 'model_comparison.csv', index=False)
    print('Saved to', a.output_dir)


if __name__ == '__main__':
    main()
