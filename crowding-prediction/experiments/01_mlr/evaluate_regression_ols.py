"""Evaluate Katsura MLR model versions on a held-out CSV.

Select the algorithm using --model-type, independently of the model filename.
--source points to the Python implementation used to train that version.

Examples:
  python evaluate_regression_ols_universal.py --model-type day-type \
    --source crowding_mlr_day_type.py --model models/v1.1.joblib \
    --history data/historical.csv --test data/november_test.csv \
    --output-dir reports/v1.1

  python evaluate_regression_ols_universal.py --model-type matching-all \
    --source crowding_mlr_all_matching_days.py --model models/v1.0.joblib \
    --history data/historical.csv --test data/november_test.csv \
    --output-dir reports/v1.0

  python evaluate_regression_ols_universal.py --model-type matching-latest \
    --source crowding_mlr.py --model models/v0.9.joblib \
    --history data/historical.csv --test data/november_test.csv

Options: --origin-every 12 --max-origins-per-sensor 200
Test weather is observed weather, not archived weather forecasts.
"""
from __future__ import annotations
import argparse
import importlib.util
import json
from collections import defaultdict
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import r2_score


def load_source(path):
    spec = importlib.util.spec_from_file_location('crowding_source', path)
    if spec is None or spec.loader is None:
        raise ValueError(f'Cannot import training source: {path}')
    module = importlib.util.module_from_spec(spec)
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


def model_mode(src, bundle, requested_type):
    expected = {
        'day-type': 'no_matching_days',
        'matching-all': 'all_matching_days',
        'matching-latest': 'latest_matching_days',
    }
    mode = expected[requested_type]
    saved_mode = bundle.get('history_mode')
    if saved_mode is None and 'M' in bundle:
        saved_mode = 'latest_matching_days'
    if saved_mode != mode:
        raise ValueError(
            f'--model-type {requested_type!r} expects {mode!r}, '
            f'but the saved model has {saved_mode!r}. '
            'Check that the model and type belong together.'
        )
    if mode == 'no_matching_days':
        if 'historical_profile' in src.FEATURES:
            raise ValueError('day-type requires a training source without historical_profile')
    elif mode == 'all_matching_days':
        if 'historical_profile' not in src.FEATURES or not hasattr(src, 'P') or hasattr(src, 'M'):
            raise ValueError('matching-all requires the all-matching-days training source')
    else:
        if not hasattr(src, 'M') or int(src.M) != int(bundle['M']):
            raise ValueError('matching-latest requires a source with the saved M value')
    if int(bundle['L']) != int(src.L):
        raise ValueError('Saved model L differs from source')
    if mode != 'no_matching_days' and int(bundle['P']) != int(src.P):
        raise ValueError('Saved model P differs from source')
    if 'features' in bundle and list(bundle['features']) != list(src.FEATURES):
        raise ValueError('Saved feature list differs from source')
    return mode


def make_index(src, past, mode):
    if mode == 'no_matching_days':
        return src.build_index(past), None
    return src.build_index(past)


def make_features(src, row, counts, auxiliary, mode):
    if mode == 'no_matching_days':
        return src.feature_row(row, counts)
    return src.feature_row(row, counts, auxiliary)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--model-type', required=True, choices=['day-type', 'matching-all', 'matching-latest'],
                        help='Algorithm type; independent of model filename/version')
    parser.add_argument('--source', required=True, help='Python training implementation for this model version')
    parser.add_argument('--history', required=True)
    parser.add_argument('--test', required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--output-dir', default='reports/november')
    parser.add_argument('--origin-every', type=int, default=12)
    parser.add_argument('--max-origins-per-sensor', type=int, default=200)
    args = parser.parse_args()
    if args.origin_every < 1 or args.max_origins_per_sensor < 1:
        parser.error('origin-every and max-origins-per-sensor must be positive')

    src = load_source(args.source)
    bundle = joblib.load(args.model)
    mode = model_mode(src, bundle, args.model_type)
    model = bundle['model']
    train = src.read_csv(args.history, True)
    test = src.read_csv(args.test, True)
    if train.empty or test.empty:
        raise ValueError('Both history and test must have observations')
    if train.timestamp.max() >= test.timestamp.min():
        raise ValueError('Training history must end before the first test timestamp')
    if set(train.sensor_id).isdisjoint(set(test.sensor_id)):
        raise ValueError('No sensors shared between history and test')

    combined = pd.concat([train, test], ignore_index=True).sort_values(['sensor_id', 'timestamp'])
    if combined.duplicated(['sensor_id', 'timestamp']).any():
        raise ValueError('Duplicate sensor/timestamp rows')
    by_sensor = {sid: g.set_index('timestamp', drop=False) for sid, g in combined.groupby('sensor_id')}
    test_by_sensor = {sid: g.set_index('timestamp', drop=False) for sid, g in test.groupby('sensor_id')}
    horizon = int(src.HORIZON)
    results = []
    completed_origins = 0
    for sid, g in by_sensor.items():
        if sid not in test_by_sensor:
            continue
        tg = test_by_sensor[sid]
        test_times = set(tg.index)
        origins = g.index.unique().sort_values()
        eligible = [t for t in origins if t < tg.index.max()
                    and t + src.FREQ >= tg.index.min()
                    and all(t + step * src.FREQ in test_times for step in range(1, horizon + 1))]
        chosen = eligible[::args.origin_every][:args.max_origins_per_sensor]
        print(f'{sid}: {len(chosen)} complete forecast origins', flush=True)
        # Build base observations incrementally rather than scanning the entire year per origin.
        all_rows = g.reset_index(drop=True)
        for origin in chosen:
            past = all_rows.loc[all_rows.timestamp <= origin]
            counts, auxiliary = make_index(src, past, mode)
            local = []
            for step in range(1, horizon + 1):
                ts = origin + step * src.FREQ
                row = tg.loc[ts]
                x = make_features(src, row, counts, auxiliary, mode)
                if any(pd.isna(x.get(f'lag_{j}')) for j in range(1, int(src.L) + 1)):
                    break
                if 'historical_profile' in src.FEATURES and pd.isna(x.get('historical_profile')):
                    break
                if any(pd.isna(x.get(c)) for c in ('temperature', 'rainfall')):
                    break
                raw = float(model.predict(pd.DataFrame([x])[src.FEATURES])[0])
                predicted = max(0.0, raw)
                counts[(sid, ts)] = predicted
                actual = float(row['count'])
                rec = {
                    'sensor_id': sid, 'origin': origin, 'timestamp': ts,
                    'horizon_min': step * 5, 'step': step,
                    'actual_count': actual, 'predicted_count': predicted,
                    'error': predicted - actual, 'absolute_error': abs(predicted - actual),
                    'weekday': int(ts.weekday()), 'lecture_day': int(row.lecture_day),
                    'temperature': float(row.temperature), 'rainfall': float(row.rainfall),
                }
                if 'day_type' in row.index:
                    rec['day_type'] = str(row.day_type)
                if 'historical_profile' in x:
                    rec['historical_profile'] = float(x['historical_profile'])
                local.append(rec)
            if len(local) == horizon:
                results.extend(local)
                completed_origins += 1

    if not results:
        raise ValueError('No complete forecasts. Check consecutive test periods, six preceding counts, weather, and (for old models) historical matching coverage.')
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
    ]:
        if all(c in df.columns for c in cols):
            pd.DataFrame([{**dict(zip(cols, keys if isinstance(keys, tuple) else (keys,))), **metrics(grp)}
                          for keys, grp in df.groupby(cols[0] if len(cols) == 1 else cols)]).to_csv(out / name, index=False)
    pre = model.named_steps['features']
    reg = model.named_steps['regression']
    pd.DataFrame({'feature': pre.get_feature_names_out(), 'coefficient': reg.coef_}).to_csv(
        out / 'coefficients.csv', index=False)
    summary = {
        'evaluation_type': 'out-of-sample recursive forecast evaluation (if model trained only on history)',
        'model_type': args.model_type, 'model_mode': mode, 'source': args.source, 'model_file': args.model,
        'history_file': args.history, 'test_file': args.test,
        'history_start': str(train.timestamp.min()), 'history_end': str(train.timestamp.max()),
        'test_start': str(test.timestamp.min()), 'test_end': str(test.timestamp.max()),
        'model_settings': {'L': int(src.L), 'P': getattr(src, 'P', None),
                           'M': getattr(src, 'M', None), 'forecast_steps': horizon,
                           'features': list(src.FEATURES)},
        'evaluation_settings': {'origin_every': args.origin_every,
                                'max_origins_per_sensor': args.max_origins_per_sensor},
        'sensors': sorted(df.sensor_id.unique().tolist()),
        'forecast_origins': completed_origins, 'predictions': len(df),
        'overall_metrics': metrics(df), 'intercept': float(reg.intercept_),
        'weather_note': 'Uses observed test weather as a proxy for future weather forecasts.',
        'provenance_note': 'Evaluator cannot verify which dates were used to fit the saved model.',
    }
    (out / 'model_report.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    print('\nMetrics by horizon:\n' + pd.read_csv(out / 'metrics_by_horizon.csv').round(3).to_string(index=False))
    print('\nOverall metrics:', metrics(df))
    print('Saved reports in', out.resolve())


if __name__ == '__main__':
    main()
