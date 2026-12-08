import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import "./styles.css";
import "./i18n.js";

createRoot(document.getElementById("root")).render(<App />);
