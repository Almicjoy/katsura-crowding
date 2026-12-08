
import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import {
  CircleHelp,
  X,
  Settings,
  ChartColumn,
  ChartLine,
  MapPin,
  LayoutGrid,
} from "lucide-react";

import "./Instructions.css";

const SECTIONS = [
  {
    icon: Settings,
    title: "Daily WiFi Activity",
    description: "help.daily",
  },
  {
    icon: ChartColumn,
    title: "Historical WiFi Activity",
    description: "help.historical",
  },
  {
    icon: ChartLine,
    title: "WiFi Activity Prediction",
    description: "help.prediction",
  },
  {
    icon: MapPin,
    title: "Live Map",
    description: "help.map",
  },
  {
    icon: LayoutGrid,
    title: "help.layout",
    description: "help.layoutDescription",
  },
];

export function InstructionsButton({ open, onClick }) {
  const { t } = useTranslation();

  return (
    <button
      type="button"
      className={`header-help-button ${open ? "active" : ""}`}
      title={t("help.title")}
      aria-label={t("help.title")}
      aria-expanded={open}
      aria-controls={open ? "dashboard-instructions" : undefined}
      onClick={onClick}
    >
      <CircleHelp size={18} strokeWidth={1.8} />
    </button>
  );
}

export default function Instructions({ open, onClose }) {
  const { t } = useTranslation();

  useEffect(() => {
    if (!open) return;

    document.documentElement.classList.add(
      "dashboard-help-active"
    );

    const handleKey = (e) => {
      if (e.key === "Escape") {
        onClose();
      }
    };

    window.addEventListener("keydown", handleKey);

    return () => {
      document.documentElement.classList.remove(
        "dashboard-help-active"
      );

      window.removeEventListener("keydown", handleKey);
    };
  }, [open, onClose]);

  if (!open) return null;

  return (
    <section
      id="dashboard-instructions"
      className="instructions-panel"
      aria-labelledby="instructions-title"
    >
      {/* Panel title */}
      <div className="instructions-top">
        <div className="instructions-title-icon">
          <CircleHelp size={20} strokeWidth={1.8} />
        </div>

        <h2 id="instructions-title">
          {t("help.title")}
        </h2>

        <button
          type="button"
          className="instructions-close"
          onClick={onClose}
          aria-label={t("Close")}
        >
          <X size={18} />
        </button>
      </div>

      {/* Introduction */}
      <p className="instructions-intro">
        {t("help.intro")}
      </p>

      {/* Instructions */}
      <div className="instructions-grid">
        {SECTIONS.map(
          ({ icon: Icon, title, description }) => (
            <div
              className="instructions-item"
              key={title}
            >
              <div className="instructions-icon">
                <Icon size={18} strokeWidth={1.8} />
              </div>

              <div className="instructions-content">
                <h3>{t(title)}</h3>
                <p>{t(description)}</p>
              </div>
            </div>
          )
        )}
      </div>

      {/* Close panel */}
      <div className="instructions-footer">
        <button
          type="button"
          className="btn instructions-done"
          onClick={onClose}
        >
          {t("help.done")}
        </button>
      </div>
    </section>
  );
}
