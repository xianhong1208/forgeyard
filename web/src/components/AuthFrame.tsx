import type { ReactNode } from "react";

import { useT } from "../i18n/react";
import { useDocumentTitle } from "../lib/title";
import { LangSwitch } from "./LangSwitch";
import { Mark } from "./Mark";
import { ModeToggle } from "./ModeToggle";

// Sign-in screens (Login, the code step, Register, SetPassword, Setup, the SSO callback): two columns. On the left a
// light warm panel with a small picture of machines and a deployment, the tagline and three points; on the right the
// form on the surface colour, with the language switch and the day/night button. Narrow screens: the panel is a thin
// band with the mark.
export function AuthFrame({ title, lead, children }: { title: string; lead?: ReactNode; children: ReactNode }) {
  useDocumentTitle(title);
  const t = useT();
  return (
    <div className="auth">
      <aside className="auth-panel" aria-label="Forgeyard">
        <div className="auth-brand">
          <Mark size={30} />
          <span>Forgeyard</span>
        </div>
        <MiniFleet />
        <div className="auth-pitch">
          <p className="auth-tagline">{t("common.appTagline")}</p>
          <ul className="auth-values">
            <li>{t("auth.frame.value1")}</li>
            <li>{t("auth.frame.value2")}</li>
            <li>{t("auth.frame.value3")}</li>
          </ul>
        </div>
      </aside>
      <main className="auth-main">
        <div className="auth-tools">
          <LangSwitch className="auth-langs" />
          <ModeToggle />
        </div>
        <div className="auth-card">
          <h1>{title}</h1>
          {lead && <div className="lead">{lead}</div>}
          {children}
        </div>
      </main>
    </div>
  );
}

// A small, still picture of what Forgeyard does: machines with their GPUs in use and a model being served. Only the
// bars breathe a little (none with reduced motion). Decorative: hidden from screen readers.
const MACHINES = [
  { name: "node-a", kind: "nv", gpus: [72, 64] },
  { name: "node-b", kind: "amd", gpus: [38] },
  { name: "cpu-1", kind: "cpu", gpus: [21] },
];

function MiniFleet() {
  const t = useT();
  return (
    <div className="mini-fleet" aria-hidden="true">
      {MACHINES.map((m, i) => (
        <div key={m.name} className={`mini-machine mini-${m.kind}`}>
          <div className="mini-head">
            <span className="mini-kind" />
            <span className="mini-name">{m.name}</span>
            <span className="mini-dot" />
          </div>
          {m.gpus.map((pct, g) => (
            <div key={g} className="mini-gpu">
              <span className="mini-label">{m.kind === "cpu" ? "CPU" : `GPU ${g}`}</span>
              <span className="mini-bar"><span style={{ width: `${pct}%`, animationDelay: `${(i + g) * 0.7}s` }} /></span>
              <span className="mini-pct">{pct}%</span>
            </div>
          ))}
          {i === 0 && (
            <div className="mini-deploy">
              <span className="mini-live" />
              <span className="mini-model">qwen3-8b</span>
              <span className="mini-state">{t("auth.frame.running")}</span>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
