"""Standalone correlation, VIF, and permutation diagnostics for Katsura evaluator.

Regression coefficients are already exported by the evaluator as coefficients.csv.
"""
from pathlib import Path
import numpy as np
import pandas as pd


def run_diagnostics(model, source, feature_rows, predictions, output_dir, seed=42):
    """Uses held-out recursive forecast features; permutation is fixed-feature, not recursive."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    X = pd.DataFrame(feature_rows)[list(source.FEATURES)].reset_index(drop=True)
    pred = predictions.reset_index(drop=True)
    if len(X) != len(pred):
        raise ValueError('Diagnostic feature rows must match prediction rows')
    # Coefficients are already available in the evaluator's coefficients.csv.
    # Do not recalculate or duplicate them here.

    numeric = [c for c in getattr(source, 'NUMERIC', []) if c in X.columns]
    numeric_df = X[numeric].apply(pd.to_numeric, errors='coerce')
    numeric_df.corr().to_csv(out / 'numeric_correlations.csv')
    # High correlations and exact dependencies can make OLS coefficients unstable.
    corr = numeric_df.corr().abs()
    pairs = [{'feature_a': a, 'feature_b': b, 'abs_pearson_r': float(corr.loc[a, b])}
             for i, a in enumerate(numeric) for b in numeric[i+1:]
             if pd.notna(corr.loc[a, b])]
    pd.DataFrame(pairs, columns=['feature_a', 'feature_b', 'abs_pearson_r']).sort_values(
        'abs_pearson_r', ascending=False).to_csv(out / 'numeric_correlation_pairs.csv', index=False)

    # VIF: numerical columns only. Infinite for exact linear dependencies.
    from sklearn.linear_model import LinearRegression
    vif = []
    for col in numeric:
        others = [c for c in numeric if c != col]
        valid = numeric_df[[col] + others].dropna()
        if len(valid) < len(others) + 2 or valid[col].var() == 0:
            value = np.nan
        else:
            fit = LinearRegression().fit(valid[others], valid[col])
            r2 = fit.score(valid[others], valid[col])
            value = np.inf if r2 >= 1 - 1e-10 else 1 / (1 - r2)
        vif.append({'feature': col, 'vif': value})
    pd.DataFrame(vif).to_csv(out / 'numeric_vif.csv', index=False)

    # Grouped, fixed-feature permutation. Does not rerun recursive forecasts.
    groups = {c: [c] for c in source.FEATURES}
    lags = [c for c in source.FEATURES if c.startswith('lag_') or c in ('change_5', 'change_15', 'volatility_30')]
    if lags:
        groups['recent_crowding_group'] = lags
    weather = [c for c in ('temperature', 'rainfall') if c in source.FEATURES]
    if weather:
        groups['weather_group'] = weather
    calendar = [c for c in ('weekday', 'period', 'lecture_day', 'day_type', 'session') if c in source.FEATURES]
    if calendar:
        groups['calendar_group'] = calendar
    y = pred.actual_count.to_numpy(dtype=float)
    baseline = np.maximum(0, model.predict(X))
    baseline_mae = float(np.mean(np.abs(baseline - y)))
    rng = np.random.default_rng(seed)
    permutation = []
    for name, cols in groups.items():
        increases = []
        for _ in range(3):
            order = rng.permutation(len(X))
            altered = X.copy()
            altered.loc[:, cols] = X.iloc[order][cols].to_numpy()
            guess = np.maximum(0, model.predict(altered))
            increases.append(float(np.mean(np.abs(guess - y)) - baseline_mae))
        permutation.append({'feature_group': name, 'columns': ';'.join(cols),
                            'mae_increase': float(np.mean(increases)),
                            'mae_increase_std': float(np.std(increases)),
                            'baseline_fixed_feature_mae': baseline_mae})
    importance = pd.DataFrame(permutation).sort_values('mae_increase', ascending=False)
    importance.to_csv(out / 'permutation_importance_fixed_features.csv', index=False)

    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(max(6, len(numeric) * 0.7), max(5, len(numeric) * 0.65)))
        im = ax.imshow(numeric_df.corr().to_numpy(), vmin=-1, vmax=1, cmap='coolwarm')
        ax.set_xticks(range(len(numeric)), numeric, rotation=70, ha='right')
        ax.set_yticks(range(len(numeric)), numeric)
        fig.colorbar(im, ax=ax, label='Pearson correlation')
        fig.tight_layout()
        fig.savefig(out / 'correlation_heatmap.png', dpi=160)
        plt.close(fig)
        top = importance.head(15).iloc[::-1]
        fig, ax = plt.subplots(figsize=(9, max(4, len(top) * 0.37)))
        ax.barh(top.feature_group, top.mae_increase)
        ax.set_xlabel('Increase in MAE after permutation (people)')
        ax.set_title('Fixed-feature permutation importance (not recursive)')
        fig.tight_layout()
        fig.savefig(out / 'permutation_importance.png', dpi=160)
        plt.close(fig)
    except ImportError:
        print('matplotlib unavailable; CSV diagnostics saved without PNG plots')
    print('Diagnostics saved in', out.resolve())
    print('Note: permutation is fixed-feature, NOT full recursive permutation importance.')
    print('Note: lag changes are exact linear combinations of lag values; OLS coefficients may be non-unique.')


def main():
    """Run diagnostics independently using an existing evaluation's predictions CSV.

    Rebuilds the exact recursive feature inputs from saved forecast values; it
    does NOT rerun forecasts or require an evaluation_features.csv file.
    """
    import argparse
    import joblib
    from evaluate_regression_ols import (
        load_source, model_mode, make_index, make_features,
    )

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument('--model-type', required=True,
                        choices=['day-type', 'matching-all', 'matching-latest'])
    parser.add_argument('--source', required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--history', required=True)
    parser.add_argument('--test', required=True)
    parser.add_argument('--predictions', required=True,
                        help='Existing individual_predictions.csv from the evaluator')
    parser.add_argument('--output-dir', default='reports/diagnostics')
    parser.add_argument('--seed', type=int, default=42)
    args = parser.parse_args()

    src = load_source(args.source)
    bundle = joblib.load(args.model)
    mode = model_mode(src, bundle, args.model_type)
    model = bundle['model']
    history = src.read_csv(args.history, True)
    test = src.read_csv(args.test, True)
    if history.empty or test.empty:
        parser.error('History and test must both contain observations')
    combined = pd.concat([history, test], ignore_index=True)
    if combined.duplicated(['sensor_id', 'timestamp']).any():
        raise ValueError('Duplicate sensor/timestamp in combined history and test')
    by_sensor = {sid: group.sort_values('timestamp')
                 for sid, group in combined.groupby('sensor_id')}
    test_rows = {
        sid: group.set_index('timestamp', drop=False)
        for sid, group in test.groupby('sensor_id')
    }
    predictions = pd.read_csv(args.predictions)
    required = {'sensor_id', 'origin', 'timestamp', 'predicted_count', 'actual_count'}
    missing = required - set(predictions.columns)
    if missing:
        raise ValueError(f'Predictions CSV is missing columns: {sorted(missing)}')
    predictions['origin'] = pd.to_datetime(predictions['origin'])
    predictions['timestamp'] = pd.to_datetime(predictions['timestamp'])
    if predictions.duplicated(['sensor_id', 'origin', 'timestamp']).any():
        raise ValueError('Duplicate prediction rows for the same sensor/origin/timestamp')

    # Preserve the CSV's row order so features align with actual_count exactly.
    feature_rows = [None] * len(predictions)
    predictions = predictions.reset_index(drop=True)
    for (sid, origin), group in predictions.groupby(['sensor_id', 'origin'], sort=False):
        if sid not in by_sensor or sid not in test_rows:
            raise ValueError(f'Sensor {sid!r} missing from history/test')
        past = by_sensor[sid].loc[by_sensor[sid]['timestamp'] <= origin]
        counts, auxiliary = make_index(src, past, mode)
        for idx, record in group.sort_values('timestamp').iterrows():
            ts = record['timestamp']
            if ts not in test_rows[sid].index:
                raise ValueError(f'Test timestamp missing for {sid} at {ts}')
            row = test_rows[sid].loc[ts]
            features = make_features(src, row, counts, auxiliary, mode)
            feature_rows[idx] = features
            # Reuse the SAVED recursive prediction, not the observed future count.
            counts[(sid, ts)] = float(record['predicted_count'])
    if any(row is None for row in feature_rows):
        raise ValueError('Could not reconstruct features for every prediction')
    print(f'Reconstructed {len(feature_rows):,} feature rows from saved predictions.')
    run_diagnostics(model, src, feature_rows, predictions, args.output_dir, seed=args.seed)


if __name__ == '__main__':
    main()
