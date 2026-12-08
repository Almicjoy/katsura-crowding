import i18n from "i18next";
import { initReactI18next } from "react-i18next";

import en from "./locales/en.json";
import ja from "./locales/ja.json";

const KEY = "katsura-language";

let saved;

try {
  saved = localStorage.getItem(KEY);
} catch {}

const initial = ["en", "ja"].includes(saved)
  ? saved
  : navigator.language.startsWith("ja")
    ? "ja"
    : "en";

i18n.use(initReactI18next).init({
  resources: {
    en: { translation: en },
    ja: { translation: ja },
  },
  lng: initial,
  fallbackLng: "en",
  supportedLngs: ["en", "ja"],
  keySeparator: false,
  nsSeparator: false,
  interpolation: {
    escapeValue: false,
  },
});

document.documentElement.lang = initial;

i18n.on("languageChanged", (lang) => {
  document.documentElement.lang = lang;

  try {
    localStorage.setItem(KEY, lang);
  } catch {}
});

// Translate sensor names
export function sensorName(sensor) {
  return sensor
    ? i18n.t(`sensor.${sensor.id}`, {
        defaultValue: sensor.name || sensor.id,
      })
    : "";
}

// Translate weekdays
export function weekdayName(day) {
  const days = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
  ];

  const value =
    typeof day === "number"
      ? days[day]
      : days.find(
          (d) => d.toLowerCase() === String(day).toLowerCase()
        ) || day;

  return value == null ? "" : i18n.t(String(value));
}

// Translate weather conditions
export function weatherName(value) {
  return value == null ? "" : i18n.t(String(value));
}

// Format dates according to the selected language
export function localizedDate(date) {
  if (!date) return "";

  const d = new Date(`${date}T00:00:00+09:00`);

  if (Number.isNaN(d.getTime())) return date;

  return new Intl.DateTimeFormat(
    i18n.resolvedLanguage === "ja" ? "ja-JP" : "en-US",
    {
      year: "numeric",
      month: "long",
      day: "numeric",
      weekday: "long",
      timeZone: "Asia/Tokyo",
    }
  ).format(d);
}

export default i18n;