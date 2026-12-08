"""
python experiments/09_historical_weighing/evaluate_profiles.py \
  --input data/experiments/ltsm/prepared_5min_4_sensors.csv \
  --peaks outputs/peak_analysis/detected_peaks.csv \
  --save-profiles
"""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd

SENSORS=['AMPM18-KJ011','AMPM18-KJ016']
TYPES=['class_weekday','non_class_weekday']
def period(s):
    h,m=map(int,s.split(':')); return h*12+m//5

def weights(ages,weeks,week,tau,half):
    n=len(ages); eq=np.ones(n); sim=-np.abs(weeks-week)/tau
    def norm(log): return np.exp(log-np.max(log))
    return {'H0':eq,'H1':(np.arange(n)>=n-3).astype(float),'H2':(np.arange(n)>=n-6).astype(float),**{f'H{i}':norm(-ages*np.log(2)/h) for i,h in enumerate([7,14,28,56],3)},'H7':np.arange(1,n+1,dtype=float),'H8':norm(sim),'H9':norm(sim-ages*np.log(2)/half)}

def main():
    p=argparse.ArgumentParser(); p.add_argument('--input',default='data/experiments/ltsm/prepared_5min_4_sensors.csv'); p.add_argument('--peaks',default='data/experiments/peak_analysis/detected_peaks.csv'); p.add_argument('--output',default='data/experiments/weighted_profiles'); p.add_argument('--min-history',type=int,default=12); p.add_argument('--tau',type=float,default=4); p.add_argument('--half-life',type=float,default=28); p.add_argument('--save-profiles',action='store_true'); a=p.parse_args()
    if not 3<=a.min_history<=12 or min(a.tau,a.half_life)<=0: p.error('Invalid weighting settings')
    df=pd.read_csv(a.input,usecols=['sensor','date','5_min_period','users','day_type','semester_week']); df=df[df.sensor.isin(SENSORS)&df.day_type.isin(TYPES)].copy(); df.date=pd.to_datetime(df.date).dt.normalize(); df.users=pd.to_numeric(df.users,errors='coerce'); df.semester_week=pd.to_numeric(df.semester_week,errors='coerce'); df['5_min_period']=pd.to_numeric(df['5_min_period'],errors='raise')
    if df.duplicated(['sensor','date','5_min_period']).any(): raise ValueError('Duplicate sensor/date/period')
    if not df['5_min_period'].isin(range(288)).all(): raise ValueError('Invalid period')
    peaks=pd.read_csv(a.peaks); peaks.date=pd.to_datetime(peaks.date).dt.normalize(); peaks=peaks[peaks.meal.isin(['lunch','dinner'])]; windows={(s,d):g for (s,d),g in peaks.groupby(['sensor','date'])}
    rows=[]; daily=[]; coverage=[]; profiles=[]
    for s in SENSORS:
        history={}; sub=df[df.sensor==s]
        for d,g in sub.groupby('date',sort=True):
            if g.day_type.nunique()!=1 or g.semester_week.nunique()!=1: raise ValueError(f'Inconsistent or missing metadata: {s} {d}')
            kind=g.day_type.iloc[0]; week=float(g.semester_week.iloc[0]); x=g.set_index('5_min_period').users.reindex(range(288)).to_numpy(float); key=(kind,d.dayofweek); prior=history.setdefault(key,[]); prev=prior[-12:]; status='evaluated'
            if not np.isfinite(x).all() or (x<0).any(): status='incomplete_day'
            elif len(prev)<a.min_history: status='insufficient_history'
            else:
                stack=np.stack([q[1] for q in prev]); ages=np.array([(d-q[0]).days for q in prev]); weeks=np.array([q[2] for q in prev]); ws=weights(ages,weeks,week,a.tau,a.half_life)
                for model,w in ws.items():
                    w=w/w.sum(); h=w@stack; base=dict(sensor=s,date=d.date().isoformat(),day_type=kind,model=model,history_n=len(prev),effective_n=1/(w@w),weighted_age=w@ages)
                    daily.append(dict(base,full_day_mae=np.abs(h-x).mean(),full_day_bias=(h-x).mean()))
                    if a.save_profiles: profiles.append(pd.DataFrame(dict(base,period=np.arange(288),actual=x,predicted=h)))
                    for _,r in windows.get((s,d),pd.DataFrame()).iterrows():
                        l,b=period(r.window_start),period(r.window_end)
                        if not 0<=l<b<=288: raise ValueError('Invalid meal window')
                        actual=x[l:b]; pred=h[l:b]; hist=stack[:,l:b]; ap=actual.max(); at=l+actual.argmax(); pp=pred.max(); pt=l+pred.argmax(); hp=w@hist.max(axis=1); ht=w@(hist.argmax(axis=1)+l)
                        rows.append(dict(base,meal=r.meal,window_start=r.window_start,window_end=r.window_end,actual_peak=ap,actual_period=at,profile_peak=pp,profile_period=pt,weighted_daily_peak=hp,weighted_daily_period=ht,meal_mae=np.abs(pred-actual).mean(),peak_error=pp-ap,peak_abs_error=abs(pp-ap),timing_error=5*(pt-at),timing_abs_error=5*abs(pt-at),daily_peak_abs_error=abs(hp-ap),daily_timing_abs_error=5*abs(ht-at),peak_zscore=r.peak_zscore))
            coverage.append(dict(sensor=s,date=d.date().isoformat(),day_type=kind,status=status,history_n=len(prev)))
            if np.isfinite(x).all() and (x>=0).all(): prior.append((d,x,week))
    out=Path(a.output); out.mkdir(parents=True,exist_ok=True); pd.DataFrame(coverage).to_csv(out/'coverage.csv',index=False)
    if not rows: raise SystemExit('No eligible meal rows; check coverage and peak dates')
    r=pd.DataFrame(rows); d=pd.DataFrame(daily); r.to_csv(out/'daily_meal_metrics.csv',index=False); d.to_csv(out/'daily_profile_metrics.csv',index=False)
    keys=['sensor','day_type','meal','model']; summary=r.groupby(keys).agg(n=('date','size'),meal_mae=('meal_mae','mean'),peak_mae=('peak_abs_error','mean'),peak_bias=('peak_error','mean'),timing_mae_minutes=('timing_abs_error','mean'),timing_bias_minutes=('timing_error','mean'),weighted_daily_peak_mae=('daily_peak_abs_error','mean'),weighted_daily_timing_mae=('daily_timing_abs_error','mean'),effective_n=('effective_n','mean')).reset_index()
    for label,mask in [('high',r.peak_zscore>=1),('low',r.peak_zscore<=-1)]:
        z=r[mask].groupby(keys).peak_abs_error.agg(['mean','size']).rename(columns={'mean':label+'_peak_mae','size':label+'_n'}).reset_index(); summary=summary.merge(z,on=keys,how='left')
    baseline=summary[summary.model=='H0'][keys[:-1]+['peak_mae','meal_mae','timing_mae_minutes']]; summary=summary.merge(baseline,on=keys[:-1],suffixes=('','_H0'))
    for col in ['peak_mae','meal_mae','timing_mae_minutes']: summary[col+'_improvement_pct']=100*(1-summary[col]/summary[col+'_H0'].replace(0,np.nan))
    summary.to_csv(out/'meal_summary.csv',index=False); d.groupby(['sensor','day_type','model']).agg(n=('date','size'),full_day_mae=('full_day_mae','mean'),full_day_bias=('full_day_bias','mean')).reset_index().to_csv(out/'profile_summary.csv',index=False)
    if profiles: pd.concat(profiles,ignore_index=True).to_csv(out/'profiles.csv.gz',index=False,compression='gzip')
    print(summary.to_string(index=False)); print('Outputs:',out)
if __name__=='__main__': main()
