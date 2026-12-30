// One layout for a thing's own page (machine, deployment; preview 2026-12-30): a header card with the name, a coloured
// status pill, the one big number, one primary action and the rest in a "⋯" menu, and a row of key figures; then tabs,
// each with one kind of content, the first an Overview (a verdict and four cards); settings fold to one line that says
// their current value.
import { IconArrowRight, IconChevronDown } from "@tabler/icons-react";
import { type KeyboardEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";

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

// The header card: name, kind and status pill, the one big number, one primary action and the "⋯" menu, an optional
// row of chips, then one row of small key figures. It stays above every tab.
export type Figure = { key: string; label: string; value: ReactNode; sub?: ReactNode; title?: string };

export function HeaderCard({ eyebrow, mark, title, status, primary, menu, menuLabel, lead, big, chips, figures, figuresLabel }: {
  eyebrow: string; mark?: ReactNode; title: string; status?: ReactNode; primary?: ReactNode;
  menu: RowMenuItem[]; menuLabel: string; lead?: ReactNode; big?: Figure | null; chips?: ReactNode; figures: Figure[]; figuresLabel: string;
}) {
  return (
    <header className="page-header dp-card">
      <div className="dp-card-top">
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
        {big && (
          <div className="dp-big" data-tile={big.key} title={big.title}>
            <div className="dp-tile-k">{big.label}</div>
            <div className="dp-tile-v">{big.value}</div>
            {big.sub && <div className="dp-tile-sub">{big.sub}</div>}
          </div>
        )}
        {(primary || menu.length > 0) && (
          <div className="page-actions dp-actions">
            {primary}
            <RowMenu label={menuLabel} items={menu} buttonClass="btn dp-more" />
          </div>
        )}
      </div>
      {chips && <div className="dp-card-chips">{chips}</div>}
      {figures.length > 0 && (
        <dl className="dp-figures" aria-label={figuresLabel}>
          {figures.map((x) => (
            <div key={x.key} className="dp-fig" data-tile={x.key} title={x.title ?? (typeof x.value === "string" ? x.value : undefined)}>
              <dt className="dp-tile-k">{x.label}</dt>
              <dd className="dp-tile-v">{x.value}</dd>
              {x.sub && <dd className="dp-tile-sub">{x.sub}</dd>}
            </div>
          ))}
        </dl>
      )}
    </header>
  );
}

// ---------------------------------------------------------------- tabs
// Each tab shows one kind of content. The tab is in the address (?tab=memory; none for the first), so back and forward
// move between tabs, and a link to a section (#update, #routing …) opens the tab that holds it.
export type TabDef = { key: string; label: string; anchors?: string[] };

export function tabForHash(tabs: TabDef[], hash: string): string | null {
  const name = hash.replace(/^#/, "");
  if (!name) return null;
  return tabs.find((x) => x.key === name || (x.anchors ?? []).includes(name))?.key ?? null;
}

export function useTabs(tabs: TabDef[]) {
  const location = useLocation();
  const navigate = useNavigate();
  const first = tabs[0]?.key ?? "";
  const asked = new URLSearchParams(location.search).get("tab");
  const active = tabForHash(tabs, location.hash) ?? (asked && tabs.some((x) => x.key === asked) ? asked : first);
  const hrefOf = (key: string) => {
    const q = new URLSearchParams(location.search);
    if (key === first) q.delete("tab"); else q.set("tab", key);
    const s = q.toString();
    return s ? `?${s}` : location.pathname;
  };
  const select = (key: string) => {
    if (key !== active) navigate(hrefOf(key));
  };
  // A link to a section inside a tab: once that tab shows, bring the section into view.
  const { hash } = location;
  const known = !!tabForHash(tabs, hash);
  useEffect(() => {
    if (!known) return;
    const frame = window.requestAnimationFrame(() => document.getElementById(hash.slice(1))?.scrollIntoView?.({ block: "start" }));
    return () => window.cancelAnimationFrame(frame);
  }, [hash, known]);
  return { active, select, hrefOf };
}

export function TabBar({ tabs, active, onSelect, label, idPrefix }: {
  tabs: TabDef[]; active: string; onSelect: (key: string) => void; label: string; idPrefix: string;
}) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const move = (e: KeyboardEvent<HTMLDivElement>) => {
    const i = tabs.findIndex((x) => x.key === active);
    const next = e.key === "ArrowRight" ? (i + 1) % tabs.length : e.key === "ArrowLeft" ? (i - 1 + tabs.length) % tabs.length
      : e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : -1;
    if (next < 0) return;
    e.preventDefault();
    onSelect(tabs[next].key);
    refs.current[tabs[next].key]?.focus();
  };
  return (
    <div className="dp-tabs" role="tablist" aria-label={label} onKeyDown={move}>
      {tabs.map((x) => (
        <button key={x.key} type="button" role="tab" id={`${idPrefix}-tab-${x.key}`} aria-controls={`${idPrefix}-panel-${x.key}`}
          aria-selected={x.key === active} tabIndex={x.key === active ? 0 : -1} className="dp-tab" data-tab={x.key}
          ref={(el) => { refs.current[x.key] = el; }} onClick={() => onSelect(x.key)}>
          {x.label}
        </button>
      ))}
    </div>
  );
}

// Every panel stays mounted (its data keeps polling, links into it keep working); the others are hidden.
export function TabPanel({ tab, active, idPrefix, children }: { tab: string; active: string; idPrefix: string; children: ReactNode }) {
  return (
    <div role="tabpanel" id={`${idPrefix}-panel-${tab}`} aria-labelledby={`${idPrefix}-tab-${tab}`} hidden={tab !== active}
      tabIndex={0} className="dp-panel" data-panel={tab}>
      {children}
    </div>
  );
}

// ---------------------------------------------------------------- the Overview tab
// A one-line verdict with its reasons, then a 2 × 2 grid of cards, each with a status chip, a small chart and one or two
// plain sentences that read the data.
export type Tone = "good" | "neutral" | "bad";
export type VerdictTone = "good" | "off" | "warn" | "bad";
export type CardTone = { key: string; title: string; tone: Tone };

export function ToneChip({ tone }: { tone: Tone }) {
  const t = useT();
  return <span className={`dp-chip dp-chip-${tone}`} data-testid="ov-chip" data-tone={tone}>{t(`common.detail.tone.${tone}`)}</span>;
}

export function Verdict({ tone, label, text, cards }: { tone: VerdictTone; label: string; text: ReactNode; cards: CardTone[] }) {
  const t = useT();
  const groups = (["bad", "neutral", "good"] as const).map((x) => [x, cards.filter((c) => c.tone === x)] as const).filter(([, l]) => l.length);
  return (
    <section className={`panel dp-verdict dp-verdict-${tone}`} aria-label={t("common.detail.verdict")} data-testid="ov-verdict" data-tone={tone}>
      <div className="dp-verdict-k">
        <span className="dp-verdict-small">{t("common.detail.verdict")}</span>
        <strong className="dp-verdict-label">{label}</strong>
      </div>
      <div className="dp-verdict-body">
        <p className="dp-verdict-text" data-testid="ov-verdict-text">{text}</p>
        <p className="dp-verdict-reasons">
          {groups.map(([x, l]) => (
            <span key={x} className="dp-verdict-group"><span className={`dp-verdict-word dp-tone-${x}`}>{t(`common.detail.tone.${x}`)}</span>{" "}
              {l.map((c) => c.title).join(t("common.detail.listSep"))}</span>
          ))}
        </p>
      </div>
    </section>
  );
}

export function OverviewCard({ id, title, tone, tab, tabLabel, href, visual, children }: {
  id: string; title: string; tone: Tone; tab: string; tabLabel: string; href: string; visual?: ReactNode; children: ReactNode;
}) {
  const t = useT();
  return (
    <section className="panel dp-ovcard" data-card={id} aria-labelledby={`ov-${id}`}>
      <div className="dp-ovcard-head">
        <h2 id={`ov-${id}`}>{title}</h2>
        <ToneChip tone={tone} />
      </div>
      {visual && <div className="dp-ovcard-visual">{visual}</div>}
      <div className="dp-ovcard-text">{children}</div>
      <Link to={href} className="dp-ovcard-link" data-tab-link={tab} aria-label={t("common.detail.openTab", { tab: tabLabel })}>
        {tabLabel} <IconArrowRight size={14} aria-hidden="true" />
      </Link>
    </section>
  );
}

// A row of small vertical bars (one per GPU): how full each is; a card Forgeyard may not use is drawn hatched.
export function MiniBars({ bars, label }: { bars: { key: string; name: string; used: number; off?: boolean }[]; label: string }) {
  return (
    <div className="dp-minibars" role="img" aria-label={label}>
      {bars.map((b) => (
        <span key={b.key} className={`dp-minibar${b.off ? " dp-minibar-off" : ""}`} title={`${b.name} · ${Math.round(b.used * 100)}%`}>
          <span className="dp-minibar-track"><span className="dp-minibar-fill" style={{ height: `${Math.round(Math.max(0, Math.min(1, b.used)) * 100)}%` }} /></span>
          <span className="dp-minibar-name">{b.name}</span>
        </span>
      ))}
    </div>
  );
}

// One horizontal bar: the parts in order (a share each), the rest free.
export function Meter({ parts, label }: { parts: { share: number; kind: "fy" | "other" | "warn" }[]; label: string }) {
  return (
    <span className="dp-meter" role="img" aria-label={label}>
      {parts.map((p, i) => <span key={i} className={`dp-meter-${p.kind}`} style={{ width: `${(Math.max(0, Math.min(1, p.share)) * 100).toFixed(2)}%` }} />)}
    </span>
  );
}

// A small line chart of one series (oldest first).
export function Sparkline({ values, label }: { values: number[]; label: string }) {
  const w = 240;
  const h = 44;
  const max = Math.max(1, ...values);
  const step = values.length > 1 ? w / (values.length - 1) : w;
  const pts = values.map((v, i) => `${(i * step).toFixed(1)},${(h - 3 - (v / max) * (h - 6)).toFixed(1)}`).join(" ");
  return (
    <svg className="dp-spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" role="img" aria-label={label}>
      <polyline points={pts} fill="none" vectorEffect="non-scaling-stroke" />
    </svg>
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
