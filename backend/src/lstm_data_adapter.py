"""Assemble LSTM inference requests from existing Katsura endpoints.

No training-time data are read except an explicitly selected historical-profile
pickle for LSTM-2. Historical replay requires exact date-keyed profiles; live
LSTM-2 is deliberately refused when the cache has no entries for that date.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo
import os

import requests

from src.lstm_inference import InputError, SENSORS, VARIANTS

JST = ZoneInfo('Asia/Tokyo')


def _base_url():
    url = os.getenv('LSTM_SOURCE_API_BASE', '').rstrip('/')
    if not url.startswith(('https://', 'http://')):
        raise RuntimeError('Set LSTM_SOURCE_API_BASE to your trusted API origin (http:// or https://)')
    return url


def _get_json(session, path, params):
    try:
        response = session.get(_base_url() + path, params=params, timeout=25)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise RuntimeError(f'Cannot retrieve {path}: {exc}') from exc
    if not isinstance(payload, dict) or payload.get('error'):
        raise RuntimeError(f'Unexpected response from {path}: {payload!r}')
    return payload


def _weather(hour):
    w = hour.get('weather')
    return w if isinstance(w, dict) else {}


def _counts_and_weather(payload, day, sensor):
    if payload.get('sensor') != sensor:
        raise InputError(f'WiFi endpoint returned a different sensor for {day}')
    actual_day = payload.get('date')
    if isinstance(actual_day, dict):
        actual_day = actual_day.get('date')
    if actual_day != day:
        raise InputError(f'WiFi endpoint returned a different date for {day}')
    hours = payload.get('hours')
    if not isinstance(hours, list) or len(hours) != 24:
        raise InputError(f'Expected 24 hours for {day}; use detail=full')
    slots = {}
    seen_hours = set()
    for h in hours:
        try:
            hour = int(h['hour'])
        except (KeyError, ValueError, TypeError):
            raise InputError(f'Invalid hour in WiFi data for {day}') from None
        if hour in seen_hours or hour not in range(24):
            raise InputError(f'Duplicate or invalid hour in WiFi data for {day}')
        seen_hours.add(hour)
        values = h.get('slot_counts')
        if not isinstance(values, list) or len(values) != 12:
            raise InputError(f'Expected 12 five-minute counts for hour {hour} on {day}')
        weather = _weather(h)
        for minute_index, value in enumerate(values):
            timestamp = datetime.fromisoformat(day).replace(tzinfo=JST, hour=hour, minute=minute_index*5)
            slots[timestamp] = {'users': value,
                                'temperature': weather.get('temp_c', weather.get('temperature')),
                                'rainfall': weather.get('precipitation_mm', weather.get('rain_mm', weather.get('rainfall')))}
    return slots


@lru_cache(maxsize=2)
def _profiles(path):
    import pandas as pd
    frame = pd.read_pickle(path, compression="infer")  # Only trusted, locally deployed files; never user-uploaded pickle.
    required = {'sensor', 'date', '5_min_period', 'historical_profile'}
    if not required.issubset(frame.columns):
        raise RuntimeError(f'Profile pickle lacks {required - set(frame.columns)}')
    if frame.duplicated(['sensor', 'date', '5_min_period']).any():
        raise RuntimeError('Profile pickle has duplicate sensor/date/period keys')
    return frame.set_index(['sensor', 'date', '5_min_period'])['historical_profile']


def _profile_for(series, sensor, timestamp):
    key = (sensor, timestamp.date().isoformat(), timestamp.hour*12 + timestamp.minute//5)
    try:
        value = float(series.loc[key])
    except (KeyError, ValueError, TypeError):
        raise InputError(f'No historical profile for {key}; live LSTM-2 needs a deployment profile generator') from None
    import math
    if not math.isfinite(value) or value < 0:
        raise InputError(f'Historical profile is missing/invalid for {key}')
    return value


def build_request(sensor_id, variant, *, origin_timestamp=None, date=None, period=None, include_actuals=False):
    """Build the exact request accepted by src.lstm_inference.predict().

    For live requests, choose the latest consecutive completed window; never
    interpret a partial slot as a final observation. The endpoint's slot labels
    follow training convention (00:00 represents the 00:00-00:05 interval).
    """
    if sensor_id not in SENSORS or variant not in VARIANTS:
        raise InputError('Unsupported sensor_id or variant')
    if type(include_actuals) is not bool:
        raise InputError('include_actuals must be boolean')
    if date is not None or period is not None:
        if origin_timestamp is not None:
            raise InputError('Use either origin_timestamp or date and period')
        if type(period) is not int or not 0 <= period <= 287:
            raise InputError('period must be an integer from 0 to 287')
        try:
            from datetime import date as Date
            day_value = Date.fromisoformat(date)
            if day_value.isoformat() != date:
                raise ValueError()
        except (TypeError, ValueError):
            raise InputError('date must be YYYY-MM-DD') from None
        origin_timestamp = (datetime.combine(day_value, datetime.min.time(), tzinfo=JST)
                            + timedelta(minutes=5*period)).isoformat()
    now = datetime.now(JST)
    live = origin_timestamp is None
    if live:
        origin = now.replace(minute=(now.minute//5)*5, second=0, microsecond=0) - timedelta(minutes=5)
    else:
        try:
            origin = datetime.fromisoformat(origin_timestamp)
        except (TypeError, ValueError):
            raise InputError('origin_timestamp must be ISO 8601 with timezone') from None
        if origin.tzinfo is None or origin.utcoffset() is None:
            raise InputError('origin_timestamp must include a timezone')
        origin = origin.astimezone(JST)
        if origin.second or origin.microsecond or origin.minute % 5:
            raise InputError('origin_timestamp must align to five-minute slots')
        if origin > now.replace(minute=(now.minute//5)*5, second=0, microsecond=0) - timedelta(minutes=5):
            raise InputError('Requested origin is not a completed five-minute interval')
    lookback, horizon = 12, 4
    step = timedelta(minutes=5)
    with requests.Session() as session:
        day = now.date().isoformat() if live else origin.date().isoformat()
        payload = _get_json(session, '/api/history_day_cache',
                            {'sensor': sensor_id, 'date': day, 'detail': 'full'})
        all_slots = _counts_and_weather(payload, day, sensor_id)
        if live:
            # final_through is an interval END; our timestamps are STARTS.
            cutoff = origin
            final_through = payload.get('data', {}).get('final_through')
            if final_through:
                end = datetime.fromisoformat(f'{day}T{final_through}').replace(tzinfo=JST)
                cutoff = min(cutoff, end - step)
            candidates = sorted((t for t in all_slots if t <= cutoff), reverse=True)
            origin = next((t for t in candidates
                           if (t + horizon*step).date() == t.date()
                           and all(all_slots.get(t-i*step, {}).get('users') is not None
                                   for i in range(lookback))), None)
            if origin is None:
                raise InputError('No complete 12-observation window today')
            # Avoid presenting old forecasts as live if the source is delayed.
            if now - (origin + step) >= horizon*step:
                raise InputError(f'Latest complete WiFi window is stale: {origin.isoformat()}')
        past = [origin - step*(lookback-1-i) for i in range(lookback)]
        future = [origin + step*(i+1) for i in range(horizon)]
        if any(t.date() != origin.date() for t in past + future):
            raise InputError('Observation and forecast window must remain within one JST calendar day')
        calendar = None
        if variant == 'LSTM-3':
            calendar = _get_json(session, '/api/day_info_2', {'date': origin.date().isoformat()})
            if calendar.get('date') != origin.date().isoformat():
                raise InputError('Calendar API returned the wrong date')
    request = {'sensor_id': sensor_id, 'variant': variant, 'origin_timestamp': origin.isoformat(), 'observations': []}
    for t in past:
        record = all_slots.get(t)
        if not record or record['users'] is None:
            raise InputError(f'Missing completed WiFi observation at {t.isoformat()}')
        obs = {'timestamp': t.isoformat(), 'users': record['users']}
        if variant == 'LSTM-3':
            obs['temperature'] = record['temperature']
            obs['rainfall'] = record['rainfall']
        request['observations'].append(obs)
    if variant == 'LSTM-3':
        request['calendar'] = {key: calendar.get(key) for key in ('semester_week', 'term', 'day_type', 'academic_phase')}
    if variant == 'LSTM-2':
        path = os.getenv('LSTM_PROFILE_CACHE_FILE')

        if not path or not Path(path).is_file():
            raise RuntimeError(
                'Set LSTM_PROFILE_CACHE_FILE to the trusted deployed '
                'profiles_*.pkl or profiles_*.pkl.gz'
            )

        series = _profiles(str(Path(path).resolve()))

        for t, obs in zip(past, request['observations']):
            obs['historical_profile'] = _profile_for(
                series, sensor_id, t
            )

        request['future_historical_profile'] = [
            _profile_for(series, sensor_id, t)
            for t in future
        ]
    if include_actuals:
        request['_actual_counts'] = {t.isoformat(): all_slots.get(t, {}).get('users')
                                     for t in future}
    return request
