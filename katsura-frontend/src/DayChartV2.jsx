import { useTranslation } from "react-i18next";
import { sensorName, weekdayName, weatherName, localizedDate } from "./i18n.js";
import { useEffect, useRef, useState } from "react";
import { api, dl, hl, tl, fmt, aggregateSlots, aggregateHour } from "./lib.js";

/**
 * 5- or 15-minute histogram for the selected day and its day-type historical profile,
 * plus the weather, rain and comparison details for the hovered / selected hour underneath.
 *
 * Props: sensorId, date, data (the day's response), refreshKey,
 *        range (list of hours to show), aggregation (5 or 15), children (rendered under the legend)
 * Give it key={`${sensorId}-${date}`} so the selected hour resets when the day or sensor changes.
 */
export default function DayChartV2({
  sensorId,
  date,
  data,
  refreshKey = 0,
  comparisonData = null,
  comparisonDate = "",
  range = [],
  aggregation = 5,
  children,
}) {
  const { t } = useTranslation();
  const box = useRef(null);
  const [w, setW] = useState(1);
  const [sel, setSel] = useState(null);
  const [hov, setHov] = useState(null);
  const [selectedSlot, setSelectedSlot] = useState(null);
  const [dayTypeProfile, setDayTypeProfile] = useState(null);
  const [profileLoading, setProfileLoading] = useState(true);
  const [profileError, setProfileError] = useState("");

  useEffect(() => {
    let cancelled = false;
    setDayTypeProfile(null);
    setProfileLoading(true);
    setProfileError("");

    const params = new URLSearchParams({ sensor: sensorId, date });
    // Refreshes use the same centralized API helper as the historical profile chart.
    if (refreshKey > 0) params.set("_", String(Date.now()));

    api(`/api/day_type_profile?${params.toString()}`)
      .then((body) => {
        if (!Array.isArray(body?.slot_counts) || body.slot_counts.length !== 288) {
          throw new Error("Historical profile response must contain 288 slot_counts");
        }
        if (!cancelled) setDayTypeProfile(body);
      })
      .catch((err) => { if (!cancelled) setProfileError(err.message || "Unable to load historical profile"); })
      .finally(() => { if (!cancelled) setProfileLoading(false); });

    return () => { cancelled = true; };
  }, [sensorId, date, refreshKey]);


  // Always work with a valid, non-empty list of hours.
  const hours = Array.isArray(range)
    ? [...new Set(range.filter(
        (h) => Number.isInteger(h) && h >= 0 && h < 24
      ))].sort((a, b) => a - b)
    : [];

  // Only allow the supported aggregation intervals.
  const interval = aggregation === 15 ? 15 : 5;

    useEffect(() => {
    if (!box.current || typeof ResizeObserver === "undefined") return;

    const ro = new ResizeObserver(([entry]) => {
        const width = Math.floor(entry.contentRect.width);
        setW((previous) => width > 0 && width !== previous ? width : previous);
    });

    ro.observe(box.current);

    return () => ro.disconnect();
    }, []);


  if (hours.length === 0) {
    return (
      <div>
        {children}
        <p className="muted">{t("No hours selected. Please select a valid time range.")}</p>
      </div>
    );
  }

  const n = hours.length;
  const t0 = hours[0];
  const t1 = hours[n - 1] + 1;
  const slotH = interval / 60;

  const hourData = (h) => data?.hours?.[h];

  // Day-type baseline: one sensor-specific historical mean per five-minute period.
  // Accepted formats: [288 means], {slot_counts: [288 means]},
  // or {hours: {0: {slot_counts: [12 means]}, ...}}.
  // Do not derive this baseline from the currently selected day's observations.
  const profileArray = Array.isArray(dayTypeProfile)
    ? dayTypeProfile
    : dayTypeProfile?.slot_counts;
  const profileHours = dayTypeProfile?.hours;
  const reference5 = (h, fiveMinIndex) => {
    const raw = Array.isArray(profileArray)
      ? profileArray[h * 12 + fiveMinIndex]
      : profileHours?.[h]?.slot_counts?.[fiveMinIndex];
    if (raw === null || raw === undefined || raw === "") return null;
    const value = Number(raw);
    return Number.isFinite(value) ? value : null;
  };
  const referenceAt = (h, j) => {
    const values = Array.from({ length: interval / 5 }, (_, k) =>
      reference5(h, j * (interval / 5) + k)
    ).filter((v) => v != null);
    return values.length === interval / 5
      ? values.reduce((a, b) => a + b, 0) / values.length
      : null;
  };
  const mainAvg = hours.map((h) => aggregateHour(hourData(h), interval));
  const rain = hours.map((h) => hourData(h)?.weather?.precipitation_mm ?? null);
  const bars = hours.flatMap((h) =>
    aggregateSlots(hourData(h)?.slot_counts ?? [], interval).map((v, j) => ({ h, j, v }))
  );
  const historical = hours.flatMap((h) =>
    Array.from({ length: 60 / interval }, (_, j) => ({ h, j, v: referenceAt(h, j) }))
  );
  const slotValue = (day, h, j) =>
    aggregateSlots(day?.hours?.[h]?.slot_counts ?? [], interval)[j] ?? null;
  const neutral = "var(--chart-bar)";
  const peakColor = "#6ee7b7";
  const historicalColor = "var(--daychart-history, #d97706)";
  const historicalOpacity = 0.38;
  const historicalMarker = "var(--daychart-history-marker, #b45309)";

  // Geometry: one time axis, so a bar sits exactly under the hour it belongs to
  const H = 300,
    m = { l: 42, r: 12, t: 24, b: 28 };
  const iw = Math.max(1, w - m.l - m.r),
    ih = H - m.t - m.b;
  const peak = Math.max(
    1,
    ...bars.map((b) => b.v ?? 0),
    ...mainAvg.map((v) => v ?? 0),
    ...historical.map((b) => b.v ?? 0),
    ...(comparisonData ? hours.flatMap((h) => aggregateSlots(comparisonData?.hours?.[h]?.slot_counts ?? [], interval).filter((v) => v != null)) : []),
  );
  // Keep the tallest observed bar close to the top, with 8% headroom.
  // Avoid niceMax(), which can round the axis far above the observed peak.
  const max = peak * 1.08;
  const X = (t) => m.l + ((t - t0) / (t1 - t0)) * iw;
  const Y = (v) => m.t + ih - (v / max) * ih;
  const xi = (i) => X(hours[i] + 0.5); // center of each hour for rain bars
  const barW = (iw * slotH) / (t1 - t0);
  const rainMax = Math.max(0, ...rain.filter((v) => v != null));
  const rmax = Math.max(2, rainMax);
  const step = Math.ceil(n / (w < 480 ? 5 : 10));

  // Selected hour defaults to the latest hour that has data
  const last = [...hours].reverse().find((h) => aggregateHour(hourData(h), interval) != null);
  const hour = hours.includes(sel) ? sel : (last ?? t0);

  // Highest observed block across the selected day's displayed time range.
  // Ignore missing blocks; retain the earliest block when values are tied.
  const observedBars = bars.filter((b) => b.v != null && Number.isFinite(b.v));
  const highestBlock = observedBars.length
    ? observedBars.reduce((best, b) => b.v > best.v ? b : best)
    : null;

  // The latest available slot is based on actual counts, not the wall clock.
  const latest = [...bars].reverse().find((b) => b.v != null && Number.isFinite(b.v)) ?? null;
  const peakIsLatest = Boolean(highestBlock && latest && highestBlock.h === latest.h && highestBlock.j === latest.j);
  const slotFromPointer = (e) => {
    if (!box.current) return null;
    const r = box.current.getBoundingClientRect();
    const px = (e.clientX - r.left) * (w / Math.max(1, r.width));
    const t = Math.min(t1 - 1e-6, Math.max(t0, t0 + ((px - m.l) / iw) * (t1 - t0)));
    const h = Math.floor(t);
    return { h, slot: Math.min(Math.floor(((t - h) * 60) / interval), 60 / interval - 1) };
  };
  const pick = (e) => setHov(slotFromPointer(e));
  const selectBar = (e) => {
    const next = slotFromPointer(e);
    if (!next) return;
    setSelectedSlot(next);
    setSel(next.h);
    setHov(null);
  };
  const activeSlot = hov ?? selectedSlot;
  const selectedValue = selectedSlot ? slotValue(data, selectedSlot.h, selectedSlot.slot) : null;


  // Tooltip while hovering
  let tip = null;
  if (activeSlot) {
    const hd = hourData(activeSlot.h);
    const block = slotValue(data, activeSlot.h, activeSlot.slot);
    const reference = referenceAt(activeSlot.h, activeSlot.slot);
    const wt = hd?.weather;
    tip = (
      <>
        <b>
          {hl(activeSlot.h)}–{hl(activeSlot.h + 1)}
        </b>
        <div>
          {tl(activeSlot.h, activeSlot.slot * interval)} {t("block:")} {block == null ? t("no data") : t("deviceCount", {count: fmt(block)})}
        </div>
        <div>
          <i className="dot" style={{ background: neutral, opacity: 1, filter: "none", border: "none" }} />
          {t("Selected day:")} {block == null ? t("no data") : t("deviceCount", {count: fmt(block)})}
        </div>
        {reference != null && (
          <div>{t("Day-type mean:")} {t("deviceCount", {count: fmt(reference, 1)})}{block != null && ` (${block >= reference ? "+" : ""}${fmt(block - reference, 1)})`}</div>
        )}
        {wt && (
          <div className="muted">
            {weatherName(wt.condition)}, {fmt(wt.temp_c, 1)} °C
            {wt.precipitation_mm > 0 ? `, ${fmt(wt.precipitation_mm, 1)} mm ${t("Rain")}` : ""}
          </div>
        )}
      </>
    );
  }
  const tipX = activeSlot ? X(activeSlot.h + (activeSlot.slot + 0.5) * slotH) : 0;

  // Details for the selected hour
  const h = hourData(hour);
  const average = aggregateHour(h, interval);
  const blocks = aggregateSlots(h?.slot_counts ?? [], interval).filter((v) => v != null);
  const w0 = h?.weather;

  return (
    <div>
      {profileLoading && <p className="muted">{t("Loading historical day-type average…")}</p>}
      {profileError && <p className="err">{t("Historical average:")} {profileError}</p>}
      {!profileLoading && !profileError && dayTypeProfile?.sample_days === 0 && (
        <p className="muted">{t("No matching historical days are cached yet. Refresh to continue backfilling.")}</p>
      )}
      {dayTypeProfile?.sample_days > 0 && (
        <p className="muted">
          {t("Reference:")} {t(dayTypeProfile.day_type, {defaultValue: dayTypeProfile.day_type})}
          {dayTypeProfile.day_type?.includes("weekday") ? ` (${weekdayName(dayTypeProfile.weekday)})` : ""}
          {` · ${t("historicalDays", {count: dayTypeProfile.sample_days})}`}
          {dayTypeProfile.pending_days > 0 ? ` · ${t("pendingDays", {count: dayTypeProfile.pending_days})}` : ""}
        </p>
      )}
      <div ref={box} className="chartbox">
        <svg
          viewBox={`0 0 ${w} ${H}`}
          height={H}
          onPointerMove={pick}
          onPointerDown={selectBar}
          onPointerLeave={() => setHov(null)}
          onPointerCancel={() => setHov(null)}
          role="img"
          aria-label={t("Device counts compared with the historical mean for the selected day type")}
        >
          {[0, 0.25, 0.5, 0.75, 1].map((t) => (
            <g key={t}>
              <line x1={m.l} x2={w - m.r} y1={Y(max * t)} y2={Y(max * t)} stroke="var(--line)" />
              <text className="axis" x={m.l - 6} y={Y(max * t) + 4} textAnchor="end">
                {Math.round(max * t)}
              </text>
            </g>
          ))}

          {/* Historical reference remains visible even for unobserved periods. */}
          {historical.map((b) => b.v == null || !Number.isFinite(b.v) ? null : (
            <rect key={`historical-${b.h}-${b.j}`}
              x={X(b.h + b.j * slotH) + barW * 0.1}
              y={Y(b.v)} width={barW * 0.8} height={Y(0) - Y(b.v)}
              fill={historicalColor} opacity={historicalOpacity} pointerEvents="none" />
          ))}
          {/* Observed bars use the same footprint as the prediction chart. */}
          {bars.map((b) => b.v == null || !Number.isFinite(b.v) ? null : (
            <rect key={`observed-${b.h}-${b.j}`}
              x={X(b.h + b.j * slotH) + barW * 0.24}
              y={Y(b.v)} width={barW * 0.52} height={Y(0) - Y(b.v)}
              fill={highestBlock?.h === b.h && highestBlock?.j === b.j ? peakColor : neutral} pointerEvents="none" />
          ))}
          {/* Optional second day's observed counts: a dashed violet step line.
              This is separate from the day-type historical mean shown as background bars. */}
          {comparisonData && (() => {
            const paths = [];
            let d = "";
            let prev = false;
            bars.forEach((b) => {
              const v = slotValue(comparisonData, b.h, b.j);
              if (v == null || !Number.isFinite(v)) {
                if (d) paths.push(d);
                d = "";
                prev = false;
                return;
              }
              const x0 = X(b.h + b.j * slotH);
              const x1 = X(b.h + (b.j + 1) * slotH);
              const y = Y(v);
              if (!prev) d = `M ${x0} ${y} H ${x1}`;
              else d += ` V ${y} H ${x1}`;
              prev = true;
            });
            if (d) paths.push(d);
            return paths.map((path, i) => (
              <path key={`comparison-step-${i}`} d={path} fill="none"
                stroke="var(--daychart-comparison, #7c3aed)" strokeWidth="1.5" strokeDasharray="5 3"
                strokeLinejoin="miter" pointerEvents="none" />
            ));
          })()}

          {/* Compact peak annotation, offset from the tallest bar. */}
          {highestBlock && !peakIsLatest && (() => {
            const cx = X(highestBlock.h + (highestBlock.j + 0.5) * slotH);
            const cy = Y(highestBlock.v);
            const direction = cx + 58 < w - m.r ? 1 : -1;
            const endX = cx + direction * 15;
            const endY = Math.max(10, cy - 13);
            return (
              <g pointerEvents="none">
                <line x1={cx} y1={cy} x2={endX} y2={endY}
                  stroke={peakColor} strokeWidth="1" />
                <text x={endX + direction * 3} y={endY + 3}
                  textAnchor={direction === 1 ? "start" : "end"}
                  fontSize="10" fontWeight="600" fill={peakColor}>{t("Peak")}</text>
              </g>
            );
          })()}

          {/* The latest available interval gets a distinct guide and marker. */}
          {latest && (() => {
            const cx = X(latest.h + (latest.j + 0.5) * slotH);
            const cy = Y(latest.v);
            const labelWidth = peakIsLatest ? 112 : 76;
            const labelX = Math.max(m.l + labelWidth / 2, Math.min(w - m.r - labelWidth / 2, cx));
            return (
              <g pointerEvents="none">
                <line x1={cx} x2={cx} y1={m.t + 19} y2={Y(0)}
                  stroke="var(--chart-origin)" strokeWidth="1.8" strokeDasharray="4 3" visibility={peakIsLatest ? "hidden" : "visible"} />
                <circle cx={cx} cy={cy} r="5" fill="#ffffff" stroke="var(--chart-origin)" strokeWidth="2.5" />
                <rect x={labelX - labelWidth / 2} y={m.t - 2} width={labelWidth} height="20" rx="5" fill="#0e7490" />
                <text x={labelX} y={m.t + 12} textAnchor="middle" fontSize="10" fontWeight="700" fill="white">{peakIsLatest ? t("PEAK · LATEST") : t("LATEST")}</text>
              </g>
            );
          })()}

          {/* rain, per hour */}
          {rain.map(
            (v, i) =>
              v > 0 && (
                <rect
                  key={`rain-${i}`}
                  x={xi(i) - Math.max(3, (iw / n) * 0.3)}
                  width={Math.max(6, (iw / n) * 0.6)}
                  y={m.t + ih - (v / rmax) * 50}
                  height={(v / rmax) * 50}
                  fill="var(--rain)"
                  opacity=".65"
                />
              ),
          )}

          {/* Small reference ticks keep the mean visible when observations exceed it. */}
          {historical.map((b) => b.v == null || !Number.isFinite(b.v) ? null : (
            <line key={`reference-${b.h}-${b.j}`}
              x1={X(b.h + b.j * slotH) + barW * 0.1}
              x2={X(b.h + b.j * slotH) + barW * 0.9}
              y1={Y(b.v)} y2={Y(b.v)} stroke={historicalMarker}
              strokeWidth="2" pointerEvents="none" />
          ))}

          {activeSlot && hours.includes(activeSlot.h) && activeSlot.slot >= 0 && activeSlot.slot < 60 / interval && (
            <rect x={X(activeSlot.h + activeSlot.slot * slotH)} y={m.t}
              width={barW} height={ih} fill="#38bdf8" fillOpacity=".12"
              stroke="#0284c7" strokeWidth="1" pointerEvents="none" />
          )}

          {range.map(
            (hh, i) =>
              i % step === 0 && (
                <text key={hh} className="axis" x={X(hh)} y={H - 8} textAnchor="middle">
                  {hl(hh)}
                </text>
              ),
          )}

          {mainAvg.every((v) => v == null) && (
            <text x={w / 2} y={H / 2} textAnchor="middle" className="axis">
              {t("No data yet for these hours")}
            </text>
          )}
        </svg>
        {tip && (
          <div
            className="tip"
            style={{
              left: tipX,
              transform: tipX > w * 0.55 ? "translateX(calc(-100% - 12px))" : "translateX(12px)",
            }}
          >
            {tip}
          </div>
        )}
      </div>

      <div className="legend">
        <span><i style={{ display: "inline-block", width: 14, height: 14, background: neutral, opacity: 1, filter: "none", border: "none", borderRadius: 2, flexShrink: 0 }} />{t("Observed count")}</span>
        <span><i style={{ display: "inline-block", width: 14, height: 14, boxSizing: "border-box", background: "var(--daychart-history-swatch, #efd4ac)", borderTop: `2px solid ${historicalMarker}`, opacity: 1, filter: "none", flexShrink: 0 }} />{t("Historical day-type mean")}</span>
        {comparisonData && <span><i className="sw" style={{ display: "inline-block", width: 20, height: 0, borderTop: "2px dashed var(--daychart-comparison, #7c3aed)" }} />{localizedDate(comparisonDate)}{t(" (comparison day)")}</span>}
        <span><i className="sw rainbox" />{t("Rain, mm per hour")}{rainMax > 0 ? ` (${t("maximum")} ${rainMax.toFixed(1)} mm)` : t(" (none)")}</span>
      </div>

      {selectedSlot && (
        <div className="hour-info" style={{ borderLeft: "4px solid #0284c7", paddingLeft: 12, marginTop: 10 }}>
          <strong>{t("Selected interval:")} {tl(selectedSlot.h, selectedSlot.slot * interval)}–{tl(selectedSlot.h, (selectedSlot.slot + 1) * interval)}</strong>
          <div>{t("Selected day:")} {selectedValue == null ? t("no data") : t("deviceCount", {count: fmt(selectedValue)})}</div>
          {referenceAt(selectedSlot.h, selectedSlot.slot) != null && selectedValue != null && (
            <div>{t("Day-type mean:")} {t("deviceCount", {count: fmt(referenceAt(selectedSlot.h, selectedSlot.slot), 1)})}</div>
          )}
        </div>
      )}

      {children}

      {/* details for the selected hour */}
      <div className="hour-info">
        <h2>
          {hl(hour)}–{hl(hour + 1)}
        </h2>
        <p className="muted" style={{ margin: "2px 0 0" }}>
          {localizedDate(date)}
        </p>
        {average == null ? (
          <p className="muted">{t("No data yet for this hour.")}</p>
        ) : (
          <>
            <div className="stats">
              <div>
                <b>{fmt(average)}</b>
                <span className="muted">{t("avg devices per 5 minutes")}</span>
              </div>
              <div>
                <b>{highestBlock ? fmt(highestBlock.v) : "–"}</b>
                <span className="muted">{t("highestBlock", { interval })}</span>
              </div>
            </div>
          </>
        )}


        {w0 && (
          <>
            <h2 className="sec">{t("Weather")}{w0.forecast ? t(" (forecast)") : ""}</h2>
            <div className="stats">
              <div>
                <b style={{ fontSize: 18 }}>{weatherName(w0.condition)}</b>
                <span className="muted">{t("conditions")}</span>
              </div>
              <div>
                <b>{fmt(w0.temp_c, 1)} °C</b>
                <span className="muted">{t("feels like")} {fmt(w0.feels_like_c)} °C</span>
              </div>
              <div>
                <b>{fmt(w0.precipitation_mm, 1)} mm</b>
                <span className="muted">{t("rain this hour")}</span>
              </div>
              <div>
                <b>{fmt(w0.wind_kmh)} km/h</b>
                <span className="muted">
                  {t("humidity")} {fmt(w0.humidity_pct)}%, {t("cloud")} {fmt(w0.cloud_cover_pct)}%
                </span>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}