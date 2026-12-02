#!/usr/bin/env python3
"""Fit separate Ridge (regularized MLR) models for KJ011 and KJ016.
Chronological train/validation/test split BY DATE, not by individual rows.
Outputs test predictions, per-cutoff/horizon MAE, coefficients, grouped permutation
importance, and sample daily forecast plots. Run from project root.

python experiments/02_mlr/train.py \
  --input ./data/experiments/daily_mlr/daily_forecast_examples.csv \
  --output-dir ./outputs/daily_mlr \
  --train-fraction 0.7 \
  --val-fraction 0.15 \
  --alpha 100 \
  --importance-sample 15000 \
  --seed 42
"""
from __future__ import annotations
import argparse, json
from pathlib import Path
import numpy as np
import pandas as pd
import joblib
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

CATEGORICAL=['weekday','lecture_day','day_type']
NUMERIC=['historical_profile','session','temperature','rainfall','horizon_minutes',
 'target_sin','target_cos','cutoff_sin','cutoff_cos',
 'observed_slots','observed_mean','observed_std','observed_max','observed_sum',
 'last_count','recent_30m_mean','recent_30m_std','recent_change',
 'recent_vs_h1_ratio','recent_vs_h1_difference']
FEATURES=NUMERIC+CATEGORICAL
GROUPS={
 'historical_H1':['historical_profile'],
 'calendar':['weekday','lecture_day','day_type','session'],
 'weather':['temperature','rainfall'],
 'time_and_horizon':['horizon_minutes','target_sin','target_cos','cutoff_sin','cutoff_cos'],
 'today_observed':['observed_slots','observed_mean','observed_std','observed_max','observed_sum','last_count',
                   'recent_30m_mean','recent_30m_std','recent_change','recent_vs_h1_ratio','recent_vs_h1_difference']}

def pipeline(alpha):
    pre=ColumnTransformer([
      ('num',Pipeline([('impute',SimpleImputer(strategy='median',keep_empty_features=True)),
                       ('scale',StandardScaler())]),NUMERIC),
      ('cat',Pipeline([('impute',SimpleImputer(strategy='most_frequent')),
                       ('onehot',OneHotEncoder(handle_unknown='ignore'))]),CATEGORICAL),
    ])
    return Pipeline([('preprocess',pre),('regression',Ridge(alpha=alpha))])

def metrics(y,p):
    return {'mae':float(mean_absolute_error(y,p)),
            'rmse':float(np.sqrt(mean_squared_error(y,p))),
            'bias':float(np.mean(p-y))}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,default=Path('data/experiments/daily_mlr/daily_forecast_examples.csv'))
    p.add_argument('--output-dir',type=Path,default=Path('outputs/daily_mlr'))
    p.add_argument('--train-fraction',type=float,default=.7)
    p.add_argument('--val-fraction',type=float,default=.15)
    p.add_argument('--alpha',type=float,default=100.0,help='Ridge strength; 0 is unregularized MLR')
    p.add_argument('--importance-sample',type=int,default=15000)
    p.add_argument('--seed',type=int,default=42)
    a=p.parse_args()
    if not 0<a.train_fraction<1 or not 0<=a.val_fraction<1 or a.train_fraction+a.val_fraction>=1:p.error('Invalid fractions')
    df=pd.read_csv(a.input,dtype={'weekday':str,'lecture_day':str,'day_type':str},keep_default_na=False)
    for col in NUMERIC+['actual']:
        df[col]=pd.to_numeric(df[col],errors='coerce')
    df['day_type']=df['day_type'].replace('', 'unspecified')
    missing=set(FEATURES+['sensor_id','date','cutoff','target_time','actual','horizon_minutes'])-set(df.columns)
    if missing:raise ValueError(f'Missing columns: {sorted(missing)}')
    a.output_dir.mkdir(parents=True,exist_ok=True)
    summary=[]
    for sid in ['AMPM18-KJ011','AMPM18-KJ016']:
        d=df[df.sensor_id==sid].copy()
        dates=sorted(d.date.unique())
        if len(dates)<12:raise ValueError(f'{sid}: only {len(dates)} dates with usable H1 forecasts; need at least 12')
        i=max(1,int(len(dates)*a.train_fraction));j=max(i+1,int(len(dates)*(a.train_fraction+a.val_fraction)))
        if j>=len(dates):j=len(dates)-1
        train=d[d.date.isin(dates[:i])].copy();val=d[d.date.isin(dates[i:j])].copy();test=d[d.date.isin(dates[j:])].copy()
        folder=a.output_dir/sid.split('-')[-1].lower();folder.mkdir(parents=True,exist_ok=True)
        print(f'{sid}: train={train.date.nunique()} days, validation={val.date.nunique()}, test={test.date.nunique()}')
        model=pipeline(a.alpha)
        model.fit(train[FEATURES],train.actual)
        for name,part in [('train',train),('validation',val),('test',test)]:
            pred=np.maximum(0,model.predict(part[FEATURES]))
            row={'sensor':sid,'split':name,'days':part.date.nunique(),'rows':len(part),**metrics(part.actual.to_numpy(),pred)}
            summary.append(row)
        pred=np.maximum(0,model.predict(test[FEATURES]))
        test['predicted']=pred;test['abs_error']=np.abs(test.actual-test.predicted)
        test['h1_abs_error']=np.abs(test.actual-test.historical_profile)
        test.to_csv(folder/'test_predictions.csv',index=False)
        by_cutoff=test.groupby('cutoff',sort=True).agg(
            n_days=('date','nunique'),mae_model=('abs_error','mean'),mae_H1=('h1_abs_error','mean')).reset_index()
        by_cutoff['improvement_pct']=100*(by_cutoff.mae_H1-by_cutoff.mae_model)/by_cutoff.mae_H1.replace(0,np.nan)
        by_cutoff.to_csv(folder/'mae_by_cutoff.csv',index=False)
        test['horizon_bin']=pd.cut(test.horizon_minutes,bins=[-1,30,60,120,240,480,1080],
                                   labels=['0-30m','30-60m','1-2h','2-4h','4-8h','8h+'])
        test.groupby('horizon_bin',observed=True).agg(mae_model=('abs_error','mean'),mae_H1=('h1_abs_error','mean'),n=('actual','size')).to_csv(folder/'mae_by_horizon.csv')
        test.groupby(['cutoff','target_time']).agg(mae_model=('abs_error','mean'),mae_H1=('h1_abs_error','mean'),n_days=('date','nunique')).reset_index().to_csv(folder/'mae_by_target_interval.csv',index=False)
        joblib.dump({'model':model,'features':FEATURES,'sensor_id':sid,'alpha':a.alpha},folder/'model.joblib')
        names=model.named_steps['preprocess'].get_feature_names_out()
        coefs=model.named_steps['regression'].coef_
        pd.DataFrame({'feature':names,'coefficient':coefs,'absolute_coefficient':np.abs(coefs)}).sort_values('absolute_coefficient',ascending=False).to_csv(folder/'coefficients.csv',index=False)
        # Group permutation: measures increase in MAE, not causal effects.
        rng=np.random.default_rng(a.seed)
        sample=test.sample(n=min(len(test),a.importance_sample),random_state=a.seed)
        X=sample[FEATURES].copy(); y=sample.actual.to_numpy()
        base_mae=mean_absolute_error(y,np.maximum(0,model.predict(X)))
        importance=[]
        for group,cols in GROUPS.items():
            vals=[]
            for _ in range(3):
                shuffled=X.copy()
                # Shuffle the group jointly, preserving relationships within it.
                perm=rng.permutation(len(shuffled))
                shuffled.loc[:,cols]=X.iloc[perm][cols].to_numpy()
                vals.append(mean_absolute_error(y,np.maximum(0,model.predict(shuffled)))-base_mae)
            importance.append({'group':group,'mae_increase':np.mean(vals),'mae_increase_std':np.std(vals), 'baseline_model_mae':base_mae})
        pd.DataFrame(importance).sort_values('mae_increase',ascending=False).to_csv(folder/'feature_group_importance.csv',index=False)
        fig,ax=plt.subplots(figsize=(9,4))
        ax.plot(by_cutoff.cutoff,by_cutoff.mae_H1,label='H1 baseline')
        ax.plot(by_cutoff.cutoff,by_cutoff.mae_model,label='MLR')
        ax.set(title=f'{sid}: test MAE by forecast cutoff',xlabel='Forecast cutoff',ylabel='MAE (Wi-Fi count)')
        ax.tick_params(axis='x',rotation=70);ax.legend();fig.tight_layout();fig.savefig(folder/'mae_by_cutoff.png',dpi=160);plt.close(fig)
        # Example day: multiple forecast origins for same actual daily curve.
        example=test.date.max()
        example_data=test[test.date==example]
        origins=sorted(example_data.cutoff.unique())
        chosen=[origins[k] for k in sorted(set([0,len(origins)//2,len(origins)-1]))]
        fig,ax=plt.subplots(figsize=(11,5))
        for cutoff in chosen:
            chunk=example_data[example_data.cutoff==cutoff].sort_values('target_time')
            ax.plot(chunk.target_time,chunk.predicted,label=f'MLR at {cutoff}',alpha=.8)
        actual=example_data.sort_values('target_time').drop_duplicates('target_time')
        ax.plot(actual.target_time,actual.actual,label='Actual',color='black',linewidth=2)
        ax.plot(actual.target_time,actual.historical_profile,label='H1',linestyle='--')
        ax.set(title=f'{sid}: {example}, remaining-day forecasts',xlabel='Time',ylabel='Wi-Fi count')
        ax.set_xticks(actual.target_time.iloc[::max(1,len(actual)//12)])
        ax.tick_params(axis='x',rotation=60);ax.legend();fig.tight_layout();fig.savefig(folder/'example_day.png',dpi=160);plt.close(fig)
        (folder/'split_dates.json').write_text(json.dumps({'train':[str(v) for v in dates[:i]],'validation':[str(v) for v in dates[i:j]],'test':[str(v) for v in dates[j:]]},indent=2))
    pd.DataFrame(summary).to_csv(a.output_dir/'summary.csv',index=False)
    print(pd.DataFrame(summary).to_string(index=False))
    print('IMPORTANT: coefficients are associative, not causal. Use group permutation importance to compare predictive dependence.')
    print('IMPORTANT: this evaluation uses recorded future weather, not archived weather forecasts.')
if __name__=='__main__':main()
