"""Inference matching experiments/05_lstm/train.py model_config.json.

No training-data access is required. The caller supplies 12 complete slots and
variant-specific features. Artifacts are loaded once per warm Python process.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
import json
import os

import joblib
import numpy as np

DAY_TYPES = ('class_weekday', 'non_class_weekday', 'weekend', 'holiday')
PHASES = ('adjustment', 'classes', 'exams', 'summer_break', 'winter_break', 'spring_break', 'other')
SENSORS = {'AMPM18-KJ011': 'kj011', 'AMPM18-KJ016': 'kj016'}
VARIANTS = {'LSTM-1', 'LSTM-2', 'LSTM-3'}

class InputError(ValueError):
    pass


def _number(value, name, *, nonnegative=False):
    try:
        number = float(value)
    except (ValueError, TypeError):
        raise InputError(f'{name} must be numeric') from None
    if not np.isfinite(number) or (nonnegative and number < 0):
        raise InputError(f'{name} must be finite' + (' and nonnegative' if nonnegative else ''))
    return number


def _timestamp(value):
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise InputError('origin_timestamp must be an ISO 8601 timestamp with timezone offset') from None
    if result.tzinfo is None or result.utcoffset() is None:
        raise InputError('origin_timestamp must include a timezone offset')
    from zoneinfo import ZoneInfo
    result = result.astimezone(ZoneInfo('Asia/Tokyo'))
    if result.second or result.microsecond or result.minute % 5:
        raise InputError('origin_timestamp must align to a completed five-minute slot')
    return result


def _artifact_root():
    return Path(os.environ.get('LSTM_MODEL_ROOT', 'models/lstm')).resolve()


@lru_cache(maxsize=6)
def load_bundle(sensor, variant):
    if sensor not in SENSORS or variant not in VARIANTS:
        raise InputError('Unsupported sensor or variant')
    folder = _artifact_root() / SENSORS[sensor] / variant
    config_path = folder / 'model_config.json'
    if not config_path.is_file():
        raise FileNotFoundError(f'Model is not deployed: {sensor} {variant}')
    config = json.loads(config_path.read_text(encoding='utf-8'))
    if config.get('sensor_id') != sensor or config.get('variant') != variant:
        raise RuntimeError('Model config does not match its deployment folder')
    # Load only the filenames from our fixed, trusted bundle contract.
    for filename in ('model.tflite', 'preprocessing.joblib'):
        if not (folder / filename).is_file():
            raise FileNotFoundError(
                f'Missing deployment artifact: {filename}'
            )

    from src.litert_lstm import LiteRTLSTM

    model = LiteRTLSTM(folder / 'model.tflite')
    import tensorflow as tf
    model = tf.keras.models.load_model(folder / 'model.keras', compile=False)
    prep = joblib.load(folder / 'preprocessing.joblib')  # trusted build artifacts only
    return config, prep, model


def _features(request, config, origin):
    lookback = int(config['lookback'])
    horizon = int(config['horizon'])
    observations = request.get('observations')
    if not isinstance(observations, list) or len(observations) != lookback:
        raise InputError(f'observations must contain exactly {lookback} consecutive slots')
    variant = config['variant']
    seq_names = config['sequence_features']
    rows = []
    for i, obs in enumerate(observations):
        if not isinstance(obs, dict):
            raise InputError(f'observations[{i}] must be an object')
        expected = origin - timedelta(minutes=5 * (lookback - 1 - i))
        if 'timestamp' not in obs:
            raise InputError(f'observations[{i}].timestamp is required')
        if _timestamp(obs['timestamp']) != expected:
            raise InputError(f'observations[{i}] timestamp is not the expected consecutive slot')
        row = []
        for name in seq_names:
            if name not in obs or obs[name] is None:
                # The training code permits missing weather values via train-only median imputation.
                if name in ('temperature', 'rainfall'):
                    row.append(float('nan'))
                    continue
                raise InputError(f'observations[{i}].{name} is required')
            row.append(_number(obs[name], f'observations[{i}].{name}', nonnegative=name in ('users', 'historical_profile', 'rainfall')))
        rows.append(row)
    x = np.asarray(rows, dtype=np.float32)[None, :, :]
    future = [origin + timedelta(minutes=5*(i+1)) for i in range(horizon)]
    if any(t.date() != origin.date() for t in future):
        raise InputError('This model only supports forecasts whose four target slots remain on the same JST calendar day')
    context = []
    if variant == 'LSTM-2':
        values = request.get('future_historical_profile')
        if not isinstance(values, list) or len(values) != horizon:
            raise InputError(f'future_historical_profile must contain {horizon} values')
        context = [_number(v, f'future_historical_profile[{i}]', nonnegative=True) for i, v in enumerate(values)]
    elif variant == 'LSTM-3':
        calendar = request.get('calendar')
        if not isinstance(calendar, dict):
            raise InputError('calendar object is required for LSTM-3')
        day_type = calendar.get('day_type')
        phase = calendar.get('academic_phase')
        if day_type not in DAY_TYPES or phase not in PHASES:
            raise InputError('Invalid calendar day_type or academic_phase')
        week = _number(calendar.get('semester_week'), 'calendar.semester_week', nonnegative=True)
        if not week.is_integer() or week < 1:
            raise InputError('calendar.semester_week must be a positive integer')
        try:
            term = int(calendar.get('term'))
        except (ValueError, TypeError):
            raise InputError('calendar.term must be 1 or 2') from None
        if term not in (1, 2):
            raise InputError('calendar.term must be 1 or 2')
        # Training uses Python weekday numbering: Monday=0 ... Sunday=6.
        weekday = origin.weekday()
        periods = [t.hour*12 + t.minute//5 for t in future]
        context = ([np.sin(2*np.pi*p/288) for p in periods]
                   + [np.cos(2*np.pi*p/288) for p in periods]
                   + [week, float(term == 1), float(term == 2),
                      np.sin(2*np.pi*weekday/7), np.cos(2*np.pi*weekday/7)]
                   + [float(day_type == v) for v in DAY_TYPES]
                   + [float(phase == v) for v in PHASES])
    c = np.asarray(context, dtype=np.float32).reshape(1, -1)
    if x.shape[-1] != len(seq_names) or c.shape[-1] != len(config['context_features']):
        raise RuntimeError('Model feature dimensions disagree with model_config.json')
    return x, c, future


def predict(request):
    if not isinstance(request, dict):
        raise InputError('Request must be a JSON object')
    sensor = request.get('sensor_id')
    variant = request.get('variant')
    if sensor not in SENSORS or variant not in VARIANTS:
        raise InputError('sensor_id or variant is not supported')
    origin = _timestamp(request.get('origin_timestamp'))
    config, prep, model = load_bundle(sensor, variant)
    x, c, future = _features(request, config, origin)
    med = np.asarray(prep['feature_median'])
    x = np.where(np.isfinite(x), x, med)
    x = prep['scaler_x'].transform(x.reshape(-1, x.shape[-1])).reshape(x.shape).astype('float32')
    if c.shape[1]:
        cm = np.asarray(prep['context_median'])
        c = np.where(np.isfinite(c), c, cm)
        c = prep['scaler_c'].transform(c).astype('float32')
        inputs = [x, c]
    else:
        inputs = x
    pred = np.asarray(model.predict(inputs, verbose=0)).reshape(1, -1)
    if pred.shape[1] != len(future):
        raise RuntimeError('Model output horizon does not match configuration')
    values = prep['scaler_y'].inverse_transform(pred.reshape(-1, 1)).reshape(-1)
    values = np.maximum(values, 0)
    return {
        'sensor_id': sensor, 'variant': variant,
        'origin_timestamp': origin.isoformat(),
        'interval_minutes': config['interval_minutes'],
        'predictions': [{'timestamp': t.isoformat(), 'minutes_ahead': 5*(i+1),
                         'predicted_count': round(float(v), 3)}
                        for i, (t, v) in enumerate(zip(future, values))],
        'training_data_sha256': config.get('training_data_sha256'),
    }
