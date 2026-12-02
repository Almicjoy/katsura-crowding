#!/usr/bin/env python3
"""Experiment 06: paper-style temporal Random Forest and direct 4-step RF.

Run from project root:
 python experiments/06_rf_paper/train.py \
   --cache-root data/cache/wifi \
   --calendar-cache data/experiments/daily_mlr/day_info_2_cache.json \
   --sensor-history src/sensor_history.py \
   --output-dir outputs/rf_paper/v1

RF-Paper: same-slot temporal regression (NOT a future forecast).
RF-Direct-4: one multi-output forest predicting t+5..t+20 using only
future *known* calendar/time features at prediction origin. No lags,
profiles, weather, or other sensor data. All target slots must be 06:00-21:55.
"""
from __future__ import annotations
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.inspection import permutation_importance
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import TimeSeriesSplit

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.historical_profile_utils import eligibility, iter_rows, load_calendar

SENSORS = ('AMPM18-KJ011', 'AMPM18-KJ016')
FEATURES = ['year', 'month', 'day_of_month', 'day_of_week', 'hour', 'time_frame']


def feature_frame(df):
    x = df.copy()
    x['hour'] = (x['5_min_period'] // 12).astype(int)
    # 5-minute time frame, not a second redundant copy of hour.
    x['time_frame'] = x['5_min_period'].astype(int)
    x['day_of_week'] = pd.to_numeric(x['day_of_week'], errors='raise').astype(int)
    return x


def make_examples(df, model, horizon):
    df = feature_frame(df).sort_values(['date', '5_min_period']).copy()
    df = df[(df['hour'] >= 6) & (df['hour'] < 22)].copy()
    if model == 'RF-Paper':
        out = df[['date', '5_min_period', 'users'] + FEATURES].copy()
        out['origin_period'] = out['5_min_period']
        out['target_period'] = out['5_min_period']
        return out.reset_index(drop=True), out[FEATURES].to_numpy(float), out[['users']].to_numpy(float)
    # The model gets target-slot calendar/time features, known in advance.
    # All 4 targets must be present and consecutive on the SAME day.
    by_day = []
    for date, group in df.groupby('date', sort=True):
        group = group.set_index('5_min_period', verify_integrity=True).sort_index()
        periods = set(group.index)
        for origin in range(72, 264 - horizon):
            target_slots = list(range(origin + 1, origin + horizon + 1))
            if origin not in periods or not all(p in periods for p in target_slots):
                continue
            # Calendar/time features of the first target slot; all known at origin.
            r = group.loc[origin + 1]
            vals = group.loc[target_slots, 'users'].to_numpy(dtype=float)
            by_day.append(dict(date=date, origin_period=origin,
                               target_period=origin+1,
                               **{k: float(r[k]) for k in FEATURES},
                               **{f'actual_{5*(j+1)}min': vals[j] for j in range(horizon)}))
    if not by_day:
        return pd.DataFrame(), np.empty((0, len(FEATURES))), np.empty((0, horizon))
    out = pd.DataFrame(by_day)
    return out, out[FEATURES].to_numpy(float), out[[f'actual_{5*(j+1)}min' for j in range(horizon)]].to_numpy(float)


def forest(args):
    return RandomForestRegressor(n_estimators=args.trees, max_depth=args.max_depth,
                                 min_samples_leaf=args.min_samples_leaf,
                                 n_jobs=args.jobs, random_state=args.seed)


def metrics(y, pred, horizon):
    result = dict(overall_mae=float(np.mean(np.abs(y-pred))),
                  overall_rmse=float(np.sqrt(np.mean((y-pred)**2))),
                  overall_mse=float(np.mean((y-pred)**2)),
                  overall_r2=float(r2_score(y.reshape(-1), pred.reshape(-1))))
    for j in range(horizon):
        k = 5*(j+1)
        result.update({f'mae_{k}min':float(mean_absolute_error(y[:, j], pred[:, j])),
                       f'rmse_{k}min':float(np.sqrt(mean_squared_error(y[:, j], pred[:, j]))),
                       f'r2_{k}min':float(r2_score(y[:, j], pred[:, j]))})
    return result


def eta_squared(x, y):
    f = pd.DataFrame({'x':x, 'y':y}).dropna()
    if f.empty: return np.nan
    mean = f.y.mean(); total = ((f.y-mean)**2).sum()
    return float(sum(len(g)*(g.y.mean()-mean)**2 for _,g in f.groupby('x'))/total) if total>0 else np.nan


def plot_bars(df, column, path, title, xlabel):
    d = df.sort_values(column, ascending=True)
    fig, ax = plt.subplots(figsize=(9, 4.5))
    ax.barh(d.feature, d[column]); ax.axvline(0, color='gray', linewidth=.8)
    ax.set(xlabel=xlabel, title=title)
    fig.tight_layout(); fig.savefig(path, dpi=160); plt.close(fig)


def run_model(raw, sensor, model_name, args):
    short = sensor.split('-')[-1].lower()
    folder = args.output_dir / short / model_name
    folder.mkdir(parents=True, exist_ok=True)
    frame, x, y = make_examples(raw[raw.sensor == sensor], model_name, args.horizon)
    if len(frame) == 0:
        print(f'{short} {model_name}: no examples; skipping', flush=True)
        return None
    days = np.array(sorted(frame.date.unique()))
    if len(days) < 12:
        print(f'{short} {model_name}: only {len(days)} dates; skipping', flush=True)
        return None
    cut = int(.8 * len(days))
    train = frame.date.isin(days[:cut]).to_numpy()
    test = ~train
    if not train.any() or not test.any(): raise ValueError('Empty split')
    # Five folds over unique dates, preventing shared-day targets across folds.
    cv = []
    for fold, (fit_idx, val_idx) in enumerate(TimeSeriesSplit(n_splits=5).split(days[:cut]), 1):
        fit = frame.date.isin(days[fit_idx]).to_numpy()
        val = frame.date.isin(days[val_idx]).to_numpy()
        rf = forest(args)
        rf.fit(x[fit], y[fit].ravel() if y.shape[1] == 1 else y[fit])
        pred = np.asarray(rf.predict(x[val])).reshape(-1, y.shape[1])
        m = metrics(y[val], pred, y.shape[1])
        cv.append(dict(fold=fold, train_start=str(days[fit_idx[0]]),
                       train_end=str(days[fit_idx[-1]]),
                       validation_start=str(days[val_idx[0]]),
                       validation_end=str(days[val_idx[-1]]),
                       train_samples=int(fit.sum()), validation_samples=int(val.sum()), **m))
        print(f'{short} {model_name} fold {fold}: MAE={m["overall_mae"]:.3f}', flush=True)
    pd.DataFrame(cv).to_csv(folder/'cv_metrics.csv', index=False)
    rf = forest(args)
    rf.fit(x[train], y[train].ravel() if y.shape[1] == 1 else y[train])
    pred = np.asarray(rf.predict(x[test])).reshape(-1, y.shape[1])
    actual = y[test]
    result = dict(sensor=short, model=model_name, train_days=cut,
                  test_days=len(days)-cut, train_samples=int(train.sum()),
                  test_samples=int(test.sum()), cv_mean_mae=float(np.mean([v['overall_mae'] for v in cv])),
                  cv_std_mae=float(np.std([v['overall_mae'] for v in cv], ddof=1)),
                  **metrics(actual, pred, y.shape[1]))
    (folder/'metrics.json').write_text(json.dumps(result, indent=2))
    test_frame = frame.loc[test, ['date', 'origin_period', 'target_period']].reset_index(drop=True)
    for j in range(y.shape[1]):
        k = 5*(j+1)
        test_frame[f'actual_{k}min'] = actual[:, j]
        test_frame[f'predicted_{k}min'] = pred[:, j]
    test_frame.to_csv(folder/'predictions.csv', index=False)

    # Permutation importance: shuffle temporal feature values across test samples.
    # The scoring is the negative MAE averaged across all output horizons.
    rng = np.random.default_rng(args.seed)
    subset = rng.choice(np.where(test)[0], size=min(args.permutation_samples, int(test.sum())), replace=False)
    importance = permutation_importance(rf, x[subset], y[subset].ravel() if y.shape[1]==1 else y[subset],
                                        scoring='neg_mean_absolute_error',
                                        n_repeats=args.permutation_repeats,
                                        random_state=args.seed, n_jobs=args.jobs)
    fi = pd.DataFrame({'feature':FEATURES,
                       'permutation_mae_increase':importance.importances_mean,
                       'permutation_std':importance.importances_std,
                       'rf_impurity_importance':rf.feature_importances_})
    fi.to_csv(folder/'feature_importance.csv', index=False)
    plot_bars(fi, 'permutation_mae_increase', folder/'permutation_importance.png',
              f'{short} {model_name} permutation importance', 'Increase in MAE (Wi-Fi counts)')
    plot_bars(fi, 'rf_impurity_importance', folder/'rf_importance.png',
              f'{short} {model_name} RF importance', 'Impurity importance')

    # Associations with each prediction's actual target, averaged over horizons.
    assoc = []
    for j in range(y.shape[1]):
        for idx, name in enumerate(FEATURES):
            xx = x[test, idx]
            yy = actual[:, j]
            assoc.append(dict(feature=name, horizon_minutes=5*(j+1),
                              spearman_rho=float(pd.Series(xx).corr(pd.Series(yy), method='spearman')),
                              eta_squared=eta_squared(xx, yy)))
    associations = pd.DataFrame(assoc)
    associations.to_csv(folder/'feature_target_associations.csv', index=False)
    avg = associations.groupby('feature', as_index=False)[['spearman_rho','eta_squared']].mean()
    plot_bars(avg, 'spearman_rho', folder/'numeric_target_correlations.png',
              f'{short} {model_name} feature–target Spearman correlation', 'Spearman rho (mean across horizons)')
    plot_bars(avg, 'eta_squared', folder/'categorical_target_associations.png',
              f'{short} {model_name} feature–target eta squared', 'Eta squared (mean across horizons)')

    if model_name == 'RF-Direct-4':
        horizon_mae = np.mean(np.abs(actual-pred), axis=0)
        fig, ax = plt.subplots(figsize=(7, 4))
        ax.plot(np.arange(1,args.horizon+1)*5, horizon_mae, marker='o')
        ax.set(xlabel='Minutes ahead', ylabel='MAE (Wi-Fi counts)', title=f'{short} direct forecast error by horizon')
        fig.tight_layout(); fig.savefig(folder/'mae_by_horizon.png', dpi=160); plt.close(fig)
    hour = test_frame.target_period // 12
    by_hour = pd.DataFrame({'hour':hour, 'absolute_error':np.mean(np.abs(actual-pred), axis=1)}).groupby('hour', as_index=False).absolute_error.mean()
    by_hour.to_csv(folder/'mae_by_hour.csv', index=False)
    fig, ax = plt.subplots(figsize=(8,4)); ax.bar(by_hour.hour, by_hour.absolute_error)
    ax.set(xlabel='Forecast target hour', ylabel='MAE (Wi-Fi counts)', title=f'{short} {model_name} hourly error')
    fig.tight_layout(); fig.savefig(folder/'mae_by_hour.png', dpi=160); plt.close(fig)
    print(f'{short} {model_name}: held-out MAE={result["overall_mae"]:.3f}', flush=True)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cache-root', type=Path, default=Path('data/cache/wifi'))
    p.add_argument('--calendar-cache', type=Path, default=Path('data/experiments/daily_mlr/day_info_2_cache.json'))
    p.add_argument('--sensor-history', type=Path, default=Path('src/sensor_history.py'))
    p.add_argument('--output-dir', type=Path, default=Path('outputs/random_forest_paper/v1'))
    p.add_argument('--horizon', type=int, default=4)
    p.add_argument('--trees', type=int, default=200)
    p.add_argument('--max-depth', type=int, default=None)
    p.add_argument('--min-samples-leaf', type=int, default=2)
    p.add_argument('--jobs', type=int, default=-1)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--permutation-samples', type=int, default=2000)
    p.add_argument('--permutation-repeats', type=int, default=3)
    a = p.parse_args()
    if a.horizon < 1 or a.horizon > 12: p.error('--horizon must be between 1 and 12')
    calendar = load_calendar(a.calendar_cache)
    eligible = eligibility(a.sensor_history)
    stats = Counter()
    raw = pd.DataFrame.from_records(iter_rows(a.cache_root, calendar, eligible, SENSORS, stats))
    if raw.empty: raise SystemExit('No eligible Wi-Fi data found; check cache paths')
    print(f'Loaded {len(raw):,} records; {dict(stats)}', flush=True)
    a.output_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for sensor in SENSORS:
        for variant in ('RF-Paper', 'RF-Direct-4'):
            r = run_model(raw, sensor, variant, a)
            if r is not None: results.append(r)
    pd.DataFrame(results).to_csv(a.output_dir/'model_comparison.csv', index=False)
    print('Results:', a.output_dir)

if __name__ == '__main__':
    main()
