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
        <p className="muted">No hours selected. Please select a valid time range.</p>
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
  // Opaque colors are shared by the SVG and legend, so they match exactly.
  const positive = "#F16B78"; // observed excess above historical mean
  const negative = "#58B6F5"; // historical excess above observed count
  const neutral = "#DCE5EF";  // observed count, up to the historical mean

  // Geometry: one time axis, so a bar sits exactly under the hour it belongs to
  const H = 300,
    m = { l: 38, r: 10, t: 10, b: 26 };
  const iw = Math.max(1, w - m.l - m.r),
    ih = H - m.t - m.b;
  const peak = Math.max(
    1,
    ...bars.map((b) => b.v ?? 0),
    ...mainAvg.map((v) => v ?? 0),
    ...historical.map((b) => b.v ?? 0),
    ...(comparisonData ? hours.flatMap((h) => aggregateSlots(comparisonData?.hours?.[h]?.slot_counts ?? [], interval).filter((v) => v != null)) : []),
  );
  // Keep the tallest observed bar close to the top, with 6% headroom.
  // Avoid niceMax(), which can round the axis far above the observed peak.
  const max = peak * 1.06;
  const X = (t) => m.l + ((t - t0) / (t1 - t0)) * iw;
  const Y = (v) => m.t + ih - (v / max) * ih;
  const xi = (i) => X(hours[i] + 0.5); // center of each hour for rain bars
  const barW = Math.max(0.6, (iw * slotH) / (t1 - t0) - 1);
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
    setHov(next);
  };
  const activeSlot = hov ?? selectedSlot;
  const selectedValue = selectedSlot ? slotValue(data, selectedSlot.h, selectedSlot.slot) : null;

  const barOpacity = () => 1; // Full opacity keeps bar colors identical to legend swatches.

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
          {hl(activeSlot.h)} to {hl(activeSlot.h + 1)}
        </b>
        <div>
          {tl(activeSlot.h, activeSlot.slot * interval)} block: {block == null ? "no data" : `${fmt(block)} devices`}
        </div>
        <div>
          <i className="dot" style={{ background: neutral, opacity: 1, filter: "none", border: "none" }} />
          Selected day: {block == null ? "no data" : `${fmt(block)} devices`}
        </div>
        {reference != null && block != null && (
          <div>Day-type mean: {fmt(reference, 1)} devices ({block >= reference ? "+" : ""}{fmt(block - reference, 1)})</div>
        )}
        {wt && (
          <div className="muted">
            {wt.condition}, {fmt(wt.temp_c, 1)} °C
            {wt.precipitation_mm > 0 ? `, ${fmt(wt.precipitation_mm, 1)} mm rain` : ""}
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
      {profileLoading && <p className="muted">Loading historical day-type average…</p>}
      {profileError && <p className="err">Historical average: {profileError}</p>}
      {!profileLoading && !profileError && dayTypeProfile?.sample_days === 0 && (
        <p className="muted">No matching historical days are cached yet. Refresh to continue backfilling.</p>
      )}
      {dayTypeProfile?.sample_days > 0 && (
        <p className="muted">
          Reference: {dayTypeProfile.day_type?.replaceAll("_", " ")}
          {dayTypeProfile.day_type?.includes("weekday") ? ` (${dayTypeProfile.weekday})` : ""}
          {` · ${dayTypeProfile.sample_days} historical days`}
          {dayTypeProfile.pending_days > 0 ? ` · ${dayTypeProfile.pending_days} still pending` : ""}
        </p>
      )}
      <div ref={box} className="chartbox">
        <svg
          viewBox={`0 0 ${w} ${H}`}
          height={H}
          onPointerMove={pick}
          onPointerDown={selectBar}
          onPointerLeave={(e) => e.pointerType === "mouse" && setHov(null)}
          role="img"
          aria-label="Device counts compared with the historical mean for the selected day type"
        >
          {[0, 0.25, 0.5, 0.75, 1].map((t) => (
            <g key={t}>
              <line x1={m.l} x2={w - m.r} y1={Y(max * t)} y2={Y(max * t)} stroke="var(--line)" />
              <text className="axis" x={m.l - 6} y={Y(max * t) + 4} textAnchor="end">
                {Math.round(max * t)}
              </text>
            </g>
          ))}

          {/* the selected hour */}
          {range.includes(hour) && (
            <rect x={X(hour)} y={m.t} width={X(hour + 1) - X(hour)} height={ih} fill="var(--mute)" opacity=".08" />
          )}

          {/* Persistent selection band and outline across the entire plot. */}
          {selectedSlot && (
            <g pointerEvents="none">
              <rect x={X(selectedSlot.h + selectedSlot.slot * slotH)} y={m.t}
                width={Math.max(1, X(slotH) - X(0))} height={ih}
                fill="#38bdf8" fillOpacity="0.13" stroke="#0284c7"
                strokeWidth="1.5" />
            </g>
          )}

          {/* Each interval uses the same horizontal footprint for all layers.
              Gray = observed amount up to the mean; red = observed excess;
              blue = the amount by which the historical mean exceeds observation.
              No reference line is drawn; comparison is encoded by the colored difference. */}
          {bars.map((b) => {
            // Zero is a valid observation: show the full historical shortfall in blue.
            if (b.v == null || !Number.isFinite(b.v)) return null;
            const ref = referenceAt(b.h, b.j);
            const x = X(b.h + b.j * slotH) + 0.5 + barW * 0.18;
            const bw = Math.max(0.4, barW * 0.64);
            const common = ref == null ? b.v : Math.min(b.v, ref);
            const opacity = barOpacity(b);
            return (
              <g key={`comparison-${b.h}-${b.j}`} pointerEvents="none">
                {common > 0 && (
                  <rect x={x} y={Y(common)} width={bw}
                    height={Y(0) - Y(common)} fill={neutral} opacity={opacity} />
                )}
                {ref != null && b.v > ref && (
                  <rect x={x} y={Y(b.v)} width={bw}
                    height={Y(ref) - Y(b.v)} fill={positive} opacity={opacity} />
                )}
                {ref != null && ref > b.v && (
                  <rect x={x} y={Y(ref)} width={bw}
                    height={Y(b.v) - Y(ref)} fill={negative} opacity={opacity} />
                )}
              </g>
            );
          })}

          {/* Thin bright gray-white step line: each horizontal tread rests at the
              actual count for its full interval. Missing values break the line;
              zero is a valid count and remains on the baseline. */}
          {(() => {
            const paths = [];
            let d = "";
            let previous = null;
            bars.forEach((b, i) => {
              if (b.v == null || !Number.isFinite(b.v)) {
                if (d) paths.push(d);
                d = "";
                previous = null;
                return;
              }
              const x0 = X(b.h + b.j * slotH);
              const x1 = X(b.h + (b.j + 1) * slotH);
              const y = Y(b.v);
              if (previous == null) {
                d = `M ${x0} ${y} H ${x1}`;
              } else {
                // Vertical rise/drop at the interval boundary, then a flat tread.
                d += ` V ${y} H ${x1}`;
              }
              previous = b;
            });
            if (d) paths.push(d);
            return paths.map((path, i) => (
              <path key={`actual-step-${i}`} d={path} fill="none"
                stroke="#E8EDF2" strokeWidth="1.25"
                strokeLinejoin="miter" strokeLinecap="butt"
                pointerEvents="none" />
            ));
          })()}

          {/* Optional second day's observed counts: a dashed violet step line.
              This is separate from the day-type historical mean used for bar colors. */}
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
                stroke="#C4A1FF" strokeWidth="1.5" strokeDasharray="5 3"
                strokeLinejoin="miter" pointerEvents="none" />
            ));
          })()}

          {/* Highlight the highest observed block across the selected day. */}
          {highestBlock && !peakIsLatest && (() => {
            const cx = X(highestBlock.h + (highestBlock.j + 0.5) * slotH);
            const cy = Y(highestBlock.v);
            const labelWidth = 42;
            const labelX = Math.max(m.l + labelWidth / 2, Math.min(w - m.r - labelWidth / 2, cx));
            const labelY = Math.max(m.t + 1, cy - 25);
            return (
              <g pointerEvents="none">
                <line x1={cx} x2={cx} y1={m.t + 19} y2={Y(0)}
                  stroke="#fbbf24" strokeWidth="1.8" strokeDasharray="4 3" />
                <circle cx={cx} cy={cy} r="5" fill="#ffffff" stroke="#b7791f" strokeWidth="2.5" />
                <rect x={labelX - labelWidth / 2} y={labelY} width={labelWidth} height="17"
                  rx="4" fill="#92400e" />
                <text x={labelX} y={labelY + 12} textAnchor="middle"
                  fontSize="10" fontWeight="700" fill="white">PEAK</text>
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
                  stroke="#0891b2" strokeWidth="1.8" strokeDasharray="4 3" />
                <circle cx={cx} cy={cy} r="5" fill="#ffffff" stroke="#0891b2" strokeWidth="2.5" />
                <rect x={labelX - labelWidth / 2} y={m.t - 2} width={labelWidth} height="20" rx="5" fill={peakIsLatest ? "#92400e" : "#0e7490"} />
                <text x={labelX} y={m.t + 12} textAnchor="middle" fontSize="10" fontWeight="700" fill="white">{peakIsLatest ? "PEAK · LATEST" : "LATEST"}</text>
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
              No data yet for these hours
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
        <span><i className="sw" style={{ display: "inline-block", width: 20, height: 0, borderTop: "1.25px solid #E8EDF2" }} />Actual observed count (step line)</span>
        <span><i className="sw barbox" style={{ background: neutral, opacity: 1, filter: "none", border: "none" }} />Observed count (up to mean)</span>
        <span><i className="sw barbox" style={{ background: positive, opacity: 1, filter: "none", border: "none" }} />Above historical mean (excess only)</span>
        <span><i className="sw barbox" style={{ background: negative, opacity: 1, filter: "none", border: "none" }} />Below historical mean (shortfall only)</span>
        {comparisonData && <span><i className="sw" style={{ display: "inline-block", width: 20, height: 0, borderTop: "1.5px dashed #C4A1FF" }} />{dl(comparisonDate)} (comparison day)</span>}
        <span><i className="sw rainbox" />Rain, mm per hour{rainMax > 0 ? ` (tallest bar ${rainMax.toFixed(1)} mm)` : " (none)"}</span>
      </div>

      {latest && (
        <div className="hour-info" style={{ borderLeft: "4px solid #0891b2", paddingLeft: 12, marginTop: 10 }}>
          <strong>Latest available {interval}-minute interval</strong>
          <div>{tl(latest.h, latest.j * interval)}–{tl(latest.h, (latest.j + 1) * interval)}: <b>{fmt(latest.v)} devices</b></div>
          <div className="muted">Latest reported observation (not necessarily a live, in-progress count).</div>
        </div>
      )}
      {selectedSlot && (
        <div className="hour-info" style={{ borderLeft: "4px solid #0284c7", paddingLeft: 12, marginTop: 10 }}>
          <strong>Selected interval: {tl(selectedSlot.h, selectedSlot.slot * interval)}–{tl(selectedSlot.h, (selectedSlot.slot + 1) * interval)}</strong>
          <div>Selected day: {selectedValue == null ? "no data" : `${fmt(selectedValue)} devices`}</div>
          {referenceAt(selectedSlot.h, selectedSlot.slot) != null && selectedValue != null && (
            <div>Day-type mean: {fmt(referenceAt(selectedSlot.h, selectedSlot.slot), 1)} devices</div>
          )}
        </div>
      )}

      {children}

      {/* details for the selected hour */}
      <div className="hour-info">
        <h2>
          {hl(hour)} to {hl(hour + 1)}
        </h2>
        <p className="muted" style={{ margin: "2px 0 0" }}>
          {dl(date, true)}
        </p>
        {average == null ? (
          <p className="muted">No data yet for this hour.</p>
        ) : (
          <>
            <div className="stats">
              <div>
                <b>{fmt(average)}</b>
                <span className="muted">avg devices per 5 minutes</span>
              </div>
              <div>
                <b>{highestBlock ? fmt(highestBlock.v) : "–"}</b>
                <span className="muted">highest {interval}-minute block today (selected range)</span>
              </div>
            </div>
          </>
        )}


        {w0 && (
          <>
            <h2 className="sec">Weather{w0.forecast ? " (forecast)" : ""}</h2>
            <div className="stats">
              <div>
                <b style={{ fontSize: 18 }}>{w0.condition}</b>
                <span className="muted">conditions</span>
              </div>
              <div>
                <b>{fmt(w0.temp_c, 1)} °C</b>
                <span className="muted">feels like {fmt(w0.feels_like_c)} °C</span>
              </div>
              <div>
                <b>{fmt(w0.precipitation_mm, 1)} mm</b>
                <span className="muted">rain this hour</span>
              </div>
              <div>
                <b>{fmt(w0.wind_kmh)} km/h</b>
                <span className="muted">
                  humidity {fmt(w0.humidity_pct)}%, cloud {fmt(w0.cloud_cover_pct)}%
                </span>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}