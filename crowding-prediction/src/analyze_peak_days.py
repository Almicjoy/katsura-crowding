#!/usr/bin/env python3
"""Daily lunch-peak discovery from Experiment 3's prepared examples CSV.

Install: pip install pandas numpy matplotlib scipy
Run:
 python src/analyze_peak_days.py \
   --input data/experiments/lightgbm/lightgbm_forecast_examples.csv \
   --output-dir outputs/lunch_peak_analysis

Every target is deduplicated across cutoffs BEFORE calculating daily peaks.
Historical reference groups use ONLY earlier dates. Daily peak labels are
retrospective outcomes; do not use them as same-day forecast features.
"""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.signal import find_peaks, peak_prominences, peak_widths

SENSORS = ("AMPM18-KJ011", "AMPM18-KJ016")
META = ("weekday", "day_type", "lecture_day", "semester_week", "semester",
        "term", "temperature", "rainfall", "session", "phase")
MORNING_END = 11 * 12


def hhmm(period):
    return f"{int(period)//12:02d}:{(int(period)%12)*5:02d}"


def read_unique_targets(path, chunksize):
    columns = pd.read_csv(path, nrows=0).columns.tolist()
    required = {"sensor_id", "date", "actual"}
    if not required.issubset(columns):
        raise ValueError(f"CSV missing {sorted(required-set(columns))}")
    if "target_period" not in columns and "target_time" not in columns:
        raise ValueError("Need target_period or target_time in CSV")
    wanted = list(required | ({"target_period", "target_time", "cutoff"} & set(columns)) |
                  (set(META) & set(columns)))
    frames = []
    for chunk in pd.read_csv(path, usecols=wanted, chunksize=chunksize, low_memory=False):
        chunk = chunk[chunk.sensor_id.isin(SENSORS)].copy()
        if chunk.empty:
            continue
        if "target_period" not in chunk:
            tm = chunk.target_time.astype(str).str.extract(r"(\d{1,2}):(\d{2})")
            chunk["target_period"] = pd.to_numeric(tm[0], errors="coerce") * 12 + (
                pd.to_numeric(tm[1], errors="coerce") // 5)
        chunk["target_period"] = pd.to_numeric(chunk.target_period, errors="coerce")
        chunk["actual"] = pd.to_numeric(chunk.actual, errors="coerce")
        chunk["date"] = pd.to_datetime(chunk.date, errors="coerce").dt.strftime("%Y-%m-%d")
        chunk = chunk.dropna(subset=["date", "target_period", "actual"])
        chunk = chunk[chunk.target_period.between(0, 287)]
        # Within each chunk, retain the earliest cutoff (same actual target).
        if "cutoff" in chunk:
            chunk = chunk.sort_values("cutoff")
        chunk = chunk.drop_duplicates(["sensor_id", "date", "target_period"])
        frames.append(chunk)
    if not frames:
        raise ValueError("No usable sensor data found")
    result = pd.concat(frames, ignore_index=True)
    if "cutoff" in result:
        result = result.sort_values("cutoff")
    result = result.drop_duplicates(["sensor_id", "date", "target_period"])
    return result.sort_values(["sensor_id", "date", "target_period"]).reset_index(drop=True)


def detect_lunch_peak(day, start, end, smooth_slots=7):
    """Peak from lunch-window data; fallback to maximum when no local peak is found."""
    s = day.set_index("target_period").actual.astype(float)
    window = s[(s.index >= start) & (s.index < end)]
    if window.empty:
        return np.nan, np.nan, np.nan, "no_data"
    # Reindex so smoothing is performed on equally spaced five-minute slots.
    full = window.reindex(np.arange(start, end)).to_numpy(dtype=float)
    smoothed = pd.Series(full).rolling(smooth_slots, center=True, min_periods=1).mean().to_numpy()
    valid = np.isfinite(smoothed)
    if not valid.any():
        return np.nan, np.nan, np.nan, "no_data"
    # Detect candidate local peaks on smoothed data, select highest smoothed peak.
    z = smoothed.copy()
    z[~valid] = -1e9
    candidates, _ = find_peaks(z)
    if len(candidates):
        idx = int(candidates[np.argmax(z[candidates])])
        method = "smoothed_local_peak"
    else:
        idx = int(np.nanargmax(smoothed))
        method = "smoothed_max_fallback"
    # Report actual max separately so spikes are not hidden by smoothing.
    actual_max_slot = int(window.idxmax())
    actual_max = float(window.max())
    return actual_max, actual_max_slot, float(smoothed[idx]), method


def make_daily(df, start, end, morning_start, baseline_min):
    out = []
    for (sensor, date), day in df.groupby(["sensor_id", "date"], sort=True):
        lunch = day[day.target_period.between(start, end - 1)]
        morning = day[day.target_period.between(morning_start, start - 1)]
        if len(lunch) < 12:  # require >= one hour of observed lunch data
            continue
        peak, peak_slot, smoothed_peak, method = detect_lunch_peak(day, start, end)
        rec = {"sensor_id": sensor, "date": date,
               "lunch_peak": peak, "lunch_peak_period": peak_slot,
               "lunch_peak_time": hhmm(peak_slot),
               "lunch_smoothed_peak": smoothed_peak,
               "peak_detection_method": method,
               "lunch_mean": lunch.actual.mean(),
               "lunch_sum": lunch.actual.sum(),
               "lunch_observed_slots": len(lunch),
               "morning_mean": morning.actual.mean() if len(morning) else np.nan,
               "morning_max": morning.actual.max() if len(morning) else np.nan,
               "morning_last": morning.sort_values("target_period").actual.iloc[-1] if len(morning) else np.nan,
               "morning_observed_slots": len(morning)}
        # Metadata from morning rows if available; never use target-day future values
        # as candidate *predictive* inputs.
        m = morning if len(morning) else day
        for col in META:
            if col in m:
                values = m[col].dropna()
                rec[col] = values.iloc[0] if len(values) else np.nan
        out.append(rec)
    daily = pd.DataFrame(out)
    if daily.empty:
        raise ValueError("No days with >=12 lunch observations")
    daily["date_dt"] = pd.to_datetime(daily.date)
    daily["weekday_name"] = daily.date_dt.dt.day_name()
    daily["month"] = daily.date_dt.dt.month
    daily["week_of_year"] = daily.date_dt.dt.isocalendar().week.astype(int)
    # Group by sensor, day type and weekday, with fallback to sensor+weekday.
    for col in ("day_type", "weekday"):
        if col not in daily:
            daily[col] = daily["weekday_name"] if col == "weekday" else "unknown"
    daily["group_key"] = daily[["sensor_id", "day_type", "weekday"]].astype(str).agg("|".join, axis=1)
    daily = daily.sort_values(["sensor_id", "date_dt"]).reset_index(drop=True)
    baselines = []
    for row in daily.itertuples():
        earlier = daily[(daily.sensor_id == row.sensor_id) &
                        (daily.date_dt < row.date_dt)]
        matched = earlier[earlier.group_key == row.group_key]
        if len(matched) < baseline_min:
            matched = earlier[earlier.weekday.astype(str) == str(row.weekday)]
        if len(matched) < baseline_min:
            matched = earlier
        if len(matched) < baseline_min:
            baselines.append((np.nan, np.nan, len(matched)))
        else:
            baselines.append((matched.lunch_peak.mean(),
                              matched.lunch_peak.std(ddof=1), len(matched)))
    daily[["baseline_mean", "baseline_std", "baseline_days"]] = pd.DataFrame(
        baselines, index=daily.index)
    daily["peak_excess"] = daily.lunch_peak - daily.baseline_mean
    daily["peak_ratio"] = daily.lunch_peak / daily.baseline_mean.replace(0, np.nan)
    daily["peak_z"] = daily.peak_excess / daily.baseline_std.replace(0, np.nan)
    return daily


def canonical_day_type(value):
    """Normalize day_info_2 categories; don't infer holidays from weekday alone."""
    v = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "class_weekday": "class_weekday", "class": "class_weekday",
        "non_class_weekday": "non_class_weekday", "nonclass_weekday": "non_class_weekday",
        "non_class": "non_class_weekday", "weekend": "weekend",
        "holiday": "holiday", "national_holiday": "holiday",
    }
    return aliases.get(v, "unknown")


def plot_day_type_timelines(daily, folder, zthreshold):
    """Four separate day-type panels. Lines break on every missing calendar date."""
    types = [
        ("class_weekday", "Class weekdays"),
        ("non_class_weekday", "Non-class weekdays"),
        ("weekend", "Weekends"),
        ("holiday", "Holidays"),
    ]
    first = daily.date_dt.min()
    last = daily.date_dt.max()
    calendar = pd.date_range(first, last, freq="D")
    fig, axes = plt.subplots(4, 1, figsize=(15, 13), sharex=True,
                             constrained_layout=True)
    for ax, (kind, title) in zip(axes, types):
        part = daily[daily.day_type_normalized == kind].copy()
        # Reindex to the full calendar: NaN breaks plotted lines across
        # weekends, missing sensor dates, vacations, and any other gaps.
        full = part.set_index("date_dt").reindex(calendar)
        ax.plot(calendar, full.lunch_peak, color="tab:blue", lw=1.3,
                marker="o", markersize=3, label="Observed lunch maximum")
        ax.plot(calendar, full.baseline_mean, color="tab:orange", ls="--",
                lw=1.2, label="Prior-day historical baseline")
        high = part[part.peak_z >= zthreshold]
        ax.scatter(high.date_dt, high.lunch_peak, s=38, color="tab:red",
                   zorder=4, label=f"High peak (Z ≥ {zthreshold:g})")
        ax.set_title(f"{title} (n={len(part)} days)", loc="left", fontsize=11)
        ax.set_ylabel("Wi-Fi count")
        ax.grid(alpha=.2)
        if part.empty:
            ax.text(.5, .5, "No observations for this day type",
                    ha="center", va="center", transform=ax.transAxes)
    axes[0].legend(loc="upper right", ncol=3, fontsize=9)
    axes[-1].set_xlabel("Date")
    fig.suptitle(f"{daily.sensor_id.iloc[0]}: lunch peaks by academic day type", fontsize=14)
    fig.savefig(folder / "daily_lunch_peaks_by_day_type.png", dpi=170)
    plt.close(fig)


def plot_sensor(daily, targets, folder, zthreshold):
    folder.mkdir(parents=True, exist_ok=True)
    daily = daily.sort_values("date_dt").copy()
    daily["day_type_normalized"] = daily.day_type.map(canonical_day_type)
    unknown = (daily.day_type_normalized == "unknown").sum()
    if unknown:
        print(f"WARNING {daily.sensor_id.iloc[0]}: {unknown} days have missing/unrecognized "
              "day_type; cannot classify those as class/non-class/weekend/holiday. "
              "Check the input CSV's day_type column.")
    high = daily.peak_z >= zthreshold

    # Original combined plot, now also broken across ALL missing calendar dates.
    calendar = pd.date_range(daily.date_dt.min(), daily.date_dt.max(), freq="D")
    full = daily.set_index("date_dt").reindex(calendar)
    fig, ax = plt.subplots(figsize=(13, 4.5))
    ax.plot(calendar, full.lunch_peak, "o-", ms=3, label="Observed lunch maximum")
    ax.plot(calendar, full.baseline_mean, "--", label="Prior-day matched baseline")
    ax.scatter(daily.loc[high, "date_dt"], daily.loc[high, "lunch_peak"],
               color="tab:red", s=35, zorder=5, label=f"High peak (Z ≥ {zthreshold:g})")
    ax.set(ylabel="Wi-Fi device count", title=f"{daily.sensor_id.iloc[0]}: daily lunch peaks")
    ax.grid(alpha=.2); ax.legend(); fig.autofmt_xdate(); fig.tight_layout()
    fig.savefig(folder / "daily_lunch_peaks.png", dpi=170); plt.close(fig)
    plot_day_type_timelines(daily, folder, zthreshold)

    # Count AND denominator: fraction of comparable days that are high.
    plotdata = daily.dropna(subset=["peak_z"]).copy()
    if len(plotdata):
        heat = plotdata.pivot_table(index="weekday_name", columns="month",
                  values="peak_z", aggfunc=lambda x: (x >= zthreshold).mean(), observed=True)
        heat = heat.reindex(["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"])
        fig, ax = plt.subplots(figsize=(10, 4.8))
        vals = heat.to_numpy(float)
        im = ax.imshow(np.ma.masked_invalid(vals), cmap="YlOrRd", vmin=0, vmax=1, aspect="auto")
        ax.set_xticks(range(len(heat.columns)), heat.columns)
        ax.set_yticks(range(len(heat.index)), heat.index)
        ax.set(xlabel="Month", title="Fraction of days classified high-peak (small samples possible)")
        fig.colorbar(im, ax=ax, label="High-peak fraction")
        fig.tight_layout(); fig.savefig(folder / "high_peak_weekday_month_heatmap.png", dpi=170)
        plt.close(fig)

    # Daily trajectories averaged by high/other; labels are retrospective.
    relevant = targets[(targets.sensor_id == daily.sensor_id.iloc[0]) &
                       targets.target_period.between(6*12, 20*12-1)]
    joined = relevant.merge(daily[["date", "peak_z"]], on="date", how="inner")
    joined = joined.dropna(subset=["peak_z"])
    joined["group"] = np.where(joined.peak_z >= zthreshold, "High-peak days", "Other days")
    profile = joined.groupby(["group", "target_period"]).actual.agg(["mean", "count"]).reset_index()
    profile.to_csv(folder / "mean_profiles.csv", index=False)
    fig, ax = plt.subplots(figsize=(12, 5))
    for name, g in profile.groupby("group"):
        ax.plot(g.target_period / 12, g["mean"], label=name)
    ax.axvspan(11, 14, color="grey", alpha=.12, label="Lunch window")
    ax.set(xlabel="Time of day (hour)", ylabel="Mean Wi-Fi count",
           title="Average observed trajectory: high-peak vs other days")
    ax.legend(); ax.grid(alpha=.2); fig.tight_layout()
    fig.savefig(folder / "high_vs_normal_daily_profiles.png", dpi=170); plt.close(fig)

    fig, ax = plt.subplots(figsize=(7.5, 5.5))
    ax.scatter(daily.loc[~high, "morning_mean"], daily.loc[~high, "lunch_peak"],
               alpha=.65, label="Other / insufficient baseline")
    ax.scatter(daily.loc[high, "morning_mean"], daily.loc[high, "lunch_peak"],
               alpha=.8, label="High-peak days")
    ax.set(xlabel="Morning mean Wi-Fi count", ylabel="Actual lunch maximum",
           title="Morning activity vs subsequent lunch peak")
    ax.grid(alpha=.2); ax.legend(); fig.tight_layout()
    fig.savefig(folder / "morning_vs_lunch_peak.png", dpi=170); plt.close(fig)

    # Descriptive summaries, not causal effects.
    for col in ("weekday_name", "day_type", "semester_week", "month"):
        if col in daily:
            temp = daily.dropna(subset=["peak_z"]).copy()
            temp["is_high"] = temp.peak_z >= zthreshold
            summary = temp.groupby(col, dropna=False).agg(
                days=("date", "count"), high_days=("is_high", "sum"),
                mean_peak=("lunch_peak", "mean"), mean_peak_z=("peak_z", "mean"))
            summary["high_fraction"] = summary.high_days / summary.days
            summary.to_csv(folder / f"summary_by_{col}.csv")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--input", type=Path, default=Path("data/experiments/lightgbm_forecast_examples.csv"))
    p.add_argument("--output-dir", type=Path, default=Path("outputs/lunch_peak_analysis"))
    p.add_argument("--lunch-start", type=int, default=11, help="Hour, inclusive")
    p.add_argument("--lunch-end", type=int, default=14, help="Hour, exclusive")
    p.add_argument("--morning-start", type=int, default=6)
    p.add_argument("--min-history-days", type=int, default=5)
    p.add_argument("--z-threshold", type=float, default=1.0)
    p.add_argument("--chunksize", type=int, default=150000)
    args = p.parse_args()
    if not (0 <= args.morning_start < args.lunch_start < args.lunch_end <= 24):
        p.error("Require morning-start < lunch-start < lunch-end, all in 0..24")
    targets = read_unique_targets(args.input, args.chunksize)
    daily = make_daily(targets, args.lunch_start*12, args.lunch_end*12,
                       args.morning_start*12, args.min_history_days)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    daily.drop(columns=["date_dt"]).to_csv(args.output_dir / "all_daily_lunch_peaks.csv", index=False)
    high = daily[daily.peak_z >= args.z_threshold]
    high.drop(columns=["date_dt"]).to_csv(args.output_dir / "high_lunch_peak_days.csv", index=False)
    for sensor, group in daily.groupby("sensor_id"):
        dest = args.output_dir / sensor.lower().split("-")[-1]
        plot_sensor(group, targets, dest, args.z_threshold)
        print(f"{sensor}: {len(group)} days; {group.peak_z.notna().sum()} with historical baseline; "
              f"{(group.peak_z >= args.z_threshold).sum()} high-peak days")
        print(group.nlargest(8, "peak_z")[["date", "lunch_peak", "baseline_mean",
              "peak_z", "weekday_name", "day_type"]].to_string(index=False))
    print(f"\nSaved CSV files and figures to {args.output_dir}")
    print("Important: High-peak labels use actual lunch observations; for exploratory analysis only.")


if __name__ == "__main__":
    main()
