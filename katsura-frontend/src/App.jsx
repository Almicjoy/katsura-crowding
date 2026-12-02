import { useEffect, useRef, useState } from "react";
import "./AppConfig.css";
import { CAMPUS, SENSORS } from "./config.js";

import LiveMap from "./LiveMap.jsx";
import DayChartV2 from "./DayChartV2.jsx";
import HistoricalDayTypeProfile from "./HistoricalDayTypeProfile.jsx";
import Survey from "./Survey.jsx";
import WeatherCrowding from "./WeatherCrowding.jsx";
import Dashboard from "./Dashboard.jsx";

import {
  COLORS,
  today,
  dl,
  wd,
  hl,
  tl,
  fmt,
  niceMax,
  toPath,
  dayKind,
  dayUrl,
  cached,
  TODAY_MAX_AGE_MS,
  INFO_MAX_AGE_MS,
  aggregateSlots,
  aggregateHour,
} from "./lib.js";

function useDay(sensor, date, dayRefresh) {
  const [s, set] = useState({ loading: true, comps: [] });
  const seen = useRef(dayRefresh);
  useEffect(() => {
    let dead = false;
    const force = dayRefresh !== seen.current; // true only when the Refresh button was pressed
    seen.current = dayRefresh;
    const patch = (fn) => !dead && set(fn);
    const ageFor = (d) => (d === today() ? TODAY_MAX_AGE_MS : null);

    set((p) => (force ? { ...p, refreshing: true } : { loading: true, comps: [] }));

    cached(dayUrl(sensor, date), { date, maxAge: ageFor(date), force }).then(
      (e) =>
        patch((p) => ({
          ...p,
          data: e.body,
          updated: e.t,
          loading: false,
          refreshing: false,
          error: undefined,
        })),
      (error) => patch((p) => ({ ...p, error, loading: false, refreshing: false })),
    );

    const fill = (d, data) =>
      patch((p) => ({
        ...p,
        comps: p.comps.map((c) => (c.date === d ? { ...c, data, pending: false } : c)),
      }));

    cached(`/api/day_info_2?date=${date}`, { date, maxAge: INFO_MAX_AGE_MS, force })
      .then(({ body }) => patch((p) => ({ ...p, info: body, comps: [] })))
      .catch(() => patch((p) => ({ ...p, info: null, comps: [] })));

    return () => {
      dead = true;
    };
  }, [sensor, date, dayRefresh]);
  return s;
}

function ordinal(n) {
  const num = Number(n);
  if (num % 100 >= 11 && num % 100 <= 13) return `${num}th`;

  switch (num % 10) {
    case 1: return `${num}st`;
    case 2: return `${num}nd`;
    case 3: return `${num}rd`;
    default: return `${num}th`;
  }
}


function ConfigFields({ sensorId, setSensorId, aggregation, setAggregation, date, setDate, from, setFrom, to, setTo }) {
  return (
    <>
        <label className="wide">
          Sensor
          <select value={sensorId} onChange={(e) => setSensorId(e.target.value)}>
            {SENSORS.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Aggregation
          <select
            value={aggregation}
            onChange={(e) => setAggregation(Number(e.target.value))}
          >
            <option value={5}>5 minutes</option>
            <option value={15}>15 minutes</option>
          </select>
        </label>
        <label className="wide">
          Date
          <input
            type="date"
            value={date}
            max={today()}
            onChange={(e) => e.target.value && setDate(e.target.value)}
          />
        </label>
        <div className="time-range">
          <label>
            From
            <select value={from} onChange={(e) => setFrom(+e.target.value)}>
              {Array.from({ length: 24 }, (_, h) => (
                <option key={h} value={h}>
                  {tl(h, 0)}
                </option>
              ))}
            </select>
          </label>

          <label>
            To
            <select value={to} onChange={(e) => setTo(+e.target.value)}>
              {Array.from({ length: 24 }, (_, h) => (
                <option key={h} value={h}>
                  {tl(h, 0)}
                </option>
              ))}
            </select>
          </label>
        </div>
          </>
  );
}

export default function App() {
  const [configOpen, setConfigOpen] = useState(false);
  const configCloseRef = useRef(null);
  const configOpenRef = useRef(null);
  const [sensorId, setSensorId] = useState("AMPM18-KJ016");
  const [date, setDate] = useState(today());
  const [from, setFrom] = useState(6);
  const [to, setTo] = useState(22);
  const [selHour, setSelHour] = useState(null);
  const [shown, setShown] = useState({});
  const [dayRefresh, setDayRefresh] = useState(0);
  const [weekdayRefresh, setWeekdayRefresh] = useState(0);
  const [mapRefresh, setMapRefresh] = useState(0);
  const [aggregation, setAggregation] = useState(5);
  const [comparisonDate, setComparisonDate] = useState("");
  const [comparisonData, setComparisonData] = useState(null);
  const [customDate, setCustomDate] = useState("");
  const [comparisonLoading, setComparisonLoading] = useState(false);
  const [comparisonError, setComparisonError] = useState("");
  // DayChart V2: historical mean for the selected sensor and academic day type.
  const [historicalDayTypeProfile, setHistoricalDayTypeProfile] = useState(null);
  const [profileLoading, setProfileLoading] = useState(true);
  const [profileError, setProfileError] = useState("");

  useEffect(() => {
    let cancelled = false;
    setHistoricalDayTypeProfile(null);
    setProfileLoading(true);
    setProfileError("");

    const url =
      `/api/day_type_profile?sensor=${encodeURIComponent(sensorId)}` +
      `&date=${encodeURIComponent(date)}`;

    // Keep the profile fresh while Redis is still backfilling historical days.
    cached(url, { date, maxAge: 30_000, force: dayRefresh > 0 })
      .then(({ body }) => {
        if (cancelled) return;
        if (!Array.isArray(body?.slot_counts) || body.slot_counts.length !== 288) {
          throw new Error("Historical profile response must contain 288 slot_counts");
        }
        setHistoricalDayTypeProfile(body);
        setProfileLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setProfileError(err.message || "Unable to load historical profile");
        setProfileLoading(false);
      });

    return () => { cancelled = true; };
  }, [sensorId, date, dayRefresh]);

  useEffect(() => {
    if (!configOpen) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    configCloseRef.current?.focus();
    const onKeyDown = (event) => {
      if (event.key === "Escape") setConfigOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", onKeyDown);
      configOpenRef.current?.focus();
    };
  }, [configOpen]);

  const sensor = SENSORS.find((s) => s.id === sensorId);
  const {
    data,
    info,
    comps = [],
    updated,
    error,
    loading,
    refreshing,
  } = useDay(sensorId, date, dayRefresh);

  useEffect(() => {
    let cancelled = false;

    setComparisonData(null);
    setComparisonError("");

    if (!comparisonDate || comparisonDate === date) {
      setComparisonLoading(false);
      return;
    }

    setComparisonLoading(true);

    cached(dayUrl(sensorId, comparisonDate), {
      date: comparisonDate,
      maxAge: null,
    })
      .then(({ body }) => {
        if (!cancelled) {
          setComparisonData(body);
          setComparisonLoading(false);
        }
      })
      .catch((error) => {
        if (!cancelled) {
          setComparisonData(null);
          setComparisonError(
            error.status === 404
              ? "No data is available for the selected comparison date."
              : `Could not load comparison data: ${error.message}`
          );
          setComparisonLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [sensorId, date, comparisonDate]);

  const busy = loading || refreshing || comps.some((c) => c.pending);
  useEffect(() => setSelHour(null), [sensorId, date]);

  const lo = Math.min(from, to),
    hi = Math.max(from, to);
  const range = Array.from({ length: hi - lo + 1 }, (_, i) => lo + i);
  const pick = (d) =>
    range.map((h) => aggregateHour(d?.hours?.[h], aggregation));
  const isOn = (c, i) => c.data && (shown[c.date] ?? i < 2);
  const mainVals = pick(data);
  const last = [...range]
    .reverse()
    .find((h) => aggregateHour(data?.hours?.[h], aggregation) != null);
  const hour = range.includes(selHour) ? selHour : (last ?? lo);
  const series = [
    ...comps
      .map((c, i) => isOn(c, i) && {
        key: c.date,
        color: c.color,
        values: pick(c.data),
      })
      .filter(Boolean),

    ...(comparisonData && comparisonDate !== date
      ? [{
          key: "user-comparison",
          color: "#16a085",
          values: pick(comparisonData),
        }]
      : []),

    {
      key: "main",
      main: true,
      color: "var(--main)",
      values: mainVals,
      partial: range.map((h) =>
        data?.hours?.[h]?.average_5min != null &&
        !data.hours[h].complete
      ),
    },
  ];
  const rain = range.map((h) => data?.hours?.[h]?.weather?.precipitation_mm ?? null);
  const daily = data?.weather?.daily;
  const dayTypeLabels = {
    class_weekday: "Class weekday",
    non_class_weekday: "Non-class weekday",
    weekend: "Weekend",
    holiday: "Holiday",
  };
  const kind = info?.day_type
    ? (dayTypeLabels[info.day_type] ?? info.day_type.replaceAll("_", " "))
    : dayKind(info);


  const tip = (h) => {
    const x = data?.hours?.[h];
    const wt = x?.weather;
    return (
      <>
        <b>
          {hl(h)} to {hl(h + 1)}
        </b>
        <div>
          <i className="dot" style={{ background: "var(--main)" }} />
          {wd(date)}, {dl(date).split(", ").slice(1).join(", ")}:{" "}
          {aggregateHour(x, aggregation) == null
              ? "no data yet"
              : `${fmt(aggregateHour(x, aggregation))} devices per ${aggregation} min`}
        </div>
        {comps.map(
          (c, i) =>
            isOn(c, i) && (
              <div key={c.date}>
                <i className="dot" style={{ background: c.color }} />
                {dl(c.date)}: {fmt(aggregateHour(c.data?.hours?.[h], aggregation))} devices
              </div>
            ),
        )}
        {comparisonData && comparisonDate !== date && (
          <div>
            <i
              className="dot"
              style={{
                background: "#16a085",
              }}
            />
            {dl(comparisonDate)}:{" "}
            {fmt(aggregateHour(comparisonData?.hours?.[h], aggregation))}
            {" "}devices
          </div>
        )}
        {wt && (
          <div className="muted">
            {wt.condition}, {fmt(wt.temp_c, 1)} °C
            {wt.precipitation_mm > 0 ? `, ${fmt(wt.precipitation_mm, 1)} mm rain` : ""}
          </div>
        )}
      </>
    );
  };

  const configProps = {
    sensorId, setSensorId, aggregation, setAggregation,
    date, setDate, from, setFrom, to, setTo,
  };

  return (
    <div className="wrap">
      <header className="site-header">
        <div className="header-brand">
          <img
            src="/kyodai-logo.svg"
            alt="Katsura Campus WiFi Activity logo"
            className="header-logo"
          />
        </div>

        <div className="header-divider" aria-hidden="true" />

        <div className="header-content">
          <h1>Katsura Campus WiFi Times</h1>
        </div>
      </header>

      <p className="muted" style={{ fontSize: 12, lineHeight: 1.5, margin: "10px 0 6px" }}>
        <strong>About WiFi Activity:</strong> WiFi device counts are used as a proxy for crowding on campus.
        Device counts do not necessarily equal the number of people present: a person may carry
        multiple devices, some devices may not be detected, and detection rates can vary.
      </p>

      <div className="page-subheader">
        <div className="date-row">
          <p className="date">{dl(date, true)}</p>

          {kind && (
            <span className={`badge ${info?.is_class_day ? "yes" : ""}`}>
              {kind}
            </span>
          )}
        </div>

        <div className="date-info">
          <p className="sub">
            {info
              ? info.semester
                ? `Semester ${info.semester}${
                    info.session != null &&
                    info.session !== "null" &&
                    info.weekday
                      ? `, ${ordinal(info.session)} ${info.weekday}`
                      : ""
                  }`
                : "Outside the academic calendar"
              : "Loading…"}
          </p>

          {info?.detail && (
            <p className="sub date-detail">{info.detail}</p>
          )}
        </div>
      </div>


      <div className="controls app-config-desktop">
        <ConfigFields {...configProps} />
      </div>
      <div className="app-config-mobile-trigger">
        <button
          ref={configOpenRef}
          type="button"
          className="btn app-config-open"
          onClick={() => setConfigOpen(true)}
          aria-haspopup="dialog"
          aria-expanded={configOpen}
        >
          <span aria-hidden="true">⚙</span> Configure dashboard
        </button>
        <span className="app-config-summary">
          {sensor?.name ?? sensorId} · {aggregation} min · {tl(lo, 0)}–{tl(hi, 0)}
        </span>
      </div>
      {configOpen && (
        <div
          className="app-config-backdrop"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) setConfigOpen(false);
          }}
        >
          <section
            className="app-config-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="app-config-title"
          >
            <div className="app-config-dialog-header">
              <h2 id="app-config-title">Dashboard settings</h2>
              <button
                ref={configCloseRef}
                type="button"
                className="app-config-close"
                aria-label="Close settings"
                onClick={() => setConfigOpen(false)}
              >
                ×
              </button>
            </div>
            <div className="controls app-config-dialog-fields">
              <ConfigFields {...configProps} />
            </div>
            <div className="app-config-dialog-footer">
              <button
                type="button"
                className="btn app-config-done"
                onClick={() => setConfigOpen(false)}
              >
                Done
              </button>
            </div>
          </section>
        </div>
      )}
      <Dashboard

        liveMap={
          <LiveMap
            selectedId={sensorId}
            onSelect={setSensorId}
          />
        }

        dayChart={
          <div className="card">
            <div className="bar">
              <h2 className="sec">
                Device count per {aggregation} minutes — Day Chart V2
              </h2>
              <div className="refresh">
                {updated && (
                  <span className="muted">
                    Updated {new Date(updated).toLocaleString("en-US", {
                      month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
                    })}
                  </span>
                )}
                <button className="btn" onClick={() => setDayRefresh(prev => prev + 1)} disabled={busy || profileLoading}>
                  {busy || profileLoading ? "Loading…" : "Refresh data"}
                </button>
              </div>
            </div>

            {error ? (
              <p className="err">
                Could not load daily WiFi activity data.
              </p>
            ) : loading ? (
              <p className="muted">Loading…</p>
            ) : (
            <>
              {profileLoading && <p className="muted">Loading historical day-type average…</p>}
              {profileError && <p className="err">Historical average: {profileError}</p>}
              {!profileLoading && !profileError && historicalDayTypeProfile?.sample_days === 0 && (
                <p className="muted">No matching historical days are cached yet. Refresh to continue backfilling.</p>
              )}
              {historicalDayTypeProfile?.sample_days > 0 && (
                <p className="muted">
                  Reference: {historicalDayTypeProfile.day_type?.replaceAll("_", " ")}
                  {historicalDayTypeProfile.day_type?.includes("weekday")
                    ? ` (${historicalDayTypeProfile.weekday})` : ""}
                  {` · ${historicalDayTypeProfile.sample_days} historical days`}
                  {historicalDayTypeProfile.pending_days > 0
                    ? ` · ${historicalDayTypeProfile.pending_days} still pending` : ""}
                </p>
              )}
              <DayChartV2
              comparisonData={comparisonData && comparisonDate !== date ? comparisonData : null}
              comparisonDate={comparisonDate}
              key={`${sensorId}-${date}-v2`}
              date={date}
              data={data}
              dayType={historicalDayTypeProfile?.day_type}
              dayTypeProfile={historicalDayTypeProfile}
              range={range}
              aggregation={aggregation}
              >
                {/* Custom comparison date controls */}
                <div className="custom-compare">
                  <label>
                    Compare with another day

                    <input
                      type="date"
                      value={customDate}
                      max={today()}
                      onChange={(e) => {
                        const selectedDate = e.target.value;
                        setCustomDate(selectedDate);
                        setComparisonDate(selectedDate);
                      }}
                    />
                  </label>

                  {customDate && (
                    <button
                      className="btn"
                      onClick={() => {
                        setCustomDate("");
                        setComparisonDate("");
                        setComparisonData(null);
                        setComparisonError("");
                      }}
                    >
                      Clear
                    </button>
                  )}
                </div>
                {comparisonLoading && <p className="muted">Loading comparison data…</p>}
                {comparisonError && <p className="err">{comparisonError}</p>}
              </DayChartV2>
            </>
            )}
          </div>
        }

        weekdayProfile={<HistoricalDayTypeProfile sensorId={sensorId} />}
        weatherCrowding={
          <WeatherCrowding
            sensorId={sensorId}
            from={lo}
            to={hi}
          />
}
      />
      <div className="page-subheader">
        <Survey/>
      </div>

      <footer className="site-footer">
        <div className="footer-inner">
          <div className="footer-brand">
            <img
              src="/its-lab-logo.png"
              alt="ITS Lab, Kyoto University"
              className="footer-logo"
            />
          </div>

          <div className="footer-content">
            <p className="footer-description">
              Katsura Campus WiFi Activity Research by ITS Lab, Kyoto University.
            </p>

            <div className="footer-meta">
              <span>© {new Date().getFullYear()} ITS Lab.</span>
              <a href="/acknowledgements">Acknowledgments</a>
            </div>
          </div>
        </div>

      </footer>


    </div>
  );
}
