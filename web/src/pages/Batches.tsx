// Batches (1.6.6, #192): the batches sent through /v1/batches, newest first, and one batch's detail (its lines, rate
// and estimated end, the problems found in its input file, its results for the person whose key made it, cancel).
// Who sees which batches follows the request log (the server decides); admins also change the batch settings here.
import { IconArrowLeft, IconClockPause, IconDownload, IconRefresh } from "@tabler/icons-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { HelpLink, HelpLinks } from "../components/HelpLink";
import { TimeOfDay } from "../components/TimeOfDay";
import { Notice, PageHeader } from "../components/ui";
import { useT, type Translator } from "../i18n/react";
import { api, errorText } from "../lib/api";
import { exact, when } from "../lib/format";
import { num } from "../lib/gateway";
import { requestsLink } from "../lib/requests";
import { usePoll } from "../lib/poll";
import type { BatchFileInfo, BatchRow, BatchSettings, BatchSettingsResponse, BatchesResponse } from "../lib/types";
import { useApi } from "../lib/useApi";

// Statuses in which a batch still changes (the page asks again) and may be cancelled.
const RUNNING = ["validating", "in_progress", "finalizing", "cancelling"];
const CANCELLABLE = ["validating", "in_progress"];
const POLL_MS = 5000;

const iso = (s: number | null | undefined) => (s ? new Date(s * 1000).toISOString() : null);
const ended = (b: BatchRow) => b.completed_at ?? b.failed_at ?? b.expired_at ?? b.cancelled_at;

function StatusChip({ status }: { status: string }) {
  const t = useT();
  return <span className={`chip batch-st batch-st-${status}`}>{t.maybe(`batches.status.${status}`, status)}</span>;
}

function Bar({ b }: { b: BatchRow }) {
  const { total, completed, failed } = b.request_counts;
  const share = total ? Math.min(100, ((completed + failed) * 100) / total) : 0;
  return <span className="bar batch-bar" aria-hidden="true"><span style={{ width: `${share}%` }} /></span>;
}

function who(t: Translator, b: BatchRow): { main: string; sub: string | null } {
  const key = b.key.name ?? t("batches.deletedKey");
  if (b.team) return { main: key, sub: t("batches.ofTeam", { name: b.team.title ?? b.team.name }) };
  return { main: key, sub: b.user ? b.user.username ?? t("batches.deleted") : null };
}

function rate(t: Translator, b: BatchRow): string {
  if (!b.progress) return "—";
  if (!b.progress.lines_per_minute) return t("batches.noRate");
  const per = t("batches.perMinute", { rate: num(b.progress.lines_per_minute) });
  return b.progress.estimated_end_at ? `${per} · ${t("batches.endsAround", { at: exact(iso(b.progress.estimated_end_at)) })}` : per;
}

// "20:00" for a Unix time on a time zone's clock (24-hour), as the run window is set.
function clockAt(at: number, tz: string): string {
  try {
    return new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: tz }).format(new Date(at * 1000));
  } catch {
    return new Date(at * 1000).toISOString().slice(11, 16);
  }
}

// Why a batch that may still start lines does not: the run window is closed. When it opens on the window's clock,
// and on the viewer's when that shows another time.
export function windowWait(t: Translator, b: BatchRow): string | null {
  if (!b.window_opens_at || !b.window_tz) return null;   // set only while waiting_for_window
  const there = clockAt(b.window_opens_at, b.window_tz);
  const here = clockAt(b.window_opens_at, localZone());
  return here === there ? t("batches.wait.opens", { time: there, tz: b.window_tz })
    : t("batches.wait.opensLocal", { time: there, tz: b.window_tz, local: here });
}

// ---------------------------------------------------------------- the list
export function BatchesPage() {
  const t = useT();
  const [search, setSearch] = useSearchParams();
  const everyone = search.get("everyone") === "true";
  const team = search.get("team");
  const q = new URLSearchParams();
  if (team) q.set("team", team);
  else if (everyone) q.set("everyone", "true");
  const path = `/batches?${q}`;
  const { data, error, reload } = useApi<BatchesResponse>(path);
  const admin = !!data?.is_admin;
  usePoll(reload, POLL_MS);

  const pickWhose = (all: boolean, name: string | null) => {
    const next = new URLSearchParams();
    if (name) next.set("team", name);
    else if (all) next.set("everyone", "true");
    setSearch(next);
  };

  return (
    <>
      <PageHeader index={t("batches.index")} title={t("batches.title")}
        lead={data ? (data.team ? t("batches.lead.team", { name: data.team.title ?? data.team.name })
          : data.everyone ? t("batches.lead.everyone") : t("batches.lead.mine")) : t("batches.lead.loading")}
        actions={<button type="button" className="btn" onClick={reload}><IconRefresh size={16} aria-hidden="true" /> {t("batches.refresh")}</button>} />
      <HelpLinks>
        <HelpLink page="how-to" anchor="send-a-batch">{t("batches.help.how")}</HelpLink>
        <HelpLink page="concepts" anchor="batches">{t("batches.help.what")}</HelpLink>
      </HelpLinks>
      {error && <Notice tone="error">{error}</Notice>}

      <div className="usage-controls req-whose">
        {admin && (
          <div className="segmented" role="group" aria-label={t("batches.whose")}>
            <button type="button" className={everyone || team ? "" : "on"} aria-pressed={!everyone && !team} onClick={() => pickWhose(false, null)}>{t("usage.mine")}</button>
            <button type="button" className={everyone && !team ? "on" : ""} aria-pressed={everyone && !team} onClick={() => pickWhose(true, null)}>{t("usage.everyone")}</button>
          </div>
        )}
        {(data?.teams.length ?? 0) > 0 && (
          <label className="field-inline small">{t("usage.team")}
            <select value={team ?? ""} aria-label={t("usage.team")} onChange={(e) => pickWhose(false, e.target.value || null)}>
              <option value="">{t("usage.teamNone")}</option>
              {data?.teams.map((x) => <option key={x.id} value={x.name}>{x.title}</option>)}
            </select>
          </label>
        )}
      </div>

      {data && <Rows key={path} path={path} first={data} />}
      {admin && <Settings />}
    </>
  );
}

// Keyed by the API path: another scope starts again from the newest page.
function Rows({ path, first }: { path: string; first: BatchesResponse }) {
  const t = useT();
  const [older, setOlder] = useState<BatchesResponse[]>([]);
  const [moreError, setMoreError] = useState<string | null>(null);
  const rows = [...first.batches, ...older.flatMap((p) => p.batches)];
  const next = older.length ? older[older.length - 1].next_before : first.next_before;
  const loadMore = async () => {
    if (!next) return;
    try {
      const page = await api<BatchesResponse>(`${path}&before=${next}`);
      setOlder((o) => [...o, page]);
      setMoreError(null);
    } catch (e) {
      setMoreError(errorText(e));
    }
  };
  return (
    <>
      {moreError && <Notice tone="error">{moreError}</Notice>}
      <div className="table-wrap">
        <table className="table batch-table">
          <thead>
            <tr>
              <th>{t("batches.col.batch")}</th><th>{t("batches.col.who")}</th><th>{t("batches.col.status")}</th>
              <th>{t("batches.col.progress")}</th><th>{t("batches.col.rate")}</th><th>{t("batches.col.created")}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((b) => {
              const w = who(t, b);
              const wait = windowWait(t, b);
              return (
                <tr key={b.id}>
                  <td data-label={t("batches.col.batch")}>
                    <div><Link to={`/batches/${b.id}`} className="mono batch-id">{b.id}</Link><div className="muted small mono">{b.model}</div></div>
                  </td>
                  <td data-label={t("batches.col.who")}><div>{w.main}{w.sub && <div className="muted small">{w.sub}</div>}</div></td>
                  <td data-label={t("batches.col.status")}>
                    <div><StatusChip status={b.status} />{wait && <div className="batch-wait small"><IconClockPause size={14} aria-hidden="true" /> {wait}</div>}</div>
                  </td>
                  <td data-label={t("batches.col.progress")}>
                    <div className="batch-lines">
                      <span className="num">{t("batches.done", { done: num(b.request_counts.completed + b.request_counts.failed), total: num(b.request_counts.total) })}</span>
                      <Bar b={b} />
                    </div>
                  </td>
                  <td data-label={t("batches.col.rate")} className="small">{rate(t, b)}</td>
                  <td data-label={t("batches.col.created")} title={exact(iso(b.created_at))}>{when(iso(b.created_at))}</td>
                </tr>
              );
            })}
            {rows.length === 0 && <tr><td colSpan={6} className="muted">{t("batches.none")}</td></tr>}
          </tbody>
        </table>
      </div>
      {next && (
        <div className="load-more">
          <button type="button" className="btn" onClick={() => void loadMore()}>{t("batches.older")}</button>
        </div>
      )}
    </>
  );
}

// ---------------------------------------------------------------- one batch
export function BatchDetailPage() {
  const t = useT();
  const { id = "" } = useParams();
  const { data, error, reload } = useApi<{ batch: BatchRow }>(`/batches/${encodeURIComponent(id)}`);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const b = data?.batch;
  usePoll(reload, POLL_MS);

  const cancel = async () => {
    if (!b || !window.confirm(t("batches.cancelQuestion", { id: b.id }))) return;
    setBusy(true);
    try {
      await api(`/batches/${encodeURIComponent(b.id)}/cancel`, { method: "POST" });
      setMessage({ tone: "ok", text: t("batches.cancelled") });
      reload();
    } catch (e) {
      setMessage({ tone: "error", text: errorText(e) });
    } finally {
      setBusy(false);
    }
  };

  const back = <p className="crumb"><Link to="/batches"><IconArrowLeft size={14} aria-hidden="true" /> {t("batches.back")}</Link></p>;
  if (!b) {
    return (
      <>
        {back}
        <PageHeader index={t("batches.index")} title={t("batches.title")} />
        {error ? <Notice tone="warn">{error}</Notice> : <p className="muted">{t("common.loading")}</p>}
      </>
    );
  }
  const w = who(t, b);
  const wait = windowWait(t, b);
  const { total, completed, failed } = b.request_counts;
  const over = !RUNNING.includes(b.status);
  const facts: [string, ReactNode][] = [
    [t("batches.field.status"), <StatusChip status={b.status} />],
    [t("batches.field.model"), <code>{b.model}</code>],
    [t("batches.field.endpoint"), <code>{b.endpoint}</code>],
    [t("batches.field.key"), <>{w.main}{b.key.prefix && <span className="mono muted"> {b.key.prefix}…</span>}</>],
    ...(b.team ? [[t("batches.field.team"), b.team.title ?? b.team.name] as [string, ReactNode]] : []),
    ...(b.user ? [[t("batches.field.person"), b.user.username ?? t("batches.deleted")] as [string, ReactNode]] : []),
    [t("batches.field.window"), b.completion_window],
    [t("batches.field.created"), exact(iso(b.created_at))],
    [over ? t("batches.field.ended") : t("batches.field.expires"), exact(iso(over ? ended(b) : b.expires_at))],
    [t("batches.field.tokens"), t("batches.tokens", { input: num(b.usage.input_tokens), output: num(b.usage.output_tokens) })],
    ...(b.metadata && Object.keys(b.metadata).length
      ? [[t("batches.field.metadata"), <span className="mono small">{Object.entries(b.metadata).map(([k, v]) => `${k}=${v}`).join(", ")}</span>] as [string, ReactNode]]
      : []),
  ];
  const scope = b.mine ? {} : b.team ? { team: b.team.name } : { admin: true };
  return (
    <>
      {back}
      <PageHeader index={t("batches.index")} title={b.id}
        actions={CANCELLABLE.includes(b.status) ? (
          <button type="button" className="btn btn-danger" disabled={busy} onClick={() => void cancel()}>{t("batches.cancel")}</button>
        ) : undefined} />
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      {wait && <Notice><strong>{wait}</strong> {t("batches.wait.detail")}</Notice>}

      <section className="panel">
        <dl className="facts batch-facts">
          {facts.map(([k, v]) => <div key={k} className="req-fact"><dt>{k}</dt><dd>{v}</dd></div>)}
        </dl>
        <p className="small"><Link to={requestsLink({ batch: b.id }, scope)}>{t("batches.requests")}</Link></p>
      </section>

      <section className="panel" aria-labelledby="batch-lines">
        <h2 id="batch-lines">{t("batches.counts.title")}</h2>
        <div className="batch-counts">
          <Count label={t("batches.counts.total")} value={total} />
          <Count label={t("batches.counts.completed")} value={completed} hint={t("batches.counts.completedHint")} />
          <Count label={t("batches.counts.failed")} value={failed} hint={t("batches.counts.failedHint")} />
          <Count label={over ? t("batches.counts.leftOver") : t("batches.counts.left")} value={Math.max(0, total - completed - failed)} />
        </div>
        <Bar b={b} />
        {!over && (
          <>
            <h3>{t("batches.rate.title")}</h3>
            {!b.progress ? <p className="muted small">{t("batches.rate.elsewhere")}</p>
              : b.progress.lines_per_minute ? (
                <p>{t("batches.rate.value", { rate: num(b.progress.lines_per_minute) })}
                  {b.progress.estimated_end_at && <> {t("batches.rate.end", { at: exact(iso(b.progress.estimated_end_at)) })}</>}</p>
              ) : <p className="muted small">{t("batches.rate.none")}</p>}
          </>
        )}
      </section>

      {b.errors && b.errors.data.length > 0 && (
        <section className="panel" aria-labelledby="batch-errors">
          <h2 id="batch-errors">{t("batches.errors.title")}</h2>
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>{t("batches.errors.line")}</th><th>{t("batches.errors.code")}</th><th>{t("batches.errors.message")}</th></tr></thead>
              <tbody>
                {b.errors.data.map((e, i) => (
                  <tr key={i}><td className="num">{e.line ?? "—"}</td><td><code>{e.code}</code></td><td>{e.message}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section className="panel" aria-labelledby="batch-files">
        <h2 id="batch-files">{t("batches.files.title")}</h2>
        {!b.mine && <Notice>{b.team ? t("batches.files.teamKey") : t("batches.files.notOwner")}</Notice>}
        <dl className="facts batch-facts">
          <div className="req-fact"><dt>{t("batches.files.output")}</dt>
            <dd><FileLine b={b} f={b.output_file} which="output" none={over ? t("batches.files.gone") : t("batches.files.notYet")} /></dd></div>
          <div className="req-fact"><dt>{t("batches.files.errors")}</dt>
            <dd><FileLine b={b} f={b.error_file} which="errors" none={over ? t("batches.files.none") : t("batches.files.notYet")} /></dd></div>
        </dl>
      </section>
    </>
  );
}

function Count({ label, value, hint }: { label: string; value: number; hint?: string }) {
  return (
    <div className="batch-count" title={hint}>
      <span className="muted small">{label}</span>
      <strong className="num">{num(value)}</strong>
    </div>
  );
}

function FileLine({ b, f, which, none }: { b: BatchRow; f: BatchFileInfo | null | undefined; which: "output" | "errors"; none: string }) {
  const t = useT();
  if (!f) return <span className="muted">{none}</span>;
  return (
    <span className="batch-file">
      <span>{t("batches.files.size", { lines: num(f.lines), size: t.bytes(f.bytes) })}</span>
      <span className="muted small">{f.kept ? t("batches.files.kept", { at: exact(iso(f.expires_at)) }) : t("batches.files.gone")}</span>
      {b.mine && f.kept && (
        <a className="btn btn-small" href={`/api/batches/${encodeURIComponent(b.id)}/${which}`} download>
          <IconDownload size={15} aria-hidden="true" /> {t("batches.files.download")}
        </a>
      )}
    </span>
  );
}

// ---------------------------------------------------------------- the batch settings (admins)
function localZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

// One click for the usual run windows (the "Any time" choice is no window).
type PresetKey = "batches.settings.preset.nights" | "batches.settings.preset.smallHours" | "batches.settings.preset.offHours";
const PRESETS: [PresetKey, string, string][] = [
  ["batches.settings.preset.nights", "20:00", "08:00"],
  ["batches.settings.preset.smallHours", "00:00", "06:00"],
  ["batches.settings.preset.offHours", "18:00", "09:00"],
];

// Every time zone name the browser knows, for the time zone field's suggestions (none where it cannot list them).
function zones(): string[] {
  try {
    return (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? [];
  } catch {
    return [];
  }
}

// The run window in words: when lines start, over midnight or not, and how many hours a day.
function windowWords(t: Translator, win: BatchSettings["run_window"]): string {
  if (!win) return t("batches.settings.anyTime");
  const mins = (x: string) => Number(x.slice(0, 2)) * 60 + Number(x.slice(3));
  const [a, b] = [mins(win.start), mins(win.end)];
  const hours = t.num(((b - a + 1440) % 1440) / 60, { maximumFractionDigits: 2 });
  return t(b < a ? "batches.settings.overnight" : "batches.settings.sameDay", { start: win.start, end: win.end, tz: win.tz, hours });
}

function Settings() {
  const t = useT();
  const { data, reload } = useApi<BatchSettingsResponse>("/batches/settings");
  const [draft, setDraft] = useState<BatchSettings | null>(null);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const s = draft ?? data?.settings ?? null;
  if (!data || !s) return null;
  const changed = draft !== null && JSON.stringify(draft) !== JSON.stringify(data.settings);
  const win = s.run_window;
  const setWin = (w: Partial<NonNullable<BatchSettings["run_window"]>>) =>
    setDraft({ ...s, run_window: { start: "20:00", end: "08:00", tz: localZone(), ...win, ...w } });
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!draft) return;
    setSaving(true);
    try {
      await api("/batches/settings", { method: "PUT", body: draft });
      setMessage({ tone: "ok", text: t("batches.settings.saved") });
      setDraft(null);
      reload();
    } catch (err) {
      setMessage({ tone: "error", text: errorText(err) });
    } finally {
      setSaving(false);
    }
  };
  const number = (k: "retention_days" | "storage_gb" | "max_window_days") => (e: { target: { value: string } }) =>
    setDraft({ ...s, [k]: Number(e.target.value) });
  return (
    <section className="panel req-settings" aria-labelledby="batch-settings-title">
      <h2 id="batch-settings-title">{t("batches.settings.title")}</h2>
      <p className="muted small">{t("batches.settings.lead")}</p>
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <form onSubmit={save} className="req-settings-form batch-settings">
        <div className="field">
          <label htmlFor="batch-retention">{t("batches.settings.retention")}</label>
          <input id="batch-retention" type="number" min={1} max={data.max_retention_days} value={s.retention_days} onChange={number("retention_days")} />
          <p className="field-hint">{t("batches.settings.retentionHint", { max: data.max_retention_days })}</p>
        </div>
        <div className="field">
          <label htmlFor="batch-storage">{t("batches.settings.storage")}</label>
          <input id="batch-storage" type="number" min={1} value={s.storage_gb} onChange={number("storage_gb")} />
          <p className="field-hint">{t("batches.settings.storageHint", { used: t.bytes(data.used_bytes) })}</p>
        </div>
        <div className="field">
          <label htmlFor="batch-window">{t("batches.settings.window")}</label>
          <input id="batch-window" type="number" min={1} max={30} value={s.max_window_days} onChange={number("max_window_days")} />
          <p className="field-hint">{t("batches.settings.windowHint")}</p>
        </div>
        <div className="field">
          <span className="field-label" id="batch-run-label">{t("batches.settings.runWindow")}</span>
          <div className="segmented" role="group" aria-labelledby="batch-run-label">
            <button type="button" className={win ? "" : "on"} aria-pressed={!win} onClick={() => setDraft({ ...s, run_window: null })}>{t("batches.settings.anyTimeChoice")}</button>
            <button type="button" className={win ? "on" : ""} aria-pressed={!!win} onClick={() => setWin({})}>{t("batches.settings.setHours")}</button>
          </div>
          <p className="field-hint">{t("batches.settings.runWindowHint")}</p>
        </div>
        {win && (
          <>
            <div className="batch-presets" role="group" aria-label={t("batches.settings.presets")}>
              <span className="muted small">{t("batches.settings.presets")}</span>
              {PRESETS.map(([key, start, end]) => (
                <button key={key} type="button" className="btn btn-small" aria-pressed={win.start === start && win.end === end}
                  onClick={() => setWin({ start, end })}>
                  {t(key, { start, end })}
                </button>
              ))}
            </div>
            <div className="batch-window">
              <TimeOfDay id="batch-from" label={t("batches.settings.from")} value={win.start} onChange={(start) => setWin({ start })} />
              <TimeOfDay id="batch-until" label={t("batches.settings.until")} value={win.end} onChange={(end) => setWin({ end })} />
              <div className="field batch-tz">
                <label htmlFor="batch-tz">{t("batches.settings.tz")}</label>
                <input id="batch-tz" list="batch-tz-list" value={win.tz} onChange={(e) => setWin({ tz: e.target.value })} autoComplete="off" spellCheck={false} />
                <datalist id="batch-tz-list">{zones().map((z) => <option key={z} value={z} />)}</datalist>
                <p className="field-hint">{t("batches.settings.tzHint")}
                  {win.tz !== localZone() && <> <button type="button" className="linkish" onClick={() => setWin({ tz: localZone() })}>{t("batches.settings.tzMine", { tz: localZone() })}</button></>}
                </p>
              </div>
            </div>
          </>
        )}
        <p className="batch-window-says" aria-live="polite">{windowWords(t, win)}{changed && <span className="muted"> {t("batches.settings.notSaved")}</span>}</p>
        <div className="row-gap">
          <button type="submit" className="btn btn-primary btn-small" disabled={!changed || saving}>{t("batches.settings.save")}</button>
          {changed && <button type="button" className="btn btn-quiet btn-small" onClick={() => setDraft(null)}>{t("common.cancel")}</button>}
        </div>
      </form>
    </section>
  );
}
