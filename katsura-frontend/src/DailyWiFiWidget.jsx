import WidgetSettings from "./WidgetSettings.jsx";
import { useTranslation } from "react-i18next";
import { sensorName, localizedDate } from "./i18n.js";
import { useEffect, useRef, useState } from "react";
import { SENSORS } from "./config.js";
import { today, tl, dayKind, dayUrl, cached, TODAY_MAX_AGE_MS, INFO_MAX_AGE_MS } from "./lib.js";
import DayChartV2 from "./DayChartV2.jsx";
import "./WidgetConfig.css";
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
  const { t } = useTranslation();
  return (
    <>
        <label className="wide">
          {t("Sensor")}
          <select value={sensorId} onChange={(e) => setSensorId(e.target.value)}>
            {SENSORS.map((s) => (
              <option key={s.id} value={s.id}>
                {sensorName(s)}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t("Aggregation")}
          <select
            value={aggregation}
            onChange={(e) => setAggregation(Number(e.target.value))}
          >
            <option value={5}>{t("5 minutes")}</option>
            <option value={15}>{t("15 minutes")}</option>
          </select>
        </label>
        <label className="wide">
          {t("Date")}
          <input
            type="date"
            value={date}
            max={today()}
            onChange={(e) => e.target.value && setDate(e.target.value)}
          />
        </label>
        <div className="time-range">
          <label>
            {t("From")}
            <select value={from} onChange={(e) => setFrom(+e.target.value)}>
              {Array.from({ length: 24 }, (_, h) => (
                <option key={h} value={h}>
                  {tl(h, 0)}
                </option>
              ))}
            </select>
          </label>

          <label>
            {t("To")}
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

export default function DailyWiFiWidget({ sensorId, setSensorId }) {
  const [date, setDate] = useState(today());
  const [from, setFrom] = useState(6);
  const [to, setTo] = useState(22);
  const [dayRefresh, setDayRefresh] = useState(0);
  const [aggregation, setAggregation] = useState(5);
  const [comparisonDate, setComparisonDate] = useState("");
  const [comparisonData, setComparisonData] = useState(null);
  const [customDate, setCustomDate] = useState("");
  const [comparisonLoading, setComparisonLoading] = useState(false);
  const [comparisonError, setComparisonError] = useState("");
  const { t, i18n } = useTranslation();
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
              : "Could not load comparison data: " + error.message
          );
          setComparisonLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [sensorId, date, comparisonDate]);

  const busy = loading || refreshing || comps.some((c) => c.pending);
  const lo = Math.min(from,to), hi = Math.max(from,to);
  const range = Array.from({length: hi-lo+1}, (_,i)=>lo+i);
  const dayTypeLabels = {
    class_weekday: t("Class weekday"),
    non_class_weekday: t("Non-class weekday"),
    weekend: t("Weekend"),
    holiday: t("Holiday"),
  };
  const kind = info?.day_type
    ? (dayTypeLabels[info.day_type] ?? info.day_type.replaceAll("_", " "))
    : dayKind(info);


  const configProps = {
    sensorId, setSensorId, aggregation, setAggregation,
    date, setDate, from, setFrom, to, setTo,
  };

  return (
          <div className="card daily-widget-config">
            <WidgetSettings><div className="widget-config-fields"><ConfigFields {...configProps} /></div>                {/* Custom comparison date controls */}
                <div className="custom-compare">
                  <label>
                    {t("Compare with another day")}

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
                      {t("Clear")}
                    </button>
                  )}
                </div>
</WidgetSettings>
            <p className="muted widget-config-summary">{sensorName(SENSORS.find(s => s.id === sensorId))} · {t(aggregation === 5 ? "5 minutes" : "15 minutes")} · {tl(lo,0)}–{tl(hi,0)}</p>
      <div className="page-subheader">
        <div className="date-row">
          <p className="date">{localizedDate(date)}</p>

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
                ? `${t("Semester")} ${info.semester}${
                    info.session != null &&
                    info.session !== "null" &&
                    info.weekday
                      ? `, ${ordinal(info.session)} ${info.weekday}`
                      : ""
                  }`
                : t("Outside the academic calendar")
              : t("Loading…")}
          </p>

          {info?.detail && (
            <p className="sub date-detail">{info.detail}</p>
          )}
        </div>
      </div>



            <div className="bar">
              <div className="refresh">
                {updated && (
                  <span className="muted">
                    {t("Updated")} {new Date(updated).toLocaleString(i18n.resolvedLanguage === "ja" ? "ja-JP" : "en-US", {
                      month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
                    })}
                  </span>
                )}
                <button className="btn" onClick={() => setDayRefresh(prev => prev + 1)} disabled={busy}>
                  {busy ? t("Loading…") : t("Refresh data")}
                </button>
              </div>
            </div>

            {error ? (
              <p className="err">
                {t("Could not load daily WiFi activity data.")}
              </p>
            ) : loading ? (
              <p className="muted">{t("Loading…")}</p>
            ) : (
            <>
              <DayChartV2
               sensorId={sensorId}
               refreshKey={dayRefresh}
              comparisonData={comparisonData && comparisonDate !== date ? comparisonData : null}
              comparisonDate={comparisonDate}
              key={`${sensorId}-${date}-v2`}
              date={date}
              data={data}
              range={range}
              aggregation={aggregation}
              >
                {comparisonLoading && <p className="muted">{t("Loading comparison data…")}</p>}
                {comparisonError && <p className="err">{t(comparisonError, { defaultValue: comparisonError })}</p>}
              </DayChartV2>
            </>
            )}
          </div>
  );
}
