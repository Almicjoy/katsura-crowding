"""
python experiments/07_peak_analysis/analyze_correlations.py
"""

import argparse
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import pearsonr,spearmanr
TARGETS=['meal_peak','peak_deviation','peak_zscore','remaining_meal_peak','next_20min_peak']
EXCLUDE=TARGETS+['actual_peak_period','peak_already_observed','sensor','date','meal','cutoff','window_start','window_end','day_type']
def main():
    p=argparse.ArgumentParser(); p.add_argument('--output-dir',default='outputs/peak_analysis'); p.add_argument('--min-n',type=int,default=15); a=p.parse_args(); out=Path(a.output_dir); df=pd.read_csv(out/'daily_peak_features.csv'); df=df[df.meal!='unclassified']; rows=[]
    for (sensor,meal,cutoff),g in df.groupby(['sensor','meal','cutoff']):
        for typ in ['all_weekdays','class_weekday','non_class_weekday']:
            sub=g if typ=='all_weekdays' else g[g.day_type==typ]
            for target in TARGETS:
                # Early peak analysis only on cutoffs before the historically detected meal window ends;
                # do not select rows based on actual future peak time.
                x=pd.get_dummies(sub.drop(columns=EXCLUDE,errors='ignore'),columns=['weekday','academic_phase','term'],dtype=float); x['class_weekday']=(sub.day_type=='class_weekday').astype(float)
                for f in x.select_dtypes(include='number'):
                    pair=pd.DataFrame({'x':x[f],'y':sub[target]}).replace([np.inf,-np.inf],np.nan).dropna(); n=len(pair)
                    if n<a.min_n or pair.x.nunique()<2 or pair.y.nunique()<2: continue
                    for method,fn in [('pearson',pearsonr),('spearman',spearmanr)]:
                        r,pv=fn(pair.x,pair.y); rows.append(dict(sensor=sensor,meal=meal,cutoff=cutoff,day_type=typ,target=target,feature=f,method=method,n=n,correlation=r,p_value=pv))
    result=pd.DataFrame(rows)
    if result.empty: raise SystemExit('No valid correlations; check sample size')
    def bh(p):
        v=p.to_numpy(); order=np.argsort(v); q=np.minimum.accumulate((v[order]*len(v)/np.arange(1,len(v)+1))[::-1])[::-1]; ans=np.empty(len(v)); ans[order]=np.minimum(q,1); return ans
    result['q_value']=result.groupby(['sensor','meal','cutoff','day_type','target','method']).p_value.transform(bh); result['abs_correlation']=result.correlation.abs(); result=result.sort_values(['sensor','meal','cutoff','day_type','target','method','abs_correlation'],ascending=[True]*6+[False]); result.to_csv(out/'correlations.csv',index=False); result.groupby(['sensor','meal','cutoff','day_type','target','method']).head(10).to_csv(out/'top_correlations.csv',index=False); print(f'{len(result)} correlations')
if __name__=='__main__': main()
