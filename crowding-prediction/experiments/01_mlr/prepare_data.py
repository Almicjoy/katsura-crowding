#!/usr/bin/env python3
"""Flatten cached Katsura Wi-Fi daily JSON into a five-minute regression CSV.

Examples:
    python prepare_training_csv_date_range.py
    python prepare_training_csv_date_range.py --input data/cache/wifi --start 2026-11-01 --end 2026-11-09 --output data/november_test.csv

Dates are inclusive. No third-party dependencies required.
"""
import argparse
import csv
import json
import math
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

FIELDS = ["timestamp", "sensor_id", "count", "temperature", "rainfall", "weekday", "period", "lecture_day", "session", "semester", "phase", "day_type", "non_class_reason"]

def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None

def classify_day(info, day):
    is_class_day = info.get("is_class_day")
    reason = info.get("reason")
    phase = info.get("phase")
    rescheduled = info.get("rescheduled", False)

    reason_text = str(reason).strip() if reason is not None else ""
    reason_normalized = reason_text.lower()

    if is_class_day is True:
        return (
            "rescheduled_class" if rescheduled else "class_day",
            ""
        )

    if is_class_day is False:
        # Academic breaks are not automatically holidays.
        if reason_normalized in {"break", "academic break"}:
            return "academic_break", reason_text

        if reason_normalized in {"exams-feedback", "exams", "exam period"}:
            return "exam_period", reason_text

        # Ordinary weekends are not holidays.
        if reason_normalized in {
            "weekend", "saturday", "sunday"
        }:
            return "weekend", reason_text

        # A specific non-class reason can indicate a holiday
        # or another special university closure.
        if reason_text and reason_normalized not in {
            "classes", "non-class", "non_class"
        }:
            return "holiday", reason_text

        if phase == "break":
            return "academic_break", reason_text

        if phase == "exams-feedback":
            return "exam_period", reason_text

        if day.weekday() >= 5:
            return "weekend", reason_text

        return "non_class_weekday", reason_text

    return "unknown", reason_text


def flatten(path, stats):
    try:
        with path.open(encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        stats["unreadable_files"] += 1
        print(f"WARNING: cannot read {path}: {exc}")
        return
    if not isinstance(data, dict):
        stats["invalid_files"] += 1
        return
    sensor = data.get("sensor") or path.parent.name
    info = data.get("date") or {}
    if not isinstance(info, dict):
        info = {"date": info}
    day_text = info.get("date") or path.stem
    try:
        day = date.fromisoformat(day_text)
    except (TypeError, ValueError):
        stats["invalid_files"] += 1
        print(f"WARNING: invalid date in {path}")
        return
    day_type, non_class_reason = classify_day(info, day)
    class_day = info.get("is_class_day")
    lecture_day = int(class_day) if isinstance(class_day, bool) else ""
    session = info.get("session")
    session = session if session is not None else ""
    semester = info.get("semester") or ""
    phase = info.get("phase") or ""
    hours = data.get("hours") or []
    if not isinstance(hours, list):
        stats["invalid_files"] += 1
        return
    seen = set()
    for h in hours:
        if not isinstance(h, dict):
            stats["invalid_hours"] += 1
            continue
        hour = h.get("hour")
        if not isinstance(hour, int) or not 0 <= hour < 24 or hour in seen:
            stats["invalid_hours"] += 1
            continue
        seen.add(hour)
        slots = h.get("slot_counts")
        if not isinstance(slots, list):
            stats["missing_slot_arrays"] += 1
            continue
        if len(slots) != 12:
            stats["short_or_long_slot_arrays"] += 1
        weather = h.get("weather") or {}
        temp = number(weather.get("temp_c"))
        rain = number(weather.get("precipitation_mm"))
        if rain is None:
            rain = number(weather.get("rain_mm"))
        if weather.get("forecast") is True:
            stats["forecast_weather_hours"] += 1
            temp = rain = None
        for slot in range(12):
            if slot >= len(slots):
                stats["missing_slots"] += 1
                continue
            count = number(slots[slot])
            if count is None or count < 0:
                stats["missing_slots"] += 1
                continue
            if temp is None or rain is None:
                stats["missing_weather_rows"] += 1
                continue
            period = hour * 12 + slot
            timestamp = datetime.combine(day, datetime.min.time()) + timedelta(minutes=period * 5)
            stats["written_rows"] += 1
            yield {
                "timestamp": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                "sensor_id": sensor,
                "count": int(count) if count.is_integer() else count,
                "temperature": temp,
                "rainfall": rain,
                "weekday": day.weekday(),
                "period": period,
                "lecture_day": lecture_day,
                "session": session,
                "semester": semester,
                "phase": phase,
                "day_type": day_type,
                "non_class_reason": non_class_reason,
            }
    stats["missing_hours"] += 24 - len(seen)
    stats["processed_files"] += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("cache/wifi"), help="Root cache folder containing sensor subfolders")
    parser.add_argument("--output", type=Path, default=Path("data/historical.csv"), help="Destination CSV path, including filename")
    parser.add_argument("--start", type=date.fromisoformat, help="First date (YYYY-MM-DD), inclusive")
    parser.add_argument("--end", type=date.fromisoformat, help="Last date (YYYY-MM-DD), inclusive")
    args = parser.parse_args()
    if args.start and args.end and args.start > args.end:
        parser.error("--start cannot be later than --end")

    all_paths = sorted(args.input.glob("*/*.json"))
    paths = []
    for path in all_paths:
        try:
            file_day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if args.start and file_day < args.start:
            continue
        if args.end and file_day > args.end:
            continue
        paths.append(path)
    if not paths:
        parser.error(f"No dated JSON files match the selected range in {args.input}/*/*.json")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    stats = Counter()
    with args.output.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        for path in paths:
            writer.writerows(flatten(path, stats))
    print(f"Found {len(paths):,} matching JSON files (out of {len(all_paths):,} cached files)")
    print(f"Date filter: {args.start or 'unbounded'} through {args.end or 'unbounded'} (inclusive)")
    print(f"Wrote {stats['written_rows']:,} rows to {args.output}")
    for key in ("processed_files", "unreadable_files", "invalid_files", "invalid_hours", "missing_hours", "missing_slot_arrays", "short_or_long_slot_arrays", "missing_slots", "forecast_weather_hours", "missing_weather_rows"):
        print(f"  {key}: {stats[key]:,}")
    print("Note: rainfall values are hourly totals copied to each five-minute slot; do not sum these duplicated values as five-minute rainfall.")


if __name__ == "__main__":
    main()
