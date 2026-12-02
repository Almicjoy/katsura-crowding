#!/usr/bin/env python3
"""Test 3: leakage-aware day-ahead and rolling real-time Katsura Wi-Fi forecasts.

Requires historical_profile_utils.py and a separately built historical profile cache.
Uses cached sensor/day-info JSON; respects sensor_is_eligible.
A: day-ahead count at target slot using prior-day historical profiles and prior-day weather proxy.
B: count at origin + horizon using recent observed counts, change/volatility, and other sensors.

Note: previous-day weather is a *known proxy*, NOT a weather forecast. For deployable
weather forecasts, replace it with archived forecasts issued before the target day.

python experiments/04_feature_importance/analyze_v3.py \
  --cache-root data/cache/wifi \
  --calendar-cache data/experiments/daily_mlr/day_info_2_cache.json \
  --sensor-history src/sensor_history.py \
  --output-dir outputs/feature_importance/v3
"""
from __future__ import annotations
import argparse, importlib.util, json, hashlib, os
from collections import defaultdict
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder
from sklearn.ensemble import RandomForestRegressor
from sklearn.pipeline import Pipeline
from sklearn.inspection import permutation_importance
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import sys
PROJECT_ROOT = Path(__file__).resolve().parents[2] if Path(__file__).resolve().parent.name == "04_feature_importance" else Path.cwd()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from src.historical_profile_utils import eligibility, load_calendar, iter_rows, profile_cache_signature, load_prebuilt_profiles






def add_previous_day_weather(df):
    """Weather from calendar day D-1, same hour, known before D starts."""
    df=df.copy()
    df['_hour']=df['5_min_period']//12
    w=df.groupby(['date','_hour'],as_index=False)[['temperature','rainfall']].mean()
    w['date']=(pd.to_datetime(w['date'])+pd.Timedelta(days=1)).dt.strftime('%Y-%m-%d')
    w=w.rename(columns={'temperature':'prev_day_temperature','rainfall':'prev_day_rainfall'})
    return df.merge(w,on=['date','_hour'],how='left').drop(columns=['_hour'])


def add_realtime(df, horizon, other_sensors):
    """At origin slot t, predict slot t+h; all live features are observed at <=t."""
    df=df.sort_values(['sensor','date','5_min_period']).copy()
    lookup=df.set_index(['sensor','date','5_min_period'])['users']
    origin=df.copy()
    origin['origin_period']=origin['5_min_period']
    # Forecast target is at t+h, and target-calendar/profile features refer to that slot.
    origin['5_min_period']=origin['origin_period']+horizon
    origin=origin[origin['5_min_period']<288].copy()
    target=df[['sensor','date','5_min_period','users','historical_profile','profile_n_days']].rename(columns={
        'users':'target_users','historical_profile':'target_historical_profile','profile_n_days':'target_profile_n_days'})
    origin=origin.drop(columns=['users','historical_profile','profile_n_days']).merge(
        target,on=['sensor','date','5_min_period'],how='inner',validate='one_to_one')
    origin['users']=origin.pop('target_users')
    origin['historical_profile']=origin.pop('target_historical_profile')
    origin['profile_n_days']=origin.pop('target_profile_n_days')
    # Exact slots only: no shifting across missing data or days.
    for k in range(1,7):
        keys=list(zip(origin.sensor,origin.date,origin.origin_period-(k-1)))
        origin[f'lag_{k}']=[lookup.get(key,np.nan) if key[2]>=0 else np.nan for key in keys]
    origin['change_5']=origin['lag_1']-origin['lag_2']
    origin['change_15']=origin['lag_1']-origin['lag_4']
    origin['volatility_30']=origin[[f'lag_{k}' for k in range(1,7)]].std(axis=1)
    for other in other_sensors:
        if other not in set(df.sensor): continue
        name='other_'+other.split('-')[-1].lower()
        origin[name]=[lookup.get((other,d,int(p)),np.nan) for d,p in zip(origin.date,origin.origin_period)]
    # At origin, temperature and rainfall are observed; not target-hour weather.
    origin=origin.rename(columns={'temperature':'origin_temperature','rainfall':'origin_rainfall'})
    return origin


def eta_squared(x, y):
    """Fraction of target variance explained by a categorical grouping (descriptive)."""
    v = pd.DataFrame({'x': x, 'y': pd.to_numeric(y, errors='coerce')}).dropna()
    if len(v) < 3:
        return np.nan
    grand = v.y.mean()
    total = ((v.y - grand) ** 2).sum()
    if total <= 0:
        return np.nan
    return float(sum(len(g) * (g.y.mean() - grand) ** 2 for _, g in v.groupby('x', observed=True)) / total)


def plot_horizontal(frame, value_col, title, xlabel, path, top=None):
    data = frame[['feature', value_col]].dropna().sort_values(value_col, ascending=False)
    if top is not None:
        data = data.head(top)
    data = data.iloc[::-1]
    fig, ax = plt.subplots(figsize=(10, max(4, len(data) * 0.4 + 1)))
    ax.barh(data.feature, data[value_col])
    ax.axvline(0, color='gray', linewidth=0.8)
    ax.set_title(title)
    ax.set_xlabel(xlabel)
    fig.tight_layout()
    fig.savefig(path, dpi=170)
    plt.close(fig)


def save_associations(frame, columns, categorical, output):
    """Compute descriptive associations on held-out test observations."""
    results = []
    for c in columns:
        if c in categorical:
            method = 'eta_squared'
            score = eta_squared(frame[c], frame.users)
        else:
            method = 'spearman_rho'
            v = frame[[c, 'users']].dropna()
            score = float(v[c].corr(v.users, method='spearman')) if len(v) > 2 and v[c].nunique() > 1 else np.nan
        results.append({'feature': c, 'association_method': method, 'association_value': score})
    result = pd.DataFrame(results)
    result.to_csv(output / 'feature_target_associations.csv', index=False)
    numeric = result[result.association_method == 'spearman_rho']
    categoric = result[result.association_method == 'eta_squared']
    plot_horizontal(numeric, 'association_value', 'Numeric feature–target association',
                    'Spearman correlation with target Wi-Fi count', output / 'numeric_target_correlations.png')
    plot_horizontal(categoric, 'association_value', 'Categorical feature–target association',
                    'Eta squared (fraction of target variance)', output / 'categorical_target_associations.png')
    return result


def evaluate(df, features, categorical, output, seed, trees, train_cap, test_cap, repeats):
    output.mkdir(parents=True,exist_ok=True)
    metrics=[]
    for label, frame in [('combined',df)]+[(s.split('-')[-1].lower(),df[df.sensor==s]) for s in sorted(df.sensor.unique())]:
        days=sorted(frame.date.unique())
        if len(days)<20: continue
        cut=max(1,min(len(days)-1,int(len(days)*0.8)))
        tr=frame[frame.date.isin(days[:cut])].copy()
        te=frame[frame.date.isin(days[cut:])].copy()
        if len(tr)>train_cap:tr=tr.sample(train_cap,random_state=seed)
        if len(te)>test_cap:te=te.sample(test_cap,random_state=seed)
        cat=[c for c in categorical if c in features and tr[c].nunique(dropna=True)>1]
        num=[c for c in features if c not in categorical and tr[c].notna().any()]
        cols=cat+num
        if not cols: continue
        for c in num:
            med=tr[c].median()
            if pd.isna(med):med=0
            tr[c]=tr[c].fillna(med);te[c]=te[c].fillna(med)
        for c in cat:
            tr[c]=tr[c].fillna('missing').astype(str)
            te[c]=te[c].fillna('missing').astype(str)
        pre=ColumnTransformer([('cat',OneHotEncoder(handle_unknown='ignore'),cat),('num','passthrough',num)])
        pipe=Pipeline([('prep',pre),('rf',RandomForestRegressor(n_estimators=trees,min_samples_leaf=5,
                   max_features=0.8,n_jobs=-1,random_state=seed))])
        pipe.fit(tr[cols],tr.users)
        pred=pipe.predict(te[cols])
        record=dict(group=label,train_days=cut,test_days=len(days)-cut,train_rows=len(tr),test_rows=len(te),
            mae=float(mean_absolute_error(te.users,pred)),rmse=float(np.sqrt(mean_squared_error(te.users,pred))),
            r2=float(r2_score(te.users,pred)),bias=float(np.mean(pred-te.users)))
        metrics.append(record)
        sub=output/label;sub.mkdir(exist_ok=True)
        (sub/'metrics.json').write_text(json.dumps(record,indent=2))
        perm=permutation_importance(pipe,te[cols],te.users,n_repeats=repeats,
                    scoring='neg_mean_absolute_error',random_state=seed,n_jobs=1)
        ranking=pd.DataFrame({'feature':cols,'permutation_mae_increase':perm.importances_mean,
                               'permutation_std':perm.importances_std}).sort_values('permutation_mae_increase',ascending=False)
        associations=save_associations(te, cols, cat, sub)
        ranking=ranking.merge(associations,on='feature',how='left')
        ranking.to_csv(sub/'feature_ranking.csv',index=False)
        plot_horizontal(ranking, 'permutation_mae_increase', 'Held-out permutation importance',
                        'Increase in test MAE when feature is shuffled (Wi-Fi counts)',
                        sub/'permutation_importance.png')
        # Aggregate one-hot RF impurity importance back to the original feature name.
        prep=pipe.named_steps['prep']
        raw_importances=pipe.named_steps['rf'].feature_importances_
        feature_names=[]
        if cat:
            feature_names.extend(name for name, levels in zip(cat, prep.named_transformers_['cat'].categories_)
                                 for _ in levels)
        feature_names.extend(num)
        if len(feature_names)!=len(raw_importances):
            raise RuntimeError('RF feature mapping mismatch')
        rf_importance=(pd.DataFrame({'feature':feature_names,'importance':raw_importances})
                       .groupby('feature',as_index=False)['importance'].sum())
        rf_importance.to_csv(sub/'rf_importance.csv',index=False)
        plot_horizontal(rf_importance, 'importance', 'Random Forest impurity importance',
                        'Mean decrease in impurity (normalized)', sub/'rf_importance.png')
        print(f'{label}: {len(days)} dates; MAE={record["mae"]:.2f}; top features: '+', '.join(ranking.feature.head(5)))
    pd.DataFrame(metrics).to_csv(output/'model_metrics.csv',index=False)
    return metrics


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cache-root',type=Path,default=Path('data/cache/wifi'))
    p.add_argument('--calendar-cache',type=Path,default=Path('data/experiments/daily_mlr/day_info_2_cache.json'))
    p.add_argument('--sensor-history',type=Path,default=Path('src/sensor_history.py'))
    p.add_argument('--output-dir',type=Path,default=Path('outputs/feature_importance_test3'))
    p.add_argument('--mode',choices=['A','B','both'],default='both')
    p.add_argument('--horizon',type=int,default=6,help='B forecast horizon in five-minute slots (6=30 minutes)')
    p.add_argument('--profile-days',type=int,default=8,help='Most recent N matching prior days')
    p.add_argument('--profile-cache-dir',type=Path,default=Path('data/cache/historical_profiles'))
    p.add_argument('--other-sensors',nargs='*',default=['AMPM18-KJ008','AMPM18-KJ009','AMPM18-KJ012','AMPM18-KJ013','AMPM18-KJ014','AMPM18-KJ015'])
    p.add_argument('--trees',type=int,default=200)
    p.add_argument('--max-train-rows',type=int,default=250000)
    p.add_argument('--max-test-rows',type=int,default=25000)
    p.add_argument('--repeats',type=int,default=3)
    p.add_argument('--seed',type=int,default=42)
    a=p.parse_args()
    if a.horizon<1 or a.horizon>=288:p.error('--horizon must be 1..287')
    if a.profile_days<1:p.error('--profile-days must be positive')
    eligible=eligibility(a.sensor_history)
    calendar=load_calendar(a.calendar_cache)
    from collections import Counter
    sensors=['AMPM18-KJ011','AMPM18-KJ016']
    all_sensors=list(dict.fromkeys(sensors+a.other_sensors))
    raw=pd.DataFrame.from_records(iter_rows(a.cache_root,calendar,eligible,all_sensors,Counter()))
    if raw.empty:raise SystemExit('No eligible sensor data')
    signature=profile_cache_signature(a.cache_root,a.calendar_cache,a.sensor_history,a.profile_days,all_sensors)
    raw=load_prebuilt_profiles(raw,a.profile_cache_dir,signature)
    base=['5_min_period','sensor','day_type','day_of_week','semester_week','year','month','day_of_month','historical_profile','profile_n_days']
    cats=['sensor','day_type','day_of_week']
    if a.mode in ('A','both'):
        a_df=add_previous_day_weather(raw[raw.sensor.isin(sensors)].copy())
        cols=base+['prev_day_temperature','prev_day_rainfall']
        print('\nA: day-ahead; previous-day weather proxy (not future observed weather)')
        evaluate(a_df,cols,cats,a.output_dir/'A_day_ahead',a.seed,a.trees,a.max_train_rows,a.max_test_rows,a.repeats)
    if a.mode in ('B','both'):
        b_df=add_realtime(raw,a.horizon,a.other_sensors)
        b_df=b_df[b_df.sensor.isin(sensors)].copy()
        live=[f'lag_{i}' for i in range(1,7)]+['change_5','change_15','volatility_30','origin_temperature','origin_rainfall']
        live += [c for c in b_df.columns if c.startswith('other_')]
        print(f'\nB: real-time {a.horizon*5}-minute horizon; observations at or before origin')
        evaluate(b_df,base+live,cats,a.output_dir/f'B_realtime_{a.horizon*5}min',a.seed,a.trees,
                 a.max_train_rows,a.max_test_rows,a.repeats)
    (a.output_dir/'METHOD.md').write_text(
        '# Test 3 methods\n\nA: target-slot prediction with calendar, historical mean of up to '
        f'{a.profile_days} prior matching sensor/day_type/weekday/slot days, and previous-day same-hour weather proxy. '
        'Previous-day weather is not a forecast.\n\nB: target at origin + '
        f'{a.horizon*5} minutes, with lag_1=current origin count, lag_2=5 minutes earlier, through lag_6=25 minutes earlier; '
        'change_5=lag_1-lag_2; change_15=lag_1-lag_4; volatility_30=std(lag_1..lag_6); '
        'other sensor values and weather observed at origin.\n\n'
        'Historical profiles use strictly earlier dates, including prior test dates as they become available. '
        'Chronological 80/20 date splits per group; random row caps applied only after split. '
        'A and B have different information sets and prediction targets; do not interpret their MAE difference as a causal effect of live data. '
        'For a controlled incremental comparison, train the A feature set on B rows with the same test dates and target horizon.\n')
    print('\nSaved:',a.output_dir)

if __name__=='__main__':main()
