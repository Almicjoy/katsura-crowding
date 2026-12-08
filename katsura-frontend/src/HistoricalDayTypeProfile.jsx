import WidgetSettings from "./WidgetSettings.jsx";
import { useTranslation } from "react-i18next";
import { sensorName, weekdayName, weatherName, localizedDate } from "./i18n.js";
import { useEffect, useRef, useState } from "react";
import { SENSORS } from "./config.js";
import "./WidgetConfig.css";
import { api } from "./lib.js";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const TYPES = [
  ["class_weekday", "Class weekday"],
  ["non_class_weekday", "Non-class weekday"],
  ["weekend", "Weekend"],
  ["holiday", "Holiday"],
];
const fmtTime = (i) => `${String(Math.floor(i / 12)).padStart(2, "0")}:${String((i % 12) * 5).padStart(2, "0")}`;

export default function HistoricalDayTypeProfile() {
  const { t } = useTranslation();
  const [sensorId, setSensorId] = useState("AMPM18-KJ016");
  const [dayType, setDayType] = useState("class_weekday");
  const [weekday, setWeekday] = useState(0);
  const [profile, setProfile] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [hover, setHover] = useState(null);
  const [selected, setSelected] = useState(null);
  const [width, setWidth] = useState(800);
  const wrapper = useRef(null);

  const allowed = dayType === "holiday" ? [] : dayType === "weekend" ? [5, 6] : [0, 1, 2, 3, 4];
  const selectedWeekday = dayType === "holiday" ? null : allowed.includes(weekday) ? weekday : allowed[0];
  const changeType = (next) => {
    setDayType(next);
    setWeekday(next === "weekend" ? 5 : 0);
    setHover(null);
  };

  useEffect(() => {
    if (!wrapper.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(320, entry.contentRect.width)));
    observer.observe(wrapper.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    let cancelled = false;
    setHover(null);
    setSelected(null);
    setLoading(true);
    setError("");
    setProfile(null);
    const params = new URLSearchParams({ sensor: sensorId, day_type: dayType, lookback_days: "365" });
    if (selectedWeekday != null) params.set("weekday", String(selectedWeekday));
    api(`/api/historical_daytype_profile?${params.toString()}`)
      .then((body) => {
        if (!Array.isArray(body?.slot_counts) || body.slot_counts.length !== 288) throw new Error("Expected 288 five-minute periods");
        return body;
      })
      .then((body) => { if (!cancelled) setProfile(body); })
      .catch((err) => { if (!cancelled) setError(err.message); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [sensorId, dayType, selectedWeekday]);

  const values = profile?.slot_counts || [];
  const peak = profile?.peak_slot;
  const max = Math.max(1, ...values.filter((v) => typeof v === "number"));
  const W = Math.max(320, width);
  const H = 250, left = 44, right = 12, top = 20, bottom = 30;
  const plotW = W - left - right, plotH = H - top - bottom;
  const x = (i) => left + (i / 288) * plotW;
  const y = (v) => top + plotH * (1 - v / (max * 1.13));
  const barWidth = plotW / 288 * 0.8;
  const baseline = y(0);
  const active = hover ?? selected;
  const pick = (e) => {
    const bounds = e.currentTarget.getBoundingClientRect();
    return Math.max(0, Math.min(287, Math.floor((e.clientX - bounds.left) / Math.max(1, bounds.width) * 288)));
  };

  return (
    <section className="card" ref={wrapper}>
      <WidgetSettings>      <div className="widget-config-fields">
        <label className="historical-sensor-field">{t("Sensor")}
          <select value={sensorId} onChange={e => setSensorId(e.target.value)}>
            {SENSORS.map(s => <option key={s.id} value={s.id}>{sensorName(s)}</option>)}
          </select>
        </label>
        <label>{t("Day type")}
          <select value={dayType} onChange={(e) => changeType(e.target.value)}>
            {TYPES.map(([value, label]) => <option key={value} value={value}>{t(label)}</option>)}
          </select>
        </label>
        {dayType !== "holiday" && <label>{t("Day of week")}
          <select value={selectedWeekday} onChange={(e) => { setWeekday(Number(e.target.value)); setHover(null); }}>
            {allowed.map((i) => <option key={i} value={i}>{weekdayName(DAYS[i])}</option>)}
          </select>
        </label>}
        {dayType === "holiday" && <span className="muted">{t("All holidays combined (no weekday filter)")}</span>}
      </div>
</WidgetSettings>
      <p className="muted widget-config-summary">{sensorName(SENSORS.find(s => s.id === sensorId))} · {t(TYPES.find(([v]) => v === dayType)?.[1])}{selectedWeekday != null && ` · ${weekdayName(DAYS[selectedWeekday])}`}</p>
      {error && <p className="err">{error}</p>}
      {loading && <p className="muted">{t("Loading historical observations…")}</p>}
      {profile && <>
        <p className="muted" style={{ marginBottom: 8 }}>
          {t("historicalDays", {count: profile.sample_days})} · {t("288 five-minute periods")} · 00:00–24:00
          {profile.pending_days > 0 ? ` · ${t("pendingDays", {count: profile.pending_days})}` : ""}
        </p>
        {profile.sample_days === 0 ? <p className="muted">{t("No historical observations are available yet.")}</p> : <>
          <svg viewBox={`0 0 ${W} ${H}`} style={{ display: "block", width: "100%", height: H, overflow: "visible" }} role="img" aria-label={t("Mean historical Wi-Fi device counts over 288 five-minute intervals")}>
            {[0, 0.25, 0.5, 0.75, 1].map((f) => {
              const v = max * 1.13 * f;
              return <g key={f}><line x1={left} x2={W-right} y1={y(v)} y2={y(v)} stroke="currentColor" strokeOpacity=".13" />
                <text x={left-7} y={y(v)+4} textAnchor="end" fill="currentColor" opacity=".65" fontSize="11">{Math.round(v)}</text></g>;
            })}
            {Array.from({ length: 7 }, (_, k) => k*4).map((h) => <g key={h}>
              <line x1={x(h*12)} x2={x(h*12)} y1={top} y2={top+plotH} stroke="currentColor" strokeOpacity=".08" />
              <text x={x(h*12)} y={H-7} textAnchor="middle" fill="currentColor" opacity=".7" fontSize="11">{String(h).padStart(2,"0")}:00</text>
            </g>)}
            {values.map((v, i) =>
              typeof v === "number" && Number.isFinite(v) ? (
                <rect
                  key={i}
                  x={x(i) + (plotW / 288 - barWidth) / 2}
                  y={y(Math.max(0, v))}
                  width={barWidth}
                  height={Math.max(0, baseline - y(Math.max(0, v)))}
                  fill={i === peak ? "#fbbf24" : "var(--chart-bar)"}
                />
              ) : null
            )}
            {peak != null && values[peak] != null && (
              <text x={x(peak + 0.5)} y={Math.max(12, y(values[peak]) - 7)}
                textAnchor="middle" fill="var(--chart-peak-label)" fontSize="11" fontWeight="bold">{t("PEAK")}</text>
            )}
            {active != null && <rect x={x(active)} y={top} width={plotW / 288} height={plotH}
              fill="#38bdf8" fillOpacity=".12" stroke="#0284c7" strokeWidth="1" pointerEvents="none" />}
            <rect x={left} y={top} width={plotW} height={plotH} fill="transparent"
              onPointerMove={(e) => setHover(pick(e))}
              onPointerLeave={() => setHover(null)}
              onPointerCancel={() => setHover(null)}
              onPointerDown={(e) => { setSelected(pick(e)); setHover(null); }} />
          </svg>
          <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", gap: 10, marginTop: 8 }}>
            <span><span style={{ color: "var(--chart-bar)" }}>▮</span> {t("Historical mean count (bars)")}</span>
            <span><span style={{ color: "#fbbf24" }}>●</span> {t("Peak:")} {peak != null ? `${fmtTime(peak)}–${fmtTime(peak + 1)} · ${t("deviceCount", {count: Number(profile.peak_count).toFixed(1)})}` : t("No peak available")}</span>
          </div>
          <div className="hour-info" style={{ marginTop: 8, minHeight: "2.8em", fontVariantNumeric: "tabular-nums" }}>
            <strong>{t("Selected interval:")}</strong>{" "}
            {active != null ? `${fmtTime(active)}–${fmtTime(active + 1)}` : "—"}
            <div>{active != null && values[active] != null
              ? t("deviceCount", {count: values[active].toFixed(1)})
              : "—"}</div>
          </div>
        </>}
        <p className="muted" style={{ marginTop: 8 }}>{t("Only days before today (Japan time) are included; the current day is excluded.")}</p>
      </>}
    </section>
  );
}
