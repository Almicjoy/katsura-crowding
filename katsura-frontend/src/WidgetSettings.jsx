import { useContext, useEffect, useRef, useId } from "react";
import { useTranslation } from "react-i18next";
import { X } from "lucide-react";
import { WidgetSettingsContext } from "./WidgetSettingsContext.js";

export default function WidgetSettings({ children }) {
  const { t, i18n } = useTranslation();
  const { open, close } = useContext(WidgetSettingsContext);
  const dialog = useRef(null);
  const id = useId();
  const ja = i18n.resolvedLanguage === "ja";
  useEffect(() => {
    const el = dialog.current;
    if (open && !el.open) el.showModal();
    if (!open && el.open) el.close();
  }, [open]);
  return <dialog ref={dialog} className="widget-settings-dialog" aria-labelledby={id}
    onCancel={close} onClose={close} onClick={e => { if (e.target === dialog.current) close(); }}>
    <div className="widget-settings-inner">
      <div className="widget-settings-head"><h2 id={id}>{ja ? "表示設定" : "Chart settings"}</h2>
        <button type="button" className="widget-settings-button" onClick={close} aria-label={t("Close")}><X size={20}/></button></div>
      {children}
      <div className="widget-settings-footer"><button type="button" className="btn primary" onClick={close}>{t("Done")}</button></div>
    </div>
  </dialog>;
}
