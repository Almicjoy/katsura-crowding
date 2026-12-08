"""
python experiments/07_peak_analysis/plot_correlations.py \
  --target peak_deviation \
  --method spearman

python experiments/07_peak_analysis/plot_correlations.py \
  --target peak_zscore \
  --method spearman

python experiments/07_peak_analysis/plot_correlations.py \
  --target next_20min_peak \
  --method spearman
"""

import argparse
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

def main():
    p=argparse.ArgumentParser(); p.add_argument('--output-dir',default='data/experiments/peak_analysis'); p.add_argument('--target',default='peak_deviation'); p.add_argument('--method',default='spearman'); p.add_argument('--top',type=int,default=15); a=p.parse_args(); out=Path(a.output_dir); plots=out/'plots'; plots.mkdir(exist_ok=True); df=pd.read_csv(out/'correlations.csv'); data=pd.read_csv(out/'daily_peak_features.csv'); df=df[(df.target==a.target)&(df.method==a.method)]
    for (s,meal,typ),g in df.groupby(['sensor','meal','day_type']):
        features=g.groupby('feature').abs_correlation.max().nlargest(a.top).index; pivot=g.pivot(index='feature',columns='cutoff',values='correlation').reindex(features); stem=f'{s}_{meal}_{typ}_{a.target}_{a.method}'
        fig,ax=plt.subplots(figsize=(10,max(5,len(features)*.4))); im=ax.imshow(pivot,vmin=-1,vmax=1,cmap='RdBu_r',aspect='auto'); ax.set_xticks(range(len(pivot.columns)),pivot.columns); ax.set_yticks(range(len(features)),features); ax.set_title(stem); fig.colorbar(im,ax=ax)
        for i,j in np.ndindex(pivot.shape):
            v=pivot.iloc[i,j]; ax.text(j,i,f'{v:.2f}' if np.isfinite(v) else '—',ha='center',va='center',fontsize=8)
        fig.tight_layout(); fig.savefig(plots/f'{stem}_heatmap.png',dpi=150); plt.close(fig)
        fig,ax=plt.subplots(figsize=(10,5));
        for f in features[:6]: ax.plot(pivot.columns,pivot.loc[f],marker='o',label=f)
        ax.axhline(0,color='gray'); ax.set_ylim(-1,1); ax.legend(fontsize=8); ax.set_ylabel(a.method); fig.tight_layout(); fig.savefig(plots/f'{stem}_evolution.png',dpi=150); plt.close(fig)
        best=g.sort_values('abs_correlation',ascending=False).drop_duplicates('feature'); best=best[best.feature.isin(data.columns)].head(3)
        for _,b in best.iterrows():
            sub=data[(data.sensor==s)&(data.meal==meal)&(data.cutoff==b.cutoff)]; sub=sub if typ=='all_weekdays' else sub[sub.day_type==typ]; fig,ax=plt.subplots(); ax.scatter(sub[b.feature],sub[a.target],alpha=.65); ax.set(xlabel=b.feature,ylabel=a.target,title=f'{b.cutoff} | r={b.correlation:.2f}, n={b.n}'); fig.tight_layout(); fig.savefig(plots/f'{stem}_{b.feature}_scatter.png',dpi=150); plt.close(fig)
if __name__=='__main__': main()
