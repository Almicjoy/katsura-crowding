"""Evaluate the direct multi-horizon GBM crowding model (crowding_gbm_direct.py) on a held-out CSV.

Forecasts 12 five-minute steps from many origins in the test period and reports accuracy by
horizon, sensor, day type, calendar group (class day / weekday non-class / weekend), session,
lecture day and hour, plus a comparison with "last value" and "same time last week" baselines.

Examples:
  python evaluate_regression_gbm.py --model models/gbm_v1.joblib \
    --history data/historical.csv --test data/november_test.csv --output-dir reports/gbm_v1

  python evaluate_regression_gbm.py --source crowding_gbm_direct.py --model models/gbm_v1.joblib \
    --history data/historical.csv --test data/november_test.csv \
    --origin-every 12 --max-origins-per-sensor 200

--source defaults to crowding_gbm_direct.py next to this file.
Test weather is observed weather, not archived weather forecasts.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import r2_score

DEFAULT_SOURCE = Path(__file__).with_name('crowding_gbm_direct.py')


def load_source(path):
    path = Path(path)
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise ValueError(f'Cannot import training source: {path}')
    module = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = module
    spec.loader.exec_module(module)
    return module


def metrics(group):
    actual = group['actual_count'].to_numpy(dtype=float)
    pred = group['predicted_count'].to_numpy(dtype=float)
    err = pred - actual
    smape_den = np.abs(actual) + np.abs(pred)
    return {
        'n': int(len(group)),
        'mae': float(np.abs(err).mean()),
        'rmse': float(np.sqrt(np.mean(err ** 2))),
        'bias': float(err.mean()),
        'r2': float(r2_score(actual, pred)) if len(group) > 1 and np.var(actual) > 0 else None,
        'wape_pct': float(100 * np.abs(err).sum() / np.abs(actual).sum()) if np.abs(actual).sum() else None,
        'smape_pct': float(100 * np.mean(np.divide(2 * np.abs(err), smape_den,
                                                   out=np.zeros_like(err), where=smape_den != 0))),
    }


def grouped_metrics(df, cols):
    rows = []
    for keys, grp in df.groupby(cols):
        keys = keys if isinstance(keys, tuple) else (keys,)
        rows.append({**dict(zip(cols, keys)), **metrics(grp)})
    return pd.DataFrame(rows)


def baseline_table(df):
    rows = []
    for h, g in df.groupby('horizon_min'):
        wk = g.dropna(subset=['baseline_last_week'])
        model_mae = g['absolute_error'].mean()
        last_mae = (g['actual_count'] - g['baseline_last_value']).abs().mean()
        rows.append({
            'horizon_min': h, 'n': len(g), 'model_mae': model_mae, 'last_value_mae': last_mae,
            'skill_vs_last_value_pct': 100 * (1 - model_mae / last_mae) if last_mae else None,
            'last_week_n': len(wk),
            'last_week_mae': (wk['actual_count'] - wk['baseline_last_week']).abs().mean() if len(wk) else None,
            'model_mae_on_last_week_rows': wk['absolute_error'].mean() if len(wk) else None,
        })
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--source', default=str(DEFAULT_SOURCE), help='crowding_gbm_direct.py')
    parser.add_argument('--history', required=True)
    parser.add_argument('--test', required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--output-dir', default='reports/gbm')
    parser.add_argument('--origin-every', type=int, default=12)
    parser.add_argument('--max-origins-per-sensor', type=int, default=200)
    args = parser.parse_args()
    if args.origin_every < 1 or args.max_origins_per_sensor < 1:
        parser.error('origin-every and max-origins-per-sensor must be positive')

    src = load_source(args.source)
    bundle = joblib.load(args.model)
    src.check_bundle(bundle)
    train = src.read_csv(args.history, True)
    test = src.read_csv(args.test, True)
    if train.empty or test.empty:
        raise ValueError('Both history and test must have observations')
    if train.timestamp.max() >= test.timestamp.min():
        raise ValueError('Training history must end before the first test timestamp')
    if set(train.sensor_id).isdisjoint(set(test.sensor_id)):
        raise ValueError('No sensors shared between history and test')

    unseen = {}
    for col in src.STR_CATS:
        vals = sorted(set(test[col].astype(str)) - set(bundle['maps'][col]))
        if vals:
            unseen[col] = vals
            warnings.warn(f'Test file has {col} values not seen in training: {vals}.')

    combined = pd.concat([train, test], ignore_index=True).sort_values(['sensor_id', 'timestamp']).reset_index(drop=True)
    if combined.duplicated(['sensor_id', 'timestamp']).any():
        raise ValueError('Duplicate sensor/timestamp rows')
    truth = {(r.sensor_id, r.timestamp): float(r.y) for r in combined.itertuples(index=False)}
    test_rows = {(r.sensor_id, r.timestamp): r for r in test.itertuples(index=False)}
    horizon, freq, nlag = int(src.HORIZON), src.FREQ, int(src.NLAG)

    origins, targets = [], []
    for sid, g in combined.groupby('sensor_id'):
        test_times = set(test.loc[test.sensor_id == sid, 'timestamp'])
        if not test_times:
            continue
        eligible = [t for t in g['timestamp']
                    if all(t + k * freq in test_times for k in range(1, horizon + 1))
                    and all((sid, t - j * freq) in truth for j in range(nlag))]
        chosen = eligible[::args.origin_every][:args.max_origins_per_sensor]
        kept = 0
        for origin in chosen:
            rows = [test_rows[(sid, origin + k * freq)] for k in range(1, horizon + 1)]
            if any(pd.isna(r.temperature) or pd.isna(r.rainfall) for r in rows):
                continue
            origins.append((sid, origin))
            targets.append(rows)
            kept += 1
        print(f'{sid}: {kept} complete forecast origins', flush=True)
    if not origins:
        raise ValueError('No complete forecasts. Check consecutive test periods, six preceding counts, and weather.')

    preds = src.forecast_origins(bundle, combined, origins)

    results = []
    for (sid, origin), rows, p in zip(origins, targets, preds):
        last_value = truth[(sid, origin)]
        for step, (row, pred) in enumerate(zip(rows, p), start=1):
            if np.isnan(pred):
                continue
            actual = float(row.y)
            wd = row.timestamp.weekday()
            calendar = 'weekend' if wd >= 5 else ('class_day' if row.lecture_day == 1 else 'weekday_non_class')
            results.append({
                'sensor_id': sid, 'origin': origin, 'timestamp': row.timestamp,
                'horizon_min': step * 5, 'step': step,
                'actual_count': actual, 'predicted_count': float(pred),
                'error': float(pred) - actual, 'absolute_error': abs(float(pred) - actual),
                'baseline_last_value': last_value,
                'baseline_last_week': truth.get((sid, row.timestamp - src.WEEK), np.nan),
                'weekday': int(wd), 'hour': int(row.timestamp.hour), 'calendar': calendar,
                'lecture_day': int(row.lecture_day), 'day_type': str(row.day_type),
                'session': str(row.session), 'phase': str(row.phase),
                'temperature': float(row.temperature), 'rainfall': float(row.rainfall),
            })
    if not results:
        raise ValueError('All forecasts were missing; check the origin counts.')

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(results)
    df.to_csv(out / 'individual_predictions.csv', index=False)
    for name, cols in [
        ('metrics_by_horizon.csv', ['horizon_min']),
        ('metrics_by_sensor.csv', ['sensor_id']),
        ('metrics_by_sensor_and_horizon.csv', ['sensor_id', 'horizon_min']),
        ('metrics_by_day_type.csv', ['day_type']),
        ('metrics_by_sensor_and_day_type.csv', ['sensor_id', 'day_type']),
        ('metrics_by_calendar.csv', ['calendar']),
        ('metrics_by_sensor_and_calendar.csv', ['sensor_id', 'calendar']),
        ('metrics_by_session.csv', ['session']),
        ('metrics_by_lecture_day.csv', ['lecture_day']),
        ('metrics_by_hour.csv', ['hour']),
    ]:
        grouped_metrics(df, cols).to_csv(out / name, index=False)
    baselines = baseline_table(df)
    baselines.to_csv(out / 'baseline_comparison_by_horizon.csv', index=False)

    wk = df.dropna(subset=['baseline_last_week'])
    overall = metrics(df)
    summary = {
        'evaluation_type': 'out-of-sample direct multi-horizon forecast evaluation (if model trained only on history)',
        'model_type': 'direct-poisson-gbm', 'model_version': bundle['version'],
        'source': args.source, 'model_file': args.model,
        'history_file': args.history, 'test_file': args.test,
        'history_start': str(train.timestamp.min()), 'history_end': str(train.timestamp.max()),
        'test_start': str(test.timestamp.min()), 'test_end': str(test.timestamp.max()),
        'model_settings': {'forecast_steps': horizon, 'features': list(src.FEATURES),
                           'training_params': bundle.get('params')},
        'evaluation_settings': {'origin_every': args.origin_every,
                                'max_origins_per_sensor': args.max_origins_per_sensor},
        'sensors': sorted(df.sensor_id.unique().tolist()),
        'forecast_origins': len(origins), 'predictions': len(df),
        'overall_metrics': overall,
        'baseline_overall_mae': {
            'last_value': float((df['actual_count'] - df['baseline_last_value']).abs().mean()),
            'same_time_last_week': float((wk['actual_count'] - wk['baseline_last_week']).abs().mean()) if len(wk) else None,
            'same_time_last_week_n': int(len(wk)),
            'model_on_last_week_rows': float(wk['absolute_error'].mean()) if len(wk) else None,
        },
        'unseen_test_categories': unseen,
        'weather_note': 'Uses observed test weather as a proxy for future weather forecasts.',
        'provenance_note': 'Evaluator cannot verify which dates were used to fit the saved model.',
    }
    (out / 'model_report.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')

    print('\nMetrics by horizon:\n' + pd.read_csv(out / 'metrics_by_horizon.csv').round(3).to_string(index=False))
    print('\nMetrics by calendar group:\n' + pd.read_csv(out / 'metrics_by_calendar.csv').round(3).to_string(index=False))
    print('\nModel vs. baselines by horizon:\n' + baselines.round(3).to_string(index=False))
    print('\nOverall metrics:', overall)
    print('Baseline overall MAE:', summary['baseline_overall_mae'])
    print('Saved reports in', out.resolve())


if __name__ == '__main__':
    main()