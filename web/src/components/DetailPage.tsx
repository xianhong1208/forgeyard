// One layout for a thing's own page (machine, deployment; preview 2026-12-30): a header with the name, a coloured
// status pill, one primary action and the rest in a "⋯" menu; a row of summary tiles; links to the sections; the
// sections; and the settings at the bottom, each folded to one line that says its current value.
import { IconChevronDown } from "@tabler/icons-react";
import { type ReactNode, useEffect, useState } from "react";
import { useLocation } from "react-router";

import { useT } from "../i18n/react";
import { RowMenu, type RowMenuItem } from "./Menu";

export type PillTone = "ok" | "run" | "wait" | "warn" | "bad" | "off";

export function StatusPill({ tone, children, title }: { tone: PillTone; children: ReactNode; title?: string }) {
  return (
    <span className={`dp-pill dp-pill-${tone}`} data-testid="dp-status" data-tone={tone} title={title}>
      <span className="dp-pill-dot" aria-hidden="true" />{children}
    </span>
  );
}

export function DetailHeader({ eyebrow, mark, title, status, primary, menu, menuLabel, lead }: {
  eyebrow: string; mark?: ReactNode; title: string; status?: ReactNode; primary?: ReactNode;
  menu: RowMenuItem[]; menuLabel: string; lead?: ReactNode;
}) {
  return (
    <header className="page-header dp-header">
      <div className="dp-head-main">
        {mark}
        <div className="dp-head-text">
          <p className="eyebrow">{eyebrow}</p>
          <div className="dp-title-row">
            <h1>{title}</h1>
            {status}
          </div>
          {lead && <p className="lead dp-lead">{lead}</p>}
        </div>
      </div>
      {(primary || menu.length > 0) && (
        <div className="page-actions dp-actions">
          {primary}
          <RowMenu label={menuLabel} items={menu} buttonClass="btn dp-more" />
        </div>
      )}
    </header>
  );
}

export type Tile = { key: string; label: string; value: ReactNode; sub?: ReactNode; title?: string };

export function SummaryTiles({ tiles, label }: { tiles: Tile[]; label: string }) {
  return (
    <section className="dp-tiles" aria-label={label}>
      {tiles.map((x) => (
        <div key={x.key} className="dp-tile" data-tile={x.key} title={x.title}>
          <div className="dp-tile-k">{x.label}</div>
          <div className="dp-tile-v">{x.value}</div>
          {x.sub && <div className="dp-tile-sub">{x.sub}</div>}
        </div>
      ))}
    </section>
  );
}

// The first `limit` items of a long list, and a button that shows the rest (or hides them again).
export function useShowAll<T>(list: T[], limit = 5) {
  const [all, setAll] = useState(false);
  return { shown: all ? list : list.slice(0, limit), all, setAll, more: list.length > limit, total: list.length };
}

export function ShowAllButton({ all, setAll, total, controls }: { all: boolean; setAll: (v: boolean) => void; total: number; controls: string }) {
  const t = useT();
  return (
    <button type="button" className="btn btn-quiet btn-small dp-showall" aria-expanded={all} aria-controls={controls} onClick={() => setAll(!all)}>
      <IconChevronDown size={14} aria-hidden="true" className={all ? "lp-rot" : undefined} />
      {all ? t("common.detail.showFewer") : t("common.detail.showAll", { count: total })}
    </button>
  );
}

// The settings group at the bottom of the page.
export function SettingsGroup({ children }: { children: ReactNode }) {
  const t = useT();
  return (
    <section className="dp-settings" id="settings" aria-labelledby="settings-h">
      <h2 id="settings-h">{t("common.detail.settings")}</h2>
      {children}
    </section>
  );
}

// One setting, folded by default to a line with its name and current value. It opens itself when the address
// points at it or at a section inside it (a link to #update, #engine-images, #routing …), so old links still land.
const opensAt = (names: string, hash: string) => names.split(" ").includes(hash.replace(/^#/, ""));

export function Setting({ id, title, summary, anchors = [], children }: {
  id: string; title: string; summary: ReactNode; anchors?: string[]; children: ReactNode;
}) {
  const names = [id, ...anchors].join(" ");
  const { hash } = useLocation();
  const [open, setOpen] = useState(() => opensAt(names, hash));
  // A link inside the app (react-router) changes the location; a plain #anchor fires hashchange.
  const [seen, setSeen] = useState(hash);
  if (hash !== seen) {
    setSeen(hash);
    if (opensAt(names, hash)) setOpen(true);
  }
  useEffect(() => {
    const onHash = () => { if (opensAt(names, window.location.hash)) setOpen(true); };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [names]);
  return (
    <details className="panel dp-setting" id={id} open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <span className="dp-setting-title">{title}</span>
        <span className="dp-setting-value" data-testid={`setting-value-${id}`}>{summary}</span>
        <IconChevronDown size={16} aria-hidden="true" className="dp-setting-chev" />
      </summary>
      <div className="dp-setting-body">{children}</div>
    </details>
  );
}
