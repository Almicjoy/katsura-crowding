"""Reusable Katsura Wi-Fi sensor installation history and date filtering.

Dates are inclusive; documented stopped intervals override operational periods.
Use sensor_is_eligible(sensor_id, day) to retain only the latest operational
installation, or get_sensor_period(sensor_id, day) to inspect the applicable period.
Keep this module beside your preparation scripts, or on PYTHONPATH.
"""
from __future__ import annotations
from datetime import date, datetime
from typing import NamedTuple

class SensorPeriod(NamedTuple):
    code: str | None
    start: str
    end: str | None
    status: str

SENSOR_HISTORY: dict[str, tuple[SensorPeriod, ...]] = {
    'AMPM18-KJ008': (SensorPeriod('KJ008-1','2021-09-29','2025-04-14','operational'), SensorPeriod('KJ008-2','2025-04-15',None,'operational')),
    'AMPM18-KJ009': (SensorPeriod('KJ009-1','2021-09-29',None,'operational'),),
    'AMPM18-KJ010': (SensorPeriod('KJ010-1','2021-09-30','2022-11-30','operational'), SensorPeriod('KJ010-2','2022-12-01','2024-12-20','operational'), SensorPeriod(None,'2024-12-21','2025-05-20','stopped'), SensorPeriod('KJ010-3','2025-05-21','2025-06-02','operational'), SensorPeriod(None,'2025-06-03','2025-06-24','stopped'), SensorPeriod('KJ010-4','2025-06-25',None,'operational')),
    'AMPM18-KJ011': (SensorPeriod('KJ011-1','2021-09-29','2025-04-14','operational'), SensorPeriod('KJ011-2','2025-04-15',None,'operational'), SensorPeriod(None,'2026-05-01','2026-06-21','stopped')),
    'AMPM18-KJ012': (SensorPeriod('KJ012-1','2021-09-29',None,'operational'),),
    'AMPM18-KJ013': (SensorPeriod('KJ013-1','2021-09-29',None,'operational'),),
    'AMPM18-KJ014': (SensorPeriod('KJ014-1','2021-09-29','2025-02-22','operational'), SensorPeriod(None,'2025-02-23','2025-06-24','stopped'), SensorPeriod('KJ014-2','2025-06-25',None,'operational')),
    'AMPM18-KJ015': (SensorPeriod('KJ015-1','2021-09-29',None,'operational'),),
    'AMPM18-KJ016': (SensorPeriod('KJ016-1','2021-09-29',None,'operational'),),
    'AMPM18-KJ017': (SensorPeriod('KJ017-1','2021-09-29',None,'operational'),),
}

def _iso_day(day: str | date | datetime) -> str:
    if isinstance(day, datetime):
        return day.date().isoformat()
    if isinstance(day, date):
        return day.isoformat()
    return date.fromisoformat(day).isoformat()

def latest_operational_code(sensor_id: str) -> str:
    periods = SENSOR_HISTORY[sensor_id]
    operational = [p for p in periods if p.status == 'operational']
    if not operational:
        raise ValueError(f'No operational periods for {sensor_id}')
    return max(operational, key=lambda p: p.start).code

def get_sensor_period(sensor_id: str, day: str | date | datetime) -> SensorPeriod | None:
    day = _iso_day(day)
    matching = [p for p in SENSOR_HISTORY[sensor_id] if p.start <= day and (p.end is None or day <= p.end)]
    return next((p for p in matching if p.status == 'stopped'), None) or next((p for p in matching if p.status == 'operational'), None)

def sensor_is_eligible(sensor_id: str, day: str | date | datetime, policy: str = 'latest') -> bool:
    """latest: current operational version only; all: legacy no filtering."""
    if policy == 'all':
        return True
    if policy != 'latest':
        raise ValueError(f'Unknown policy: {policy}')
    period = get_sensor_period(sensor_id, day)
    return period is not None and period.status == 'operational' and period.code == latest_operational_code(sensor_id)

def exclusion_reason(sensor_id: str, day: str | date | datetime) -> str | None:
    """Reason a date is ineligible under latest-version policy, else None."""
    period = get_sensor_period(sensor_id, day)
    if period is None:
        return 'outside_documented_period'
    if period.status == 'stopped':
        return 'outage'
    if period.code != latest_operational_code(sensor_id):
        return 'previous_version'
    return None

# Backward-compatible names for existing preparation scripts.
sensor_period = get_sensor_period
sensor_is_current = sensor_is_eligible
