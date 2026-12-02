#!/usr/bin/env python3
"""Train nested GBM cafeteria above-average classifiers at each morning cutoff.

Input: cafeteria_cutoff_training.csv from prepare_cafeteria_classification.py.
Runs independently for each target sensor and cutoff, using identical chronological
train/validation/test dates for Models A-E. No future target columns enter X.

Usage:
 python cafeteria_crowding/train_cafeteria_classifier.py \
   --csv ./data/prepared_cafeteria/cafeteria_cutoff_training.csv \
   --output-dir ./outputs/cafeteria_models

IMPORTANT: Replace the example entrance IDs with the ACTUAL entrance sensor IDs.
Do not list cafeteria entrances KJ011/KJ016 as campus/cluster entrance sensors
unless they really are the predictor sensors you intend to test.
"""
from __future__ import annotations
import argparse
import json
import re
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import (balanced_accuracy_score, precision_score, recall_score,
                             f1_score, roc_auc_score, accuracy_score, confusion_matrix)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

TARGET_IDS = {'kj011','kj016'}
EXCLUDED_IDS = {'kj010','kj017'}
SENSOR_RE = re.compile(r'^(kj\d{3})_')
CATEGORICAL = ['day_type','weekday']
FORBIDDEN = {'above_average','above_5pct','below_minus_5pct','target_actual_sum',
             'target_expected_sum','target_deviation_pct','target_coverage',
             'target_history_days','target_start','target_end','date','cutoff',
             'target_sensor','weekday_name','weather_source_sensor',
             'sensors_with_adequate_morning_coverage'}


def parse():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--csv',type=Path,default=Path('data/prepared_cafeteria/cafeteria_cutoff_training.csv'))
    p.add_argument('--output-dir',type=Path,default=Path('outputs/cafeteria_models'))
    p.add_argument('--entrance-sensors',nargs='+',default=['KJ009','KJ015'])
    p.add_argument('--targets',nargs='+',default=['KJ011','KJ016'])
    p.add_argument('--cutoffs',nargs='+',default=['10:00','11:00','11:30'])
    p.add_argument('--train-frac',type=float,default=.6)
    p.add_argument('--val-frac',type=float,default=.2)
    p.add_argument('--min-split-days',type=int,default=8)
    p.add_argument('--min-class-count',type=int,default=2)
    p.add_argument('--max-iter',type=int,default=150)
    p.add_argument('--learning-rate',type=float,default=.05)
    p.add_argument('--max-leaf-nodes',type=int,default=15)
    p.add_argument('--min-samples-leaf',type=int,default=10)
    p.add_argument('--random-state',type=int,default=42)
    return p.parse_args()


def norm_id(s):
    m=re.search(r'(?:KJ|kj)(\d{3})$',str(s))
    if not m: raise ValueError(f'Invalid sensor ID: {s}')
    return f'kj{m.group(1)}'


def sensor_columns(df,sensor):
    return sorted(c for c in df.columns if c.startswith(sensor+'_') and
                  (c.endswith('_available') or c.endswith('_coverage') or
                   '_morning_' in c or '_last_' in c or '_change_' in c))


def make_sets(df,target,entrances):
    all_sensors=sorted({m.group(1) for c in df.columns if (m:=SENSOR_RE.match(c))})
    input_sensors=[s for s in all_sensors if s not in TARGET_IDS|EXCLUDED_IDS]
    entrances=[s for s in entrances if s in input_sensors]
    base=[c for c in CATEGORICAL if c in df]
    ent=sorted({c for s in entrances for c in sensor_columns(df,s)})
    noncaf=sorted({c for s in input_sensors for c in sensor_columns(df,s)})
    own=sensor_columns(df,target)
    other=[c for c in df.columns if c.startswith('weather_') and c!='weather_source_sensor']
    other += [c for c in ('semester_week','lecture_number','term') if c in df]
    sets={
      'A_Baseline':base,
      'B_Entrance':base+ent,
      'C_NonCafeteria':base+noncaf,
      'D_OwnMorning':base+noncaf+own,
      'E_OtherFeatures':base+noncaf+own+sorted(set(other)),
    }
    sets={k:list(dict.fromkeys(c for c in v if c in df and c not in FORBIDDEN)) for k,v in sets.items()}
    return sets,{'all_sensors':all_sensors,'non_cafeteria_sensors':input_sensors,
                 'entrance_sensors_used':entrances,'own_target':target,
                 'excluded_sensors':sorted(EXCLUDED_IDS),'other_features':sorted(set(other))}


def model_for(cols,df,a):
    cat=[c for c in cols if c in CATEGORICAL or (c=='term' and df[c].dtype=='object')]
    num=[c for c in cols if c not in cat]
    transformers=[]
    if num:
        transformers.append(('num',SimpleImputer(strategy='median',add_indicator=False,keep_empty_features=True),num))
    if cat:
        transformers.append(('cat',Pipeline([
            ('imputer',SimpleImputer(strategy='most_frequent')),
            ('encode',OneHotEncoder(handle_unknown='ignore',sparse_output=False))]),cat))
    prep=ColumnTransformer(transformers,remainder='drop',sparse_threshold=0)
    gbm=HistGradientBoostingClassifier(max_iter=a.max_iter,learning_rate=a.learning_rate,
        max_leaf_nodes=a.max_leaf_nodes,min_samples_leaf=a.min_samples_leaf,
        l2_regularization=1.,random_state=a.random_state,early_stopping=False)
    return Pipeline([('prep',prep),('gbm',gbm)])


def score(y,proba,threshold):
    y=np.asarray(y,dtype=int)
    pred=(np.asarray(proba)>=threshold).astype(int)
    cm=confusion_matrix(y,pred,labels=[0,1])
    return {'n':len(y),'positive_rate':float(y.mean()),
            'accuracy':accuracy_score(y,pred),
            'balanced_accuracy':balanced_accuracy_score(y,pred),
            'precision':precision_score(y,pred,zero_division=0),
            'recall':recall_score(y,pred,zero_division=0),
            'f1':f1_score(y,pred,zero_division=0),
            'roc_auc':roc_auc_score(y,proba) if len(np.unique(y))==2 else np.nan,
            'tn':int(cm[0,0]),'fp':int(cm[0,1]),'fn':int(cm[1,0]),'tp':int(cm[1,1])}


def choose_threshold(y,proba):
    # Tune threshold on validation only, never on test. Tie-break toward 0.5.
    options=np.linspace(.1,.9,81)
    values=[(balanced_accuracy_score(y,np.asarray(proba)>=t),-abs(t-.5),t) for t in options]
    return float(max(values)[2])


def main():
    a=parse()
    if not a.csv.exists():raise SystemExit(f'Input CSV missing: {a.csv}')
    if not 0<a.train_frac<1 or not 0<a.val_frac<1 or a.train_frac+a.val_frac>=1:
        raise SystemExit('train-frac and val-frac must leave a nonzero test fraction')
    entrances=[norm_id(s) for s in a.entrance_sensors]
    if len(set(entrances))!=len(entrances):raise SystemExit('Duplicate entrance IDs')
    if set(entrances)&(TARGET_IDS|EXCLUDED_IDS):
        raise SystemExit('Entrance IDs overlap cafeteria targets or excluded sensors. Verify sensor mapping.')
    df=pd.read_csv(a.csv,low_memory=False)
    for required in ('date','target_sensor','cutoff','day_type','weekday','above_average'):
        if required not in df:raise SystemExit(f'Missing required column: {required}')
    df['date']=pd.to_datetime(df['date'],errors='coerce')
    df=df.dropna(subset=['date','above_average'])
    df=df[df.day_type.isin(['class_weekday','non_class_weekday'])].copy()
    df['target_id']=df.target_sensor.map(norm_id)
    df['above_average']=df.above_average.astype(int)
    a.output_dir.mkdir(parents=True,exist_ok=True)
    all_metrics=[];all_preds=[];split_records=[];configs=[];warnings=[]
    for target in [norm_id(x) for x in a.targets]:
        target_rows=df[df.target_id==target]
        common_dates=None
        for cutoff_value in a.cutoffs:
            cutoff_dates=set(target_rows.loc[target_rows.cutoff==cutoff_value,'date'])
            common_dates=cutoff_dates if common_dates is None else common_dates & cutoff_dates
        common_dates=common_dates or set()
        if not common_dates:
            warnings.append(f'{target}: no dates shared by all requested cutoffs')
            continue
        # The three cutoffs must describe the same outcome for each date.
        labels=target_rows[target_rows.date.isin(common_dates)].groupby('date').above_average.nunique()
        if (labels>1).any():
            raise SystemExit(f'{target}: target labels differ across cutoffs for the same date')
        for cutoff in a.cutoffs:
            subset=target_rows[(target_rows.cutoff==cutoff)&(target_rows.date.isin(common_dates))].copy()
            subset=subset.sort_values('date').drop_duplicates(['date'],keep='first')
            if subset.empty:
                warnings.append(f'{target} {cutoff}: no rows (check dataset TARGETS in preparation script)')
                continue
            dates=np.sort(subset.date.unique())
            n=len(dates);n_train=int(n*a.train_frac);n_val=int(n*a.val_frac)
            train_dates=set(dates[:n_train]);val_dates=set(dates[n_train:n_train+n_val]);test_dates=set(dates[n_train+n_val:])
            if min(len(train_dates),len(val_dates),len(test_dates))<a.min_split_days:
                warnings.append(f'{target} {cutoff}: too few distinct dates for chronological splits: {n}')
                continue
            sets,config=make_sets(subset,target,entrances)
            if not config['entrance_sensors_used']:
                raise SystemExit(f'No matching entrance sensor columns for {target}. Check --entrance-sensors and CSV.')
            tr=subset[subset.date.isin(train_dates)];va=subset[subset.date.isin(val_dates)];te=subset[subset.date.isin(test_dates)]
            if min(tr.above_average.value_counts().min() if tr.above_average.nunique()==2 else 0,
                   va.above_average.value_counts().min() if va.above_average.nunique()==2 else 0)<a.min_class_count:
                warnings.append(f'{target} {cutoff}: train or validation lacks enough examples of each class')
                continue
            for split_name,part in [('train',tr),('validation',va),('test',te)]:
                split_records.append({'target':target,'cutoff':cutoff,'split':split_name,
                    'n_days':len(part),'start_date':part.date.min().strftime('%Y-%m-%d'),
                    'end_date':part.date.max().strftime('%Y-%m-%d'),
                    'above_average_rate':part.above_average.mean()})
            configs.append({'target':target,'cutoff':cutoff,'feature_groups':config,
                            'model_features':sets})
            for model_name,cols in sets.items():
                if not cols:
                    warnings.append(f'{target} {cutoff} {model_name}: no features')
                    continue
                # Drop columns with no observed training data; avoids all-missing predictors.
                cols=[c for c in cols if tr[c].notna().any()]
                # Drop constant numeric columns in train, but retain categorical columns.
                cols=[c for c in cols if c in CATEGORICAL or tr[c].nunique(dropna=True)>1]
                if not cols:
                    warnings.append(f'{target} {cutoff} {model_name}: all features empty/constant')
                    continue
                pipe=model_for(cols,tr,a)
                try:
                    pipe.fit(tr[cols],tr.above_average)
                    val_p=pipe.predict_proba(va[cols])[:,1]
                    threshold=choose_threshold(va.above_average,val_p)
                    test_p=pipe.predict_proba(te[cols])[:,1]
                except Exception as exc:
                    warnings.append(f'{target} {cutoff} {model_name}: fit error: {exc}')
                    continue
                for split_name,part,proba in [('validation',va,val_p),('test',te,test_p)]:
                    metrics=score(part.above_average,proba,threshold)
                    all_metrics.append({'target_sensor':target,'cutoff':cutoff,'model':model_name,
                                        'split':split_name,'threshold':threshold,'n_features':len(cols),**metrics})
                    for date_val,y,p in zip(part.date,part.above_average,proba):
                        all_preds.append({'date':date_val.strftime('%Y-%m-%d'),'target_sensor':target,
                            'cutoff':cutoff,'model':model_name,'split':split_name,
                            'actual':int(y),'prob_above_average':float(p),
                            'threshold':threshold,'predicted':int(p>=threshold)})
                print(f'{target} {cutoff} {model_name}: test balanced accuracy='
                      f'{all_metrics[-1]["balanced_accuracy"]:.3f}, F1={all_metrics[-1]["f1"]:.3f}, '
                      f'AUC={all_metrics[-1]["roc_auc"]:.3f}')
    if not all_metrics:
        raise SystemExit('No models trained. '+ '; '.join(warnings))
    metrics=pd.DataFrame(all_metrics)
    metrics.to_csv(a.output_dir/'model_metrics.csv',index=False)
    pd.DataFrame(all_preds).to_csv(a.output_dir/'model_predictions.csv',index=False)
    pd.DataFrame(split_records).to_csv(a.output_dir/'chronological_splits.csv',index=False)
    # Incremental effect of each nested feature set, in percentage points.
    test=metrics[metrics.split=='test'].copy()
    test['model_order']=test.model.map({'A_Baseline':0,'B_Entrance':1,
      'C_NonCafeteria':2,'D_OwnMorning':3,'E_OtherFeatures':4})
    test=test.sort_values(['target_sensor','cutoff','model_order'])
    for metric in ['balanced_accuracy','precision','recall','f1','roc_auc']:
        test[f'{metric}_delta_pp']=100*test.groupby(['target_sensor','cutoff'])[metric].diff()
    test.drop(columns=['model_order']).to_csv(a.output_dir/'test_model_comparison.csv',index=False)
    # Difference between cutoffs for each model and target.
    pivot=test.pivot_table(index=['target_sensor','model'],columns='cutoff',values='balanced_accuracy')
    pivot.to_csv(a.output_dir/'balanced_accuracy_by_cutoff.csv')
    cutoff_changes=pivot.copy()
    if '10:00' in pivot and '11:00' in pivot:
        cutoff_changes['10_to_11_delta_pp']=100*(pivot['11:00']-pivot['10:00'])
    if '11:00' in pivot and '11:30' in pivot:
        cutoff_changes['11_to_1130_delta_pp']=100*(pivot['11:30']-pivot['11:00'])
    if '10:00' in pivot and '11:30' in pivot:
        cutoff_changes['10_to_1130_delta_pp']=100*(pivot['11:30']-pivot['10:00'])
    cutoff_changes.to_csv(a.output_dir/'cutoff_accuracy_improvements.csv')
    (a.output_dir/'run_config.json').write_text(json.dumps({
        'input_csv':str(a.csv),'entrance_sensors':entrances,'requested_targets':a.targets,
        'cutoffs':a.cutoffs,'train_frac':a.train_frac,'val_frac':a.val_frac,
        'gbm':{'max_iter':a.max_iter,'learning_rate':a.learning_rate,
               'max_leaf_nodes':a.max_leaf_nodes,'min_samples_leaf':a.min_samples_leaf},
        'configs':configs,'warnings':warnings,
        'note':'Feature groups nested A ⊆ B ⊆ C ⊆ D ⊆ E. Test dates shared per target/cutoff. '
               'Threshold tuned on validation; metrics computed on untouched chronological test.'
    },indent=2,default=str),encoding='utf-8')
    print('\nTEST METRICS\n'+test[['target_sensor','cutoff','model','n','balanced_accuracy','precision','recall','f1','roc_auc']].to_string(index=False))
    for w in warnings:print('WARNING:',w)
    print('\nSaved outputs in',a.output_dir.resolve())

if __name__=='__main__':main()
