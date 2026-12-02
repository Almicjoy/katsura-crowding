"""Independent academic calendar for the Day Info 2 API.

This is intentionally separate from _academic_calendar.py, which remains unchanged.
Week numbers are consecutive seven-day blocks starting April 1 or October 1.
"""
from datetime import date, datetime, timedelta

CLASS_WEEKDAYS = {0, 1, 2, 3, 4}
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
PROBLEMS = []

_RAW = [
    {
        "name": "2021/22 October-March", "term": "fall",
        "start": "2021-10-01",
        "classes": ("2021-10-01", "2022-01-24"),
        "exams-feedback": ("2022-01-25", "2022-02-07"),
        "breaks": [("winter", "2021-12-29", "2022-01-03"), ("spring", "2022-02-08", "2022-03-31")],
        "events": {
            "2021-10-02": "Entrance Ceremonies",
            "2022-01-04": "Date Available for Make-up Classes",
            "2022-01-20": "Date Available for Make-up Classes",
            "2022-01-14": "Day before Common Test for University Admissions",
            "2022-01-15": "Common Test for University Admissions (1st day)",
            "2022-01-16": "Common Test for University Admissions (2nd day)",  
            "2022-03-24": "Completion Ceremonies",
            "2022-03-25": "Graduation Ceremonies",
        },
        "holiday": {
            "2021-11-03": "Culture Day",
            "2021-11-19": "November Festival",
            "2021-11-22": "November Festival",
            "2021-11-23": "Labor Thanksgiving Day",
            "2022-01-10": "Coming of Age Day",
            "2022-02-11": "National Foundation Day",
            "2022-02-23": "Emperor's Birthday",
            "2022-03-21": "Vernal Equinox Day",
        },
    },
        {
        "name": "2022/23 April-September", "term": "spring",
        "start": "2022-04-01",
        "adjustment-period": ("2022-04-01", "2022-04-07"),
        "classes": ("2022-04-08", "2022-07-21"),
        "exams-feedback": ("2022-07-22", "2022-08-04"),
        "breaks": [("summer", "2022-08-05", "2022-09-30")],
        "events": {
            "2022-04-07": "Entrance Ceremonies",
            "2022-09-24": "Completion Ceremonies", # missing data
        },
        "holiday": {
            "2022-04-29": "Showa Day",
            "2022-05-03": "Constitution Memorial Day",
            "2022-05-04": "Greenery Day",
            "2022-05-05": "Children's Day",
            "2022-06-18": "University Foundation Day",
            "2022-07-18": "Marine Day",
            "2022-07-23": "Sports Day",
            "2022-08-11": "Mountain Day",
            "2022-09-19": "Respect for the Aged Day",
            "2022-09-23": "Autumnal Equinox Day",
        },
    },
    {
        "name": "2022/23 October-March", "term": "fall",
        "start": "2022-10-01",
        "classes": ("2022-10-03", "2023-01-24"),
        "exams-feedback": ("2023-01-25", "2023-02-07"),
        "breaks": [("winter", "2022-12-29", "2023-01-03"), ("spring", "2023-02-08", "2023-03-31")],
        "rescheduling": {
            "2023-01-10": (0, 12),  # rescheduled to 12th Monday class
        },
        "events": {
            "2022-10-02": "Entrance Ceremonies",    # missing data
            "2022-12-03": "TOEFL Test Day",
            "2023-01-04": "Date Available for Make-up Classes",
            "2023-01-14": "Research and Exercise-based Class Day",
            "2023-01-13": "Day before Common Test for University Admissions",
            "2023-01-14": "Common Test for University Admissions (1st day)",
            "2023-01-15": "Common Test for University Admissions (2nd day)",  
            "2023-03-24": "Completion Ceremonies",
            "2023-03-25": "Graduation Ceremonies", # missing data
        },
        "holiday": {
            "2022-10-10": "Sports Day",
            "2022-11-03": "Culture Day",
            "2022-11-21": "November Festival",
            "2022-11-22": "November Festival",
            "2022-11-23": "Labor Thanksgiving Day",
            "2023-01-09": "Coming of Age Day",
            "2023-02-11": "National Foundation Day",
            "2023-02-23": "Emperor's Birthday",
            "2023-03-21": "Vernal Equinox Day",
        },
    },
    {
        "name": "2023/24 April-September", "term": "spring",
        "start": "2023-04-01",
        "adjustment-period": ("2023-04-03", "2023-04-07"),
        "classes": ("2023-04-10", "2023-07-21"),
        "exams-feedback": ("2023-07-24", "2023-08-04"),
        "breaks": [("summer", "2023-08-05", "2023-09-30")],
        "events": {
            "2023-04-07": "Entrance Ceremonies",
            "2023-07-18": "Date Available for Make-up Classes",
            "2023-09-25": "Completion Ceremonies",
        },
        "holiday": {
            "2023-04-29": "Showa Day",
            "2023-05-03": "Constitution Memorial Day",
            "2023-05-04": "Greenery Day",
            "2023-05-05": "Children's Day",
            "2023-06-18": "University Foundation Day",
            "2023-07-17": "Marine Day",
            "2023-08-11": "Mountain Day",
            "2023-09-18": "Respect for the Aged Day",
            "2023-09-23": "Autumnal Equinox Day",
        },
    },
    {
        "name": "2023/24 October-March", "term": "fall",
        "start": "2023-10-01",
        "classes": ("2023-10-02", "2024-01-23"),
        "exams-feedback": ("2024-01-24", "2024-02-06"),
        "breaks": [("winter", "2023-12-29", "2024-01-03"), ("spring", "2024-02-07", "2024-03-31")],
        "rescheduling": {
            "2023-12-26": (4, 11),  # rescheduled to 11th Friday class
            "2024-01-23": (4, 14), # rescheduled to 14th Friday class
        },
        "events": {
            "2023-10-07": "Entrance Ceremonies",
            "2024-01-04": "Date Available for Make-up Classes",
            "2024-01-12": "Day before Common Test for University Admissions",
            "2024-01-13": "Common Test for University Admissions (1st day)",
            "2024-01-14": "Common Test for University Admissions (2nd day)",
            "2024-03-25": "Completion Ceremonies",
            "2024-03-26": "Graduation Ceremonies",
        },
        "holiday": {
            "2023-10-09": "Sports Day",
            "2023-11-03": "Culture Day",
            "2023-11-22": "November Festival",
            "2023-11-23": "Labor Thanksgiving Day",
            "2023-11-24": "November Festival",
            "2024-01-08": "Coming of Age Day",
            "2024-02-12": "National Foundation Day",
            "2024-02-23": "Emperor's Birthday",
            "2024-03-20": "Vernal Equinox Day",
        },
    },
    {
        "name": "2024/25 April-September", "term": "spring",
        "start": "2024-04-01",
        "adjustment-period": ("2024-04-01", "2024-04-05"),
        "classes": ("2024-04-08", "2024-07-22"),
        "exams-feedback": ("2024-07-23", "2024-08-05"),
        "breaks": [("summer", "2024-08-06", "2024-09-30")],
        "rescheduling": {
            "2024-05-02": (0, 4),  # rescheduled to 4th Monday class
        },
        "events": {
            "2024-04-05": "Entrance Ceremonies",
            "2024-07-17": "Date Available for Make-up Classes",
            "2024-09-24": "Completion Ceremonies",
        },
        "holiday": {
            "2024-04-29": "Showa Day",
            "2024-05-03": "Constitution Memorial Day",
            "2024-05-06": "Children's Day",
            "2024-06-18": "University Foundation Day",
            "2024-07-15": "Marine Day",
            "2024-08-12": "Mountain Day",
            "2024-09-16": "Respect for the Aged Day",
            "2024-09-23": "Autumnal Equinox Day",
        },
    },
    {
        "name": "2024/25 October-March", "term": "fall",
        "start": "2024-10-01",
        "classes": ("2024-10-01", "2025-01-24"),
        "exams-feedback": ("2025-01-27", "2025-02-07"),
        "breaks": [("winter", "2024-12-30", "2025-01-03"), ("spring", "2025-02-08", "2025-03-31")],
        "rescheduling": {
            "2024-10-15": (0, 2),  # rescheduled to 2nd Monday class
            "2025-01-15": (0, 13),  # rescheduled to 13th Monday class
        },  
        "events": {
            "2024-10-05": "Entrance Ceremonies",
            "2025-01-17": "Day before Common Test for University Admissions",
            "2025-01-18": "Common Test for University Admissions (1st day)",
            "2025-01-19": "Common Test for University Admissions (2nd day)",
            "2025-01-21": "Date Available for Make-up Classes",
            "2025-01-23": "Date Available for Make-up Classes",
            "2025-03-24": "Completion Ceremonies",
            "2025-03-25": "Graduation Ceremonies",
        },
        "holiday": {
            "2024-10-14": "Sports Day",
            "2024-11-04": "Culture Day",
            "2024-11-20": "November Festival",
            "2024-11-21": "November Festival",
            "2024-11-22": "November Festival",
            "2025-01-13": "Coming of Age Day",
            "2025-02-11": "National Foundation Day",
            "2025-02-24": "Emperor's Birthday",
            "2025-03-20": "Vernal Equinox Day",
        },
    },
    {
        "name": "2025/26 April-September", "term": "spring",
        "start": "2025-04-01",
        "adjustment-period": ("2025-04-01", "2025-04-07"),
        "classes": ("2025-04-08", "2025-07-22"),
        "exams-feedback": ("2025-07-23", "2025-08-05"),
        "breaks": [("summer", "2025-08-06", "2025-09-30")],
        "rescheduling": {
            "2025-07-17": (0, 14),  # rescheduled to 14th Monday class
        },
        "events": {
            "2025-04-07": "Entrance Ceremonies",
            "2025-07-18": "Date Available for Make-up Classes",
            "2025-09-24": "Completion Ceremonies",
        },
        "holiday": {
            "2025-04-29": "Showa Day",
            "2025-05-05": "Children's Day",
            "2025-05-06": "Greenery Day",
            "2025-06-18": "University Foundation Day",
            "2025-07-21": "Marine Day",
            "2025-08-11": "Mountain Day",
            "2025-09-15": "Respect for the Aged Day",
            "2025-09-23": "Autumnal Equinox Day",
        },
    },
    {
        "name": "2025/26 October-March", "term": "fall",
        "start": "2025-10-01",
        "classes": ("2025-10-01", "2026-01-26"),
        "exams-feedback": ("2026-01-27", "2026-02-09"),
        "breaks": [("winter", "2025-12-29", "2026-01-03"), ("spring", "2026-02-10", "2026-03-31")],
        "rescheduling": {
            "2025-10-15": (0, 2),  # rescheduled to 2nd Monday class
            "2025-11-06": (0, 5),  # rescheduled to 5th Monday class
        },
        "events": {
            "2025-10-04": "Entrance Ceremonies",
            "2026-01-16": "Day before Common Test for University Admissions",
            "2026-01-17": "Common Test for University Admissions (1st day)",
            "2026-01-18": "Common Test for University Admissions (2nd day)",
            "2026-01-21": "Date Available for Make-up Classes",
            "2026-01-22": "Date Available for Make-up Classes",
            "2026-03-23": "Graduation Ceremonies",
        },
        "holiday": {
            "2025-10-13": "Sports Day",
            "2025-11-03": "Culture Day",
            "2025-11-21": "November Festival",
            "2025-11-24": "Labor Thanksgiving Day",
            "2025-11-25": "November Festival",
            "2026-01-12": "Coming of Age Day",
            "2026-02-11": "National Foundation Day",
            "2026-02-23": "Emperor's Birthday",
            "2026-03-20": "Vernal Equinox Day",
        },
    },
    {
        "name": "2026/27 April-September", "term": "spring",
        "start": "2026-04-01",
        "adjustment-period": ("2026-04-01", "2026-04-07"),
        "classes": ("2026-04-08", "2026-07-22"),
        "exams-feedback": ("2026-07-23", "2026-08-05"),
        "breaks": [("summer", "2026-08-06", "2026-09-30")],
        "rescheduling": {
            "2026-05-01": (0, 4),  # rescheduled to 4th Monday class
        },
        "events": {
            "2026-04-07": "Entrance Ceremonies",
            "2026-09-24": "Completion Ceremonies",
        },
        "holiday": {
            "2026-04-29": "Showa Day",
            "2026-05-04": "Greenery Day",
            "2026-05-05": "Children's Day",
            "2026-05-06": "Constitution Memorial Day",
            "2026-06-18": "University Foundation Day",
            "2026-07-20": "Marine Day",
            "2026-08-11": "Mountain Day",
            "2026-09-21": "Respect for the Aged Day",
            "2026-09-22": "Citizens' Holiday",
            "2026-09-23": "Autumnal Equinox Day"
        },
    },
    {
        "name": "2026/27 October-March", "term": "fall",
        "start": "2026-10-01",
        "classes": ("2026-10-01", "2027-01-22"),
        "exams-feedback": ("2027-01-25", "2027-02-05"),
        "breaks": [("winter", "2026-12-29", "2027-01-03"), ("spring", "2027-02-08", "2027-03-31")],
        "rescheduling": {
            "2026-10-15": (0, 2),  # rescheduled to 2nd Monday class
            "2026-11-26": (1, 7),  # rescheduled to 7th Tuesday class
        },
        "events": {
            "2026-10-03": "Entrance Ceremonies",
            "2027-01-15": "Day before Common Test for University Admissions",
            "2027-01-16": "Common Test for University Admissions (1st day)",
            "2027-01-17": "Common Test for University Admissions (2nd day)",
            "2027-01-20": "Date Available for Make-up Classes",
            "2027-03-23": "Graduation Ceremonies",
        },
        # days inside the class period with no classes -> reason shown to the frontend
        "holiday": {
            "2026-10-12": "Sports Day",
            "2026-11-03": "Culture Day",
            "2026-11-20": "November Festival",
            "2026-11-23": "Labor Thanksgiving Day",
            "2026-11-24": "November Festival",
            "2027-01-11": "Coming of Age Day",
            "2027-02-11": "National Foundation Day",
            "2027-02-23": "Emperor's Birthday",
            "2027-03-22": "Vernal Equinox Day",
        },
    },
    {
        "name": "2027/28 April-September", "term": "spring",
        "start": "2027-04-01",
        "adjustment-period": ("2027-04-01", "2027-04-07"),
        "classes": ("2027-04-08", "2027-07-22"),
        "exams-feedback": ("2027-07-23", "2027-08-05"),
        "breaks": [("summer", "2027-08-06", "2027-09-30")],
        "rescheduling": {
            "2027-07-22": (0, 14),  # rescheduled to 14th Monday class
        },
        "events": {
            "2027-04-07": "Entrance Ceremonies",
            "2027-09-24": "Completion Ceremonies",
        },
        "holiday": {
            "2027-04-29": "Showa Day",
            "2027-05-03": "Constitution Memorial Day",
            "2027-05-04": "Greenery Day",
            "2027-05-05": "Children's Day",
            "2027-06-18": "University Foundation Day",
            "2027-07-19": "Marine Day",
            "2027-08-11": "Mountain Day",
            "2027-09-20": "Respect for the Aged Day",
            "2027-09-23": "Autumnal Equinox Day"
        },
    },
    {
        "name": "2027/28 October-March", "term": "fall",
        "start": "2027-10-01",
        "classes": ("2027-10-01", "2028-01-24"),
        "exams-feedback": ("2028-01-25", "2028-02-07"),
        "breaks": [("winter", "2027-12-29", "2028-01-03"), ("spring", "2028-02-08", "2028-03-31")],
        "rescheduling": {
            "2027-10-14": (0, 2),  # rescheduled to 2nd Monday class
        },
        "events": {
            "2027-10-02": "Entrance Ceremonies",
            "2028-01-04": "Date Available for Make-up Classes",
            "2028-01-14": "Day before Common Test for University Admissions",
            "2028-01-15": "Common Test for University Admissions (1st day)",
            "2028-01-16": "Common Test for University Admissions (2nd day)",
            "2028-03-23": "Graduation Ceremonies",
        },
        "holiday": {
            "2027-10-11": "Sports Day",
            "2027-11-03": "Culture Day",
            "2027-11-19": "November Festival",
            "2027-11-22": "November Festival",
            "2027-11-23": "Labor Thanksgiving Day",
            "2028-01-10": "Coming of Age Day",
            "2028-02-11": "National Foundation Day",
            "2028-02-23": "Emperor's Birthday",
            "2028-03-20": "Vernal Equinox Day",
        },
    },
]




def _d(value):
    return date.fromisoformat(value)


def _rng(value):
    return (_d(value[0]), _d(value[1]))


def _within(day, bounds):
    return bounds[0] <= day <= bounds[1]


def _resched(name, raw):
    out = {}
    for iso, value in (raw or {}).items():
        try:
            wd, number = map(int, value)
            if not (0 <= wd <= 6 and number >= 1):
                raise ValueError("weekday must be 0-6, lecture number >= 1")
            out[iso] = (wd, number)
        except (ValueError, TypeError) as exc:
            PROBLEMS.append(f"{name}: invalid rescheduling {iso}: {exc}")
    return out


SEMESTERS = []
for record in sorted(_RAW, key=lambda r: r["start"]):
    start = _d(record["start"])
    end = date(start.year, 9, 30) if start.month == 4 else date(start.year + 1, 3, 31)
    SEMESTERS.append({
        "name": record["name"],
        "term": 1 if start.month == 4 else 2,
        "start": start,
        "end": end,
        "classes": _rng(record["classes"]),
        "exams-feedback": _rng(record["exams-feedback"]),
        "breaks": [(label, _d(a), _d(b)) for label, a, b in record["breaks"]],
        "events": record.get("events", {}),
        "holiday": record.get("holiday", {}),
        "rescheduling": _resched(record["name"], record.get("rescheduling")),
    })


def get_semester(day):
    """Return the calendar semester containing a date, or None."""
    if isinstance(day, datetime):
        day = day.date()
    elif isinstance(day, str):
        day = _d(day)
    return next((s for s in SEMESTERS if s["start"] <= day <= s["end"]), None)


def get_break_name(sem, day):
    for label, start, end in sem["breaks"]:
        if start <= day <= end:
            return {"summer": "Summer Break", "winter": "Winter Break",
                    "spring": "Spring Break"}.get(label, "Academic Break")
    return None


def assign_day_type(day, sem=None):
    """Holiday > weekend > break > class/exam weekday > non-class weekday."""
    if isinstance(day, str):
        day = _d(day)
    if isinstance(day, datetime):
        day = day.date()
    if sem is None:
        sem = get_semester(day)
    if sem is None:
        return None
    if day.isoformat() in sem["holiday"]:
        return "holiday"
    if day.weekday() not in CLASS_WEEKDAYS:
        return "weekend"
    if get_break_name(sem, day):
        return "non_class_weekday"
    if (_within(day, sem["classes"]) or
            _within(day, sem["exams-feedback"])):
        return "class_weekday"
    return "non_class_weekday"


def _number_sessions(sem):
    """Keep lecture numbers separate from class-day classification.

    Events without an explicitly assigned lecture number retain no lecture number,
    consistent with the original calendar's counting convention.
    """
    out, count = {}, {}
    day = sem["classes"][0]
    while day <= sem["classes"][1]:
        iso = day.isoformat()
        if iso in sem["rescheduling"] and not get_break_name(sem, day) and iso not in sem["holiday"]:
            wd, number = sem["rescheduling"][iso]
            count[wd] = number
            out[iso] = (number, wd)
        elif (assign_day_type(day, sem) == "class_weekday"
              and iso not in sem["events"]):
            wd = day.weekday()
            count[wd] = count.get(wd, 0) + 1
            out[iso] = (count[wd], wd)
        day += timedelta(days=1)
    return out


for semester in SEMESTERS:
    semester["sessions"] = _number_sessions(semester)


