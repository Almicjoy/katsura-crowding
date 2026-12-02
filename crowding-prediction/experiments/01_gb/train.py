"""Direct multi-horizon Poisson gradient-boosting model for 5-minute Wi-Fi crowding counts (v3).

Why this replaces the interaction-MLR version
---------------------------------------------
* Direct forecasting: one model per horizon step (5..60 min). Each model sees only
  OBSERVED counts at the forecast origin, so there is no recursion, no error
  compounding and no hourly "sawtooth" drift.
* Multiplicative: Poisson (log-link) loss on counts divided by each sensor's mean
  level. A holiday scales the whole day down instead of subtracting a fixed amount,
  and sensors with very different sizes share what they learn.
* Calendar-aware profiles: leave-one-day-out average count for the target time by
  (sensor, day_type, period) and by (sensor, lecture_day, weekday-if-class-day, period).
  Weekday holidays therefore inherit a holiday/non-class shape instead of a Tuesday shape.
* "Running hot/cold" ratio: recent counts at the origin divided by the usual profile.
* Same-time-last-week count, plus a flag saying whether last week had the same day_type.
* Trees learn sensor x weekday x time-of-day x day_type interactions on their own
  (class-change spikes, session effects, phase/semester shifts).

Usage:
    python crowding_gbm_direct.py train   --history data/historical.csv --model models/gbm_v1.joblib
    python crowding_gbm_direct.py predict --history data/historical.csv --future data/future.csv \
        --model models/gbm_v1.joblib --output predictions.csv

Required columns: timestamp, sensor_id, temperature, rainfall, lecture_day, session, day_type
(+ count in the history). Optional: phase, semester (missing -> "none").
The future CSV must hold exactly 12 consecutive five-minute rows per sensor, starting
right after that sensor's last historical row.
"""
from __future__ import annotations

import argparse
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

VERSION = 'gbm_direct_v1'
HORIZON = 12
FREQ = pd.Timedelta(minutes=5)
WEEK = pd.Timedelta(days=7)
WEEK_STEPS = 7 * 288
NLAG = 6          # individual lags used as features
NROLL = 12        # window for the one-hour mean
EPS = 0.05        # in sensor-normalised units
SMOOTH = 5        # centred smoothing window (periods) for profiles / last-week feature

STR_CATS = ['sensor_id', 'day_type', 'session', 'phase', 'semester']
REQUIRED = ['timestamp', 'sensor_id', 'temperature', 'rainfall', 'lecture_day', 'session', 'day_type']
OPTIONAL = ['phase', 'semester']
PROFILE_KEYS = {
    'p1': ['sensor_id', 'day_type', 'period'],
    'p2': ['sensor_id', 'lecture_day', 'wd2', 'period'],   # wd2 = weekday on class days, -1 otherwise
}
FEATURES = (['sensor', 'weekday', 'day_type', 'session', 'phase', 'semester', 'lecture_day',
             'period', 'temperature', 'rainfall', 'prof1', 'prof2', 'lw', 'lw_same_type']
            + [f'lag{j}' for j in range(NLAG)] + ['mean6', 'mean12', 'ratio6'])
CATEGORICAL = ['sensor', 'weekday', 'day_type', 'session', 'phase', 'semester', 'lecture_day']
LAG0 = FEATURES.index('lag0')


# --------------------------------------------------------------------------- #
# Data loading
# --------------------------------------------------------------------------- #
def clean_session(s):
    """Session as a string category. Missing/blank -> 'none'; 1.0 -> '1'."""
    num = pd.to_numeric(s, errors='coerce')
    txt = s.astype('string').str.strip()
    fmt = num.map(lambda v: str(int(v)) if pd.notna(v) and float(v).is_integer() else str(v))
    out = fmt.where(num.notna(), txt).fillna('none').astype(str)
    return out.replace({'': 'none'})


def read_csv(path, observed):
    df = pd.read_csv(path)
    required = REQUIRED + (['count'] if observed else [])
    missing = set(required) - set(df.columns)
    if missing:
        raise ValueError(f'{path}: missing columns {sorted(missing)}')
    df['timestamp'] = pd.to_datetime(df['timestamp'])
    if df['timestamp'].dt.tz is not None:
        df['timestamp'] = df['timestamp'].dt.tz_convert('Asia/Tokyo').dt.tz_localize(None)
    if (df['timestamp'].dt.minute % 5 != 0).any() or (df['timestamp'].dt.second != 0).any():
        raise ValueError('All timestamps must align to exact five-minute boundaries')
    df['sensor_id'] = df['sensor_id'].astype(str)
    if df['day_type'].isna().any() or df['day_type'].astype(str).str.strip().eq('').any():
        raise ValueError(f'{path}: day_type must be nonempty on every row')
    df['day_type'] = df['day_type'].astype(str).str.strip()
    df['session'] = clean_session(df['session'])
    for col in OPTIONAL:
        if col not in df.columns:
            df[col] = 'none'
        df[col] = df[col].astype('string').str.strip().fillna('none').replace({'': 'none'}).astype(str)
    for col in ['temperature', 'rainfall', 'lecture_day'] + (['count'] if observed else []):
        df[col] = pd.to_numeric(df[col], errors='coerce')
    if df['lecture_day'].isna().any() or (~df['lecture_day'].isin([0, 1])).any():
        raise ValueError('lecture_day must be 0 or 1 on every row (empty lecture_day found?)')
    df['lecture_day'] = df['lecture_day'].astype(int)
    if observed:
        if df['count'].isna().any() or (df['count'] < 0).any():
            raise ValueError('Historical counts must be nonnegative and nonmissing')
        df = df.rename(columns={'count': 'y'})
    if df.duplicated(['sensor_id', 'timestamp']).any():
        raise ValueError(f'{path}: duplicate sensor/timestamp rows')
    keep = REQUIRED + OPTIONAL + (['y'] if observed else [])
    return df[keep].sort_values(['sensor_id', 'timestamp']).reset_index(drop=True)


def add_time_cols(M):
    M['period'] = ((M['timestamp'].dt.hour * 60 + M['timestamp'].dt.minute) // 5).astype(np.int64)
    M['weekday'] = M['timestamp'].dt.weekday.astype(np.int64)
    M['wd2'] = np.where(M['lecture_day'] == 1, M['weekday'], -1).astype(np.int64)


def take(arr, idx):
    """arr[idx] with NaN for out-of-range indices."""
    out = np.full(idx.shape, np.nan, dtype=np.float32)
    ok = (idx >= 0) & (idx < arr.shape[0])
    out[ok] = arr[idx[ok]]
    return out


def smooth_rows(H, win=SMOOTH):
    """Centred rolling mean of y along each sensor's five-minute grid, returned per row."""
    out = np.empty(len(H))
    ts = H['timestamp']
    for sid, idx in H.groupby('sensor_id').indices.items():
        t = ts.iloc[idx]
        pos = ((t - t.min()) // FREQ).to_numpy().astype(np.int64)
        d = np.full(int(pos.max()) + 1, np.nan)
        d[pos] = H['y'].to_numpy()[idx]
        sm = pd.Series(d).rolling(win, center=True, min_periods=1).mean().to_numpy()
        out[idx] = sm[pos]
    return out


def fit_tables(H):
    H = H.copy()
    add_time_cols(H)
    ysm = smooth_rows(H)
    H['ysm'] = ysm
    tables = {}
    for name, keys in PROFILE_KEYS.items():
        t = H.groupby(keys)['ysm'].agg(['sum', 'count']).reset_index()
        t.columns = keys + [f'{name}_s', f'{name}_n']
        tables[name] = t
    return tables, ysm


# --------------------------------------------------------------------------- #
# Feature construction
# --------------------------------------------------------------------------- #
class Prepared:
    """Rows (history + any future rows) with profiles, encodings and dense per-sensor series.

    loo: optional array (raw units, aligned with M) of each row's own smoothed value;
    it is subtracted from that row's profile so training rows never see their own day.
    """

    def __init__(self, M, bundle, loo=None):
        M = M.reset_index(drop=True).copy()
        if 'y' not in M:
            M['y'] = np.nan
        add_time_cols(M)
        scales = bundle['scales']
        unseen = sorted(set(M['sensor_id']) - set(scales))
        if unseen:
            warnings.warn(f'Sensors not seen in training: {unseen}; using the median sensor scale.')
        scale = M['sensor_id'].map(scales).fillna(float(np.median(list(scales.values())))).to_numpy(float)
        for name, keys in PROFILE_KEYS.items():
            M = M.merge(bundle['tables'][name], how='left', on=keys)
        prof = {}
        for name in PROFILE_KEYS:
            s = M[f'{name}_s'].to_numpy(float)
            n = M[f'{name}_n'].to_numpy(float)
            if loo is not None:
                has = ~np.isnan(loo)
                s = s - np.where(has, loo, 0.0)
                n = n - has.astype(float)
            with np.errstate(invalid='ignore', divide='ignore'):
                p = np.where(n > 0, s / np.maximum(n, 1), np.nan)
            prof[name] = p / scale
        self.M = M
        self.scale = scale
        self.yn = M['y'].to_numpy(float) / scale
        cats = {c: M[c].astype(str).map(bundle['maps'][c]).to_numpy(float) for c in STR_CATS}
        self.cov = {
            'sensor': cats['sensor_id'], 'day_type': cats['day_type'], 'session': cats['session'],
            'phase': cats['phase'], 'semester': cats['semester'],
            'weekday': M['weekday'].to_numpy(float), 'lecture_day': M['lecture_day'].to_numpy(float),
            'period': M['period'].to_numpy(float),
            'temperature': M['temperature'].to_numpy(float), 'rainfall': M['rainfall'].to_numpy(float),
            'prof1': prof['p1'], 'prof2': prof['p2'],
        }
        self.sid = M['sensor_id'].to_numpy()
        self.pos = np.zeros(len(M), dtype=np.int64)
        self.dense = {}
        ts = M['timestamp']
        for sid, idx in M.groupby('sensor_id').indices.items():
            t = ts.iloc[idx]
            pos = ((t - t.min()) // FREQ).to_numpy().astype(np.int64)
            n = int(pos.max()) + 1
            y = np.full(n, np.nan, np.float32)
            p1 = np.full(n, np.nan, np.float32)
            dt = np.full(n, np.nan, np.float32)
            y[pos] = self.yn[idx]
            p1[pos] = prof['p1'][idx]
            dt[pos] = cats['day_type'][idx]
            ysm = pd.Series(y).rolling(SMOOTH, center=True, min_periods=1).mean().to_numpy(np.float32)
            self.pos[idx] = pos
            self.dense[sid] = {'y': y, 'p1': p1, 'dt': dt, 'ysm': ysm}

    def build(self, h, rows):
        """Feature matrix for targets at M-row positions `rows`, forecast h steps ahead.

        Only counts at or before the origin (target - h steps) are used.
        """
        rows = np.asarray(rows, dtype=np.int64)
        X = np.full((len(rows), len(FEATURES)), np.nan, dtype=np.float32)
        col = {f: i for i, f in enumerate(FEATURES)}
        sid_arr = self.sid[rows]
        for sid in np.unique(sid_arr):
            sel = np.where(sid_arr == sid)[0]
            r = rows[sel]
            d = self.dense[sid]
            p = self.pos[r]
            o = p - h
            lags = np.column_stack([take(d['y'], o - j) for j in range(NROLL)])
            plags = np.column_stack([take(d['p1'], o - j) for j in range(NLAG)])
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', RuntimeWarning)
                mean6 = np.nanmean(lags[:, :NLAG], axis=1)
                mean12 = np.nanmean(lags, axis=1)
                pmean = np.nanmean(plags, axis=1)
            lw = take(d['ysm'], p - WEEK_STEPS)
            dt_lw = take(d['dt'], p - WEEK_STEPS)
            dt_t = self.cov['day_type'][r]
            same = np.where(np.isnan(lw) | np.isnan(dt_lw) | np.isnan(dt_t), np.nan,
                            (dt_lw == dt_t).astype(np.float32))
            for f in ('sensor', 'weekday', 'day_type', 'session', 'phase', 'semester', 'lecture_day',
                      'period', 'temperature', 'rainfall', 'prof1', 'prof2'):
                X[sel, col[f]] = self.cov[f][r]
            for j in range(NLAG):
                X[sel, col[f'lag{j}']] = lags[:, j]
            X[sel, col['mean6']] = mean6
            X[sel, col['mean12']] = mean12
            X[sel, col['ratio6']] = (mean6 + EPS) / (pmean + EPS)
            X[sel, col['lw']] = lw
            X[sel, col['lw_same_type']] = same
        return X


# --------------------------------------------------------------------------- #
# Training / forecasting
# --------------------------------------------------------------------------- #
def check_bundle(bundle):
    if bundle.get('version') != VERSION or list(bundle.get('features', [])) != FEATURES:
        raise ValueError(f'Model was not trained by this script version ({VERSION}); retrain.')


def fit_bundle(hist, max_iter, learning_rate, max_leaf_nodes, min_samples_leaf, max_rows, seed=0):
    hist = hist.reset_index(drop=True)
    scales = hist.groupby('sensor_id')['y'].mean().clip(lower=0.1).to_dict()
    maps = {c: {v: i for i, v in enumerate(sorted(hist[c].astype(str).unique()))} for c in STR_CATS}
    for c, m in maps.items():
        if len(m) > 250:
            raise ValueError(f'{c} has {len(m)} distinct values; categorical limit is 250.')
    tables, ysm = fit_tables(hist)
    bundle = {'version': VERSION, 'features': FEATURES, 'scales': scales, 'maps': maps, 'tables': tables,
              'models': {}, 'params': {'max_iter': max_iter, 'learning_rate': learning_rate,
                                       'max_leaf_nodes': max_leaf_nodes, 'min_samples_leaf': min_samples_leaf,
                                       'max_rows': max_rows}}
    P = Prepared(hist, bundle, loo=ysm)
    rows = np.arange(len(P.M))
    if len(rows) > max_rows:
        rows = np.sort(np.random.default_rng(seed).choice(rows, max_rows, replace=False))
    mask = [f in CATEGORICAL for f in FEATURES]
    for h in range(1, HORIZON + 1):
        X = P.build(h, rows)
        y = P.yn[rows]
        keep = ~np.isnan(X[:, LAG0])
        if keep.sum() < 100:
            raise ValueError(f'Only {int(keep.sum())} usable training rows for horizon {h}.')
        model = HistGradientBoostingRegressor(
            loss='poisson', learning_rate=learning_rate, max_iter=max_iter,
            max_leaf_nodes=max_leaf_nodes, min_samples_leaf=min_samples_leaf, l2_regularization=1.0,
            categorical_features=mask, early_stopping=False, random_state=seed)
        model.fit(X[keep], y[keep])
        bundle['models'][h] = model
        pred = model.predict(X[keep]) * P.scale[rows][keep]
        mae = float(np.mean(np.abs(pred - y[keep] * P.scale[rows][keep])))
        print(f'  horizon {h * 5:>2} min: {int(keep.sum()):,} rows, in-sample MAE {mae:.2f}', flush=True)
    return bundle


def forecast_origins(bundle, M, origins):
    """Forecast HORIZON steps from each (sensor_id, origin_timestamp).

    M must contain every row from the history through the last forecast target (covariates
    such as day_type/weather for the future rows; y may be NaN there). Returns an array of
    shape (len(origins), HORIZON) in raw counts; NaN where the origin count is missing.
    """
    P = Prepared(M, bundle)
    key = pd.Series(np.arange(len(P.M)), index=pd.MultiIndex.from_arrays([P.M['sensor_id'], P.M['timestamp']]))
    sids = [o[0] for o in origins]
    ots = pd.DatetimeIndex([o[1] for o in origins])
    out = np.full((len(origins), HORIZON), np.nan)
    for h in range(1, HORIZON + 1):
        rows = key.reindex(pd.MultiIndex.from_arrays([sids, ots + h * FREQ])).to_numpy()
        if np.isnan(rows).any():
            raise ValueError(f'Missing covariate rows for horizon {h * 5} min.')
        rows = rows.astype(np.int64)
        X = P.build(h, rows)
        pred = np.maximum(bundle['models'][h].predict(X) * P.scale[rows], 0.0)
        pred[np.isnan(X[:, LAG0])] = np.nan
        out[:, h - 1] = pred
    return out


def train(args):
    hist = read_csv(args.history, True)
    print(f'Training {HORIZON} direct models on {len(hist):,} rows, {hist.sensor_id.nunique()} sensors...')
    bundle = fit_bundle(hist, args.max_iter, args.learning_rate, args.max_leaf_nodes,
                        args.min_samples_leaf, args.max_rows)
    Path(args.model).parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, args.model)
    print('Note: in-sample MAE is not a valid estimate of forecasting performance; use the evaluator.')
    print(f'Saved model: {args.model}')


def predict(args):
    bundle = joblib.load(args.model)
    check_bundle(bundle)
    hist = read_csv(args.history, True)
    future = read_csv(args.future, False)
    for col in STR_CATS:
        unseen = sorted(set(future[col].astype(str)) - set(bundle['maps'][col]))
        if unseen:
            warnings.warn(f'Future file has {col} values not seen in training: {unseen}.')
    origins, groups = [], []
    for sid, group in future.groupby('sensor_id', sort=False):
        group = group.sort_values('timestamp')
        if len(group) != HORIZON:
            raise ValueError(f'{sid}: expected exactly {HORIZON} future rows, got {len(group)}')
        last = hist.loc[hist.sensor_id == sid, 'timestamp'].max()
        if pd.isna(last):
            raise ValueError(f'No history for sensor {sid}')
        rows = list(group.itertuples(index=False))
        if rows[0].timestamp != last + FREQ:
            raise ValueError(f'{sid}: first forecast must be {last + FREQ}, got {rows[0].timestamp}')
        if any(rows[j].timestamp != rows[0].timestamp + j * FREQ for j in range(HORIZON)):
            raise ValueError(f'{sid}: future timestamps must be consecutive five-minute periods')
        origins.append((sid, last))
        groups.append(rows)
    recent = hist[hist['timestamp'] >= hist['timestamp'].max() - pd.Timedelta(days=9)]
    M = pd.concat([recent, future], ignore_index=True)
    preds = forecast_origins(bundle, M, origins)
    if np.isnan(preds).any():
        bad = [o[0] for o, p in zip(origins, preds) if np.isnan(p).any()]
        raise ValueError(f'Missing the latest observed count for sensors: {bad}')
    outputs = []
    for (sid, _), rows, p in zip(origins, groups, preds):
        for step, (row, pred) in enumerate(zip(rows, p), start=1):
            outputs.append({
                'sensor_id': sid, 'timestamp': row.timestamp, 'step': step,
                'predicted_count': round(float(pred), 2),
                'predicted_count_rounded': int(np.floor(pred + 0.5)),
                'day_type': row.day_type, 'session': row.session,
                'forecast_temperature': row.temperature, 'forecast_rainfall': row.rainfall,
            })
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    out = pd.DataFrame(outputs)
    out.to_csv(args.output, index=False)
    print(f'Saved {len(out)} forecasts to {args.output}')
    print(out.to_string(index=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    a = sub.add_parser('train')
    a.add_argument('--history', required=True)
    a.add_argument('--model', default='models/crowding_gbm_direct.joblib')
    a.add_argument('--max-iter', type=int, default=300, help='Boosting rounds per horizon')
    a.add_argument('--learning-rate', type=float, default=0.08)
    a.add_argument('--max-leaf-nodes', type=int, default=31)
    a.add_argument('--min-samples-leaf', type=int, default=50)
    a.add_argument('--max-rows', type=int, default=800_000, help='Random training-row cap per horizon')
    b = sub.add_parser('predict')
    b.add_argument('--history', required=True)
    b.add_argument('--future', required=True)
    b.add_argument('--model', default='models/crowding_gbm_direct.joblib')
    b.add_argument('--output', default='predictions.csv')
    args = parser.parse_args()
    {'train': train, 'predict': predict}[args.command](args)


if __name__ == '__main__':
    main()