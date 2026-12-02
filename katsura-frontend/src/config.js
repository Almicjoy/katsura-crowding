export const API_BASE =
  import.meta.env.VITE_API_BASE ||
  "https://www.katsura-crowding-api-test.vercel.app";
export const DAY_ENDPOINT = "/api/history_day_cache"; // file name of your history_day function

// Replace SENSORS in src/config.js with this, and update CAMPUS to the centre of the pins.
export const CAMPUS = { lat: 34.9809, lon: 135.6798 };

export const SENSORS = [
  { id: "AMPM18-KJ008", name: "C Cluster: C1 Building Entrance", loc: [34.983057583684726, 135.67695960623746] },
  { id: "AMPM18-KJ009", name: "C Cluster: Main Entrance", loc: [34.982365611695265, 135.67769630947933] },
  { id: "AMPM18-KJ010", name: "C Cluster: ITS Lab", loc: [34.98256451490079, 135.67690280655785] },
  { id: "AMPM18-KJ011", name: "C Cluster: Cenatio Silva (Cafeteria)", loc: [34.983145597638725, 135.67798288938803] },
  { id: "AMPM18-KJ012", name: "B Cluster: Main Student Library", loc: [34.980936467837076, 135.68078092815006] },
  { id: "AMPM18-KJ013", name: "A Cluster: A4 Building Rear Entrance", loc: [34.9788878321967, 135.6822687797368] },
  { id: "AMPM18-KJ014", name: "A Cluster: P3P Parking Mae", loc: [34.979145821124455, 135.6831683957342] },
  { id: "AMPM18-KJ015", name: "B Cluster: Boulangerie Seri Bakery", loc: [34.9798260907664, 135.68112695453104] },
  { id: "AMPM18-KJ016", name: "B Cluster: Cafeteria Entrance", loc: [34.98149432442253, 135.68061977226762] },
  { id: "AMPM18-KJ017", name: "B Cluster: Cafeteria Exit", loc: [34.981525640697285, 135.68085379499442] },
];
export const PROFILE_ENDPOINT = "/api/weekday_profile";


export const SENSOR_HISTORY = {
  "AMPM18-KJ008": {
    originalName: "C-Cluster Office",
    periods: [
      { code: "KJ008-1", start: "2021-09-29", end: "2025-04-14", status: "operational" },
      { code: "KJ008-2", start: "2025-04-15", end: null, status: "operational" },
    ],
  },
  "AMPM18-KJ009": {
    originalName: "C1-1 Guard Room",
    periods: [
      { code: "KJ009-1", start: "2021-09-29", end: null, status: "operational" },
    ],
  },
  "AMPM18-KJ010": {
    originalName: "Backup unit",
    periods: [
      { code: "KJ010-1", start: "2021-09-30", end: "2022-11-30", status: "operational" },
      { code: "KJ010-2", start: "2022-12-01", end: "2024-12-20", status: "operational" },
      { code: null, start: "2024-12-21", end: "2025-05-20", status: "stopped" },
      { code: "KJ010-3", start: "2025-05-21", end: "2025-06-02", status: "operational" },
      { code: null, start: "2025-06-03", end: "2025-06-24", status: "stopped" },
      { code: "KJ010-4", start: "2025-06-25", end: null, status: "operational" },
    ],
  },
  "AMPM18-KJ011": {
    originalName: "B-Cluster Entrance",
    periods: [
      { code: "KJ011-1", start: "2021-09-29", end: "2025-04-14", status: "operational" },
      { code: "KJ011-2", start: "2025-04-15", end: null, status: "operational" },
      { code: null, start: "2026-05-01", end: "2026-06-21", status: "stopped" },
    ],
  },
  "AMPM18-KJ012": {
    originalName: "B-Cluster Library",
    periods: [
      { code: "KJ012-1", start: "2021-09-29", end: null, status: "operational" },
    ],
  },
  "AMPM18-KJ013": {
    originalName: "A-Cluster Lecture Room",
    periods: [
      { code: "KJ013-1", start: "2021-09-29", end: null, status: "operational" },
    ],
  },
  "AMPM18-KJ014": {
    originalName: "South West Corner of Building A4",
    periods: [
      { code: "KJ014-1", start: "2021-09-29", end: "2025-02-22", status: "operational" },
      { code: null, start: "2025-02-23", end: "2025-06-24", status: "stopped" },
      { code: "KJ014-2", start: "2025-06-25", end: null, status: "operational" },
    ],
  },
  "AMPM18-KJ015": {
    originalName: "Bakery",
    periods: [
      { code: "KJ015-1", start: "2021-09-29", end: null, status: "operational" },
    ],
  },
  "AMPM18-KJ016": {
    originalName: "Cafeteria entrance",
    periods: [
      { code: "KJ016-1", start: "2021-09-29", end: null, status: "operational" },
    ],
  },
  "AMPM18-KJ017": {
    originalName: "Inside the cafeteria",
    periods: [
      { code: "KJ017-1", start: "2021-09-29", end: null, status: "operational" },
    ],
  },
};

// Returns the applicable operational period on a given date.
// Stopped periods take precedence over overlapping operational periods.
export function getSensorPeriod(sensorId, date) {
  const periods = SENSOR_HISTORY[sensorId]?.periods ?? [];

  const matching = periods.filter(
    (p) => date >= p.start && (p.end === null || date <= p.end)
  );

  return matching.find((p) => p.status === "stopped")
    ?? matching.find((p) => p.status === "operational")
    ?? null;
}
