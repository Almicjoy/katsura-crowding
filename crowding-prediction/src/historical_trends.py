#!/usr/bin/env python3
"""Analyze historical Wi-Fi 5-minute crowding by day_info_2 calendar day type.

Example:
 python plot_historical_daytype_profiles.py --csv data/training.csv \
   --api-base http://localhost:3000 --sensor AMPM18-KJ012 \
   --output-dir outputs/historical_profiles

Dependencies: pip install pandas numpy matplotlib requests
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import date
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import requests

DAY_TYPES = ("holiday", "weekend", "class_weekday", "non_class_weekday")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
WEEKDAY_TYPES = {"class_weekday", "non_class_weekday"}
COLORS = {"holiday": "#c77d45", "weekend": "#9874bc",
          "class_weekday": "#3478a7", "non_class_weekday": "#3c927c"}


def cli():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", required=True, help="Training CSV containing timestamp, sensor_id, count")
    ap.add_argument("--api-base", default="http://localhost:3000", help="Base URL of Vercel backend")
    ap.add_argument("--sensor", default=None, help="Sensor ID; omit for all sensors separately")
    ap.add_argument("--start", default=None, help="Inclusive YYYY-MM-DD")
    ap.add_argument("--end", default=None, help="Inclusive YYYY-MM-DD")
    ap.add_argument("--output-dir", default="outputs/historical_profiles")
    ap.add_argument("--calendar-cache", default=None, help="JSON file storing day_info_2 results")
    ap.add_argument("--timeout", type=int, default=20)
    ap.add_argument("--retries", type=int, default=3)
    ap.add_argument("--outlier-z", type=float, default=3.5,
                    help="Robust modified-z threshold for per-period outlier detection")
    ap.add_argument("--min-outlier-n", type=int, default=5,
                    help="Minimum observations per period before flagging outliers")
    ap.add_argument("--smooth", type=int, default=1,
                    help="Optional centered rolling mean over profile points (1 = no smoothing)")
    ap.add_argument("--exclude-outliers", action="store_true",
                    help="Exclude flagged observations from the plotted mean/std; raw statistics still exported")
    ap.add_argument("--no-api", action="store_true",
                    help="Use api/_academic_calendar_2.py locally instead of HTTP (requires backend on PYTHONPATH)")
    return ap.parse_args()


def fetch_calendar(days, args, outdir):
    cache_path = Path(args.calendar_cache) if args.calendar_cache else outdir / "day_info_cache.json"
    try:
        cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    except (ValueError, OSError):
        cache = {}
    session = requests.Session()

    result = {}
    for idx, d in enumerate(days, 1):
        if d in cache and cache[d].get("day_type") in DAY_TYPES:
            result[d] = cache[d]
            continue
        url = args.api_base.rstrip("/") + "/api/day_info_2"

        response = session.get(
            url,
            params={"date": d},
            timeout=args.timeout,
        )

        response.raise_for_status()
        info = response.json()
        if info.get("day_type") not in DAY_TYPES:
            print(f"WARNING: {d} has unknown calendar day type; skipping")
            continue
        result[d] = info
        cache[d] = info
        if idx % 25 == 0:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False))
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False))
    return result


def read_counts(args):
    required = {"timestamp", "sensor_id", "count"}
    df = pd.read_csv(args.csv, usecols=lambda c: c in required)
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"CSV missing required columns: {sorted(missing)}")
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    # If timestamps include offsets, normalize to Japan local time before extracting dates/slots.
    if isinstance(df["timestamp"].dtype, pd.DatetimeTZDtype):
        df["timestamp"] = df["timestamp"].dt.tz_convert("Asia/Tokyo").dt.tz_localize(None)
    df["count"] = pd.to_numeric(df["count"], errors="coerce")
    df = df.dropna(subset=["timestamp", "count", "sensor_id"])
    df = df[df["count"] >= 0].copy()
    df["date"] = df["timestamp"].dt.strftime("%Y-%m-%d")
    df["period"] = df["timestamp"].dt.hour * 12 + df["timestamp"].dt.minute // 5
    # Avoid quietly mixing off-grid timestamps.
    offgrid = df["timestamp"].dt.minute.mod(5).ne(0) | df["timestamp"].dt.second.ne(0)
    if offgrid.any():
        print(f"WARNING: discarding {offgrid.sum()} off-grid timestamps")
        df = df.loc[~offgrid].copy()
    if args.sensor:
        df = df[df["sensor_id"] == args.sensor]
    if args.start:
        df = df[df["date"] >= args.start]
    if args.end:
        df = df[df["date"] <= args.end]
    if df.empty:
        raise ValueError("No valid CSV rows match your filters")
    # Exactly one observation per sensor/day/period, avoiding duplicate-row bias.
    dup = df.duplicated(["sensor_id", "date", "period"], keep=False)
    if dup.any():
        print(f"WARNING: {dup.sum()} duplicate rows; averaging duplicates per 5-minute slot")
        df = df.groupby(["sensor_id", "date", "period"], as_index=False)["count"].mean()
    return df


def add_calendar(df, info):
    meta = pd.DataFrame([
        {"date": d, "day_type": v["day_type"], "weekday": v["weekday"],
         "semester": v.get("semester"), "semester_week": v.get("semester_week"),
         "is_class_day": v.get("is_class_day")}
        for d, v in info.items()
    ])
    if meta.empty:
        raise ValueError("No calendar metadata returned")
    df = df.merge(meta, on="date", how="inner", validate="many_to_one")
    if df.empty:
        raise ValueError("No observations have valid calendar metadata")
    # Weekdays use day-of-week-specific H1 grouping; weekends/holidays pool all days.
    df["group"] = np.where(
        df["day_type"].isin(WEEKDAY_TYPES),
        df["day_type"] + " / " + df["weekday"],
        df["day_type"]
    )
    return df


def robust_outlier_flags(df, threshold, min_n):
    """Period-specific median/MAD outliers; conservative fallback when MAD=0.

    Flag only with at least min_n dates. If MAD=0, use IQR fences if IQR>0;
    otherwise flag non-median values only when there is a nonzero majority baseline.
    """
    def flag_group(g):
        values = g["count"].to_numpy(dtype=float)
        n = len(values)
        flags = np.zeros(n, dtype=bool)
        if n < min_n:
            return pd.Series(flags, index=g.index)
        median = np.median(values)
        mad = np.median(np.abs(values - median))
        if mad > 0:
            flags = np.abs(0.67448975 * (values - median) / mad) > threshold
        else:
            q1, q3 = np.percentile(values, [25, 75])
            iqr = q3 - q1
            if iqr > 0:
                flags = (values < q1 - 1.5 * iqr) | (values > q3 + 1.5 * iqr)
            # If all or most observations coincide, do not automatically call
            # every deviation an outlier: MAD=IQR=0 provides no reliable scale.
        return pd.Series(flags, index=g.index)
    df = df.copy()
    df["outlier"] = (df.groupby(["sensor_id", "group", "period"], group_keys=False)
                       .apply(flag_group, include_groups=False)
                       .reindex(df.index).fillna(False).astype(bool))
    return df


def summarize(df, exclude):
    raw = (df.groupby(["sensor_id", "day_type", "group", "period"], as_index=False)
             .agg(raw_mean=("count", "mean"), raw_std=("count", "std"),
                  n_raw=("count", "size"), n_outliers=("outlier", "sum")))
    source = df.loc[~df["outlier"]] if exclude else df
    clean = (source.groupby(["sensor_id", "day_type", "group", "period"], as_index=False)
             .agg(mean=("count", "mean"), std=("count", "std"),
                  median=("count", "median"), n=("count", "size")))
    merged = raw.merge(clean, on=["sensor_id", "day_type", "group", "period"], how="left")
    # Reindex to all 288 slots per existing group, retaining NaNs for missing slots.
    keys = df[["sensor_id", "day_type", "group"]].drop_duplicates()
    full = keys.merge(pd.DataFrame({"period": range(288)}), how="cross")
    merged = full.merge(merged, on=["sensor_id", "day_type", "group", "period"], how="left")
    for col in ("n", "n_raw", "n_outliers"):
        merged[col] = merged[col].fillna(0).astype(int)
    merged["std"] = merged["std"].fillna(0).where(merged["n"] > 0)
    merged["raw_std"] = merged["raw_std"].fillna(0).where(merged["n_raw"] > 0)
    merged["time"] = merged["period"].map(lambda x: f"{x // 12:02d}:{(x % 12)*5:02d}")
    return merged.sort_values(["sensor_id", "day_type", "group", "period"])


def smooth(values, win):
    if win <= 1:
        return values
    return pd.Series(values).rolling(win, center=True, min_periods=1).mean().to_numpy()


def plot_lines(ax, subset, smooth_win, show_band=True, label=None, color=None):
    subset = subset.sort_values("period")
    x = subset["period"].to_numpy()
    y = smooth(subset["mean"].to_numpy(dtype=float), smooth_win)
    sd = smooth(subset["std"].to_numpy(dtype=float), smooth_win)
    ax.plot(x, y, lw=1.7, label=label, color=color)
    if show_band:
        ax.fill_between(x, np.maximum(0, y - sd), y + sd, color=color, alpha=0.16)
    ax.set_xlim(0, 287)
    ax.set_xticks(np.arange(0, 288, 36))
    ax.set_xticklabels([f"{h:02d}:00" for h in range(0, 24, 3)])
    ax.set_xlabel("Time of day (5-minute periods)")
    ax.set_ylabel("Unique devices / 5 minutes")
    ax.grid(alpha=0.2)


def plot_sensor(profiles, df, sensor, outdir, smooth_win):
    outdir.mkdir(parents=True, exist_ok=True)
    sub = profiles[profiles["sensor_id"] == sensor]
    safe_sensor = sensor.replace("/", "_")
    # One chart per day type. Weekday types contain one line for each weekday.
    for dtype in DAY_TYPES:
        p = sub[sub["day_type"] == dtype]
        if p.empty:
            continue
        fig, ax = plt.subplots(figsize=(15, 5.5))
        if dtype in WEEKDAY_TYPES:
            for wd in WEEKDAYS[:5]:
                grp = p[p["group"] == f"{dtype} / {wd}"]
                if not grp.empty:
                    plot_lines(ax, grp, smooth_win, show_band=False, label=wd)
            ax.legend(ncol=5, loc="upper center")
            title = f"{sensor} — {dtype}: comparison of weekday H1 means"
        else:
            plot_lines(ax, p, smooth_win, show_band=True, label=dtype,
                       color=COLORS[dtype])
            ax.legend(loc="upper right")
            title = f"{sensor} — {dtype}: historical mean ±1 SD"
        ax.set_title(title)
        fig.tight_layout()
        fig.savefig(outdir / f"{safe_sensor}_{dtype}.png", dpi=170)
        plt.close(fig)

    # Each weekday profile with its own ±1 SD shading, separately for the two weekday types.
    for dtype in WEEKDAY_TYPES:
        p = sub[sub["day_type"] == dtype]
        if p.empty:
            continue
        fig, axes = plt.subplots(5, 1, figsize=(15, 15), sharex=True, sharey=True)
        for i, wd in enumerate(WEEKDAYS[:5]):
            grp = p[p["group"] == f"{dtype} / {wd}"]
            if not grp.empty:
                plot_lines(axes[i], grp, smooth_win, show_band=True,
                           label=wd, color=COLORS[dtype])
                axes[i].legend(loc="upper right")
            else:
                axes[i].text(.5, .5, f"No {wd} data", transform=axes[i].transAxes,
                             ha="center", va="center")
        fig.suptitle(f"{sensor} — {dtype}: per-weekday historical mean ±1 SD")
        fig.tight_layout()
        fig.savefig(outdir / f"{safe_sensor}_{dtype}_std_bands.png", dpi=170)
        plt.close(fig)

    # Compare the two pooled non-weekday types, if available.
    fig, ax = plt.subplots(figsize=(15, 5.5))
    plotted = False
    for dtype in ("holiday", "weekend"):
        p = sub[sub["day_type"] == dtype]
        if not p.empty:
            plot_lines(ax, p, smooth_win, show_band=False,
                       label=dtype, color=COLORS[dtype])
            plotted = True
    if plotted:
        ax.legend()
        ax.set_title(f"{sensor} — holiday vs weekend historical averages")
        fig.tight_layout()
        fig.savefig(outdir / f"{safe_sensor}_holiday_vs_weekend.png", dpi=170)
    plt.close(fig)



def analyze_profile_correlations(profiles, outdir):
    """Compare 288-slot mean profiles; Pearson measures shape, not equality.

    Weekday types are first pooled across weekdays using observation-weighted means.
    Also compare matching weekdays separately to test whether weekday splitting helps.
    """
    records = []
    for sensor, p in profiles.groupby("sensor_id"):
        # Weight by contributing observations, not by equal weighting of weekday means.
        valid = p.loc[p["n"] > 0].copy()
        valid["weighted_sum"] = valid["mean"] * valid["n"]
        pooled = (valid.groupby(["day_type", "period"], as_index=False)
                  .agg(weighted_sum=("weighted_sum", "sum"), n=("n", "sum")))
        pooled["mean"] = pooled["weighted_sum"] / pooled["n"]
        profiles_to_compare = {}
        for dtype, g in pooled.groupby("day_type"):
            profiles_to_compare[dtype] = g.set_index("period")["mean"]
        # Match the same weekday across class/non-class days.
        for dtype in ("class_weekday", "non_class_weekday"):
            for wd in WEEKDAYS[:5]:
                g = valid.loc[valid["group"] == f"{dtype} / {wd}"]
                if not g.empty:
                    profiles_to_compare[f"{dtype} / {wd}"] = g.set_index("period")["mean"]
        labels = list(profiles_to_compare)
        for i, a in enumerate(labels):
            for b in labels[i+1:]:
                # Avoid comparing a pooled type to its own weekday subdivision.
                if a.split(" / ")[0] == b.split(" / ")[0] and ((" / " in a) != (" / " in b)):
                    continue
                paired = pd.concat([profiles_to_compare[a], profiles_to_compare[b]], axis=1,
                                   keys=["a", "b"]).dropna()
                n = len(paired)
                r = (float(paired["a"].corr(paired["b"])) if n >= 3 and
                     paired["a"].std() > 0 and paired["b"].std() > 0 else np.nan)
                mae = float((paired["a"] - paired["b"]).abs().mean()) if n else np.nan
                rmse = float(np.sqrt(((paired["a"] - paired["b"]) ** 2).mean())) if n else np.nan
                mean_a = float(paired["a"].mean()) if n else np.nan
                mean_b = float(paired["b"].mean()) if n else np.nan
                records.append({"sensor_id": sensor, "profile_a": a, "profile_b": b,
                                "overlapping_periods": n, "pearson_r": r,
                                "mean_a": mean_a, "mean_b": mean_b,
                                "mean_difference_a_minus_b": mean_a-mean_b if n else np.nan,
                                "profile_mae": mae, "profile_rmse": rmse})
        # Main 4x4 heatmap of pooled day-type profiles.
        names = [t for t in DAY_TYPES if t in profiles_to_compare]
        if names:
            matrix = np.full((len(names), len(names)), np.nan)
            for i, a in enumerate(names):
                for j, b in enumerate(names):
                    paired = pd.concat([profiles_to_compare[a], profiles_to_compare[b]], axis=1).dropna()
                    if len(paired) >= 3 and paired.iloc[:, 0].std() > 0 and paired.iloc[:, 1].std() > 0:
                        matrix[i, j] = paired.iloc[:, 0].corr(paired.iloc[:, 1])
            fig, ax = plt.subplots(figsize=(9, 7))
            im = ax.imshow(matrix, vmin=-1, vmax=1, cmap="coolwarm")
            ax.set_xticks(range(len(names)), names, rotation=25, ha="right")
            ax.set_yticks(range(len(names)), names)
            for i in range(len(names)):
                for j in range(len(names)):
                    ax.text(j, i, f"{matrix[i,j]:.2f}" if np.isfinite(matrix[i,j]) else "N/A",
                            ha="center", va="center", color="black", fontsize=10)
            fig.colorbar(im, ax=ax, label="Pearson correlation (288-slot mean profiles)")
            ax.set_title(f"{sensor}: day-type profile correlation")
            fig.tight_layout()
            sensor_dir = outdir / sensor.replace("/", "_")
            sensor_dir.mkdir(parents=True, exist_ok=True)
            fig.savefig(sensor_dir / "day_type_correlation_heatmap.png", dpi=170)
            plt.close(fig)
    columns = ["sensor_id", "profile_a", "profile_b", "overlapping_periods",
               "pearson_r", "mean_a", "mean_b", "mean_difference_a_minus_b",
               "profile_mae", "profile_rmse"]
    result = pd.DataFrame(records, columns=columns)
    result.to_csv(outdir / "day_type_profile_correlations.csv", index=False)
    return result


def main():
    args = cli()
    if args.smooth < 1 or args.min_outlier_n < 2 or args.outlier_z <= 0:
        raise ValueError("Invalid smoothing or outlier settings")
    outdir = Path(args.output_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    df = read_counts(args)
    dates = sorted(df["date"].unique())
    print(f"Loaded {len(df):,} 5-minute records, {len(dates)} dates, "
          f"{df['sensor_id'].nunique()} sensors")
    info = fetch_calendar(dates, args, outdir)
    df = add_calendar(df, info)
    df = robust_outlier_flags(df, args.outlier_z, args.min_outlier_n)
    profile = summarize(df, args.exclude_outliers)
    profile.to_csv(outdir / "historical_profiles_288.csv", index=False)
    df.loc[df["outlier"], ["sensor_id", "date", "day_type", "weekday",
                            "period", "count", "group"]].to_csv(
        outdir / "outliers.csv", index=False)
    df[["sensor_id", "date", "day_type", "weekday", "group"]].drop_duplicates().to_csv(
        outdir / "contributing_days.csv", index=False)
    daily = (df.groupby(["sensor_id", "date", "day_type", "weekday", "group"],
                        as_index=False)
             .agg(mean_count=("count", "mean"), peak_count=("count", "max"),
                  available_periods=("period", "nunique"),
                  flagged_outliers=("outlier", "sum")))
    daily.to_csv(outdir / "daily_summary.csv", index=False)
    group_summary = (df.groupby(["sensor_id", "day_type", "group"], as_index=False)
                     .agg(n_observations=("count", "size"),
                          n_days=("date", "nunique"),
                          mean_count=("count", "mean"),
                          std_count=("count", "std"),
                          outliers=("outlier", "sum")))
    group_summary["outlier_pct"] = (100 * group_summary["outliers"]
                                    / group_summary["n_observations"])
    group_summary.to_csv(outdir / "group_summary.csv", index=False)
    corr = analyze_profile_correlations(profile, outdir)
    print(f"Profile comparisons calculated: {len(corr):,}")
    for sensor in sorted(df["sensor_id"].unique()):
        plot_sensor(profile, df, sensor, outdir / sensor.replace("/", "_"), args.smooth)
    print(f"Outliers flagged: {int(df['outlier'].sum()):,} / {len(df):,} "
          f"({df['outlier'].mean()*100:.2f}%)")
    print(f"Output: {outdir.resolve()}")


if __name__ == "__main__":
    main()
