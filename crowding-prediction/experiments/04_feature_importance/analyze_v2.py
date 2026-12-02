#!/usr/bin/env python3
"""Random Forest and feature-target association study on Katsura Wi-Fi counts.

Run from backend project root:
 python experiments/04_feature_importance/analyze_v2.py \
   --cache-root data/cache/wifi \
   --calendar-cache data/experiments/daily_mlr/day_info_2_cache.json \
   --sensor-history src/sensor_history.py \
   --output-dir outputs/feature_importance/v2

Only locally cached full /api/history_day_cache and /api/day_info_2 data are used.
Sensor eligibility is enforced by the project's sensor_is_eligible helper.
No calendar metadata is inferred when absent. Chronological split by date.
"""
from __future__ import annotations
import argparse, importlib.util, json, sys, re
from pathlib import Path
from datetime import date
from collections import Counter
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from sklearn.ensemble import RandomForestRegressor
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder
from sklearn.pipeline import Pipeline
from sklearn.inspection import permutation_importance
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

SENSORS = ('AMPM18-KJ011', 'AMPM18-KJ016')
CATEGORICAL = ['sensor','day_type','day_of_week']
NUMERIC = ['year','month','day_of_month','5_min_period','semester_week','temperature','rainfall']
FEATURES = CATEGORICAL + NUMERIC
VALID_DAY_TYPES = {'class_weekday', 'non_class_weekday', 'weekend', 'holiday'}


def eligibility(path):
    if not path.is_file():
        raise FileNotFoundError(f'Sensor history helper not found: {path}; refusing to skip version filtering')
    spec = importlib.util.spec_from_file_location('sensor_history', path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules['sensor_history'] = mod
    spec.loader.exec_module(mod)
    func = getattr(mod, 'sensor_is_eligible', None)
    if not callable(func):
        raise ValueError(f'{path} does not define callable sensor_is_eligible(sensor_id, date)')
    return func


def number(x):
    try:
        v=float(x)
        return v if np.isfinite(v) else np.nan
    except (TypeError, ValueError):
        return np.nan


def load_calendar(path):
    if not path.is_file():
        raise FileNotFoundError(f'Day info cache not found: {path}')
    obj=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(obj,dict):
        raise ValueError('Expected day_info_2_cache JSON object keyed by ISO date')
    return obj


def iter_rows(root, calendar, eligible, sensors, stats):
    for sensor in sensors:
        folder=root/sensor
        if not folder.is_dir():
            stats['missing_sensor_directories']+=1
            print(f'WARNING: no folder {folder}',file=sys.stderr)
            continue
        for path in sorted(folder.glob('*.json')):
            d=path.stem
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',d):
                continue
            try: dt=date.fromisoformat(d)
            except ValueError: continue
            stats['candidate_sensor_days']+=1
            if not eligible(sensor,d):
                stats['excluded_sensor_version_or_outage']+=1
                continue
            info=calendar.get(d)
            if not isinstance(info,dict) or info.get('day_type') is None:
                stats['excluded_missing_day_info']+=1
                continue
            day_type = str(info['day_type']).strip()
            if day_type not in VALID_DAY_TYPES:
                stats['excluded_unrecognized_day_type'] += 1
                print(f'WARNING: {d}: unrecognized day_type={day_type!r}; skipping', file=sys.stderr)
                continue
            try:
                obj=json.loads(path.read_text(encoding='utf-8'))
                hours=obj['hours']
                if not isinstance(hours,list): raise ValueError('hours must be list')
            except (OSError, ValueError, KeyError, TypeError) as exc:
                stats['excluded_invalid_sensor_json']+=1
                print(f'WARNING: {path}: {exc}',file=sys.stderr)
                continue
            wh={}
            if isinstance(obj.get('weather'),dict):
                for w in obj['weather'].get('hours',[]):
                    if isinstance(w,dict) and str(w.get('hour','')).isdigit():
                        wh[int(w['hour'])]=w
            daily=[]
            seen=set()
            for h in hours:
                if not isinstance(h,dict):continue
                try: hour=int(h['hour'])
                except (KeyError,TypeError,ValueError):continue
                if not 0<=hour<24:continue
                slots=h.get('slot_counts')
                if not isinstance(slots,list):continue
                w=h.get('weather') or wh.get(hour) or {}
                if not isinstance(w,dict):w={}
                temp=number(w.get('temp_c',w.get('temperature')))
                rain=number(w.get('precipitation_mm',w.get('rain_mm',w.get('rainfall'))))
                for j,x in enumerate(slots[:12]):
                    y=number(x)
                    if not np.isfinite(y) or y<0:continue
                    period=hour*12+j
                    if period in seen:
                        stats['duplicate_slots_skipped']+=1
                        continue
                    seen.add(period)
                    daily.append(dict(date=d,sensor=sensor,year=dt.year,month=dt.month,
                        day_of_month=dt.day,day_of_week=str(dt.weekday()),
                        **{"5_min_period": period},
                        users=y,day_type=day_type,
                        semester_week=number(info.get('semester_week')),
                        temperature=temp,rainfall=rain))
            if daily:
                stats['eligible_sensor_days']+=1
                stats['observations']+=len(daily)
                yield from daily
            else:stats['excluded_empty_days']+=1


def eta_squared(x,y):
    data=pd.DataFrame({'x':x.astype(str),'y':pd.to_numeric(y,errors='coerce')}).dropna()
    if len(data)<3:return np.nan
    mean=data.y.mean(); den=((data.y-mean)**2).sum()
    if den<=0:return np.nan
    return float(sum(len(g)*(g.y.mean()-mean)**2 for _,g in data.groupby('x'))/den)


def plot_bar(frame, field, title, out, top=20):
    sub=frame.sort_values(field,ascending=False).head(top).iloc[::-1]
    fig,ax=plt.subplots(figsize=(10,max(4,len(sub)*.38)))
    ax.barh(sub.feature,sub[field]);ax.set_title(title);ax.set_xlabel(field)
    fig.tight_layout();fig.savefig(out,dpi=170);plt.close(fig)


def main():
    ap=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--cache-root',type=Path,default=Path('data/cache/wifi'))
    ap.add_argument('--calendar-cache',type=Path,default=Path('data/experiments/daily_mlr/day_info_2_cache.json'))
    ap.add_argument('--sensor-history',type=Path,default=Path('src/sensor_history.py'))
    ap.add_argument('--output-dir',type=Path,default=Path('outputs/feature_importance_v2'))
    ap.add_argument('--sensors',nargs='+',default=list(SENSORS))
    ap.add_argument('--trees',type=int,default=200)
    ap.add_argument('--max-train-rows',type=int,default=250000)
    ap.add_argument('--max-test-rows',type=int,default=25000)
    ap.add_argument('--seed',type=int,default=42)
    ap.add_argument('--min-days',type=int,default=20)
    a=ap.parse_args()
    if not a.cache_root.is_dir():ap.error(f'Cache root not found: {a.cache_root}')
    eligible=eligibility(a.sensor_history)
    calendar=load_calendar(a.calendar_cache)
    stats=Counter()
    rows=list(iter_rows(a.cache_root,calendar,eligible,a.sensors,stats))
    if not rows:raise SystemExit('No eligible five-minute observations; inspect cache paths, calendar, and sensor history')
    data=pd.DataFrame.from_records(rows)
    a.output_dir.mkdir(parents=True,exist_ok=True)
    data.to_csv(a.output_dir/'analysis_dataset.csv',index=False)
    (a.output_dir/'exclusion_summary.json').write_text(json.dumps(dict(stats),indent=2))
    reports=[]
    for label,frame in [('combined',data)]+[(s.split('-')[-1].lower(),data[data.sensor==s]) for s in a.sensors]:
        if frame.empty:continue
        out=a.output_dir/label;out.mkdir(parents=True,exist_ok=True)
        days=np.array(sorted(frame.date.unique()))
        if len(days)<a.min_days:
            print(f'WARNING: skipping {label}: only {len(days)} days (minimum {a.min_days})')
            continue
        cut=max(1,min(len(days)-1,int(len(days)*.8)))
        train=frame[frame.date.isin(days[:cut])].copy()
        test=frame[frame.date.isin(days[cut:])].copy()
        # Sample rows for runtime, preserving chronological date partition.
        if len(train)>a.max_train_rows:train=train.sample(a.max_train_rows,random_state=a.seed)
        if len(test)>a.max_test_rows:test=test.sample(a.max_test_rows,random_state=a.seed)
        # Median from training only; all missing values remain explicitly documented.
        numeric=[c for c in NUMERIC if frame[c].notna().any()]
        categorical=[c for c in CATEGORICAL if frame[c].nunique(dropna=True)>1]
        if not numeric and not categorical:continue
        xcols=categorical+numeric
        for c in numeric:
            med=train[c].median()
            train[c]=train[c].fillna(med)
            test[c]=test[c].fillna(med)
        for c in categorical:
            train[c]=train[c].fillna('missing').astype(str)
            test[c]=test[c].fillna('missing').astype(str)
        pre=ColumnTransformer([('cat',OneHotEncoder(handle_unknown='ignore'),categorical),
                               ('num','passthrough',numeric)],remainder='drop')
        forest=RandomForestRegressor(n_estimators=a.trees,min_samples_leaf=5,
                      max_features=0.8,n_jobs=-1,random_state=a.seed)
        pipe=Pipeline([('prep',pre),('forest',forest)])
        pipe.fit(train[xcols],train.users)
        predicted=pipe.predict(test[xcols])
        metrics=dict(group=label,train_days=cut,test_days=len(days)-cut,
            train_rows=len(train),test_rows=len(test),
            mae=mean_absolute_error(test.users,predicted),
            rmse=float(np.sqrt(mean_squared_error(test.users,predicted))),
            r2=r2_score(test.users,predicted),
            bias=float(np.mean(predicted-test.users)))
        reports.append(metrics)
        # Aggregate impurity importance across all one-hot levels per original feature.
        transformed=pipe.named_steps['prep'].get_feature_names_out()
        raw_imp=pipe.named_steps['forest'].feature_importances_
        cat_names=pipe.named_steps['prep'].named_transformers_['cat'].get_feature_names_out(categorical) if categorical else []
        groups=[]
        for c,vals in zip(categorical,pipe.named_steps['prep'].named_transformers_['cat'].categories_ if categorical else []):
            groups.extend([c]*len(vals))
        groups+=numeric
        if len(groups)!=len(raw_imp):raise RuntimeError('Feature mapping mismatch')
        imp=pd.DataFrame({'feature':groups,'importance':raw_imp}).groupby('feature',as_index=False).importance.sum()
        # Permute raw columns, not one-hot levels. Test dates were never used for fitting.
        perm=permutation_importance(pipe,test[xcols],test.users,n_repeats=3,
                        scoring='neg_mean_absolute_error',random_state=a.seed,n_jobs=1)
        perm_df=pd.DataFrame({'feature':xcols,'permutation_mae_increase':perm.importances_mean,
                              'permutation_std':perm.importances_std})
        assoc=[]
        for c in xcols:
            if c in numeric:
                v=frame[[c,'users']].dropna()
                score=v[c].corr(v.users,method='spearman') if len(v)>2 and v[c].nunique()>1 else np.nan
                method='spearman_rho'
            else:
                score=eta_squared(frame[c],frame.users)
                method='eta_squared'
            assoc.append(dict(feature=c,association_method=method,association_value=score))
        table=imp.merge(perm_df,on='feature',how='outer').merge(pd.DataFrame(assoc),on='feature',how='outer')
        table=table.sort_values('permutation_mae_increase',ascending=False)
        table.to_csv(out/'feature_ranking.csv',index=False)
        plot_bar(table,'importance','Random Forest impurity importance',out/'rf_importance.png')
        plot_bar(table,'permutation_mae_increase','Held-out permutation importance (MAE increase)',out/'permutation_importance.png')
        fig,ax=plt.subplots(figsize=(9,5))
        numeric_assoc=table[table.association_method=='spearman_rho'].sort_values('association_value')
        ax.barh(numeric_assoc.feature,numeric_assoc.association_value)
        ax.axvline(0,color='black',lw=.7);ax.set_xlabel('Spearman correlation with Wi-Fi count')
        ax.set_title('Numeric feature–target association');fig.tight_layout()
        fig.savefig(out/'numeric_target_correlations.png',dpi=170);plt.close(fig)
        (out/'metrics.json').write_text(json.dumps(metrics,indent=2))
        print(f'{label}: {len(days)} dates; MAE={metrics["mae"]:.2f}; top features: '+
              ', '.join(table.feature.head(5).tolist()))
    pd.DataFrame(reports).to_csv(a.output_dir/'model_metrics.csv',index=False)
    md=['# Katsura Wi-Fi feature importance report — Version 2','',
        '## Objective','Rank calendar, location, time and weather variables for explaining observed five-minute Wi-Fi device counts.',
        '',f'Rows: {len(data):,}; sensor-days: {stats["eligible_sensor_days"]:,}.',
        'Each sensor-date-five-minute slot appears at most once.',
        '', '## Data sources and validity',
        '- Daily cached `/api/history_day_cache` JSON: `hours[].slot_counts` and hourly weather.',
        '- Cached `/api/day_info_2` JSON: exact day_type (class_weekday, non_class_weekday, weekend, holiday) and semester week.',
        '- Redundant `is_weekend` and `is_class_day` flags are excluded from features and exported analysis data.',
        '- Project `sensor_is_eligible(sensor_id, date)` enforced before loading each day.',
        '- Missing day-info records excluded, not silently inferred.',
        '- `5_min_period` is the 5-minute slot within the full day (0–287).',
        '- Version 2 excludes `hour` from model features, charts, and exported analysis data because it is determined by `5_min_period`.',
        '- `users` represents observed Wi-Fi counts, not verified person counts.',
        '', '## Method',
        '- Random Forest regression with chronological 80/20 date split.',
        '- Training-only numeric median imputation; categorical one-hot encoding.',
        '- Random Forest impurity importance grouped back to original columns.',
        '- Held-out permutation importance: increase in MAE after shuffling a feature.',
        '- Spearman rank correlation for numeric features; eta-squared for categorical features.',
        '- Correlation/association is descriptive, not causal; impurity importance is not directional.',
        '- Calendar/time variables may be correlated; permutation scores can be diluted by redundancy.',
        '- Random train-row sampling, if needed, occurs after chronological splitting.',
        '', '## Exclusions', '```json',json.dumps(dict(stats),indent=2),'```',
        '', '## Model metrics',pd.DataFrame(reports).round(3).to_markdown(index=False) if reports else 'No models trained.',
        '', '## Rankings and plots']
    for m in reports:
        label=m['group'];md.extend(['',f'### {label}',
            f'![Permutation importance]({label}/permutation_importance.png)',
            f'![RF importance]({label}/rf_importance.png)',
            f'![Numeric correlations]({label}/numeric_target_correlations.png)',
            f'Full ranking: `{label}/feature_ranking.csv`.'])
    md.extend(['','## Interpretation cautions',
        'A large importance means a feature helps explain the observed target in this experiment, not that it causes crowding.',
        'This is a contemporaneous explanatory model, not a forward forecast: it predicts the Wi-Fi count at the same time as the input time-of-day and calendar variables.',
        'Do not interpret observed target-hour weather as a deployable future weather forecast.',
        'For future forecasting, repeat the analysis with features known at the forecast cutoff and a future count as the target.',
        'For robust inference, consider date-block bootstrap confidence intervals and alternative temporal splits.'])
    (a.output_dir/'REPORT.md').write_text('\n'.join(md),encoding='utf-8')
    print(f'Report saved to {a.output_dir / "REPORT.md"}')

if __name__=='__main__':main()
