"""Plot cafeteria classifier performance and diagnose class imbalance.

Run from the project root after train_cafeteria_classifiers.py:
    pip install pandas numpy matplotlib
    python cafeteria_crowding/plot_results.py --input-dir ./outputs/cafeteria_models

Optional:
    python cafeteria_crowding/plot_results.py --input-dir ./outputs/cafeteria_models --output-dir ./outputs/cafeteria_plots

Reads model_metrics.csv and model_predictions.csv from --input-dir.
Only TEST results are plotted. Class balance is counted once per unique
(date, target_sensor, cutoff), not once for every trained model.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

METRICS = ['balanced_accuracy', 'precision', 'recall', 'f1', 'roc_auc']
MODEL_NAMES = {
    'A_Baseline': 'A: Baseline',
    'B_Entrance': 'B: Entrance',
    'C_NonCafeteria': 'C: Non-cafeteria',
    'D_OwnMorning': 'D: Own morning',
    'E_OtherFeatures': 'E: Other features',
}


def sort_cutoff(v):
    try:
        h, m = str(v).split(':')[:2]
        return int(h) * 60 + int(m)
    except (ValueError, IndexError):
        return 99999


def safe_name(v):
    return re.sub(r'[^a-zA-Z0-9_-]+', '_', str(v))


def setup_plot():
    plt.rcParams.update({'font.size': 10, 'axes.spines.top': False,
                         'axes.spines.right': False, 'figure.dpi': 130,
                         'savefig.dpi': 170})


def plot_metric_lines(df, sensor, out):
    cutoffs = sorted(df.cutoff.unique(), key=sort_cutoff)
    models = sorted(df.model.unique())
    x = np.arange(len(cutoffs))
    fig, axes = plt.subplots(2, 3, figsize=(15, 9), constrained_layout=True)
    for ax, metric in zip(axes.flat, METRICS):
        for model in models:
            subset = df[df.model.eq(model)].set_index('cutoff').reindex(cutoffs)
            ax.plot(x, subset[metric].to_numpy(dtype=float), marker='o',
                    linewidth=1.8, label=MODEL_NAMES.get(model, model))
        ax.set_xticks(x, cutoffs)
        ax.set_ylim(0, 1.03)
        ax.set_title(metric.replace('_', ' ').upper())
        ax.set_ylabel('Score')
        ax.grid(axis='y', alpha=.25)
    axes.flat[5].axis('off')
    handles, labels = axes.flat[0].get_legend_handles_labels()
    axes.flat[5].legend(handles, labels, loc='center', frameon=False, fontsize=10)
    fig.suptitle(f'{sensor.upper()} — TEST metrics by morning cutoff', fontsize=16)
    fig.savefig(out / f'{safe_name(sensor)}_metrics_by_cutoff.png')
    plt.close(fig)


def plot_heatmap(df, sensor, out):
    cutoffs = sorted(df.cutoff.unique(), key=sort_cutoff)
    models = sorted(df.model.unique())
    fig, axes = plt.subplots(1, len(METRICS), figsize=(19, 5), constrained_layout=True)
    for ax, metric in zip(axes, METRICS):
        matrix = df.pivot_table(index='model', columns='cutoff', values=metric, aggfunc='first')
        matrix = matrix.reindex(index=models, columns=cutoffs)
        values = matrix.to_numpy(dtype=float)
        img = ax.imshow(np.ma.masked_invalid(values), vmin=0, vmax=1, cmap='viridis', aspect='auto')
        ax.set_xticks(range(len(cutoffs)), cutoffs)
        ax.set_yticks(range(len(models)), [MODEL_NAMES.get(m, m) for m in models], fontsize=9)
        ax.set_title(metric.replace('_', ' ').upper())
        for r in range(len(models)):
            for c in range(len(cutoffs)):
                v = values[r, c]
                if np.isfinite(v):
                    ax.text(c, r, f'{v:.2f}', ha='center', va='center',
                            color='black' if v > .72 else 'white', fontsize=9)
        fig.colorbar(img, ax=ax, shrink=.65)
    fig.suptitle(f'{sensor.upper()} — TEST score heatmaps', fontsize=15)
    fig.savefig(out / f'{safe_name(sensor)}_metric_heatmaps.png')
    plt.close(fig)


def class_balance(pred):
    required = {'date', 'target_sensor', 'cutoff', 'model', 'split', 'actual'}
    missing = required - set(pred.columns)
    if missing:
        raise ValueError(f'model_predictions.csv is missing columns: {sorted(missing)}')
    p = pred[pred['split'].astype(str).str.lower().eq('test')].copy()
    if p.empty:
        raise ValueError('No TEST predictions found in model_predictions.csv')
    p['actual'] = pd.to_numeric(p['actual'], errors='coerce')
    if not p.actual.dropna().isin([0, 1]).all():
        raise ValueError('actual must contain only binary 0/1 labels')
    # Verify that the same day has the same actual label for all models.
    keys = ['target_sensor', 'cutoff', 'date']
    disagreements = p.groupby(keys, dropna=False)['actual'].nunique(dropna=False)
    if (disagreements > 1).any():
        raise ValueError('Actual labels disagree across models for the same sensor/cutoff/date')
    unique = p.drop_duplicates(keys).dropna(subset=['actual'])
    g = unique.groupby(['target_sensor', 'cutoff'], sort=False)['actual']
    balance = g.agg(n='count', above_average='sum').reset_index()
    balance['above_average'] = balance['above_average'].astype(int)
    balance['below_or_equal'] = balance['n'] - balance['above_average']
    balance['above_pct'] = 100 * balance['above_average'] / balance['n']
    balance['below_pct'] = 100 - balance['above_pct']
    balance['majority_class_accuracy'] = balance[['above_average', 'below_or_equal']].max(axis=1) / balance['n']
    balance['always_above_balanced_accuracy'] = np.where(
        (balance['above_average'] > 0) & (balance['below_or_equal'] > 0), .5, np.nan)
    return balance


def plot_balance(balance, out):
    sensors = sorted(balance.target_sensor.unique())
    fig, axes = plt.subplots(1, len(sensors), figsize=(max(7, len(sensors) * 6), 5),
                             squeeze=False, constrained_layout=True)
    for ax, sensor in zip(axes.flat, sensors):
        s = balance[balance.target_sensor.eq(sensor)].sort_values('cutoff', key=lambda x: x.map(sort_cutoff))
        x = np.arange(len(s))
        ax.bar(x, s.below_pct, label='Below/equal average (0)')
        ax.bar(x, s.above_pct, bottom=s.below_pct, label='Above average (1)')
        for j, row in enumerate(s.itertuples()):
            ax.text(j, row.below_pct / 2, str(row.below_or_equal), ha='center', va='center', color='white', fontweight='bold')
            ax.text(j, row.below_pct + row.above_pct / 2, str(row.above_average), ha='center', va='center', color='white', fontweight='bold')
        ax.set_xticks(x, s.cutoff)
        ax.set_ylim(0, 108)
        ax.set_ylabel('Share of test days (%)')
        ax.set_title(f'{sensor.upper()} — class balance (n={int(s.n.iloc[0])})')
    axes.flat[-1].legend(loc='upper right', fontsize=9)
    fig.suptitle('TEST class imbalance — counts shown inside bars', fontsize=15)
    fig.savefig(out / 'test_class_balance.png')
    plt.close(fig)


def plot_accuracy_vs_majority(metrics, balance, out):
    merged = metrics.merge(balance[['target_sensor', 'cutoff', 'majority_class_accuracy']],
                           on=['target_sensor', 'cutoff'], how='left')
    sensors = sorted(merged.target_sensor.unique())
    fig, axes = plt.subplots(1, len(sensors), figsize=(max(8, 7 * len(sensors)), 5),
                             squeeze=False, constrained_layout=True)
    for ax, sensor in zip(axes.flat, sensors):
        s = merged[merged.target_sensor.eq(sensor)]
        cutoffs = sorted(s.cutoff.unique(), key=sort_cutoff)
        models = sorted(s.model.unique())
        x = np.arange(len(cutoffs))
        width = .8 / len(models)
        for j, model in enumerate(models):
            z = s[s.model.eq(model)].set_index('cutoff').reindex(cutoffs)
            ax.bar(x - .4 + width * (j + .5), z.balanced_accuracy, width,
                   label=MODEL_NAMES.get(model, model))
        ax.axhline(.5, linestyle='--', color='gray', linewidth=1, label='Chance-level balanced accuracy')
        ax.set_xticks(x, cutoffs)
        ax.set_ylim(0, 1.05)
        ax.set_ylabel('TEST balanced accuracy')
        ax.set_title(sensor.upper())
        ax.grid(axis='y', alpha=.2)
    handles, labels = axes.flat[-1].get_legend_handles_labels()
    fig.legend(handles, labels, loc='lower center', ncol=3, bbox_to_anchor=(.5, -.08))
    fig.suptitle('Balanced accuracy (not inflated by majority-class frequency)', fontsize=14)
    fig.savefig(out / 'balanced_accuracy_comparison.png', bbox_inches='tight')
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--input-dir', type=Path, default=Path('outputs/cafeteria_models'))
    parser.add_argument('--output-dir', type=Path, default=None)
    args = parser.parse_args()
    inp = args.input_dir
    out = args.output_dir or inp / 'plots'
    out.mkdir(parents=True, exist_ok=True)
    metrics = pd.read_csv(inp / 'model_metrics.csv')
    pred = pd.read_csv(inp / 'model_predictions.csv')
    required = {'target_sensor', 'cutoff', 'model', 'split', *METRICS}
    missing = required - set(metrics.columns)
    if missing:
        raise ValueError(f'model_metrics.csv missing columns: {sorted(missing)}')
    metrics = metrics[metrics['split'].astype(str).str.lower().eq('test')].copy()
    if metrics.empty:
        raise ValueError('No TEST metrics found')
    for col in METRICS:
        metrics[col] = pd.to_numeric(metrics[col], errors='coerce')
    balance = class_balance(pred)
    balance.sort_values(['target_sensor', 'cutoff']).to_csv(out / 'test_class_balance.csv', index=False)
    setup_plot()
    for sensor in sorted(metrics.target_sensor.unique()):
        subset = metrics[metrics.target_sensor.eq(sensor)]
        plot_metric_lines(subset, sensor, out)
        plot_heatmap(subset, sensor, out)
    plot_balance(balance, out)
    plot_accuracy_vs_majority(metrics, balance, out)
    print('\nTEST CLASS BALANCE (counted once per date, not per model)')
    print(balance[['target_sensor', 'cutoff', 'n', 'below_or_equal', 'above_average',
                   'above_pct', 'majority_class_accuracy']].to_string(index=False,
                   formatters={'above_pct': '{:.1f}%'.format,
                               'majority_class_accuracy': '{:.1%}'.format}))
    print('\nTEST BALANCED ACCURACY')
    pivot = metrics.pivot_table(index=['target_sensor', 'model'], columns='cutoff',
                                values='balanced_accuracy', aggfunc='first')
    print(pivot.to_string(float_format=lambda v: f'{v:.3f}'))
    print('\nInterpretation: majority-class accuracy can be high when classes are imbalanced;')
    print('balanced accuracy gives equal weight to above-average and below/equal-average recall.')
    print('ROC-AUC is undefined for a test group containing only one actual class.')
    print(f'\nSaved plots and class-balance CSV to: {out.resolve()}')


if __name__ == '__main__':
    main()
