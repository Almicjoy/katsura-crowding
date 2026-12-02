"""Train an MLR crowding model and recursively forecast the next 12 five-minute periods.

Input CSV columns:
  timestamp,sensor_id,count,temperature,rainfall,lecture_day,session
  timestamp: ISO datetime in JST (e.g. 2026-11-09 10:00:00)
  count: observed Wi-Fi count; missing for future weather/calendar rows
  temperature: degrees C; rainfall: mm/hour (consistent units required)
  lecture_day: 0/1; session: lecture session number (0 outside semester)

Training CSV: historical observations at five-minute intervals.
Future CSV: one row per sensor and future five-minute timestamp with forecast
weather, lecture_day, session; count omitted or blank.

Example:
  python train.py train --history historical.csv --model crowding.joblib
  python train.py predict --history historical.csv --future future.csv \
      --model crowding.joblib --output predictions.csv
"""
from __future__ import annotations
import argparse
from collections import defaultdict
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LinearRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

L = 6                 # preceding five-minute counts
M = 4                 # previous matching days
P = 2                 # historical target +/- P five-minute periods
HORIZON = 12
FREQ = pd.Timedelta(minutes=5)
NUMERIC = ['temperature','rainfall','session','historical_profile'] + [f'lag_{l}' for l in range(1,L+1)]
CATEGORICAL = ['sensor_id','weekday','period','lecture_day']
FEATURES = NUMERIC + CATEGORICAL
REQUIRED = ['timestamp','sensor_id','temperature','rainfall','lecture_day','session']


def read_csv(path, observed):
    df = pd.read_csv(path)
    required = REQUIRED + (['count'] if observed else [])
    missing = set(required)-set(df.columns)
    if missing:
        raise ValueError(f'{path}: missing columns {sorted(missing)}')
    df['timestamp'] = pd.to_datetime(df['timestamp'])
    if df['timestamp'].dt.tz is not None:
        df['timestamp'] = df['timestamp'].dt.tz_convert('Asia/Tokyo').dt.tz_localize(None)
    if (df['timestamp'].dt.minute % 5 != 0).any() or (df['timestamp'].dt.second != 0).any():
        raise ValueError('All timestamps must align to exact five-minute boundaries')
    df['sensor_id'] = df['sensor_id'].astype(str)
    for col in ['temperature','rainfall','lecture_day','session'] + (['count'] if observed else []):
        df[col] = pd.to_numeric(df[col],errors='coerce')
    if df['lecture_day'].isna().any() or (~df['lecture_day'].isin([0,1])).any():
        raise ValueError('lecture_day must be 0 or 1 on every row')
    if observed and ((df['count'] < 0).any() or df['count'].isna().any()):
        raise ValueError('Historical counts must be nonnegative and nonmissing')
    if df.duplicated(['sensor_id','timestamp']).any():
        raise ValueError(f'{path}: duplicate sensor/timestamp rows')
    df['date'] = df['timestamp'].dt.date
    df['weekday'] = df['timestamp'].dt.weekday.astype(str)
    df['period'] = ((df['timestamp'].dt.hour*60+df['timestamp'].dt.minute)//5).astype(str)
    df['lecture_day'] = df['lecture_day'].astype(int)
    df['session'] = df['session'].fillna(0)
    return df.sort_values(['sensor_id','timestamp']).reset_index(drop=True)


def build_index(hist):
    # Exact timestamps and calendar status per sensor/date.
    counts = {}
    days = defaultdict(list)
    for row in hist.itertuples(index=False):
        counts[(row.sensor_id,row.timestamp)] = float(row.count)
        days[(row.sensor_id,row.date)] .append(row)
    return counts, days


def historical_profile(sensor, ts, lecture, days, counts):
    """Mean of target +/- P periods across last M matching weekdays and day types.
    Only days STRICTLY BEFORE the forecast timestamp's date are eligible.
    Require all 2P+1 counts on each selected historical day.
    """
    target_date = ts.date()
    candidates = []
    for (sid, day), rows in days.items():
        if sid != sensor or day >= target_date or day.weekday() != target_date.weekday():
            continue
        if int(rows[0].lecture_day) != int(lecture):
            continue
        base = pd.Timestamp.combine(day, ts.time())
        vals = [counts.get((sensor,base + j*FREQ)) for j in range(-P,P+1)]
        if all(v is not None for v in vals):
            candidates.append((day,vals))
    candidates.sort(key=lambda x:x[0],reverse=True)
    selected = candidates[:M]
    return float(np.mean([v for _,vals in selected for v in vals])) if selected else np.nan


def feature_row(row, counts, days):
    ts = row.timestamp
    sid = row.sensor_id
    out = {'sensor_id':sid, 'weekday':str(ts.weekday()),
           'period':str((ts.hour*60+ts.minute)//5),
           'lecture_day':str(int(row.lecture_day)),
           'session':float(row.session),
           'temperature':float(row.temperature),
           'rainfall':float(row.rainfall),
           'historical_profile':historical_profile(sid,ts,row.lecture_day,days,counts)}
    for lag in range(1,L+1):
        out[f'lag_{lag}'] = counts.get((sid,ts-lag*FREQ),np.nan)
    return out


def make_model():
    pre = ColumnTransformer([
        ('num',Pipeline([('fill',SimpleImputer(strategy='median',add_indicator=False))]),NUMERIC),
        ('cat',Pipeline([('fill',SimpleImputer(strategy='most_frequent')),
                         ('onehot',OneHotEncoder(handle_unknown='ignore'))]),CATEGORICAL)
    ])
    return Pipeline([('features',pre),('regression',LinearRegression())])


def train(args):
    hist = read_csv(args.history,True)
    counts, days = build_index(hist)
    records,targets = [],[]
    for row in hist.itertuples(index=False):
        x = feature_row(row,counts,days)
        # Require all lags and a matched historical profile: do not train on
        # artificially imputed target history or unavailable recent observations.
        if any(pd.isna(x[f'lag_{j}']) for j in range(1,L+1)) or pd.isna(x['historical_profile']):
            continue
        if pd.isna(x['temperature']) or pd.isna(x['rainfall']):
            continue
        records.append(x)
        targets.append(float(row.count))
    if len(records)<30:
        raise ValueError(f'Only {len(records)} eligible training rows. Need more matching historical days.')
    model=make_model()
    model.fit(pd.DataFrame(records)[FEATURES],np.asarray(targets))
    joblib.dump({'model':model,'L':L,'M':M,'P':P},args.model)
    fitted=model.predict(pd.DataFrame(records)[FEATURES])
    mae=np.mean(np.abs(np.asarray(targets)-fitted))
    print(f'Trained on {len(records):,} rows from {hist.sensor_id.nunique()} sensors. In-sample MAE: {mae:.2f}')
    print('Note: in-sample MAE is not a valid estimate of forecasting performance.')
    print(f'Saved model: {args.model}')


def predict(args):
    bundle=joblib.load(args.model)
    if (bundle['L'],bundle['M'],bundle['P']) != (L,M,P):
        raise ValueError('Model feature settings differ from this script; retrain.')
    model=bundle['model']
    hist=read_csv(args.history,True)
    future=read_csv(args.future,False)
    counts,days=build_index(hist)
    outputs=[]
    for sid, group in future.groupby('sensor_id',sort=False):
        group=group.sort_values('timestamp')
        if len(group)!=HORIZON:
            raise ValueError(f'{sid}: expected exactly {HORIZON} future rows, got {len(group)}')
        last=hist.loc[hist.sensor_id==sid,'timestamp'].max()
        if pd.isna(last):
            raise ValueError(f'No history for sensor {sid}')
        if group.iloc[0].timestamp != last+FREQ:
            raise ValueError(f'{sid}: first forecast must be {last+FREQ}, got {group.iloc[0].timestamp}')
        if any(group.iloc[j].timestamp != group.iloc[0].timestamp+j*FREQ for j in range(HORIZON)):
            raise ValueError(f'{sid}: future timestamps must be consecutive five-minute periods')
        for step,row in enumerate(group.itertuples(index=False),start=1):
            x=feature_row(row,counts,days)
            if any(pd.isna(x[f'lag_{j}']) for j in range(1,L+1)):
                raise ValueError(f'{sid} {row.timestamp}: missing recent five-minute count')
            if pd.isna(x['historical_profile']):
                raise ValueError(f'{sid} {row.timestamp}: no matching historical days')
            if pd.isna(x['temperature']) or pd.isna(x['rainfall']):
                raise ValueError(f'{sid} {row.timestamp}: missing forecast weather')
            raw=float(model.predict(pd.DataFrame([x])[FEATURES])[0])
            pred=max(0.0,raw)
            counts[(sid,row.timestamp)]=pred  # recursive predictions
            outputs.append({'sensor_id':sid,'timestamp':row.timestamp,'step':step,
                            'predicted_count':round(pred,2),
                            'predicted_count_rounded':int(np.floor(pred+0.5)),
                            'historical_profile':round(x['historical_profile'],2),
                            'forecast_temperature':row.temperature,
                            'forecast_rainfall':row.rainfall})
    pd.DataFrame(outputs).to_csv(args.output,index=False)
    print(f'Saved {len(outputs)} forecasts to {args.output}')
    print(pd.DataFrame(outputs).to_string(index=False))


def main():
    parser=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    sub=parser.add_subparsers(dest='command',required=True)
    a=sub.add_parser('train');a.add_argument('--history',required=True);a.add_argument('--model',default='crowding.joblib')
    b=sub.add_parser('predict');b.add_argument('--history',required=True);b.add_argument('--future',required=True)
    b.add_argument('--model',default='crowding.joblib');b.add_argument('--output',default='predictions.csv')
    args=parser.parse_args()
    {'train':train,'predict':predict}[args.command](args)
if __name__=='__main__':main()
