"""GET /api/day_type_profile?sensor=AMPM18-KJ016&date=YYYY-MM-DD

Historical five-minute mean by academic day type, using existing Redis
day summaries.

Optional:
    lookback_days=180 (1..730)
    max_days=120 (1..365)
    include_distribution=false
"""

import json
import math
import os
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import requests
from requests.auth import HTTPBasicAuth

from api._common import load_days, fill_days
from api.day_info_2 import build_day_info


JST = ZoneInfo("Asia/Tokyo")
SLOTS = 288

FIRST_DATA_DATE = date.fromisoformat(
    os.environ.get("HISTORY_FIRST_DATE", "2026-04-01")
)


def historical_dates(
    selected,
    day_type,
    weekday,
    lookback_days,
    max_days,
):
    """Return most recent eligible dates before selected and before today."""

    last = min(
        selected - timedelta(days=1),
        datetime.now(JST).date() - timedelta(days=1),
    )

    first = max(
        FIRST_DATA_DATE,
        selected - timedelta(days=lookback_days),
    )

    out = []
    d = last

    while d >= first and len(out) < max_days:
        info = build_day_info(d)

        if info.get("day_type") == day_type and (
            day_type not in (
                "class_weekday",
                "non_class_weekday",
            )
            or info.get("weekday") == weekday
        ):
            out.append(d)

        d -= timedelta(days=1)

    return out


def make_profile(
    sensor,
    selected,
    lookback_days=180,
    max_days=120,
    include_distribution=False,
):
    info = build_day_info(selected)
    day_type = info.get("day_type")

    if day_type is None:
        raise ValueError(
            "Selected date is outside the defined academic calendar"
        )

    days = historical_dates(
        selected,
        day_type,
        info["weekday"],
        lookback_days,
        max_days,
    )

    states = {}

    # Batch to avoid oversized Upstash pipeline requests.
    for i in range(0, len(days), 40):
        states.update(
            load_days(sensor, days[i:i + 40])
        )

    unknown = [
        d for d in days
        if states[d]["state"] == "unknown"
    ]

    if unknown and all(
        os.environ.get(k)
        for k in (
            "JRISS_DAILY_URL",
            "JRISS_USERNAME",
            "JRISS_PASSWORD",
        )
    ):
        auth = HTTPBasicAuth(
            os.environ["JRISS_USERNAME"],
            os.environ["JRISS_PASSWORD"],
        )

        fill_days(
            unknown,
            os.environ["JRISS_DAILY_URL"].rstrip("/"),
            auth,
            budget_s=5,
            workers=4,
        )

        # Refresh states after backfilling.
        for i in range(0, len(unknown), 40):
            states.update(
                load_days(sensor, unknown[i:i + 40])
            )

    sums = [0.0] * SLOTS
    ns = [0] * SLOTS
    used = []

    # Only allocate distribution arrays when requested.
    slot_values = (
        [[] for _ in range(SLOTS)]
        if include_distribution
        else None
    )

    for d in days:
        state = states[d]

        if state["state"] != "ready":
            continue

        counts = state["counts"]

        if not isinstance(counts, list) or len(counts) != SLOTS:
            continue

        used.append(d.isoformat())

        for i, value in enumerate(counts):

            # Exclude missing, boolean and non-finite values.
            if (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not math.isfinite(value)
            ):
                continue

            # Existing historical mean calculation.
            sums[i] += value
            ns[i] += 1

            # Retain individual observations if requested.
            if include_distribution:
                slot_values[i].append(value)

    remaining = sum(
        states[d]["state"] == "unknown"
        for d in days
    )

    result = {
        "sensor": sensor,
        "date": selected.isoformat(),
        "day_type": day_type,
        "weekday": info["weekday"],
        "sample_days": len(used),
        "eligible_days": len(days),
        "pending_days": remaining,
        "complete": remaining == 0,

        # Existing historical means.
        "slot_counts": [
            round(sums[i] / ns[i], 2)
            if ns[i]
            else None
            for i in range(SLOTS)
        ],

        "slot_sample_counts": ns,
        "lookback_days": lookback_days,
        "historical_dates": used,
    }

    # Optional historical observations.
    if include_distribution:
        result["slot_values"] = slot_values

    return result


class handler(BaseHTTPRequestHandler):

    def _send(self, status, payload, max_age=60):
        body = json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")

        self.send_response(status)

        self.send_header(
            "Content-Type",
            "application/json; charset=utf-8",
        )

        self.send_header(
            "Access-Control-Allow-Origin", "*"
        )

        self.send_header(
            "Access-Control-Allow-Methods",
            "GET, OPTIONS",
        )

        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type",
        )

        self.send_header(
            "Cache-Control",
            f"public, max-age={max_age}",
        )

        self.send_header(
            "Content-Length",
            str(len(body)),
        )

        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._send(204, {}, max_age=0)

    def do_GET(self):
        try:
            q = parse_qs(
                urlparse(self.path).query
            )

            sensor = (
                q.get("sensor") or [""]
            )[0]

            if (
                not sensor.startswith("AMPM18-KJ")
                or not sensor[9:].isdigit()
            ):
                raise ValueError(
                    "A valid sensor ID is required, "
                    "e.g. AMPM18-KJ016"
                )

            requested = (
                q.get("date")
                or [datetime.now(JST).date().isoformat()]
            )[0]

            selected = date.fromisoformat(requested)

            lookback = int(
                (q.get("lookback_days") or ["180"])[0]
            )

            max_days = int(
                (q.get("max_days") or ["120"])[0]
            )

            distribution_param = (
                q.get("include_distribution") or ["false"]
            )[0].lower()

            if distribution_param not in (
                "true", "false", "1", "0"
            ):
                raise ValueError(
                    "include_distribution must be true or false"
                )

            include_distribution = (
                distribution_param in ("true", "1")
            )

            if not (
                1 <= lookback <= 730
                and 1 <= max_days <= 365
            ):
                raise ValueError(
                    "lookback_days must be 1..730 "
                    "and max_days 1..365"
                )

            result = make_profile(
                sensor,
                selected,
                lookback,
                max_days,
                include_distribution=include_distribution,
            )

            self._send(
                200,
                result,
                max_age=(
                    30 if not result["complete"]
                    else 3600
                ),
            )

        except ValueError as e:
            self._send(
                400,
                {"error": str(e)},
                max_age=0,
            )

        except requests.RequestException as e:
            self._send(
                502,
                {
                    "error": "Historical data service unavailable",
                    "detail": str(e),
                },
                max_age=0,
            )

        except Exception as e:
            import traceback

            traceback.print_exc()

            self._send(
                500,
                {
                    "error": type(e).__name__,
                    "detail": str(e),
                },
                max_age=0,
            )