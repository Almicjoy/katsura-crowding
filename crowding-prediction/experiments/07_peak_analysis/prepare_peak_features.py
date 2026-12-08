"""
Build leakage-safe peak features from prepared_5min.csv. Run from project root.

python experiments/07_peak_analysis/prepare_peak_features.py \
  --history-days 12 \
  --min-history 4 \
  --smooth 7 \
  --prominence 0.05 \
  --separation-minutes 180 \
  --input data/experiments/ltsm/prepared_5min_4_sensors.csv \
  --output-dir outputs/peak_analysis
"""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.signal import find_peaks, peak_widths

SENSORS = {k: f'AMPM18-KJ{k:03d}' for k in (9,11,15,16)}
CUTS = [120,132,138,141,144,147,150] # cutoff is interval END; observations strictly before it
TYPES = ['class_weekday','non_class_weekday']
def clock(p): return f'{p//12:02d}:{p%12*5:02d}'
def mean(x): return float(np.mean(x)) if len(x) and np.isfinite(x).all() else np.nan
def maximum(x): return float(np.max(x)) if len(x) and np.isfinite(x).all() else np.nan
def ratio(x,h):
    a,b=mean(x),mean(h)
    return a/b if np.isfinite(b) and b>=1 else np.nan

def detect(profile,sensor,smooth,prominence,separation):
    if not np.isfinite(profile).all(): return []
    y=pd.Series(profile).rolling(smooth,center=True,min_periods=1).mean().to_numpy()
    if np.ptp(y)<=0: return []
    peaks,props=find_peaks(y,prominence=prominence*np.ptp(y),distance=separation)
    if not len(peaks): return []
    chosen=sorted(peaks[np.argsort(props['prominences'])[-(2 if sensor==16 else 1):]])
    widths=peak_widths(y,chosen,rel_height=.5)
    return [(int(p),max(0,int(np.floor(l))),min(288,int(np.ceil(r))+1)) for p,l,r in zip(chosen,widths[2],widths[3])]

def main():
    p=argparse.ArgumentParser(); p.add_argument('--input',default='data/experiments/ltsm/prepared_5min.csv'); p.add_argument('--output-dir',default='data/experiments/peak_analysis'); p.add_argument('--history-days',type=int,default=12); p.add_argument('--min-history',type=int,default=4); p.add_argument('--smooth',type=int,default=7); p.add_argument('--prominence',type=float,default=.05); p.add_argument('--separation-minutes',type=int,default=180); a=p.parse_args()
    if not 2<=a.min_history<=a.history_days or a.smooth<1 or a.prominence<=0 or a.separation_minutes<5: p.error('Invalid peak/history settings')
    df=pd.read_csv(a.input); df['date']=pd.to_datetime(df.date).dt.normalize(); df=df[df.sensor.isin(SENSORS.values()) & df.day_type.isin(TYPES)].copy()
    if df.duplicated(['sensor','date','5_min_period']).any(): raise ValueError('Duplicate sensor/date/period')
    df['users']=pd.to_numeric(df.users,errors='coerce').where(lambda x:x>=0)
    arrays={}; meta={}; weather={}
    for (s,d),g in df.groupby(['sensor','date']):
        g=g.set_index('5_min_period').reindex(range(288)); arrays[s,d]=g.users.to_numpy(float); weather[s,d]=(g.temperature.to_numpy(float),g.rainfall.to_numpy(float)); meta[s,d]=g.dropna(subset=['day_type']).iloc[0]
    missing=set(SENSORS.values())-set(df.sensor); print('Missing sensors:',missing)
    rows=[]; windows=[]
    for k in (11,16):
        s=SENSORS[k]; dates=sorted(d for ss,d in arrays if ss==s)
        for d in dates:
            m=meta[s,d]; x=arrays[s,d]; temp,rain=weather[s,d]
            prior=[q for q in dates if q<d and q.dayofweek==d.dayofweek and meta[s,q].day_type==m.day_type and np.isfinite(arrays[s,q]).all()][-a.history_days:]
            if len(prior)<a.min_history: continue
            stack=np.array([arrays[s,q] for q in prior]); h=stack.mean(axis=0)
            peaks=detect(h,k,a.smooth,a.prominence,max(1,a.separation_minutes//5))
            for idx,(center,l,r) in enumerate(peaks):
                # A lone KJ016 peak cannot be confidently assigned to a meal.
                meal='lunch' if k==11 or len(peaks)==2 and idx==0 else 'dinner' if len(peaks)==2 else 'unclassified'
                vals=stack[:,l:r]; histmax=vals.max(axis=1); histtime=vals.argmax(axis=1)+l; mu=histmax.mean(); sd=histmax.std(ddof=1); actual=maximum(x[l:r]); actualtime=l+np.argmax(x[l:r]) if np.isfinite(actual) else np.nan
                base=dict(sensor=s,date=d.date().isoformat(),meal=meal,day_type=m.day_type,weekday=d.day_name(),academic_phase=m.academic_phase,semester_week=m.semester_week,term=str(m.term),history_n=len(prior),window_start=clock(l),window_end=clock(r),historical_peak_mean=mu,historical_peak_median=np.median(histmax),historical_peak_std=sd,historical_peak_p90=np.quantile(histmax,.9),previous_matching_peak=histmax[-1],historical_peak_trend=np.polyfit(np.arange(len(histmax)),histmax,1)[0],historical_peak_time_mean=histtime.mean()*5,historical_peak_time_std=histtime.std(ddof=1)*5,historical_meal_mean=vals.mean(),historical_peak_duration_mean=np.mean((vals>=histmax[:,None]*.5).sum(axis=1))*5,meal_peak=actual,peak_deviation=actual-mu,peak_zscore=(actual-mu)/sd if sd>0 else np.nan,actual_peak_period=actualtime)
                windows.append(base.copy())
                for c in CUTS:
                    z=dict(base,cutoff=clock(c),remaining_meal_peak=maximum(x[max(c,l):r]) if c<r else np.nan,next_20min_peak=maximum(x[c:c+4]),peak_already_observed=bool(np.isfinite(actualtime) and actualtime<c),minutes_until_expected_peak=histtime.mean()*5-c*5)
                    for label,start in [('morning',72),('recent15',c-3),('recent30',c-6),('recent60',c-12)]:
                        v=x[start:c]; z.update({f'{label}_mean':mean(v),f'{label}_sum':mean(v)*len(v),f'{label}_max':maximum(v),f'{label}_ratio':ratio(v,h[start:c])})
                        for e in (9,15):
                            es=SENSORS[e]; ex=arrays.get((es,d),np.full(288,np.nan)); ep=[arrays[es,q] for q in prior if (es,q) in arrays and np.isfinite(arrays[es,q]).all()]; eh=np.mean(ep,axis=0) if len(ep)>=a.min_history else np.full(288,np.nan)
                            z[f'entrance{e:03d}_{label}_mean']=mean(ex[start:c]); z[f'entrance{e:03d}_{label}_ratio']=ratio(ex[start:c],eh[start:c])
                    for n in (1,3,6): z[f'change_{n*5}min']=x[c-1]-x[c-1-n]
                    recent=x[c-6:c]; z['slope_30min']=np.polyfit(np.arange(6)*5,recent,1)[0] if np.isfinite(recent).all() else np.nan; z['volatility_30min']=np.std(recent) if np.isfinite(recent).all() else np.nan
                    sofar=x[72:c]; z['max_so_far']=maximum(sofar); z['max_so_far_ratio']=z['max_so_far']/mu if mu>0 else np.nan; z['current_peak_ratio']=x[c-1]/mu if mu>0 else np.nan; z['minutes_since_max']=5*(len(sofar)-1-np.argmax(sofar)) if np.isfinite(sofar).all() else np.nan
                    z.update(morning_temperature=mean(temp[72:c]),current_temperature=temp[c-1],morning_rainfall=mean(rain[72:c])*(c-72)/12,recent_rainfall=mean(rain[c-12:c]))
                    rows.append(z)
    out=Path(a.output_dir); out.mkdir(parents=True,exist_ok=True)
    if not rows: raise SystemExit('No eligible rows: check sensor coverage and historical settings')
    pd.DataFrame(rows).to_csv(out/'daily_peak_features.csv',index=False); pd.DataFrame(windows).to_csv(out/'detected_peaks.csv',index=False); print(f'{len(rows)} feature rows, {len(windows)} detected meal windows -> {out}')
if __name__=='__main__': main()
