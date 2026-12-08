import { WidgetSettingsContext } from "./WidgetSettingsContext.js";
import { Settings } from "lucide-react";
import "./WidgetConfig.css";
import { useTranslation } from "react-i18next";
import { useEffect, useState } from "react";
import { useContainerWidth, GridLayout } from "react-grid-layout";

import "react-grid-layout/css/styles.css";
import "react-resizable/css/styles.css";

const STORAGE_KEY = "katsura-dashboard-layout";

// Day Chart V2 replaces the original Day Chart; the historical day-type
// profile replaces Weekday Profile. Keep their original IDs so existing
// saved dashboard positions are preserved.
const defaultLayout = [
  { i: "daychart", x: 0, y: 0, w: 8, h: 12, minW: 4, minH: 10 },
  { i: "livemap", x: 8, y: 0, w: 4, h: 12, minW: 3, minH: 6 },
  { i: "prediction", x: 0, y: 12, w: 12, h: 15, minW: 6, minH: 12 },
  { i: "weekday", x: 0, y: 27, w: 12, h: 12, minW: 4, minH: 6 },
];

function withMissingWidgets(saved) {
  if (!Array.isArray(saved)) return defaultLayout;

  const valid = saved.filter(
    (item) => item && defaultLayout.some((d) => d.i === item.i)
  );
  let bottom = Math.max(0, ...valid.map((item) => item.y + item.h));
  const missing = defaultLayout
    .filter((d) => !valid.some((s) => s.i === d.i))
    .map((d) => {
      const item = { ...d, y: bottom };
      bottom += d.h;
      return item;
    });
  return [...valid, ...missing];
}

function loadLayout() {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    return saved ? withMissingWidgets(JSON.parse(saved)) : defaultLayout;
  } catch {
    return defaultLayout;
  }
}


function Widget({ title, children, configurable }) {
  const { t, i18n } = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <div className="widget">
      <div className="widget-header">
        <span className="widget-title">{title}</span>
        {configurable && <button type="button" className="widget-settings-button" data-help-settings="true" aria-label={t("Settings", { defaultValue: i18n.resolvedLanguage === "ja" ? "設定" : "Settings" })} aria-expanded={open} onClick={() => setOpen(v => !v)}><Settings size={17}/></button>}
        <span className="widget-drag-handle" aria-hidden="true">⠿</span>
      </div>
      <div className="widget-content"><WidgetSettingsContext.Provider value={{open, close: () => setOpen(false)}}>{children}</WidgetSettingsContext.Provider></div>
    </div>
  );
}

export default function Dashboard({
  dayChart,
  liveMap,
  weekdayProfile,
  predictionChart,
  layoutResetKey = 0,
}) {
  const { t, i18n } = useTranslation();
  const { width, containerRef, mounted } = useContainerWidth();
  const [layout, setLayout] = useState(loadLayout);
  const [isMobile, setIsMobile] = useState(
    () => typeof window !== "undefined" &&
      window.matchMedia("(max-width: 767px)").matches
  );

  useEffect(() => {
    const media = window.matchMedia("(max-width: 767px)");
    const update = () => setIsMobile(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  function saveLayout(newLayout) {
    // Keep only active widgets, so removed V2 slots cannot be saved again.
    const next = withMissingWidgets(newLayout);
    setLayout(next);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    } catch (error) {
      console.warn("Could not save dashboard layout:", error);
    }
  }

  function resetLayout() {
    setLayout(defaultLayout);
    try {
      localStorage.removeItem(STORAGE_KEY);
    } catch (error) {
      console.warn("Could not reset dashboard layout:", error);
    }
  }
  useEffect(() => {
    if (layoutResetKey > 0) {
      resetLayout();
    }
  }, [layoutResetKey]);

  const widgets = [
    { id: "livemap", title: t("Live Map"), content: liveMap },
    { id: "daychart", title: t("Daily WiFi Activity", { defaultValue: i18n.resolvedLanguage === "ja" ? "日別WiFi検知数" : "Daily WiFi Activity" }), content: dayChart },
    { id: "weekday", title: t("Historical WiFi Activity"), content: weekdayProfile },
    { id: "prediction", title: t("WiFi Activity Prediction"), content: predictionChart },
  ];

  return (
    <section className="dashboard">


      {isMobile ? (
        <div className="dashboard-mobile">
          {widgets.map((widget) => (
            <div className="dashboard-mobile-item" key={widget.id}>
              <Widget title={widget.title} configurable={widget.id !== "livemap"}>{widget.content}</Widget>
            </div>
          ))}
        </div>
      ) : (
        <div ref={containerRef} className="dashboard-grid">
          {mounted && width > 0 && (
            <GridLayout
              width={width}
              layout={layout}
              onLayoutChange={saveLayout}
              gridConfig={{ cols: 12, rowHeight: 30, margin: [12, 12] }}
              dragConfig={{ enabled: true, handle: ".widget-drag-handle" }}
              resizeConfig={{ enabled: true, handles: ["se", "sw", "ne", "nw"] }}
              compactor={null}
            >
              {widgets.map((widget) => (
                <div key={widget.id} className="widget-grid-item">
                  <Widget title={widget.title} configurable={widget.id !== "livemap"}>{widget.content}</Widget>
                </div>
              ))}
            </GridLayout>
          )}
        </div>
      )}
    </section>
  );
}
