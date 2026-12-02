#!/usr/bin/env python3
"""Automatically detect up to two major daily peaks for KJ016 and KJ017 from historical_profiles_288.csv.

Examples:
 python analyze_cafeteria_peaks.py --input outputs/KJ016/historical_profiles_288.csv outputs/KJ017/historical_profiles_288.csv
 python analyze_cafeteria_peaks_auto.py --input outputs/KJ016/historical_profiles_288.csv outputs/KJ017/historical_profiles_288.csv

Peak range = half-prominence width around each detected maximum.
No preset lunch/dinner windows are used.
Statistics are calculated on ORIGINAL unsmoothed profile values in that range.
"""
from __future__ import annotations
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from scipy.signal import find_peaks, peak_prominences, peak_widths

SENSORS = ('AMPM18-KJ011', 'AMPM18-KJ016')

def time_slot(s):
    try:
        h,m = map(int, s.split(':'))
    except Exception as e:
        raise argparse.ArgumentTypeError('Time must be HH:MM') from e
    if not (0 <= h <= 23 and 0 <= m < 60 and m % 5 == 0):
        raise argparse.ArgumentTypeError('Time must be between 00:00 and 23:55 on a 5-minute boundary')
    return h*12+m//5

def fmt(slot):
    if pd.isna(slot): return ''
    slot=int(slot)
    return f'{slot//12:02d}:{slot%12*5:02d}'

def parse():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--input', nargs='+', required=True, help='One or more historical_profiles_288.csv files')
    p.add_argument('--output-dir', default='outputs/cafeteria_peaks_auto')
    p.add_argument('--smooth', type=int, default=7, help='Centered rolling slots for detection (default 7 = 35 minutes)')
    p.add_argument('--min-n', type=int, default=3, help='Minimum contributing days for valid slots')
    p.add_argument('--min-separation-minutes', type=int, default=180,
                   help='Minimum separation between two detected peaks (default 180)')
    p.add_argument('--min-prominence', type=float, default=0.05,
                   help='Minimum prominence relative to full-day smoothed range (default 0.05)')
    p.add_argument('--sensors', nargs='+', default=list(SENSORS))
    return p.parse_args()

def read_profiles(paths, sensors):
    parts=[]
    cols={'sensor_id','day_type','group','period','mean','std','n'}
    for path in paths:
        frame=pd.read_csv(path)
        missing=cols-set(frame.columns)
        if missing: raise ValueError(f'{path}: missing columns {sorted(missing)}')
        parts.append(frame)
    df=pd.concat(parts, ignore_index=True)
    df=df[df.sensor_id.isin(sensors)].copy()
    if df.empty: raise ValueError('No selected sensors found in supplied files')
    for col in ['period','mean','std','n']:
        df[col]=pd.to_numeric(df[col], errors='coerce')
    df=df.dropna(subset=['period'])
    df['period']=df['period'].astype(int)
    df=df[df.period.between(0,287)]
    # Multiple input files may contain the same sensor/profile. Identical duplicates are OK.
    key=['sensor_id','day_type','group','period']
    duplicates=df.duplicated(key, keep=False)
    if duplicates.any():
        same=df.loc[duplicates].groupby(key,dropna=False)[['mean','std','n']].nunique(dropna=False)
        if (same>1).any().any():
            raise ValueError('Conflicting duplicate profiles across input CSVs; supply one profile per sensor/group')
        df=df.drop_duplicates(key)
    return df

def detect_two_peaks(profile, smooth, min_n, separation_minutes, prominence_fraction):
    """Discover up to two major daily peaks without preset meal windows.

    Candidates are local maxima in the smoothed full-day mean. Rank by prominence,
    enforce minimum separation, then label two peaks as lunch/dinner or one as peak_1.
    Peak intervals use half-prominence widths, truncated to avoid overlap.
    """
    a=profile.set_index('period').reindex(range(288)).sort_index()
    mu=a['mean'].to_numpy(dtype=float)
    sd=a['std'].to_numpy(dtype=float)
    n=a['n'].to_numpy(dtype=float)
    valid=np.isfinite(mu) & (n>=min_n)
    smoothed=pd.Series(np.where(valid,mu,np.nan)).rolling(
        smooth,center=True,min_periods=max(1,(smooth+1)//2)).mean().to_numpy(copy=True)
    smoothed[~valid]=np.nan
    finite=np.flatnonzero(np.isfinite(smoothed))
    if len(finite)<10:
        return [{'meal':'','status':'insufficient_data'}],[],a,smoothed
    # Work in contiguous valid runs so missing data cannot become an artificial valley.
    candidates=[]
    for run in np.split(finite,np.where(np.diff(finite)>1)[0]+1):
        if len(run)<max(5,smooth):
            continue
        vals=smoothed[run]
        pks,props=find_peaks(vals, prominence=0, plateau_size=1)
        if not len(pks): continue
        prom=props['prominences']
        for loc,pr in zip(pks,prom):
            candidates.append((int(run[loc]),float(pr)))
    if not candidates:
        return [{'meal':'','status':'no_distinct_peak'}],[],a,smoothed
    amplitude=float(np.nanmax(smoothed)-np.nanmin(smoothed))
    minimum_prominence=prominence_fraction*amplitude
    candidates=[(k,pr) for k,pr in candidates if pr>=minimum_prominence and pr>0]
    candidates.sort(key=lambda v:v[1],reverse=True)
    chosen=[]
    min_gap=max(1,int(np.ceil(separation_minutes/5)))
    for k,pr in candidates:
        if all(abs(k-prev[0])>=min_gap for prev in chosen):
            chosen.append((k,pr))
            if len(chosen)==2: break
    chosen.sort(key=lambda v:v[0])
    if not chosen:
        return [{'meal':'','status':'no_distinct_peak'}],[],a,smoothed
    boundary=int((chosen[0][0]+chosen[1][0])//2) if len(chosen)==2 else None
    intervals=[]
    rows=[]
    for idx,(peak,prom) in enumerate(chosen):
        # Width at half prominence, using local valid segment containing the peak.
        left_run=peak;right_run=peak
        while left_run>0 and np.isfinite(smoothed[left_run-1]):left_run-=1
        while right_run<287 and np.isfinite(smoothed[right_run+1]):right_run+=1
        vals=smoothed[left_run:right_run+1]
        local_peak=peak-left_run
        widths,heights,left_ips,right_ips=peak_widths(
            vals,[local_peak],rel_height=0.5,prominence_data=peak_prominences(vals,[local_peak]))
        left=max(left_run,int(np.ceil(left_run+left_ips[0])))
        right=min(right_run,int(np.floor(left_run+right_ips[0])))
        if boundary is not None:
            if idx==0: right=min(right,boundary)
            else: left=max(left,boundary+1)
        left=min(left,peak);right=max(right,peak)
        ix=np.arange(left,right+1)
        m=mu[ix];s=sd[ix];counts=n[ix]
        def extrema(arr,mode):
            ok=np.flatnonzero(np.isfinite(arr))
            if not len(ok):return np.nan,''
            pos=ok[np.argmin(arr[ok]) if mode=='min' else np.argmax(arr[ok])]
            return float(arr[pos]),fmt(ix[pos])
        min_mu,min_mu_t=extrema(m,'min')
        max_mu,max_mu_t=extrema(m,'max')
        min_sd,min_sd_t=extrema(s,'min')
        max_sd,max_sd_t=extrema(s,'max')
        meal=('lunch' if idx==0 else 'dinner') if len(chosen)==2 else 'peak_1'
        range_mean=float(np.nanmean(m))
        range_avg_sd=float(np.nanmean(s)) if np.isfinite(s).any() else np.nan
        # Ratio of mean per-slot SD to mean per-slot count, NOT a pooled SD.
        cv=(range_avg_sd/range_mean if np.isfinite(range_avg_sd)
            and np.isfinite(range_mean) and range_mean>0 else np.nan)
        rows.append({
            'meal':meal,'status':'ok','peak_time':fmt(peak),
            'peak_mean_count':float(mu[peak]),
            'peak_std':float(sd[peak]) if np.isfinite(sd[peak]) else np.nan,
            'peak_prominence':prom,'peak_start':fmt(left),
            'peak_end_exclusive':fmt(right+1),
            'peak_duration_minutes':5*len(ix),
            'range_mean_count':range_mean,
            'range_cv':cv,'range_cv_pct':cv*100 if np.isfinite(cv) else np.nan,
            'range_min_mean_count':min_mu,'range_min_mean_time':min_mu_t,
            'range_max_mean_count':max_mu,'range_max_mean_time':max_mu_t,
            'range_avg_std':range_avg_sd,
            'range_min_std':min_sd,'range_min_std_time':min_sd_t,
            'range_max_std':max_sd,'range_max_std_time':max_sd_t,
            'range_min_contributing_days':int(np.nanmin(counts)),
            'range_avg_contributing_days':float(np.nanmean(counts)),
            'valid_slots_full_day':int(valid.sum()),
            'peak_rank_by_prominence':int(1+sum(x[1]>prom for x in chosen))
        })
        intervals.append((left,right,peak,meal))
    return rows,intervals,a,smoothed


def plot(profile,sensor,group,rows,intervals,outdir):
    p=profile.set_index('period').reindex(range(288))
    x=np.arange(288)
    mean=p['mean'].to_numpy(dtype=float)
    sd=p['std'].to_numpy(dtype=float)
    fig,ax=plt.subplots(figsize=(15,5.5))
    ax.plot(x,mean,color='#1f77b4',lw=1.5,label='Historical mean')
    ax.fill_between(x,np.maximum(0,mean-sd),mean+sd,alpha=.15,color='#1f77b4',label='Mean ± 1 SD')
    colors={'lunch':'#e89b3c','dinner':'#7a63bc','peak_1':'#e89b3c'}
    for left,right,peak,meal in intervals:
        ax.axvspan(left,right+1,color=colors[meal],alpha=.22,label=f'{meal.title()} detected range')
        ax.scatter([peak],[mean[peak]],color=colors[meal],s=42,zorder=5)
        ax.annotate(f'{meal.title()} {fmt(peak)}',xy=(peak,mean[peak]),xytext=(6,10),
                    textcoords='offset points',fontsize=9)
    ax.set_xlim(0,287)
    ax.set_xticks(np.arange(0,288,24))
    ax.set_xticklabels([f'{h:02d}:00' for h in range(0,24,2)])
    ax.set_xlabel('Time of day (JST)')
    ax.set_ylabel('Wi-Fi device count')
    ax.set_title(f'{sensor} — {group}: automatically detected peaks')
    ax.grid(alpha=.2);ax.legend(ncol=3,fontsize=9)
    fig.tight_layout()
    safe=lambda v: ''.join(c if c.isalnum() or c in '-_' else '_' for c in str(v))
    fig.savefig(outdir/f'{safe(sensor)}_{safe(group)}_meal_peaks.png',dpi=170)
    plt.close(fig)

def main():
    args=parse()
    if args.smooth<1 or args.min_n<1 or args.min_separation_minutes<5:
        raise ValueError('Invalid smooth, min-n, or min-separation-minutes')
    if not (0<=args.min_prominence<1):
        raise ValueError('--min-prominence must be in [0,1)')
    df=read_profiles(args.input,args.sensors)
    outdir=Path(args.output_dir)
    outdir.mkdir(parents=True,exist_ok=True)
    output=[]
    for (sensor,day_type,group),p in df.groupby(['sensor_id','day_type','group'],sort=True):
        rows,intervals,_,_=detect_two_peaks(
            p,args.smooth,args.min_n,args.min_separation_minutes,args.min_prominence)
        for row in rows:
            row.update({'sensor_id':sensor,'day_type':day_type,'group':group})
            output.append(row)
        plot(p,sensor,group,rows,intervals,outdir)
    summary=pd.DataFrame(output)
    front=['sensor_id','day_type','group','meal','status','peak_start','peak_time','peak_end_exclusive',
           'peak_duration_minutes','peak_mean_count','peak_std','range_mean_count','range_avg_std',
           'range_cv','range_cv_pct',
           'range_min_std','range_min_std_time','range_max_std','range_max_std_time']
    summary=summary[[c for c in front if c in summary]+[c for c in summary if c not in front]]
    summary.to_csv(outdir/'cafeteria_peak_summary.csv',index=False)
    print(summary[[c for c in ['sensor_id','group','meal','status','peak_start','peak_time',
                              'peak_end_exclusive','range_avg_std','range_cv','range_cv_pct','range_max_std',
                              'range_max_std_time'] if c in summary]].to_string(index=False))
    print(f'\\nSaved {len(summary)} analyses and plots in {outdir.resolve()}')


if __name__=='__main__':
    main()
