import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { SENSORS, CAMPUS } from "./config.js";
import { api, tl } from "./lib.js";
import { sensorName } from "./i18n.js";
const LOW="#1b9e77", MID="#e8890c", HIGH="#c2402f";
const shade=f=>f<.4?LOW:f<.7?MID:HIGH;
const esc=s=>String(s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"})[c]);
const clock=s=>s?tl(...s.split(":").map(Number)):"–";
function iconFor(count,frac,selected){
 const h=count==null||count===0?0:Math.max(4,Math.round(frac*56));
 return L.divIcon({className:"",iconSize:[36,100],iconAnchor:[18,93],html:`<div class="mk ${selected?"sel":""}"><div class="mk-num">${count??"–"}</div><div class="mk-bar"><i style="height:${h}px;background:${count==null?"#9aa5b1":shade(frac)}"></i></div><div class="mk-dot"></div></div>`});
}
export default function LiveMap({selectedId,onSelect}){
 const {t,i18n}=useTranslation();
 const el=useRef(null),map=useRef(null),markers=useRef({}),layers=useRef(null),pick=useRef(onSelect);
 pick.current=onSelect;
 const [live,setLive]=useState(null),[error,setError]=useState(null),[tick,setTick]=useState(0);
 useEffect(()=>{
  const m=L.map(el.current);
  const street=L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",{maxZoom:19,attribution:"&copy; OpenStreetMap contributors"});
  const sat=L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",{maxZoom:19,attribution:"Imagery &copy; Esri"});
  street.addTo(m); layers.current={street,sat}; map.current=m;
  const pts=SENSORS.filter(s=>s.loc).map(s=>s.loc);
  if(pts.length)m.fitBounds(pts,{paddingTopLeft:[40,100],paddingBottomRight:[40,30],maxZoom:18});else m.setView([CAMPUS.lat,CAMPUS.lon],16);
  const ro=new ResizeObserver(()=>m.invalidateSize());ro.observe(el.current);
  return ()=>{ro.disconnect();m.remove();map.current=null;markers.current={};layers.current=null;};
 },[]);
 useEffect(()=>{
  if(!map.current||!layers.current)return;
  const control=L.control.layers({[t("Street map")]:layers.current.street,[t("Satellite")]:layers.current.sat}).addTo(map.current);
  return ()=>control.remove();
 },[t,i18n.resolvedLanguage]);
 useEffect(()=>{
  let dead=false;const load=bust=>{if(document.hidden)return;api(bust?`/api/all_sensors_5min_live?_=${Date.now()}`:"/api/all_sensors_5min_live").then(d=>{if(!dead){setLive(d);setError(null);}},e=>{if(!dead)setError(e);});};
  load(tick>0);const timer=setInterval(()=>load(false),60000);return ()=>{dead=true;clearInterval(timer);};
 },[tick]);
 useEffect(()=>{
  const m=map.current;if(!m)return;
  const top=Math.max(1,...SENSORS.map(s=>live?.sensors?.[s.id]?.count).filter(c=>c!=null));
  SENSORS.forEach(s=>{if(!s.loc)return;const count=live?(live.sensors?.[s.id]?.count??0):null;const icon=iconFor(count,count==null?0:Math.sqrt(count/top),s.id===selectedId);
   let mk=markers.current[s.id];if(!mk){mk=L.marker(s.loc,{icon}).addTo(m);mk.on("click",()=>pick.current?.(s.id));markers.current[s.id]=mk;}else mk.setIcon(icon);
   mk.setZIndexOffset(s.id===selectedId?1000:0);mk.unbindTooltip();mk.bindTooltip(`<b>${esc(sensorName(s))}</b><br>${esc(count==null?t("no data"):t("deviceCount",{count}))}`,{direction:"right",offset:[14,-45]});
  });
 },[live,selectedId,t,i18n.resolvedLanguage]);
 const sel=live?.sensors?.[selectedId],name=sensorName(SENSORS.find(s=>s.id===selectedId));const [a,b]=live?.window?.split("-")??[];
 return <div className="card"><div className="bar"><h2>{t("Campus right now")}</h2><div className="refresh">{live&&<span className="muted">{clock(a)}–{clock(b)} ({t("minutesAgo",{count:Math.round(live.minutes_ago)})})</span>}<button className="btn" onClick={()=>setTick(v=>v+1)}>{t("Refresh")}</button></div></div>
 {error&&<p className="err">{t("Could not load live levels:")} {error.message}</p>}<div ref={el} className="livemap"/><div className="legend">{[[LOW,"Quieter"],[MID,"Busier"],[HIGH,"Busiest"]].map(([c,k])=><span key={k}><i className="dot" style={{background:c,marginRight:6}}/>{t(k)}</span>)}<span>{t("mapDescription")}</span></div>{name&&<p className="muted" style={{margin:"8px 0 0"}}><b>{name}:</b>{" "}{live?t("deviceCount",{count:sel?.count??0}):t("Waiting for live data")}</p>}</div>;
}
