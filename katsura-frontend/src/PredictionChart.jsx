import { useTranslation } from "react-i18next";
import { sensorName, weekdayName, weatherName, localizedDate } from "./i18n.js";
import { useEffect, useRef, useState } from 'react';
import { api } from './lib.js';
import { API_BASE, SENSORS } from './config.js';


const clock = p => `${String(Math.floor(p / 12)).padStart(2,'0')}:${String(p % 12 * 5).padStart(2,'0')}`;
const today = () => new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Tokyo',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
const jst = t => new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(t));
const periodOf = t => { const s=jst(t).slice(-5); return Number(s.slice(0,2))*12+Number(s.slice(3))/5; };
const num = v => v == null || v === '' || !Number.isFinite(Number(v)) ? null : Number(v);
const fmt = (v,d=2) => v == null ? '—' : v.toFixed(d);
const colors = {observed:'var(--chart-bar)',future:'var(--chart-historical)',prediction:'#14b8a6',origin:'var(--chart-origin)'};

const STORAGE_KEY = 'katsura-prediction-last-v1';
function loadPrediction() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');
    if (!saved || !['AMPM18-KJ011','AMPM18-KJ016'].includes(saved.sensorId) ||
        !['LSTM-1','LSTM-2','LSTM-3'].includes(saved.variant) || !['live','replay'].includes(saved.mode) ||
        !Array.isArray(saved.actual) || saved.actual.length !== 288 ||
        !Array.isArray(saved.forecasts) || saved.forecasts.length !== 4 ||
        !Number.isInteger(saved.origin) || saved.origin < 11 || saved.origin > 283 ||
        !/^\d{4}-\d{2}-\d{2}$/.test(saved.day)) return null;
    return saved;
  } catch { return null; }
}

export default function PredictionChart({date, refreshKey=0, range=[]} = {}) {
  const { t } = useTranslation();
  const [saved] = useState(loadPrediction);
  const [sensorId,setSensorId]=useState(saved?.sensorId || 'AMPM18-KJ016');
  const [variant,setVariant]=useState(saved?.variant || 'LSTM-1');
  const [mode,setMode]=useState(saved?.mode || 'live');
  const [testDate,setTestDate]=useState(saved?.day || date || today());
  const [period,setPeriod]=useState(saved?.origin ?? 144);
  const [request,setRequest]=useState(null);
  const [result,setResult]=useState(saved);
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState('');
  const [hover,setHover]=useState(null);
  const [selected,setSelected]=useState(null);
  const [width,setWidth]=useState(640);
  const box=useRef(null);
  const supported=['AMPM18-KJ011','AMPM18-KJ016'].includes(sensorId);
  // Historical settings belong to this widget, not the main dashboard.
  const changeConfig = (setter, value) => {
    setter(value); setRequest(null); setResult(null); setError(''); setHover(null); setSelected(null);
  };
  useEffect(()=>{if(!box.current || typeof ResizeObserver==='undefined')return;const ro=new ResizeObserver(([e])=>setWidth(Math.max(240,Math.floor(e.contentRect.width))));ro.observe(box.current);return ()=>ro.disconnect();},[!!result]);
  useEffect(()=>{
    if(!supported || (mode==='replay' && !request)) {setLoading(false);return;}
    if(mode==='replay' && (request.sensor_id!==sensorId || request.variant!==variant || request.date!==testDate || request.period!==period)) {setLoading(false);return;}
    const controller=new AbortController(); let cancelled=false;
    const body=mode==='live'?{sensor_id:sensorId,variant,include_actuals:false}:request;
    setLoading(true);setError('');setHover(null);setSelected(null);
    (async()=>{
      const response=await fetch(`${(API_BASE || '').replace(/\/$/,'')}/api/predict_20min_auto`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:controller.signal});
      const prediction=await response.json();
      if(!response.ok || prediction.error)throw new Error(prediction.detail || prediction.error || `HTTP ${response.status}`);
      const day=jst(prediction.origin_timestamp).slice(0,10);
      const origin=periodOf(prediction.origin_timestamp);
      const params=new URLSearchParams({sensor:sensorId,date:day,detail:'full'});
      const history=await api(`/api/history_day_cache?${params}`);
      const actual=Array(288).fill(null);
      for(const h of history.hours || [])for(let i=0;i<12;i++)if(Number.isInteger(h.hour)&&h.hour>=0&&h.hour<24)actual[h.hour*12+i]=num(h.slot_counts?.[i]);
      const forecasts=(prediction.predictions || []).map(p=>({...p,period:periodOf(p.timestamp),predicted:num(p.predicted_count),actual:mode==='replay'?num(p.actual_count):null}));
      if(!Number.isInteger(origin)||forecasts.length!==4||forecasts.some((p,i)=>p.period!==origin+i+1||p.predicted===null||jst(p.timestamp).slice(0,10)!==day))throw new Error('Unexpected forecast timestamp or count.');
      if(!cancelled) {
        const next = {day,origin,actual,forecasts,mode,sensorId,variant,savedAt:Date.now()};
        setResult(next);
        try { localStorage.setItem(STORAGE_KEY, JSON.stringify(next)); }
        catch (e) { console.warn('Could not save prediction:', e); }
      }
    })().catch(e=>{if(!cancelled)setError(e.message || 'Prediction failed');}).finally(()=>{if(!cancelled)setLoading(false);});
    return ()=>{cancelled=true;controller.abort();};
  },[sensorId,variant,mode,request,refreshKey,supported,testDate,period]);
  const run=()=>setRequest({sensor_id:sensorId,variant,date:testDate,period:Number(period),include_actuals:true});
  const refresh=()=>setRequest({refresh:Date.now()});
  const valid=Number.isInteger(Number(period))&&period>=11&&period<=283&&testDate&&testDate<=today();
  const r=result;
  const H=300,m={l:42,r:12,t:24,b:28};
  const hours=range.filter(h=>Number.isInteger(h)&&h>=0&&h<24);
  const lo=r?Math.min(hours.length?Math.min(...hours)*12:0,r.origin):0;
  const hi=r?Math.max(hours.length?(Math.max(...hours)+1)*12:288,r.origin+5):288;
  const X=p=>m.l+(p-lo)/(hi-lo)*(width-m.l-m.r);
  const shown=r?.actual.map((v,p)=>p>=lo&&p<hi&&(r.mode==='replay'||p<=r.origin)?v:null)||[];
  const max=Math.max(1,...shown.map(v=>v??0),...(r?.forecasts.map(p=>p.predicted)||[]))*1.08;
  const Y=v=>H-m.b-v/max*(H-m.b-m.t);
  const bw=(X(lo+1)-X(lo));
  const active=hover??selected;
  const pick=e=>{const rect=e.currentTarget.getBoundingClientRect();return Math.max(lo,Math.min(hi-1,Math.floor(lo+((e.clientX-rect.left)*width/rect.width-m.l)/(width-m.l-m.r)*(hi-lo))));};
  const forecast=r?.forecasts.find(p=>p.period===active);
  return <div className="prediction-widget">
    <div className="prediction-config">
      <label>{t("Sensor")}<select value={sensorId} onChange={e=>changeConfig(setSensorId,e.target.value)}>
        {['AMPM18-KJ011','AMPM18-KJ016'].map(id=><option key={id} value={id}>{sensorName(SENSORS.find(s=>s.id===id)) || id} ({id.slice(-5)})</option>)}
      </select></label>
      <label>
        {t("Prediction model")}
        <select
            value={variant}
            onChange={e => changeConfig(setVariant, e.target.value)}
        >
            <option value="LSTM-1">
            {t("LSTM-1 — Recent observations")}
            </option>
            <option value="LSTM-2">
            {t("LSTM-2 — Historical patterns")}
            </option>
            <option value="LSTM-3">
            {t("LSTM-3 — Weather and academic context")}
            </option>
        </select>
        </label>
      <label>{t("Mode")}<select value={mode} onChange={e=>changeConfig(setMode,e.target.value)}><option value="live">{t("Live prediction")}</option><option value="replay">{t("Historical testing")}</option></select></label>
      {mode==='replay'&&<>
        <label>{t("Date (JST)")}<input type="date" value={testDate} max={today()} onChange={e=>changeConfig(setTestDate,e.target.value)}/></label>
        <label>{t("Last observed period")}<select value={period} onChange={e=>changeConfig(setPeriod,Number(e.target.value))}>{Array.from({length:273},(_,i)=>i+11).map(p=><option key={p} value={p}>{clock(p)}–{clock(p+1)} (#{p})</option>)}</select></label>
        <label>{t("Prediction window")}<output>{clock(period+1)}–{clock(period+5)} JST</output></label>
      </>}
      <button type="button" className="btn prediction-run" disabled={!supported||loading||(mode==='replay'&&!valid)} onClick={mode==='replay'?run:refresh}>{loading?t("Loading…"):mode==='replay'?t("Run prediction"):t("Refresh prediction")}</button>
    </div>
    {!supported?<p className="muted">{t("Predictions are currently available for KJ011 and KJ016 only.")}</p>:<>
      {loading&&<p className="muted">{t("Loading observations and prediction…")}</p>}{error&&<p className="err">{error}</p>}
      {r&&<>
        {r.savedAt && <p className="muted">{t("Last successful prediction:")} {jst(r.savedAt)} JST{loading ? t(" · Updating…") : ''}</p>}
        <p className="muted">{r.day} · {t("Last observed period")} {clock(r.origin)}–{clock(r.origin+1)} JST · {t("Forecast")} {clock(r.origin+1)}–{clock(r.origin+5)} JST</p>
        <div className="chartbox" ref={box}><svg width="100%" height={H} viewBox={`0 0 ${width} ${H}`} role="img" aria-label={t("Observed and predicted five-minute device counts")} onPointerMove={e=>setHover(pick(e))} onPointerLeave={()=>setHover(null)} onPointerDown={e=>setSelected(pick(e))}>
          {[0,.25,.5,.75,1].map(t=><g key={t}><line x1={m.l} x2={width-m.r} y1={Y(max*t)} y2={Y(max*t)} stroke="var(--line)"/><text className="axis" x={m.l-5} y={Y(max*t)+4} textAnchor="end">{Math.round(max*t)}</text></g>)}
          <rect x={X(r.origin+1)} y={m.t} width={bw*4} height={Y(0)-m.t} fill={colors.prediction} opacity=".12"/>
          {shown.map((v,p)=>v==null?null:<rect key={p} x={X(p)+bw*.1} y={Y(v)} width={bw*.8} height={Y(0)-Y(v)} fill={p<=r.origin?colors.observed:colors.future} opacity={p<=r.origin?1:.3}/>)}
          {r.forecasts.map(p=><g key={p.period}><rect x={X(p.period)+bw*.25} y={Y(p.predicted)} width={bw*.5} height={Y(0)-Y(p.predicted)} fill={colors.prediction}/>{p.actual!=null&&<line x1={X(p.period)} x2={X(p.period+1)} y1={Y(p.actual)} y2={Y(p.actual)} stroke="#f59e0b" strokeWidth="2"/>}</g>)}
          <line x1={X(r.origin+1)} x2={X(r.origin+1)} y1={m.t} y2={Y(0)} stroke={colors.origin} strokeDasharray="4 3" strokeWidth="1.5"/>
          <text x={Math.max(m.l+30,Math.min(width-m.r-30,X(r.origin+1)))} y={14} fill={colors.origin} fontSize="11" textAnchor="middle">{t("ORIGIN")}</text>
          {active!=null&&<rect x={X(active)} y={m.t} width={bw} height={Y(0)-m.t} fill="#38bdf8" fillOpacity=".12" stroke="#0284c7"/>}
          {Array.from({length:25},(_,i)=>i*12).filter(p=>p>=lo&&p<=hi&&(p/12)% (width<480?4:2)===0).map(p=><text key={p} className="axis" x={X(p)} y={H-8} textAnchor={p===lo?'start':p===hi?'end':'middle'}>{clock(p)}</text>)}
        </svg></div>
        <div className="legend">{[[colors.observed,t("Observed")],[colors.prediction,t("Predicted")],...(r.mode==='replay'?[[colors.future,t("Subsequent actuals")],['#f59e0b',t("Actual at forecast period")]]:[])].map(([c,label])=><span key={label}><i className="sw barbox" style={{background:c}}/>{label}</span>)}</div>
        {active!=null&&<div className="hour-info">{clock(active)}–{clock(active+1)} · {t("Actual")}: {fmt(forecast?.actual??shown[active],0)}{forecast&&` · ${t("Predicted")}: ${fmt(forecast.predicted)} · ${t("Abs. error")}: ${fmt(forecast.actual==null?null:Math.abs(forecast.predicted-forecast.actual))}`}</div>}
        <section className="prediction-metrics">
          <h2 className="sec">{t("20-minute forecast")}</h2>
          <div className="prediction-metric-scroll">
            <table>
              <thead><tr>{[t("Period (JST)"), t("Predicted"), ...(r.mode==='replay' ? [t("Actual"), t("Difference"), t("Abs. error"), t("Error %")] : [])].map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
              <tbody>{r.forecasts.map(p => {
                const e = p.actual == null ? null : p.predicted - p.actual;
                const pct = e == null || p.actual === 0 ? null : 100 * Math.abs(e) / Math.abs(p.actual);
                return <tr key={p.period}>
                  <td>{clock(p.period)}–{clock(p.period+1)}</td>
                  <td>{fmt(p.predicted)}</td>
                  {r.mode==='replay' && <>
                    <td>{fmt(p.actual,0)}</td>
                    <td>{e > 0 ? '+' : ''}{fmt(e)}</td>
                    <td>{fmt(e == null ? null : Math.abs(e))}</td>
                    <td>{pct == null ? '—' : `${fmt(pct,1)}%`}</td>
                  </>}
                </tr>;
              })}</tbody>
            </table>
          </div>
        </section>
      </>}
    </>}
  </div>;
}
