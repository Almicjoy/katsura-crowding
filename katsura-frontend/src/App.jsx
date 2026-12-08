import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Sun, Moon, LayoutGrid } from "lucide-react";
import "./i18n.css";
import useTheme from "./useTheme.js";
import LiveMap from "./LiveMap.jsx";
import DailyWiFiWidget from "./DailyWiFiWidget.jsx";
import HistoricalDayTypeProfile from "./HistoricalDayTypeProfile.jsx";
import Survey from "./Survey.jsx";
import Dashboard from "./Dashboard.jsx";
import PredictionChart from "./PredictionChart.jsx";
import Instructions, {
  InstructionsButton,
} from "./Instructions.jsx";
export default function App() {
  const { t, i18n } = useTranslation();
  const { theme, setTheme } = useTheme();
  const [sensorId, setSensorId] = useState("AMPM18-KJ016");
  const [layoutResetKey, setLayoutResetKey] = useState(0);
  const [helpOpen, setHelpOpen] = useState(false);
  return (
    <div className="wrap">
      <header className="site-header">
        <div className="header-brand">
          <img
            src="/kyodai-logo-light.png"
            alt={t("Kyoto University")}
            className="kyodai-logo logo-light"
          />

          <img
            src="/kyodai-logo-dark.svg"
            alt={t("Kyoto University")}
            className="kyodai-logo logo-dark"
          />
        </div>

        <div className="header-divider" aria-hidden="true" />

        <div className="header-content">
          <h1>{t("Katsura Campus WiFi Times")}</h1>
        </div>
        
        <div className="header-preferences">
          <div className="segmented-toggle language-toggle" role="group" aria-label={t("app.language")}>
            {["en", "ja"].map(lang => <button key={lang} type="button" lang={lang} className={i18n.resolvedLanguage === lang ? "active" : ""} aria-pressed={i18n.resolvedLanguage === lang} onClick={() => i18n.changeLanguage(lang)}>{lang === "en" ? "EN" : "日本語"}</button>)}
          </div>
          <div className="segmented-toggle theme-toggle" role="group" aria-label={t("app.appearance")}>
            {[["light", Sun], ["dark", Moon]].map(([value, Icon]) => <button key={value} type="button" className={theme === value ? "active" : ""} aria-pressed={theme === value} aria-label={t(`theme.${value}`)} title={t(`theme.${value}`)} onClick={() => setTheme(value)}><Icon size={16} strokeWidth={1.8}/></button>)}
          </div>
        </div>
        <button
          type="button"
          className="header-reset-button"
          title={t("Reset layout")}
          aria-label={t("Reset layout")}
          onClick={() => setLayoutResetKey((v) => v + 1)}
        >
          <LayoutGrid size={17} strokeWidth={1.8} />
        </button>
        <InstructionsButton
          open={helpOpen}
          onClick={() => setHelpOpen((v) => !v)}
        />
      </header>

      <p className="muted" style={{ fontSize: 12, lineHeight: 1.5, margin: "10px 0 6px" }}>
        <strong>{t("About WiFi Activity:")}</strong> {t("WiFi device counts are used as a proxy for crowding on campus. Device counts do not necessarily equal the number of people present: a person may carry multiple devices, some devices may not be detected, and detection rates can vary.")}
      </p>

      <Instructions
        open={helpOpen}
        onClose={() => setHelpOpen(false)}
      />

      <Dashboard
        layoutResetKey={layoutResetKey}
        liveMap={
          <LiveMap
            selectedId={sensorId}
            onSelect={setSensorId}
          />
        }
        dayChart={
          <DailyWiFiWidget
            sensorId={sensorId}
            setSensorId={setSensorId}
          />
        }
        weekdayProfile={<HistoricalDayTypeProfile />}
        predictionChart={<PredictionChart />}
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
              {t("Katsura Campus WiFi Activity Research by ITS Lab, Kyoto University.")}
            </p>

            <div className="footer-meta">
              <span>© {new Date().getFullYear()} ITS Lab.</span>
              <a href="/acknowledgements">{t("Acknowledgments")}</a>
            </div>
          </div>
        </div>

      </footer>


    </div>
  );
}