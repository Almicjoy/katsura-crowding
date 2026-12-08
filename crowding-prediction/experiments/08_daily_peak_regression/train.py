"""
python experiments/08_daily_peak_regression/train.py
"""

import argparse
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import StandardScaler, OneHotEncoder
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.model_selection import TimeSeriesSplit
from sklearn.metrics import r2_score

H=['history_n','historical_peak_mean','historical_peak_median','historical_peak_std','historical_peak_p90','previous_matching_peak','historical_peak_trend','historical_peak_time_mean','historical_peak_time_std','historical_meal_mean','historical_peak_duration_mean']
C=['weekday','academic_phase','semester_week','term']
O=['morning_mean','morning_max','morning_ratio']
E=[f'entrance{s}_{w}_{m}' for s in ['009','015'] for w in ['morning','recent15','recent30','recent60'] for m in ['mean','ratio']]
D=[f'recent{w}_{m}' for w in [15,30,60] for m in ['mean','max','ratio']]+['change_5min','change_15min','change_30min','slope_30min','volatility_30min','max_so_far','max_so_far_ratio','current_peak_ratio','minutes_since_max','minutes_until_expected_peak']
GROUPS={'M0':[], 'M1':H,'M2':H+C,'M3':H+O,'M4':H+E,'M5':H+D,'M6':H+C+O+E+D}
CAT=['weekday','academic_phase','term']
def metrics(g):
 e=g.predicted-g.actual
 return dict(n=len(g),mae=abs(e).mean(),rmse=np.sqrt((e**2).mean()),bias=e.mean(),r2=r2_score(g.actual,g.predicted) if len(g)>1 and g.actual.nunique()>1 else np.nan,high_mae=abs(e[g.z>=1]).mean(),low_mae=abs(e[g.z<=-1]).mean(),high_n=int((g.z>=1).sum()),low_n=int((g.z<=-1).sum()))
def main():
 p=argparse.ArgumentParser();p.add_argument('--input',default='outputs/peak_analysis/daily_peak_features.csv');p.add_argument('--output',default='data/experiments/peak_regression');p.add_argument('--folds',type=int,default=5);p.add_argument('--alpha',type=float,default=10);a=p.parse_args()
 df=pd.read_csv(a.input);df=df[df.meal.eq('lunch') & df.cutoff.isin(['10:00','11:00','11:30']) & df.day_type.isin(['class_weekday','non_class_weekday'])].copy();df=df.replace([np.inf,-np.inf],np.nan);df=df.dropna(subset=['meal_peak','historical_peak_mean']);out=Path(a.output);out.mkdir(parents=True,exist_ok=True);rows=[];coverage=[]
 for keys,g in df.groupby(['sensor','day_type','cutoff']):
  g=g.sort_values('date').reset_index(drop=True);assert not g.date.duplicated().any(),keys
  if len(g)<30: print('Skipped small group',keys,len(g));continue
  coverage.append(dict(zip(['sensor','day_type','cutoff'],keys),n=len(g),first=g.date.min(),last=g.date.max()))
  for fold,(tr,te) in enumerate(TimeSeriesSplit(n_splits=a.folds).split(g),1):
   train,test=g.iloc[tr],g.iloc[te];base=test.historical_peak_mean.to_numpy();y=train.meal_peak-train.historical_peak_mean
   for model,cols in GROUPS.items():
    for alg in (['baseline'] if model=='M0' else ['OLS','Ridge']):
     if model=='M0': pred=base
     else:
      usable=[c for c in cols if train[c].notna().any()];cat=[c for c in usable if c in CAT];num=[c for c in usable if c not in CAT]
      pre=ColumnTransformer([('num',make_pipeline(SimpleImputer(strategy='median',add_indicator=True),StandardScaler()),num),('cat',make_pipeline(SimpleImputer(strategy='most_frequent'),OneHotEncoder(handle_unknown='ignore')),cat)],sparse_threshold=0)
      pipe=make_pipeline(pre,LinearRegression() if alg=='OLS' else Ridge(alpha=a.alpha));pipe.fit(train[usable],y);pred=np.maximum(0,base+pipe.predict(test[usable]))
     for (_,r),v in zip(test.iterrows(),pred): rows.append(dict(sensor=keys[0],day_type=keys[1],cutoff=keys[2],fold=fold,date=r.date,model=model,algorithm=alg,actual=r.meal_peak,predicted=v,z=r.peak_zscore,baseline=r.historical_peak_mean))
 pred=pd.DataFrame(rows);pred.to_csv(out/'predictions.csv',index=False);keys=['sensor','day_type','cutoff','model','algorithm'];summary=pred.groupby(keys).apply(lambda g:pd.Series(metrics(g))).reset_index();summary.to_csv(out/'metrics.csv',index=False);pred.groupby(keys+['fold']).apply(lambda g:pd.Series(metrics(g))).reset_index().to_csv(out/'fold_metrics.csv',index=False);pd.DataFrame(coverage).to_csv(out/'coverage.csv',index=False);print(summary.to_string(index=False))
if __name__=='__main__':main()
