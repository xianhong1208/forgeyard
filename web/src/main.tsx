import "@fontsource/schibsted-grotesk/400.css";
import "@fontsource/schibsted-grotesk/500.css";
import "@fontsource/schibsted-grotesk/600.css";
import "@fontsource/schibsted-grotesk/700.css";
import "@fontsource/martian-mono/400.css";
import "@fontsource/martian-mono/500.css";
import "./styles.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";

import App from "./App";
import { applyHtmlLang } from "./i18n/lang";
import { AuthProvider } from "./auth";
import { ThemeSwitch } from "./components/ThemeSwitch";
import { initMode } from "./lib/mode";
import { initTheme } from "./lib/theme";

applyHtmlLang(); // before the first paint, so the browser picks CJK fonts for zh-TW at once
initTheme(); // preview only: ?theme=a|b|c (lib/theme.ts)
initMode(); // day or night; public/mode.js already set it before the first paint

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <App />
        <ThemeSwitch />
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
);
