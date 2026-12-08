# LSTM 20-minute inference backend

This endpoint matches the artifacts and feature ordering saved by the updated `experiments/05_ltsm/train_2.py`.

## Install
Install `tensorflow`, `numpy`, `joblib`, and `scikit-learn` in the backend Python environment. Use **compatible TensorFlow and scikit-learn versions** with training. Never load `preprocessing.joblib` from untrusted uploads.

Copy the three deployment artifacts from each desired training folder, preserving this structure:

```
models/ltsm/
  kj011/LSTM-1/{model.keras,preprocessing.joblib,model_config.json}
  kj011/LSTM-2/{model.keras,preprocessing.joblib,model_config.json}
  kj011/LSTM-3/{model.keras,preprocessing.joblib,model_config.json}
  kj016/LSTM-1/{model.keras,preprocessing.joblib,model_config.json}
  kj016/LSTM-2/{model.keras,preprocessing.joblib,model_config.json}
  kj016/LSTM-3/{model.keras,preprocessing.joblib,model_config.json}
```

Set `LSTM_MODEL_ROOT` to the absolute or project-relative model directory if different from `models/ltsm`.

**Vercel caveat:** TensorFlow and multiple `.keras` files may exceed Python function bundle or memory limits. Check actual deployment size/runtime. A separate container inference service or lightweight ONNX/TFLite runtime may be necessary; this code does not assume TensorFlow works on every Vercel plan.

## POST /api/predict_20min

Provide `sensor_id` (`AMPM18-KJ011` or `AMPM18-KJ016`), `variant`, `origin_timestamp` (JST or another offset-aware ISO timestamp, aligned to 5 minutes), and exactly 12 chronological `observations`, each with a `timestamp` and `users`.

- LSTM-1: each observation needs `users`.
- LSTM-2: each observation additionally needs `historical_profile`; request needs `future_historical_profile` array of 4 values. These must be derived from the same leakage-safe historical-profile definition as training. The saved model **does not** include a profile lookup service.
- LSTM-3: each observation additionally needs `temperature` and `rainfall` (null permitted and imputed using training medians). Request needs `calendar` containing `semester_week`, `term` (1 spring/2 fall), `day_type`, `academic_phase`. The weekday and future time-of-day encodings are derived from the origin timestamp. Do not send forecast weather as though it were an observed value.

Example for LSTM-1 (replace the illustrative values with real observations):

```json
{
  "sensor_id": "AMPM18-KJ016",
  "variant": "LSTM-1",
  "origin_timestamp": "2026-12-06T12:00:00+09:00",
  "observations": [
    {"timestamp":"2026-12-06T11:05:00+09:00","users":15},
    {"timestamp":"2026-12-06T11:10:00+09:00","users":17},
    {"timestamp":"2026-12-06T11:15:00+09:00","users":19},
    {"timestamp":"2026-12-06T11:20:00+09:00","users":21},
    {"timestamp":"2026-12-06T11:25:00+09:00","users":22},
    {"timestamp":"2026-12-06T11:30:00+09:00","users":23},
    {"timestamp":"2026-12-06T11:35:00+09:00","users":25},
    {"timestamp":"2026-12-06T11:40:00+09:00","users":24},
    {"timestamp":"2026-12-06T11:45:00+09:00","users":26},
    {"timestamp":"2026-12-06T11:50:00+09:00","users":29},
    {"timestamp":"2026-12-06T11:55:00+09:00","users":30},
    {"timestamp":"2026-12-06T12:00:00+09:00","users":32}
  ]
}
```

Response:

```json
{
  "sensor_id":"AMPM18-KJ016", "variant":"LSTM-1",
  "origin_timestamp":"2026-12-06T12:00:00+09:00",
  "interval_minutes":5,
  "predictions":[
    {"timestamp":"2026-12-06T12:05:00+09:00","minutes_ahead":5,"predicted_count":31.2},
    {"timestamp":"2026-12-06T12:10:00+09:00","minutes_ahead":10,"predicted_count":32.1},
    {"timestamp":"2026-12-06T12:15:00+09:00","minutes_ahead":15,"predicted_count":33.0},
    {"timestamp":"2026-12-06T12:20:00+09:00","minutes_ahead":20,"predicted_count":33.8}
  ],
  "training_data_sha256":"..."
}
```

*The prediction values above are illustrative, not model results.*

### Known restrictions

- The 12 observations must be consecutive completed 5-minute slots, oldest to newest.
- All four target slots must remain on the **same JST day** as the origin; this mirrors training's day-boundary restriction.
- The endpoint performs **inference only**. The caller must acquire observed WiFi counts, profile data (LSTM-2), weather and calendar metadata (LSTM-3). A separate aggregation adapter can be added after validating the raw endpoint's exact response schema.
- This is a public POST endpoint unless you configure authentication at the hosting layer. Consider rate limiting before public deployment.
