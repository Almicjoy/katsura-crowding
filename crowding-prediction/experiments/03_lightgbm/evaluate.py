#!/usr/bin/env python3
"""Evaluate Experiment 3 test forecasts by horizon and ACTUAL crowding level.

Run:
python experiments/03_lightgbm/evaluate.py --input-dir outputs/lightgbm

Reads each sensor's test_predictions.csv; does NOT retrain models.
Bias = predicted - actual (negative means underprediction).
Crowding bins use ACTUAL counts, so are retrospective diagnostics, not deployable rules.
"""
from __future__ import annotations
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

MODELS = {
    "H1": "predicted_h1",
    "LightGBM no H1": "predicted_no_h1",
    "LightGBM + H1": "predicted_with_h1",
}
HORIZON_EDGES = [-0.01, 30, 60, 120, 240, 480, np.inf]
HORIZON_LABELS = ["0–30m", "30–60m", "1–2h", "2–4h", "4–8h", "8h+"]
CROWD_EDGES = [-0.01, 25, 50, 100, 200, 300, 400, np.inf]
CROWD_LABELS = ["0–25", "25–50", "50–100", "100–200", "200–300", "300–400", "400+"]
THRESHOLDS = [0, 50, 100, 200, 300, 400]


def aggregate(df, group_cols):
    out = []
    for keys, group in df.groupby(group_cols, observed=True, sort=False):
        keys = keys if isinstance(keys, tuple) else (keys,)
        for name, col in MODELS.items():
            valid = group[["actual", col, "weight"]].dropna()
            if valid.empty:
                continue
            error = valid[col].to_numpy(float) - valid.actual.to_numpy(float)
            w = valid.weight.to_numpy(float)
            out.append(dict(zip(group_cols, [str(k) for k in keys])) |
                       {"model": name, "n_forecasts": len(valid),
                        "n_days": group.date.nunique(),
                        "mae": np.average(np.abs(error), weights=w),
                        "bias": np.average(error, weights=w),
                        "rmse": np.sqrt(np.average(error**2, weights=w)),
                        "underprediction_pct": 100 * np.average(error < 0, weights=w),
                        "mean_actual": np.average(valid.actual, weights=w)})
    return pd.DataFrame(out)


def plot_group(table, order, key, title, out, min_n):
    fig, axes = plt.subplots(2, 1, figsize=(11, 8), sharex=True)
    x = np.arange(len(order))
    for model in MODELS:
        sub = table[table.model == model].set_index(key)
        mae, bias = [], []
        for label in order:
            if label in sub.index and sub.loc[label, "n_forecasts"] >= min_n:
                mae.append(sub.loc[label, "mae"])
                bias.append(sub.loc[label, "bias"])
            else:
                mae.append(np.nan)
                bias.append(np.nan)
        axes[0].plot(x, mae, marker="o", label=model)
        axes[1].plot(x, bias, marker="o", label=model)
    axes[0].set_ylabel("MAE (Wi-Fi counts)")
    axes[1].set_ylabel("Bias: predicted − actual")
    axes[1].axhline(0, color="black", linewidth=1, alpha=.6)
    axes[1].set_xticks(x, order)
    for ax in axes:
        ax.grid(alpha=.2)
        ax.legend()
    axes[0].set_title(title)
    axes[1].set_xlabel("Forecast horizon" if key == "horizon_bin" else
                       "Actual crowding count (retrospective)")
    fig.tight_layout()
    fig.savefig(out, dpi=170)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input-dir", type=Path, default=Path("outputs/lightgbm_change"))
    ap.add_argument("--output-dir", type=Path, default=None)
    ap.add_argument("--weighting", choices=["forecast", "target"], default="forecast",
                    help="forecast: each cutoff-target forecast equally; target: each date-target equally")
    ap.add_argument("--min-n", type=int, default=10, help="Minimum forecasts for a plotted bin")
    args = ap.parse_args()
    root = args.output_dir or args.input_dir / "error_diagnostics"
    files = sorted(args.input_dir.glob("*/test_predictions.csv"))
    if not files:
        ap.error(f"No */test_predictions.csv found under {args.input_dir}")
    for file in files:
        sid = file.parent.name
        df = pd.read_csv(file, low_memory=False)
        required = {"date", "target_time", "actual", "horizon_minutes", *MODELS.values()}
        missing = required - set(df)
        if missing:
            raise ValueError(f"{file}: missing {sorted(missing)}")
        for c in ["actual", "horizon_minutes", *MODELS.values()]:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df.dropna(subset=["actual", "horizon_minutes"])
        if df.empty:
            print(f"Skipping {sid}: no usable rows")
            continue
        df["weight"] = 1.0
        if args.weighting == "target":
            df["weight"] = 1.0 / df.groupby(["date", "target_time"])["actual"].transform("size")
        df["horizon_bin"] = pd.cut(df.horizon_minutes, HORIZON_EDGES,
                                    labels=HORIZON_LABELS, include_lowest=True)
        df["crowding_bin"] = pd.cut(df.actual, CROWD_EDGES,
                                     labels=CROWD_LABELS, include_lowest=True)
        folder = root / sid
        folder.mkdir(parents=True, exist_ok=True)
        h = aggregate(df, ["horizon_bin"])
        c = aggregate(df, ["crowding_bin"])
        h.to_csv(folder / "metrics_by_horizon.csv", index=False)
        c.to_csv(folder / "metrics_by_actual_crowding.csv", index=False)
        plot_group(h, HORIZON_LABELS, "horizon_bin",
                   f"{sid.upper()}: MAE and bias by forecast horizon",
                   folder / "mae_bias_by_horizon.png", args.min_n)
        plot_group(c, CROWD_LABELS, "crowding_bin",
                   f"{sid.upper()}: MAE and bias by actual crowding",
                   folder / "mae_bias_by_crowding.png", args.min_n)
        df["threshold"] = 0
        threshold_parts = []
        for threshold in THRESHOLDS:
            part = df[df.actual >= threshold].copy()
            if part.empty:
                continue
            part["threshold"] = threshold
            threshold_parts.append(part)
        threshold = aggregate(pd.concat(threshold_parts), ["threshold"])
        threshold.to_csv(folder / "metrics_actual_at_least.csv", index=False)
        fig, axes = plt.subplots(2, 1, figsize=(10, 8), sharex=True)
        for model in MODELS:
            sub = threshold[threshold.model == model].sort_values("threshold")
            axes[0].plot(sub.threshold.astype(int), sub.mae, marker="o", label=model)
            axes[1].plot(sub.threshold.astype(int), sub.bias, marker="o", label=model)
        axes[0].set_ylabel("MAE (Wi-Fi counts)")
        axes[1].set_ylabel("Bias: predicted − actual")
        axes[1].axhline(0, color="black", linewidth=1, alpha=.6)
        axes[1].set_xlabel("Minimum actual crowding (Wi-Fi counts)")
        for ax in axes:
            ax.grid(alpha=.2)
            ax.legend()
        axes[0].set_title(f"{sid.upper()}: errors when actual crowding exceeds threshold")
        fig.tight_layout()
        fig.savefig(folder / "mae_bias_above_threshold.png", dpi=170)
        plt.close(fig)
        print(f"{sid}: {len(df):,} forecasts across {df.date.nunique()} test days → {folder}")
        print(threshold[threshold.model == "LightGBM no H1"]
              [["threshold", "n_forecasts", "mae", "bias"]].to_string(index=False))
    print("Note: negative bias = underprediction. High-crowding groups are selected by actual,")
    print("so conditional bias can be negative even for an otherwise calibrated model.")


if __name__ == "__main__":
    main()
