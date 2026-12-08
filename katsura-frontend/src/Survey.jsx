import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";

const FORM_ID = "1FAIpQLScU2ZbhWCi0iWpxQf8SrkZn0OopxQ14FeHZs0MaDCwGQ1qmrg";
const FORM_URL = `https://docs.google.com/forms/d/e/${FORM_ID}/viewform`;

export default function Survey() {
  const { t, i18n } = useTranslation();
  const dialog = useRef(null);
  const [opened, setOpened] = useState(false);

  const language = i18n.resolvedLanguage === "ja" ? "ja" : "en";

  const open = () => {
    setOpened(true);
    dialog.current.showModal();
  };

  const close = () => dialog.current.close();

  return (
    <div className="card survey-note">
      <div>
        <h2>{t("Help improve this app")}</h2>

        <p className="muted">
          {t("Your feedback helps the lab make the crowding information more accurate and more useful.")}
          {" "}
          {t("The survey is short and takes about a minute.")}
        </p>
      </div>

      <button className="btn primary" onClick={open}>
        {t("Give feedback")}
      </button>

      <dialog
        ref={dialog}
        className="survey"
        aria-labelledby="survey-title"
        onClick={(e) =>
          e.target === dialog.current && close()
        }
      >
        <div className="survey-head">
          <div>
            <h2 id="survey-title">
              {t("Cafeteria crowding survey")}
            </h2>

            <p
              className="muted"
              style={{ margin: "2px 0 0" }}
            >
              {t("Thank you for helping the lab improve this app.")}
            </p>
          </div>

          <button
            className="btn"
            onClick={close}
            aria-label={t("Close survey")}
          >
            {t("Close")}
          </button>
        </div>

        {opened && (
          <iframe
            className="survey-frame"
            title={t("Katsura Main Student Cafeteria crowding survey")}
            src={`${FORM_URL}?embedded=true&hl=${language}`}
          />
        )}

        <p className="muted survey-foot">
          {t("Form not loading?")}{" "}

          <a
            href={`${FORM_URL}?hl=${language}`}
            target="_blank"
            rel="noreferrer"
          >
            {t("Open the survey in a new tab")}
          </a>
        </p>
      </dialog>
    </div>
  );
}