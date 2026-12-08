"""
python experiments/09_historical_weighing/plot_results.py
"""

import argparse
from pathlib import Path
import pandas as pd
import matplotlib.pyplot as plt


def main():
    p=argparse.ArgumentParser(); p.add_argument('--input',default='data/experiments/weighted_profiles'); a=p.parse_args(); root=Path(a.input); df=pd.read_csv(root/'meal_summary.csv'); out=root/'plots'; out.mkdir(exist_ok=True)
    for (s,k,m),g in df.groupby(['sensor','day_type','meal']):
        g=g.sort_values('model');
        for metric in ['meal_mae','peak_mae','timing_mae_minutes','weighted_daily_peak_mae','peak_bias']:
            fig,ax=plt.subplots(figsize=(9,4)); ax.bar(g.model,g[metric]); ax.axhline(g.loc[g.model=='H0',metric].iloc[0],linestyle='--',label='H0'); ax.set(title=f'{s} | {k} | {m}',ylabel=metric); ax.legend(); fig.tight_layout(); fig.savefig(out/f'{s}_{k}_{m}_{metric}.png',dpi=150); plt.close(fig)
    f=root/'profiles.csv.gz'
    if f.exists():
        data=pd.read_csv(f); days=pd.read_csv(root/'daily_meal_metrics.csv');
        for (s,k,m),g in days.groupby(['sensor','day_type','meal']):
            best=df[(df.sensor==s)&(df.day_type==k)&(df.meal==m)].sort_values('peak_mae').model.iloc[0]; date=g.date.max(); sub=data[(data.sensor==s)&(data.date==date)&data.model.isin(['H0',best])]; fig,ax=plt.subplots(figsize=(10,4)); first=sub[sub.model=='H0']; ax.plot(first.period/12,first.actual,label='Actual');
            for model,h in sub.groupby('model'): ax.plot(h.period/12,h.predicted,label=model)
            ax.set(xlabel='Hour',ylabel='WiFi count',title=f'{s} | {date} | {m}'); ax.legend(); fig.tight_layout(); fig.savefig(out/f'{s}_{k}_{m}_example.png',dpi=150); plt.close(fig)
if __name__=='__main__': main()
