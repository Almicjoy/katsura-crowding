"""GET /api/day_info_2?date=YYYY-MM-DD (defaults to today in JST)."""
import json
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from api._academic_calendar_2 import (
    DAY_NAMES,
    assign_day_type,
    get_break_name,
    get_semester,
)


def get_academic_phase(day, sem):
    """Return one academic phase, including dates outside teaching periods.

    Priority matters: winter break overlaps the fall classes range.
    """
    if sem is None:
        return None

    for label, start, end in sem["breaks"]:
        if start <= day <= end:
            return f"{label}_break"

    adjustment = sem.get("adjustment-period")
    if adjustment and adjustment[0] <= day <= adjustment[1]:
        return "adjustment"

    exam_start, exam_end = sem["exams-feedback"]
    if exam_start <= day <= exam_end:
        return "exams"

    class_start, class_end = sem["classes"]
    if class_start <= day <= class_end:
        return "classes"

    return "other"


def build_day_info(day):
    """Build the API response using the reusable calendar definitions."""
    if isinstance(day, datetime):
        day = day.date()
    elif isinstance(day, str):
        day = date.fromisoformat(day)

    iso = day.isoformat()
    base = {"date": iso, "weekday": DAY_NAMES[day.weekday()]}
    sem = get_semester(day)
    if sem is None:
        return {
            **base, "semester": None, "term": None,
            "is_class_day": 0, "lecture_number": None,
            "semester_start": None, "semester_end": None,
            "day_type": None, "academic_phase": None, "description": None,
            "semester_week": None, "rescheduled": 0,
        }

    day_type = assign_day_type(day, sem)
    held = sem["sessions"].get(iso)
    descriptions = []
    for entry in (
        sem["holiday"].get(iso),
        sem["events"].get(iso),
        get_break_name(sem, day),
    ):
        if entry and str(entry) not in descriptions:
            descriptions.append(str(entry))

    return {
        **base,
        "semester": sem["name"],
        "term": sem["term"],
        "is_class_day": int(day_type == "class_weekday"),
        "lecture_number": held[0] if held else None,
        "semester_start": sem["start"].isoformat(),
        "semester_end": sem["end"].isoformat(),
        "day_type": day_type,
        "academic_phase": get_academic_phase(day, sem),
        "description": "; ".join(descriptions) if descriptions else None,
        "semester_week": (day - sem["start"]).days // 7 + 1,
        "rescheduled": int(iso in sem["rescheduling"]),
    }


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            params = parse_qs(urlparse(self.path).query)
            requested = params.get("date", [None])[0]
            day = (date.fromisoformat(requested) if requested else
                   datetime.now(ZoneInfo("Asia/Tokyo")).date())
            payload, status = build_day_info(day), 200
        except ValueError:
            payload, status = {"error": "Invalid date; use YYYY-MM-DD"}, 400

        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "public, max-age=3600" if status == 200 else "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)
