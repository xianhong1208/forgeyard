// Fine-tuning (1.8.1, #581): one page with the tabs Jobs and Datasets, the new-job form (started from a dataset, or
// again from a job), and a job's page with its loss curve, events, hyperparameters and estimate, cancel and "deploy
// the adapter". What each person sees and may do is the training API's (forgeyard/training/access.py): admins every
// job and dataset, a team's operators and managers the team's, everyone else their own.
import { IconArrowLeft, IconChartLine, IconClockPause, IconDownload, IconPlus, IconRefresh, IconRepeat, IconRocket, IconSearch, IconTrash, IconUpload } from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router";

import { useAuth } from "../auth";
import { clockAt, PRESETS } from "./Batches";
import { MetricCharts, SystemCharts } from "../components/LossChart";
import { TimeOfDay } from "../components/TimeOfDay";
import { TimeZonePick, browserZone } from "../components/TimeZonePick";
import { Notice, PageHeader } from "../components/ui";
import { useT, type Translator } from "../i18n/react";
import { api, ApiError, errorText, notifyUnauthorized } from "../lib/api";
import { exact, when } from "../lib/format";
import { usePoll } from "../lib/poll";
import {
  type HubMapping, type HubPreview, type SkippedReport,
  autoValue, canCompare, checkHp, COMPARE_MAX, COMPARE_MIN, compareHref, emptyJobForm, fillDefaults, finalLosses, formFromJob, HP_NAMES,
  isFinished, jobBody, jobName, latestMetrics, lossPoints, pace, seqOf, SEED_MAX, SUFFIX_RE, systemPoints, VLLM_RANKS,
  type DatasetRows, type DatasetsResponse, type EventsResponse, type FormProblems, type HpName, type JobEvent, type JobForm,
  type EstimatePart, type JobsResponse, type SystemResponse, type JobStatus, type Trainer, type TrainersResponse, type TrainingDataset, type TrainingJob,
} from "../lib/training";
import type { CatalogResponse, TeamsResponse, User } from "../lib/types";
import { useApi } from "../lib/useApi";

const POLL_MS = 5000;
const SYSTEM_POLL_MS = 15000;   // the server writes a system sample every 15 s at most (#603)
const EVENT_PAGES = 50;      // at most 5,000 events read when a job's page opens (100 a page)
const iso = (s: number | null | undefined) => (s ? new Date(s * 1000).toISOString() : null);
const TONE: Record<JobStatus, string> = {
  queued: "wait", pending_approval: "wait", running: "run", succeeded: "ok", failed: "bad", cancelled: "off",
};

// Who may make datasets and jobs: admins, and operators of the shared pool or of a team (the API's can_run_workloads).
const canTrain = (u: User | null) => u?.role === "admin" || !!u?.is_operator;

export function JobStatusChip({ status }: { status: JobStatus }) {
  const t = useT();
  return <span className={`chip chip-tone-${TONE[status] ?? "off"} ft-status`}>{t.maybe(`training.status.${status}`, status)}</span>;
}

function owner(t: Translator, x: { team: { name: string; title: string | null } | null; created_by: string }): ReactNode {
  return x.team ? <>{x.created_by}<div className="muted small">{t("training.ofTeam", { name: x.team.title || x.team.name })}</div></> : x.created_by;
}

function Tabs({ current }: { current: "jobs" | "datasets" }) {
  const t = useT();
  return (
    <div className="tabs" role="tablist" aria-label={t("training.tabs")}>
      <Link to="/fine-tuning" role="tab" aria-selected={current === "jobs"} className={current === "jobs" ? "on" : ""}>{t("training.tab.jobs")}</Link>
      <Link to="/fine-tuning?tab=datasets" role="tab" aria-selected={current === "datasets"} className={current === "datasets" ? "on" : ""}>{t("training.tab.datasets")}</Link>
    </div>
  );
}

// ---------------------------------------------------------------- the page: Jobs and Datasets
export function FineTuningPage() {
  const t = useT();
  const { user } = useAuth();
  const [search] = useSearchParams();
  const tab = search.get("tab") === "datasets" ? "datasets" : "jobs";
  const may = canTrain(user);
  const settings = useApi<TrainingSettings>("/training/settings");
  return (
    <>
      <PageHeader index={t("training.index")} title={t("training.title")} lead={t("training.lead")}
        actions={may && tab === "jobs" ? <Link className="btn btn-primary" to="/fine-tuning/new"><IconPlus size={16} aria-hidden="true" /> {t("training.newJob")}</Link> : undefined} />
      <WindowBanner settings={settings.data} />
      <Tabs current={tab} />
      {tab === "jobs" ? <JobsTab may={may} /> : <DatasetsTab may={may} />}
      {tab === "jobs" && user?.role === "admin" && settings.data && <WindowSettings saved={settings.data} onSaved={settings.reload} />}
    </>
  );
}

// ---------------------------------------------------------------- the training window (#580)
type RunWindow = { start: string; end: string; tz: string };
type TrainingSettings = { run_window: RunWindow | null; open: boolean; opens_at: number | null };

// While the window is closed: when training runs and when it next opens (also on the viewer's clock when that differs).
// Nothing when there is no window or it is open.
function WindowBanner({ settings }: { settings: TrainingSettings | null }) {
  const t = useT();
  const win = settings?.run_window;
  if (!settings || !win || settings.open || settings.opens_at === null) return null;
  const there = clockAt(settings.opens_at, win.tz);
  const here = clockAt(settings.opens_at, browserZone());
  const vars = { start: win.start, end: win.end, tz: win.tz, time: there };
  return (
    <Notice><span className="ft-wait"><IconClockPause size={16} aria-hidden="true" />
      {here === there ? t("training.window.closed", vars) : t("training.window.closedLocal", { ...vars, local: here })}</span></Notice>
  );
}

function windowSays(t: Translator, win: RunWindow | null): string {
  if (!win) return t("training.window.anyTime");
  const mins = (x: string) => Number(x.slice(0, 2)) * 60 + Number(x.slice(3));
  const [a, b] = [mins(win.start), mins(win.end)];
  const hours = t.num(((b - a + 1440) % 1440) / 60, { maximumFractionDigits: 2 });
  return t(b < a ? "training.window.overnight" : "training.window.sameDay", { start: win.start, end: win.end, tz: win.tz, hours });
}

// Admins: the training window, edited as the Batches page edits batches' run window.
function WindowSettings({ saved, onSaved }: { saved: TrainingSettings; onSaved: () => void }) {
  const t = useT();
  const [draft, setDraft] = useState<{ run_window: RunWindow | null } | null>(null);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const win = draft ? draft.run_window : saved.run_window;
  const changed = draft !== null && JSON.stringify(draft.run_window) !== JSON.stringify(saved.run_window);
  const setWin = (w: Partial<RunWindow>) => setDraft({ run_window: { start: "20:00", end: "08:00", tz: browserZone(), ...win, ...w } });
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!draft) return;
    setBusy(true);
    try {
      await api("/training/settings", { method: "PUT", body: draft });
      setMessage({ tone: "ok", text: t("training.window.saved") });
      setDraft(null);
      onSaved();
    } catch (err) {
      setMessage({ tone: "error", text: errorText(err) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel req-settings ft-window" aria-labelledby="ft-window-title">
      <h2 id="ft-window-title">{t("training.window.title")}</h2>
      <p className="muted small">{t("training.window.lead")}</p>
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <form onSubmit={(e) => void save(e)} className="req-settings-form batch-settings">
        <div className="field">
          <span className="field-label" id="ft-window-label">{t("training.window.when")}</span>
          <div className="segmented" role="group" aria-labelledby="ft-window-label">
            <button type="button" className={win ? "" : "on"} aria-pressed={!win} onClick={() => setDraft({ run_window: null })}>{t("batches.settings.anyTimeChoice")}</button>
            <button type="button" className={win ? "on" : ""} aria-pressed={!!win} onClick={() => setWin({})}>{t("batches.settings.setHours")}</button>
          </div>
        </div>
        {win && (
          <>
            <div className="batch-presets" role="group" aria-label={t("batches.settings.presets")}>
              <span className="muted small">{t("batches.settings.presets")}</span>
              {PRESETS.map(([key, start, end]) => (
                <button key={key} type="button" className="btn btn-small" aria-pressed={win.start === start && win.end === end}
                  onClick={() => setWin({ start, end })}>{t(key, { start, end })}</button>
              ))}
            </div>
            <div className="batch-window">
              <TimeOfDay id="ft-window-from" label={t("batches.settings.from")} value={win.start} onChange={(start) => setWin({ start })} />
              <TimeOfDay id="ft-window-until" label={t("batches.settings.until")} value={win.end} onChange={(end) => setWin({ end })} />
              <div className="field batch-tz">
                <label htmlFor="ft-window-tz">{t("batches.settings.tz")}</label>
                <TimeZonePick id="ft-window-tz" value={win.tz} onChange={(tz) => setWin({ tz })} />
                <p className="field-hint">{t("batches.settings.tzHint")}</p>
              </div>
            </div>
          </>
        )}
        <p className="batch-window-says" aria-live="polite">{windowSays(t, win)}{changed && <span className="muted"> {t("batches.settings.notSaved")}</span>}</p>
        <div className="row-gap">
          <button type="submit" className="btn btn-primary btn-small" disabled={!changed || busy}>{t("batches.settings.save")}</button>
          {changed && <button type="button" className="btn btn-quiet btn-small" onClick={() => setDraft(null)}>{t("common.cancel")}</button>}
        </div>
      </form>
    </section>
  );
}

function JobsTab({ may }: { may: boolean }) {
  const t = useT();
  const { data, error, reload } = useApi<JobsResponse>("/training/jobs");
  const sets = useApi<DatasetsResponse>("/training/datasets");
  const [older, setOlder] = useState<TrainingJob[]>([]);
  const [more, setMore] = useState<boolean | null>(null);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  // #599: the jobs ticked for comparing, in the order they were ticked (the first is the baseline).
  const [picked, setPicked] = useState<string[]>([]);
  const navigate = useNavigate();
  usePoll(reload, POLL_MS);
  const first = data?.data ?? [];
  const seen = new Set(first.map((j) => j.id));
  const rows = [...first, ...older.filter((j) => !seen.has(j.id))];
  const hasMore = more ?? data?.has_more ?? false;
  const names = new Map((sets.data?.datasets ?? []).map((d) => [d.id, d.name]));

  const loadMore = async () => {
    const last = rows[rows.length - 1];
    if (!last) return;
    try {
      const page = await api<JobsResponse>(`/training/jobs?after=${encodeURIComponent(last.id)}`);
      setOlder((o) => [...o, ...page.data]);
      setMore(page.has_more);
    } catch (e) {
      setMessage({ tone: "error", text: errorText(e) });
    }
  };
  const cancel = async (j: TrainingJob) => {
    if (!window.confirm(t("training.cancelQuestion", { name: jobName(j) }))) return;
    try {
      await api(`/training/jobs/${encodeURIComponent(j.id)}/cancel`, { method: "POST" });
      setMessage({ tone: "ok", text: t("training.cancelled", { name: jobName(j) }) });
      reload();
    } catch (e) {
      setMessage({ tone: "error", text: errorText(e) });
    }
  };

  const pick = (id: string, on: boolean) => setPicked((had) => (on ? [...had.filter((x) => x !== id), id] : had.filter((x) => x !== id)));
  const ready = canCompare(picked.length);
  const pickedSays = picked.length === 0 ? t("training.compare.pickHint", { min: COMPARE_MIN, max: COMPARE_MAX })
    : picked.length > COMPARE_MAX ? t("training.compare.tooMany", { count: t.num(picked.length), max: COMPARE_MAX })
      : picked.length < COMPARE_MIN ? t("training.compare.oneMore", { min: COMPARE_MIN })
        : t("training.compare.picked", { count: t.num(picked.length) });

  return (
    <>
      <div className="ft-bar">
        <p className="muted small">{t("training.jobs.lead")}</p>
        <div className="ft-bar-actions">
          {rows.length > 1 && (
            <>
              <span className="muted small ft-picked" aria-live="polite">{pickedSays}</span>
              <button type="button" className="btn btn-small" disabled={!ready} onClick={() => navigate(compareHref(picked))}>
                <IconChartLine size={15} aria-hidden="true" /> {t("training.compare.button")}</button>
            </>
          )}
          <button type="button" className="btn btn-small" onClick={reload}><IconRefresh size={15} aria-hidden="true" /> {t("training.refresh")}</button>
        </div>
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      {data && (
        <div className="table-wrap">
          <table className="table ft-table">
            <thead>
              <tr>
                <th className="ft-pick"><span className="sr-only">{t("training.compare.col")}</span></th>
                <th>{t("training.col.job")}</th><th>{t("training.col.status")}</th><th>{t("training.col.dataset")}</th>
                <th>{t("training.col.by")}</th><th>{t("training.col.created")}</th><th>{t("training.col.finished")}</th><th><span className="sr-only">{t("training.col.actions")}</span></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((j) => (
                <tr key={j.id}>
                  <td className="ft-pick">
                    <label className="ft-pick-box">
                      <input type="checkbox" checked={picked.includes(j.id)} onChange={(e) => pick(j.id, e.target.checked)}
                        aria-label={t("training.compare.tick", { name: jobName(j) })} />
                      <span className="ft-pick-text" aria-hidden="true">{t("training.compare.col")}</span>
                    </label>
                  </td>
                  <td data-label={t("training.col.job")}>
                    <div><Link to={`/fine-tuning/${encodeURIComponent(j.id)}`} className="ft-job-link">{jobName(j)}</Link>
                      <div className="muted small mono">{j.model}{j.fine_tuned_model ? ` → ${j.fine_tuned_model}` : ""}</div></div>
                  </td>
                  <td data-label={t("training.col.status")}><JobStatusChip status={j.status} /></td>
                  <td data-label={t("training.col.dataset")}>{j.training_file ? (names.get(j.training_file) ?? <span className="mono small">{j.training_file}</span>) : "—"}</td>
                  <td data-label={t("training.col.by")}><div>{owner(t, j)}</div></td>
                  <td data-label={t("training.col.created")} title={exact(iso(j.created_at))}>{when(iso(j.created_at))}</td>
                  <td data-label={t("training.col.finished")} title={exact(iso(j.finished_at))}>{j.finished_at ? when(iso(j.finished_at)) : "—"}</td>
                  <td className="cell-actions">
                    {!isFinished(j.status) && <button type="button" className="btn btn-small btn-danger" onClick={() => void cancel(j)}>{t("training.cancel")}</button>}
                  </td>
                </tr>
              ))}
              {rows.length === 0 && <tr><td colSpan={8} className="muted">{may ? t("training.jobs.none") : t("training.jobs.noneViewer")}</td></tr>}
            </tbody>
          </table>
        </div>
      )}
      {hasMore && <div className="load-more"><button type="button" className="btn" onClick={() => void loadMore()}>{t("training.older")}</button></div>}
    </>
  );
}

// ---------------------------------------------------------------- datasets
function DatasetsTab({ may }: { may: boolean }) {
  const t = useT();
  const { data, error, reload } = useApi<DatasetsResponse>("/training/datasets");
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [how, setHow] = useState<"upload" | "hub">("upload");

  const remove = async (d: TrainingDataset) => {
    if (!window.confirm(t("training.ds.deleteQuestion", { name: d.name }))) return;
    try {
      await api(`/training/datasets/${encodeURIComponent(d.id)}`, { method: "DELETE" });
      setMessage({ tone: "ok", text: t("training.ds.deleted", { name: d.name }) });
      reload();
    } catch (e) {
      setMessage({ tone: "error", text: errorText(e) });
    }
  };
  return (
    <>
      {may && (
        <div className="segmented ft-add-how" role="group" aria-label={t("training.ds.addHow")}>
          {(["upload", "hub"] as const).map((m) => (
            <button key={m} type="button" className={how === m ? "on" : ""} aria-pressed={how === m} onClick={() => setHow(m)}>{t(`training.ds.how.${m}`)}</button>
          ))}
        </div>
      )}
      {may && how === "upload" && <UploadPanel onDone={(d) => { setMessage({ tone: "ok", text: t("training.ds.uploaded", { name: d.name, rows: t.num(d.rows) }) }); reload(); }} />}
      {may && how === "hub" && <HubImportPanel onDone={(d) => { setMessage({ tone: "ok", text: d.report?.skipped?.rows ? t("training.hub.importedSkipped", { name: d.name, rows: t.num(d.rows), skipped: t.num(d.report.skipped.rows) }) : t("training.hub.imported", { name: d.name, rows: t.num(d.rows) }) }); reload(); }} />}
      {error && <Notice tone="error">{error}</Notice>}
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      {data && (
        <div className="table-wrap">
          <table className="table ft-table">
            <thead>
              <tr>
                <th>{t("training.ds.col.name")}</th><th>{t("training.ds.col.format")}</th><th>{t("training.ds.col.rows")}</th>
                <th>{t("training.ds.col.size")}</th><th>{t("training.col.by")}</th><th>{t("training.col.created")}</th><th><span className="sr-only">{t("training.col.actions")}</span></th>
              </tr>
            </thead>
            <tbody>
              {data.datasets.map((d) => (
                <DatasetRow key={d.id} d={d} may={may} open={open === d.id} onToggle={() => setOpen(open === d.id ? null : d.id)} onDelete={() => void remove(d)} />
              ))}
              {data.datasets.length === 0 && <tr><td colSpan={7} className="muted">{may ? t("training.ds.none") : t("training.ds.noneViewer")}</td></tr>}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function DatasetRow({ d, may, open, onToggle, onDelete }: { d: TrainingDataset; may: boolean; open: boolean; onToggle: () => void; onDelete: () => void }) {
  const t = useT();
  return (
    <>
      <tr>
        <td data-label={t("training.ds.col.name")}><div><strong className="ft-ds-name">{d.name}</strong>
          {d.source
            ? <div className="muted small mono ft-ds-source" title={d.source.commit}>{t("training.hub.from", { repo: d.source.repo, split: d.source.split, commit: d.source.commit.slice(0, 7) })}</div>
            : <div className="muted small mono">{d.filename}</div>}</div></td>
        <td data-label={t("training.ds.col.format")}><span className="chip">{t.maybe(`training.ds.format.${d.format}`, d.format)}</span></td>
        <td data-label={t("training.ds.col.rows")} className="num">{t.num(d.rows)}</td>
        <td data-label={t("training.ds.col.size")}>{t.bytes(d.bytes)}</td>
        <td data-label={t("training.col.by")}><div>{owner(t, d)}</div></td>
        <td data-label={t("training.col.created")} title={exact(iso(d.created_at))}>{when(iso(d.created_at))}</td>
        <td className="cell-actions">
          <button type="button" className="btn btn-small" aria-expanded={open} onClick={onToggle}>{open ? t("training.ds.hide") : t("training.ds.preview")}</button>
          {may && <Link className="btn btn-small" to={`/fine-tuning/new?dataset=${encodeURIComponent(d.id)}`}>{t("training.ds.train")}</Link>}
          <button type="button" className="btn btn-small btn-quiet" aria-label={t("training.ds.delete", { name: d.name })} onClick={onDelete}><IconTrash size={15} aria-hidden="true" /></button>
        </td>
      </tr>
      {open && <tr className="ft-preview-row"><td colSpan={7}><Preview d={d} /></td></tr>}
    </>
  );
}

// The rows a Hub import with "skip invalid rows" left out: how many, per reason, and where the first ones are.
function Skipped({ s }: { s: SkippedReport }) {
  const t = useT();
  if (s.rows === 0) return <p className="muted small">{t("training.ds.skippedNone")}</p>;
  const reasons = Object.entries(s.codes).map(([code, n]) => t("training.ds.skippedReason", { reason: t.maybe(`training.skipCode.${code}`, code), count: t.num(n) })).join(t("training.ds.skippedSep"));
  return (
    <div className="ft-skipped">
      <p className="small">{t("training.ds.skipped", { count: t.num(s.rows) })} {reasons}</p>
      {s.first.length > 0 && (
        <details>
          <summary className="small">{t("training.ds.skippedWhere", { count: t.num(s.first.length) })}</summary>
          <ul className="ft-skipped-list mono small">
            {s.first.map((x, i) => <li key={i}>{t("training.ds.skippedAt", { file: x.file, row: t.num(x.row), reason: t.maybe(`training.skipCode.${x.code}`, x.code) })}</li>)}
          </ul>
        </details>
      )}
    </div>
  );
}

// The first rows as the trainer reads them (an alpaca file after its conversion to chat).
function Preview({ d }: { d: TrainingDataset }) {
  const t = useT();
  const { data, error } = useApi<DatasetRows>(`/training/datasets/${encodeURIComponent(d.id)}/rows?limit=5`);
  const roles = d.report?.roles ?? {};
  return (
    <div className="ft-preview" aria-label={t("training.ds.previewOf", { name: d.name })} role="region">
      <p className="muted small">{t("training.ds.roles", { system: t.num(roles.system ?? 0), user: t.num(roles.user ?? 0), assistant: t.num(roles.assistant ?? 0) })}
        {d.format === "alpaca" && <> {t("training.ds.converted")}</>}</p>
      {d.source && <p className="muted small">{t("training.hub.sourceLine", { repo: d.source.repo, split: d.source.split, commit: d.source.commit, license: d.source.license ?? t("training.hub.noLicense") })}</p>}
      {d.report?.skipped && <Skipped s={d.report.skipped} />}
      {error && <Notice tone="error">{error}</Notice>}
      {!data && !error && <p className="muted small">{t("common.loading")}</p>}
      {data && (
        <ol className="ft-rows">
          {data.data.map((row, i) => (
            <li key={i}>
              {row.messages.map((m, k) => (
                <div key={k} className={`ft-msg ft-msg-${m.role}`}><span className="ft-role">{t.maybe(`training.role.${m.role}`, m.role)}</span><span className="ft-text">{m.content}</span></div>
              ))}
            </li>
          ))}
        </ol>
      )}
      {data?.has_more && <p className="muted small">{t("training.ds.firstOf", { shown: t.num(data.data.length), rows: t.num(d.rows) })}</p>}
    </div>
  );
}

type UploadPhase = "pick" | "sending" | "error";

function UploadPanel({ onDone }: { onDone: (d: TrainingDataset) => void }) {
  const t = useT();
  const { user } = useAuth();
  const teams = useApi<TeamsResponse>("/teams");
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [team, setTeam] = useState("");
  const [phase, setPhase] = useState<UploadPhase>("pick");
  const [sent, setSent] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const mine = (teams.data?.teams ?? []).filter((x) => user?.role === "admin" || x.my_role === "operator" || x.my_role === "manager");

  const send = (e: FormEvent) => {
    e.preventDefault();
    if (!file) {
      setError(t("training.ds.pickFile"));
      return;
    }
    const q = new URLSearchParams();
    if (name.trim()) q.set("name", name.trim());
    if (team) q.set("team", team);
    const req = new XMLHttpRequest();
    setPhase("sending");
    setSent(0);
    setError(null);
    req.open("POST", `/api/training/datasets${q.toString() ? `?${q}` : ""}`);
    req.setRequestHeader("X-Forgeyard", "1");
    req.setRequestHeader("Content-Type", "application/octet-stream");
    req.setRequestHeader("X-Filename", encodeURIComponent(file.name));
    req.upload.onprogress = (ev) => setSent(ev.loaded);
    req.onerror = () => { setPhase("error"); setError(t("training.ds.brokeOff")); };
    req.onload = () => {
      let body: { detail?: { code?: string; message?: string; reason?: string; line?: number } } & Partial<TrainingDataset>;
      try { body = JSON.parse(req.responseText || "{}"); } catch { body = {}; }
      if (req.status === 201 && body.id) {
        setPhase("pick");
        setFile(null);
        setName("");
        if (input.current) input.current.value = "";
        onDone(body as TrainingDataset);
        return;
      }
      if (req.status === 401) notifyUnauthorized(body.detail?.reason);
      setPhase("error");
      setError(errorText(new ApiError(req.status, body.detail ?? {})));
    };
    req.send(file);
  };
  const frac = file && file.size ? Math.min(1, sent / file.size) : 0;
  return (
    <section className="panel ft-upload" aria-labelledby="ft-upload-title">
      <h2 id="ft-upload-title">{t("training.ds.uploadTitle")}</h2>
      <p className="muted small">{t.rich("training.ds.uploadLead", { chat: <code>{'{"messages": [...]}'}</code>, alpaca: <code>{'{"instruction", "input", "output"}'}</code> })}</p>
      <form onSubmit={send} className="ft-upload-form">
        <div className="field">
          <label htmlFor="ft-file">{t("training.ds.file")}</label>
          <input id="ft-file" ref={input} type="file" accept=".jsonl,.json,application/jsonl,application/json" disabled={phase === "sending"}
            onChange={(e) => { setFile(e.target.files?.[0] ?? null); setError(null); setPhase("pick"); }} />
          {file && <p className="field-hint">{file.name} · {t.bytes(file.size)}</p>}
        </div>
        <div className="field">
          <label htmlFor="ft-name">{t("training.ds.name")}</label>
          <input id="ft-name" value={name} maxLength={120} placeholder={file ? file.name.replace(/\.[^.]+$/, "") : ""} onChange={(e) => setName(e.target.value)} />
        </div>
        {mine.length > 0 && (
          <div className="field">
            <label htmlFor="ft-ds-team">{t("teams.field.label")}</label>
            <select id="ft-ds-team" value={team} onChange={(e) => setTeam(e.target.value)}>
              <option value="">{t("training.form.noTeam")}</option>
              {mine.map((x) => <option key={x.id} value={x.name}>{x.title || x.name}</option>)}
            </select>
          </div>
        )}
        <div className="ft-upload-go">
          <button type="submit" className="btn btn-primary" disabled={phase === "sending"}><IconUpload size={16} aria-hidden="true" /> {t("training.ds.upload")}</button>
        </div>
      </form>
      {phase === "sending" && file && (
        <div className="upl-progress">
          <span className="bar bar-dl" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(frac * 100)} aria-label={t("training.ds.sending", { file: file.name })}>
            <span style={{ width: `${Math.round(frac * 100)}%` }} />
          </span>
          <small>{frac >= 1 ? t("training.ds.checking") : t("training.ds.sent", { sent: t.bytes(sent), size: t.bytes(file.size) })}</small>
        </div>
      )}
      {error && <Notice tone="error">{error}</Notice>}
    </section>
  );
}

// A dataset from the Hugging Face Hub (1.8.2, #611): the repository (and optional revision and split), then how its
// columns become chat messages with the first rows as the trainer will read them, then the import. The server pins
// the commit the revision is when the preview is made, and the import reads that commit.
const NONE = "";
const emptyMapping = (columns: string[]): HubMapping => ({ format: "messages", column: columns[0] ?? "messages", role_key: "role", content_key: "content" });

function HubImportPanel({ onDone }: { onDone: (d: TrainingDataset) => void }) {
  const t = useT();
  const { user } = useAuth();
  const teams = useApi<TeamsResponse>("/teams");
  const [repo, setRepo] = useState("");
  const [revision, setRevision] = useState("");
  const [split, setSplit] = useState("");
  const [seen, setSeen] = useState<HubPreview | null>(null);
  const [mapping, setMapping] = useState<HubMapping | null>(null);
  const [name, setName] = useState("");
  const [team, setTeam] = useState("");
  const [skip, setSkip] = useState(false);
  const [busy, setBusy] = useState<"look" | "import" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mine = (teams.data?.teams ?? []).filter((x) => user?.role === "admin" || x.my_role === "operator" || x.my_role === "manager");

  const look = async (over: { split?: string; mapping?: HubMapping | null; fresh?: boolean } = {}) => {
    if (!repo.trim()) {
      setError(t("training.hub.needRepo"));
      return;
    }
    setBusy("look");
    setError(null);
    const fresh = over.fresh ?? false;
    try {
      const p = await api<HubPreview>("/training/datasets/hub/preview", { method: "POST", body: {
        repo: repo.trim(),
        // Once looked at, the commit stays the one shown: a new split or mapping never moves it.
        revision: fresh ? (revision.trim() || null) : (seen?.commit ?? (revision.trim() || null)),
        split: (over.split ?? (fresh ? split : seen?.split ?? split)).trim() || null,
        mapping: fresh ? null : (over.mapping !== undefined ? over.mapping : mapping),
      } });
      setSeen(p);
      setMapping(p.mapping ?? emptyMapping(p.columns));
    } catch (e) {
      setError(errorText(e));
      if (fresh) setSeen(null);
    } finally {
      setBusy(null);
    }
  };
  const change = (m: HubMapping) => { setMapping(m); void look({ mapping: m }); };
  const save = async () => {
    if (!seen || !mapping) return;
    setBusy("import");
    setError(null);
    try {
      const d = await api<TrainingDataset>("/training/datasets/hub", { method: "POST", body: {
        repo: seen.repo, revision: seen.commit, split: seen.split, mapping, skip_invalid: skip,
        ...(name.trim() ? { name: name.trim() } : {}), ...(team ? { team } : {}),
      } });
      setSeen(null);
      setRepo(""); setRevision(""); setSplit(""); setName(""); setSkip(false);
      onDone(d);
    } catch (e) {
      setError(e instanceof ApiError && e.code === "too_many_invalid_rows" && typeof e.detail.skipped === "number" && typeof e.detail.total === "number"
        ? t("training.hub.tooManyInvalid", { skipped: t.num(e.detail.skipped), total: t.num(e.detail.total) })
        : errorText(e));
    } finally {
      setBusy(null);
    }
  };
  const bad = seen ? seen.rows.filter((r) => "error" in r).length : 0;
  return (
    <section className="panel ft-upload" aria-labelledby="ft-hub-title">
      <h2 id="ft-hub-title">{t("training.hub.title")}</h2>
      <p className="muted small">{t("training.hub.lead")}</p>
      <form className="ft-upload-form" onSubmit={(e) => { e.preventDefault(); void look({ fresh: true }); }}>
        <div className="field">
          <label htmlFor="ft-hub-repo">{t("training.hub.repo")}</label>
          <input id="ft-hub-repo" value={repo} maxLength={200} placeholder="databricks/databricks-dolly-15k" spellCheck={false} autoCapitalize="off"
            onChange={(e) => { setRepo(e.target.value); setSeen(null); }} aria-describedby="ft-hub-repo-hint" />
          <p className="field-hint" id="ft-hub-repo-hint">{t("training.hub.repoHint")}</p>
        </div>
        <div className="field">
          <label htmlFor="ft-hub-rev">{t("training.hub.revision")}</label>
          <input id="ft-hub-rev" value={revision} maxLength={128} placeholder="main" spellCheck={false} autoCapitalize="off"
            onChange={(e) => { setRevision(e.target.value); setSeen(null); }} aria-describedby="ft-hub-rev-hint" />
          <p className="field-hint" id="ft-hub-rev-hint">{t("training.hub.revisionHint")}</p>
        </div>
        <div className="field">
          <label htmlFor="ft-hub-split">{t("training.hub.split")}</label>
          {seen && seen.splits.length > 0
            ? <select id="ft-hub-split" value={seen.split} onChange={(e) => void look({ split: e.target.value, mapping: null })} aria-describedby="ft-hub-split-hint">
                {seen.splits.map((x) => <option key={x.name} value={x.name}>{t("training.hub.splitOption", { name: x.name, size: t.bytes(x.bytes) })}</option>)}
              </select>
            : <input id="ft-hub-split" value={split} maxLength={200} placeholder="train" spellCheck={false} autoCapitalize="off"
                onChange={(e) => setSplit(e.target.value)} aria-describedby="ft-hub-split-hint" />}
          <p className="field-hint" id="ft-hub-split-hint">{t("training.hub.splitHint")}</p>
        </div>
        <div className="ft-upload-go">
          <button type="submit" className="btn" disabled={busy !== null}><IconSearch size={16} aria-hidden="true" /> {busy === "look" && !seen ? t("training.hub.looking") : t("training.hub.look")}</button>
        </div>
      </form>
      {error && <Notice tone="error">{error}</Notice>}
      {seen && mapping && (
        <div className="ft-hub-found">
          <dl className="ft-hub-facts">
            <div><dt>{t("training.hub.commit")}</dt><dd className="mono" title={seen.commit}>{seen.commit.slice(0, 12)}</dd></div>
            <div><dt>{t("training.hub.license")}</dt><dd>{seen.license ?? t("training.hub.noLicense")}</dd></div>
            <div><dt>{t("training.hub.size")}</dt><dd>{t("training.hub.sizeValue", { size: t.bytes(seen.bytes), files: t.num(seen.files.length) })}</dd></div>
          </dl>
          <p className="muted small">{t("training.hub.pinned")} {t("training.hub.licenseHint")}</p>
          <h3>{t("training.hub.mapTitle")}</h3>
          <p className="muted small">{seen.suggested && seen.mapping ? t("training.hub.mapSuggested") : t("training.hub.mapLead")}</p>
          <MappingFields mapping={mapping} columns={seen.columns} onChange={change} />
          <h3>{t("training.hub.previewTitle")}</h3>
          <div className="ft-preview" role="region" aria-label={t("training.hub.previewOf", { repo: seen.repo })} aria-busy={busy === "look"}>
            {bad > 0 && <Notice tone={skip ? "warn" : "error"}>{t(skip ? "training.hub.badRowsSkipped" : "training.hub.badRows", { bad: t.num(bad), shown: t.num(seen.rows.length) })}</Notice>}
            <ol className="ft-rows">
              {seen.rows.map((row, i) => (
                <li key={i}>
                  {"error" in row
                    ? <p className="ft-row-error">{row.error.message}</p>
                    : row.messages.map((m, k) => (
                      <div key={k} className={`ft-msg ft-msg-${m.role}`}><span className="ft-role">{t.maybe(`training.role.${m.role}`, m.role)}</span><span className="ft-text">{m.content}</span></div>
                    ))}
                </li>
              ))}
            </ol>
            {seen.rows.length === 0 && <p className="muted small">{t("training.hub.noRows")}</p>}
          </div>
          <div className="ft-upload-form ft-hub-save">
            <div className="field">
              <label htmlFor="ft-hub-name">{t("training.ds.name")}</label>
              <input id="ft-hub-name" value={name} maxLength={120} placeholder={`${seen.repo.split("/")[1]} (${seen.split})`} onChange={(e) => setName(e.target.value)} />
            </div>
            {mine.length > 0 && (
              <div className="field">
                <label htmlFor="ft-hub-team">{t("teams.field.label")}</label>
                <select id="ft-hub-team" value={team} onChange={(e) => setTeam(e.target.value)}>
                  <option value="">{t("training.form.noTeam")}</option>
                  {mine.map((x) => <option key={x.id} value={x.name}>{x.title || x.name}</option>)}
                </select>
              </div>
            )}
            <div className="field ft-hub-skip">
              <label className="check">
                <input type="checkbox" checked={skip} onChange={(e) => setSkip(e.target.checked)} aria-describedby="ft-hub-skip-hint" /> {t("training.hub.skip")}
              </label>
              <p className="field-hint" id="ft-hub-skip-hint">{t("training.hub.skipHint")}</p>
            </div>
            <div className="ft-upload-go">
              <button type="button" className="btn btn-primary" disabled={busy !== null || (bad > 0 && (!skip || bad === seen.rows.length))} onClick={() => void save()}>
                <IconDownload size={16} aria-hidden="true" /> {busy === "import" ? t("training.hub.importing") : t("training.hub.import")}
              </button>
            </div>
          </div>
          {busy === "import" && <p className="muted small" role="status">{t("training.hub.importingHint")}</p>}
        </div>
      )}
    </section>
  );
}

function MappingFields({ mapping, columns, onChange }: { mapping: HubMapping; columns: string[]; onChange: (m: HubMapping) => void }) {
  const t = useT();
  const pick = (id: string, label: string, hint: string, value: string | null, set: (v: string | null) => void, optional = false) => (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <select id={id} value={value ?? NONE} onChange={(e) => set(e.target.value === NONE ? null : e.target.value)} aria-describedby={`${id}-hint`}>
        {optional && <option value={NONE}>{t("training.hub.noColumn")}</option>}
        {value && !columns.includes(value) && <option value={value}>{value}</option>}
        {columns.map((c) => <option key={c} value={c}>{c}</option>)}
      </select>
      <p className="field-hint" id={`${id}-hint`}>{hint}</p>
    </div>
  );
  const key = (id: string, label: string, hint: string, value: string, set: (v: string) => void) => (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input id={id} defaultValue={value} key={value} maxLength={128} spellCheck={false} autoCapitalize="off" aria-describedby={`${id}-hint`}
        onBlur={(e) => { if (e.target.value.trim() && e.target.value.trim() !== value) set(e.target.value.trim()); }} />
      <p className="field-hint" id={`${id}-hint`}>{hint}</p>
    </div>
  );
  return (
    <div className="ft-upload-form ft-hub-map">
      <div className="field">
        <label htmlFor="ft-hub-format">{t("training.hub.format")}</label>
        <select id="ft-hub-format" value={mapping.format} aria-describedby="ft-hub-format-hint"
          onChange={(e) => onChange(e.target.value === "messages"
            ? emptyMapping(columns)
            : { format: "prompt_response", prompt: columns[0] ?? "", input: null, response: columns[1] ?? columns[0] ?? "", system: null })}>
          <option value="messages">{t("training.hub.format.messages")}</option>
          <option value="prompt_response">{t("training.hub.format.prompt_response")}</option>
        </select>
        <p className="field-hint" id="ft-hub-format-hint">{t("training.hub.formatHint")}</p>
      </div>
      {mapping.format === "messages" ? (
        <>
          {pick("ft-hub-col", t("training.hub.column"), t("training.hub.columnHint"), mapping.column, (v) => onChange({ ...mapping, column: v ?? "" }))}
          {key("ft-hub-role", t("training.hub.roleKey"), t("training.hub.roleKeyHint"), mapping.role_key, (v) => onChange({ ...mapping, role_key: v }))}
          {key("ft-hub-content", t("training.hub.contentKey"), t("training.hub.contentKeyHint"), mapping.content_key, (v) => onChange({ ...mapping, content_key: v }))}
        </>
      ) : (
        <>
          {pick("ft-hub-prompt", t("training.hub.prompt"), t("training.hub.promptHint"), mapping.prompt, (v) => onChange({ ...mapping, prompt: v ?? "" }))}
          {pick("ft-hub-input", t("training.hub.input"), t("training.hub.inputHint"), mapping.input, (v) => onChange({ ...mapping, input: v }), true)}
          {pick("ft-hub-response", t("training.hub.response"), t("training.hub.responseHint"), mapping.response, (v) => onChange({ ...mapping, response: v ?? "" }))}
          {pick("ft-hub-system", t("training.hub.system"), t("training.hub.systemHint"), mapping.system, (v) => onChange({ ...mapping, system: v }), true)}
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- a new job
export function NewJobPage() {
  const t = useT();
  const [search] = useSearchParams();
  const from = search.get("from");
  const dataset = search.get("dataset");
  const source = useApi<TrainingJob>(from ? `/training/jobs/${encodeURIComponent(from)}` : null);
  const back = <p className="crumb"><Link to="/fine-tuning"><IconArrowLeft size={14} aria-hidden="true" /> {t("training.back")}</Link></p>;
  const header = <PageHeader index={t("training.index")} title={t("training.form.title")} lead={from ? t("training.form.leadAgain", { name: source.data ? jobName(source.data) : from }) : t("training.form.lead")} />;
  if (from && !source.data) {
    return <>{back}{header}{source.error ? <Notice tone="error">{source.error}</Notice> : <p className="muted">{t("common.loading")}</p>}</>;
  }
  const initial = source.data ? formFromJob(source.data) : { ...emptyJobForm(), training_file: dataset ?? "" };
  return <>{back}{header}<JobFormView key={from ?? dataset ?? ""} initial={initial} /></>;
}

const PARAM_FIELD: Record<string, string> = {
  model: "ft-model", training_file: "ft-train", validation_file: "ft-valid", suffix: "ft-suffix", seed: "ft-seed",
  trainer: "ft-trainer", "method.supervised.adapter": "ft-adapter", preemptible: "ft-preemptible", team: "ft-team",
};

const ADVANCED_HP: HpName[] = ["batch_size", "learning_rate_multiplier", "lora_rank", "lora_alpha", "lora_dropout"];
const ADVANCED_FIELDS = new Set<string>(["ft-trainer", "ft-suffix", "ft-seed", "ft-team", "ft-preemptible", ...ADVANCED_HP.map((n) => `ft-hp-${n}`)]);

function JobFormView({ initial }: { initial: JobForm }) {
  const t = useT();
  const navigate = useNavigate();
  const { user } = useAuth();
  const admin = user?.role === "admin";
  const sets = useApi<DatasetsResponse>("/training/datasets");
  const cat = useApi<CatalogResponse>("/models");
  const trainers = useApi<TrainersResponse>("/training/trainers");
  const teams = useApi<TeamsResponse>("/teams");
  const [f, setF] = useState<JobForm>(initial);
  // The hyperparameters the person typed (or that came from the job for "Create again"); the others show the
  // trainer recipe's values and follow it when another recipe is chosen.
  const [typed, setTyped] = useState<Set<HpName>>(() => new Set(HP_NAMES.filter((n) => initial.hp[n] !== "")));
  const [problems, setProblems] = useState<FormProblems>({});
  const [error, setError] = useState<{ text: string; field: string | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const [advanced, setAdvanced] = useState(false);
  const set = <K extends keyof JobForm>(k: K, v: JobForm[K]) => setF((x) => ({ ...x, [k]: v }));
  const setHp = (n: HpName, v: string) => {
    setF((x) => ({ ...x, hp: { ...x.hp, [n]: v } }));
    setTyped((had) => new Set(had).add(n));
  };
  const bases = (cat.data?.models ?? []).filter((m) => m.task === "chat" && m.format === "safetensors");
  const trainerList = trainers.data?.data ?? [];
  const trainer = trainerList.find((x) => x.name === f.trainer) ?? trainerList[0];
  const hp = fillDefaults(f.hp, trainer, typed);
  const datasets = sets.data?.datasets ?? [];
  const chosen = datasets.find((d) => d.id === f.training_file);
  const mine = (teams.data?.teams ?? []).filter((x) => admin || x.my_role === "operator" || x.my_role === "manager");

  const check = (): FormProblems => {
    const p: FormProblems = {};
    if (!f.training_file) p.training_file = t("training.form.needDataset");
    if (!f.model) p.model = t("training.form.needModel");
    if (f.suffix.trim() && !SUFFIX_RE.test(f.suffix.trim())) p.suffix = t("training.form.badSuffix");
    const seed = f.seed.trim();
    if (seed && !(/^\d+$/.test(seed) && Number(seed) <= SEED_MAX)) p.seed = t("training.form.badSeed", { max: t.num(SEED_MAX) });
    for (const n of HP_NAMES) {
      const v = checkHp(n, hp[n]);
      if (typeof v === "object") p[n] = v.key === "training.form.hpRank" ? t(v.key, { ranks: VLLM_RANKS.join(", ") }) : t(v.key, { lo: t.num(v.lo), hi: t.num(v.hi) });
    }
    return p;
  };
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const p = check();
    setProblems(p);
    setError(null);
    if (Object.keys(p).length) {
      if (Object.keys(p).some((k) => ADVANCED_FIELDS.has(k === "suffix" || k === "seed" ? `ft-${k}` : `ft-hp-${k}`))) setAdvanced(true);
      return;
    }
    setBusy(true);
    try {
      const job = await api<TrainingJob>("/training/jobs", { method: "POST", body: jobBody({ ...f, hp, trainer: trainer?.name ?? f.trainer }, admin) });
      navigate(`/fine-tuning/${encodeURIComponent(job.id)}`, { state: { created: true } });
    } catch (err) {
      const param = err instanceof ApiError && typeof err.detail.param === "string" ? err.detail.param : null;
      const field = param ? (PARAM_FIELD[param] ?? (HP_NAMES.includes(param as HpName) ? `ft-hp-${param}` : null)) : null;
      setError({ text: errorText(err), field });
      if (field && ADVANCED_FIELDS.has(field)) setAdvanced(true);
      setBusy(false);
    }
  };
  const bad = (id: string) => error?.field === id;
  const hint = (id: string, text: string | undefined) => (text ? <p className="field-error" id={`${id}-err`}>{text}</p> : bad(id) ? <p className="field-error" id={`${id}-err`}>{error!.text}</p> : null);
  const invalid = (id: string, text: string | undefined) => (text || bad(id) ? { "aria-invalid": true, "aria-describedby": `${id}-err` } : {});
  const hpField = (n: HpName) => {
    const id = `ft-hp-${n}`;
    const auto = autoValue(n, trainer);
    return (
      <div key={n} className="field">
        <label htmlFor={id}>{t(`training.hp.${n}`)}</label>
        {n === "lora_rank" ? (
          <select id={id} value={hp[n]} onChange={(e) => setHp(n, e.target.value)} {...invalid(id, problems[n])}>
            {!VLLM_RANKS.includes(Number(hp[n])) && <option value={hp[n]}>{hp[n] || t("training.form.auto")}</option>}
            {VLLM_RANKS.map((r) => <option key={r} value={String(r)}>{r}</option>)}
          </select>
        ) : (
          <input id={id} inputMode="decimal" className="mono" value={hp[n]} placeholder={auto === null ? t("training.form.auto") : t("training.form.autoIs", { value: t.num(auto) })}
            onChange={(e) => setHp(n, e.target.value)} {...invalid(id, problems[n])} />
        )}
        {hint(id, problems[n]) ?? <p className="field-hint">{t(`training.hpHint.${n}`)}{auto !== null && typed.has(n) && hp[n] !== String(auto) ? ` ${t("training.form.recipeValue", { value: t.num(auto) })}` : ""}</p>}
      </div>
    );
  };

  return (
    <form className="wl-form ft-form" onSubmit={(e) => void submit(e)} aria-label={t("training.form.title")} noValidate>
      {error && <Notice tone="error">{error.text}</Notice>}
      <section className="panel" aria-labelledby="ft-basic">
        <h2 id="ft-basic">{t("training.form.basic")}</h2>
        <div className="grid-2">
          <div className="field">
            <label htmlFor="ft-train">{t("training.form.dataset")}</label>
            <select id="ft-train" value={f.training_file} onChange={(e) => set("training_file", e.target.value)} {...invalid("ft-train", problems.training_file)}>
              <option value="">{t("training.form.choose")}</option>
              {datasets.map((d) => <option key={d.id} value={d.id}>{d.name} · {t("training.form.rows", { rows: t.num(d.rows) })}</option>)}
              {f.training_file && sets.data && !chosen && <option value={f.training_file}>{f.training_file}</option>}
            </select>
            {hint("ft-train", problems.training_file) ?? (chosen ? <p className="field-hint">{t("training.form.datasetHint")} {t.maybe(`training.ds.format.${chosen.format}`, chosen.format)} · {t.bytes(chosen.bytes)}</p>
              : sets.data && datasets.length === 0 ? <p className="field-hint"><Link to="/fine-tuning?tab=datasets">{t("training.form.uploadFirst")}</Link></p> : <p className="field-hint">{t("training.form.datasetHint")}</p>)}
          </div>
          <div className="field">
            <label htmlFor="ft-valid">{t("training.form.validation")}</label>
            <select id="ft-valid" value={f.validation_file} onChange={(e) => set("validation_file", e.target.value)} {...invalid("ft-valid", undefined)}>
              <option value="">{t("training.form.noValidation")}</option>
              {datasets.filter((d) => d.id !== f.training_file).map((d) => <option key={d.id} value={d.id}>{d.name} · {t("training.form.rows", { rows: t.num(d.rows) })}</option>)}
            </select>
            {hint("ft-valid", undefined) ?? <p className="field-hint">{t("training.form.validationHint")}</p>}
          </div>
          <div className="field">
            <label htmlFor="ft-model">{t("training.form.base")}</label>
            <select id="ft-model" value={f.model} onChange={(e) => set("model", e.target.value)} {...invalid("ft-model", problems.model)}>
              <option value="">{t("training.form.choose")}</option>
              {bases.map((m) => <option key={m.id} value={m.name}>{m.title ?? m.name}</option>)}
              {f.model && cat.data && !bases.some((m) => m.name === f.model) && <option value={f.model}>{f.model}</option>}
            </select>
            {hint("ft-model", problems.model) ?? <p className="field-hint">{cat.data && bases.length === 0 ? t("training.form.noBase") : t("training.form.baseHint")}</p>}
          </div>
          {hpField("n_epochs")}
        </div>
        <div className="field ft-adapter">
          <span className="field-label" id="ft-adapter-label">{t("training.form.method")}</span>
          <div className="segmented" role="group" aria-labelledby="ft-adapter-label" id="ft-adapter">
            {(["lora", "qlora"] as const).map((a) => {
              const supported = !trainer || trainer.methods.includes(a);
              return (
                <button key={a} type="button" className={f.adapter === a ? "on" : ""} aria-pressed={f.adapter === a} disabled={!supported}
                  onClick={() => set("adapter", a)}>{a === "lora" ? "LoRA" : "QLoRA"}</button>
              );
            })}
          </div>
          {hint("ft-adapter", undefined) ?? <p className="field-hint">{f.adapter === "lora" ? t("training.form.loraHint") : t("training.form.qloraHint")}</p>}
        </div>
      </section>

      <details className="panel ft-advanced" open={advanced} onToggle={(e) => setAdvanced(e.currentTarget.open)}>
        <summary><span className="ft-advanced-title">{t("training.form.advanced")}</span> <span className="muted small">{t("training.form.advancedSummary")}</span></summary>
        <div className="grid-2">
          <div className="field">
            <label htmlFor="ft-trainer">{t("training.form.trainer")}</label>
            <select id="ft-trainer" value={trainer?.name ?? ""} onChange={(e) => set("trainer", e.target.value)} {...invalid("ft-trainer", undefined)}>
              {trainerList.map((x) => <option key={x.name} value={x.name}>{recipeTitle(t, x)}{x.builtin ? ` · ${t("training.form.builtin")}` : ""}</option>)}
            </select>
            {hint("ft-trainer", undefined) ?? <p className="field-hint">{(trainer && recipeDescription(t, trainer)) || t("training.form.trainerHint")}</p>}
          </div>
          {ADVANCED_HP.map(hpField)}
          <div className="field">
            <label htmlFor="ft-suffix">{t("training.form.suffix")}</label>
            <input id="ft-suffix" className="mono" value={f.suffix} maxLength={64} onChange={(e) => set("suffix", e.target.value)} {...invalid("ft-suffix", problems.suffix)} />
            {hint("ft-suffix", problems.suffix) ?? <p className="field-hint">{t("training.form.suffixHint")}</p>}
          </div>
          <div className="field">
            <label htmlFor="ft-seed">{t("training.form.seed")}</label>
            <input id="ft-seed" className="mono" inputMode="numeric" value={f.seed} placeholder={t("training.form.seedAuto")} onChange={(e) => set("seed", e.target.value)} {...invalid("ft-seed", problems.seed)} />
            {hint("ft-seed", problems.seed) ?? <p className="field-hint">{t("training.form.seedHint")}</p>}
          </div>
          {mine.length > 0 && (
            <div className="field">
              <label htmlFor="ft-team">{t("teams.field.label")}</label>
              <select id="ft-team" value={f.team} onChange={(e) => set("team", e.target.value)} {...invalid("ft-team", undefined)}>
                <option value="">{t("training.form.noTeam")}</option>
                {mine.map((x) => <option key={x.id} value={x.name}>{x.title || x.name}</option>)}
              </select>
              {hint("ft-team", undefined) ?? <p className="field-hint">{t("training.form.teamHint")}</p>}
            </div>
          )}
        </div>
        {admin && (
          <div className="field">
            <label className="check-line" htmlFor="ft-preemptible">
              <input id="ft-preemptible" type="checkbox" checked={!f.preemptible} onChange={(e) => set("preemptible", !e.target.checked)} />
              {t("training.form.notPreemptible")}
            </label>
            <p className="field-hint">{t("training.form.preemptibleHint")}</p>
          </div>
        )}
        {trainer?.micro_batch && trainer.max_length && (
          <p className="muted small ft-recipe-fixed">{t("training.form.recipeFixed", { name: recipeTitle(t, trainer), micro: t.num(trainer.micro_batch), max: t.num(trainer.max_length), save: t.num(trainer.save_minutes ?? 15) })}</p>
        )}
      </details>

      <div className="form-foot">
        <p className="muted small">{t("training.form.foot")}</p>
        <button type="submit" className="btn btn-primary" disabled={busy}>{t("training.form.submit")}</button>
      </div>
    </form>
  );
}

// ---------------------------------------------------------------- one job
// Every event when the page opens (newest first, 100 a page), then the newest page each round while the job runs.
export async function readEvents(id: string, all: boolean): Promise<JobEvent[]> {
  const got: JobEvent[] = [];
  let after: string | null = null;
  for (let page = 0; page < (all ? EVENT_PAGES : 1); page++) {
    const r: EventsResponse = await api<EventsResponse>(`/training/jobs/${encodeURIComponent(id)}/events?limit=100${after ? `&after=${after}` : ""}`);
    got.push(...r.data);
    if (!r.has_more || r.data.length === 0) break;
    after = r.data[r.data.length - 1].id;
  }
  return got;
}

function useEvents(id: string, live: boolean) {
  const [events, setEvents] = useState<JobEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const take = useCallback((got: JobEvent[], all: boolean) => {
    setError(null);
    setEvents((had) => {
      const byId = new Map((all ? [] : had).map((e) => [e.id, e]));
      for (const e of got) byId.set(e.id, e);
      return [...byId.values()].sort((a, b) => seqOf(b) - seqOf(a));
    });
  }, []);
  useEffect(() => {
    let alive = true;
    readEvents(id, true).then((got) => { if (alive) take(got, true); }, (e) => { if (alive) setError(errorText(e)); });
    return () => { alive = false; };
  }, [id, take]);
  const refresh = useCallback(() => {
    readEvents(id, false).then((got) => take(got, false), (e) => setError(errorText(e)));
  }, [id, take]);
  usePoll(live ? refresh : NOOP, POLL_MS);
  return { events, error, refresh };
}
const NOOP = () => {};

// Server-made text in the reader's language (as the console does for other server events): a training event by
// its data.code, an estimate part by its key, a built-in recipe by its name (a custom recipe cannot take a built-in
// name, so it keeps its own words). Anything without a known key (a free-form reason from the agent) is shown as the
// server wrote it.
function eventText(t: Translator, e: JobEvent): string {
  const d = (e.data ?? {}) as Record<string, unknown>;
  const code = typeof d.code === "string" ? d.code : null;
  if (!code || e.type !== "message") return e.message;
  const str = (k: string) => (d[k] === null || d[k] === undefined ? "" : String(d[k]));
  const resume = typeof d.resume_step === "number" ? t("training.event.resume", { step: t.num(d.resume_step) }) : "";
  const gpus = Array.isArray(d.gpus) && d.gpus.length ? t("training.event.gpus", { cards: d.gpus.map((g) => `#${g}`).join(", ") }) : "";
  const why = code === "requeued" ? t.maybe(`training.event.why.${str("why")}`, str("why")) : "";
  return t.maybe(`training.event.${code}`, e.message, {
    method: methodName(str("method")), base: str("base"), rows: typeof d.rows === "number" ? t.num(d.rows) : str("rows"),
    machine: str("machine"), trainer: str("trainer"), variant: str("variant"), gpus, resume, why, model: str("model"),
    reason: str("reason"), name: str("name"), deployment: str("deployment"), start: str("start"), end: str("end"),
    tz: str("tz"), opens: str("opens"),
  });
}

/** LoRA / QLoRA as written in the papers; anything else as the server sent it. */
export function methodName(m: string): string {
  return ({ lora: "LoRA", qlora: "QLoRA" } as Record<string, string>)[m.toLowerCase()] ?? m;
}

/** How long the job ran (finished - started), or has run so far; null before it starts. */
export function jobDuration(j: Pick<TrainingJob, "started_at" | "finished_at">, now: number = Date.now()): { seconds: number | null; running: boolean } {
  const start = j.started_at ? Date.parse(iso(j.started_at) ?? "") : NaN;
  if (Number.isNaN(start)) return { seconds: null, running: false };
  const end = j.finished_at ? Date.parse(iso(j.finished_at) ?? "") : now;
  return { seconds: Math.max(0, Math.round((end - start) / 1000)), running: !j.finished_at };
}

/** "45 s", "2 min 30 s", "3 h 05 min" in the reader's words. */
export function durationText(t: Translator, seconds: number): string {
  if (seconds < 60) return t("training.duration.s", { s: String(seconds) });
  if (seconds < 3600) return t("training.duration.m", { m: String(Math.floor(seconds / 60)), s: String(seconds % 60).padStart(2, "0") });
  return t("training.duration.h", { h: String(Math.floor(seconds / 3600)), m: String(Math.floor((seconds % 3600) / 60)).padStart(2, "0") });
}

function partLabel(t: Translator, p: EstimatePart): string {
  return p.key ? t.maybe(`training.est.part.${p.key}`, p.label) : p.label;
}

function partDetail(t: Translator, p: EstimatePart): string {
  if (!p.key || !p.detail) return p.detail ?? "";
  const v = p.vars ?? {};
  const n = (k: string, digits = 0) => (typeof v[k] === "number" ? t.num(v[k] as number, { maximumFractionDigits: digits }) : "");
  return t.maybe(`training.est.detail.${p.key}`, p.detail, {
    billions: typeof v.params === "number" ? t.num((v.params as number) / 1e9, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "",
    millions: typeof v.params === "number" ? t.num((v.params as number) / 1e6, { minimumFractionDigits: 1, maximumFractionDigits: 1 }) : "",
    per: n("per"), layers: n("layers"), rows: n("rows"), tokens: n("tokens"), vocab: n("vocab"),
  });
}

function recipeTitle(t: Translator, r: Trainer): string {
  return t.maybe(`training.recipe.${r.name}.title`, r.title || r.name);
}

function recipeDescription(t: Translator, r: Trainer): string | null {
  return t.maybe(`training.recipe.${r.name}.description`, r.description ?? "") || null;
}

export function JobDetailPage() {
  const t = useT();
  const { id = "" } = useParams();
  const { user } = useAuth();
  const { data: j, error, reload } = useApi<TrainingJob>(`/training/jobs/${encodeURIComponent(id)}`);
  const live = !!j && !isFinished(j.status);
  usePoll(live ? reload : NOOP, POLL_MS);
  const { events, error: eventsError, refresh } = useEvents(id, live);
  const system = useApi<SystemResponse>(`/training/jobs/${encodeURIComponent(id)}/system`);
  usePoll(live ? system.reload : NOOP, SYSTEM_POLL_MS);
  const sets = useApi<DatasetsResponse>("/training/datasets");
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [steps, setSteps] = useState(false);
  const created = (useLocation().state as { created?: boolean } | null)?.created === true;
  const back = <p className="crumb"><Link to="/fine-tuning"><IconArrowLeft size={14} aria-hidden="true" /> {t("training.back")}</Link></p>;
  if (!j) {
    return <>{back}<PageHeader index={t("training.index")} title={t("training.title")} />
      {error ? <Notice tone="warn">{error}</Notice> : <p className="muted">{t("common.loading")}</p>}</>;
  }
  const cancel = async () => {
    if (!window.confirm(t("training.cancelQuestion", { name: jobName(j) }))) return;
    setBusy(true);
    try {
      await api(`/training/jobs/${encodeURIComponent(j.id)}/cancel`, { method: "POST" });
      setMessage({ tone: "ok", text: t("training.cancelled", { name: jobName(j) }) });
      reload();
      refresh();
    } catch (e) {
      setMessage({ tone: "error", text: errorText(e) });
    } finally {
      setBusy(false);
    }
  };
  const may = canTrain(user);
  const names = new Map((sets.data?.datasets ?? []).map((d) => [d.id, d.name]));
  const points = lossPoints(events);
  const { train: lastTrain, valid: lastValid } = finalLosses(points);
  const latest = latestMetrics(events);
  // #603: tokens/s and time left while the job runs, worked out from the metrics lines; hidden when not computable
  const speed = j.status === "running" ? pace(events) : { tokensPerSecond: null, secondsLeft: null };
  const samples = system.data?.data ?? [];
  const waiting = (j.status === "queued" || j.status === "pending_approval") ? events.find((e) => e.type === "message") : undefined;
  const adapter = j.fine_tuned_model;
  const dataset = (ref: string | null) => (ref ? (names.get(ref) ?? <span className="mono">{ref}</span>) : "—");
  const method = (j.method?.supervised?.adapter ?? "lora") === "qlora" ? "QLoRA" : "LoRA";
  const took = jobDuration(j);
  // #602 (Tony, 2026-12-27): what the job is comes first, in four small groups, then the curves.
  const groups: { key: string; title: string; facts: [string, ReactNode][] }[] = [
    { key: "model", title: t("training.group.model"), facts: [
      [t("training.field.base"), <Link to={`/models/${encodeURIComponent(j.model)}`} className="mono">{j.model}</Link>],
      [t("training.field.adapter"), adapter ? <Link to={`/models/${encodeURIComponent(adapter)}`} className="mono">{adapter}</Link>
        : <span className="muted">{j.status === "succeeded" ? t("training.adapterGone") : t("training.adapterNotYet")}</span>],
    ] },
    { key: "data", title: t("training.group.data"), facts: [
      [t("training.field.dataset"), dataset(j.training_file)],
      [t("training.field.validation"), dataset(j.validation_file)],
      [t("training.field.tokens"), j.trained_tokens !== null ? t.num(j.trained_tokens) : "—"],
    ] },
    { key: "method", title: t("training.group.method"), facts: [
      [t("training.field.trainer"), <><code>{j.trainer}</code> · {method}</>],
      [t("training.field.preemptible"), j.preemptible ? t("training.preemptible.yes") : t("training.preemptible.no")],
      ...(j.metadata && Object.keys(j.metadata).length
        ? [[t("training.field.metadata"), <span className="mono small">{Object.entries(j.metadata).map(([k, v]) => `${k}=${v}`).join(", ")}</span>] as [string, ReactNode]]
        : []),
      [t("training.field.seed"), <span className="mono">{j.seed}</span>],
    ] },
    { key: "time", title: t("training.group.time"), facts: [
      [t("training.field.by"), owner(t, j)],
      [t("training.field.created"), <span className="ft-nowrap">{exact(iso(j.created_at))}</span>],
      [t("training.field.started"), j.started_at ? <span className="ft-nowrap">{exact(iso(j.started_at))}</span> : "—"],
      [t("training.field.finished"), j.finished_at ? <span className="ft-nowrap">{exact(iso(j.finished_at))}</span> : "—"],
      [took.running ? t("training.field.runningFor") : t("training.field.took"), took.seconds === null ? "—" : durationText(t, took.seconds)],
    ] },
  ];
  const shown = events.filter((e) => steps || e.type !== "metrics");
  return (
    <>
      {back}
      <PageHeader index={t("training.index")} title={jobName(j)}
        lead={<span className="mono">{j.id}</span>}
        actions={<>
          {j.status === "succeeded" && adapter && may && (
            <Link className="btn btn-primary" to={`/serving/deploy?model=${encodeURIComponent(j.model)}&adapter=${encodeURIComponent(adapter)}`}>
              <IconRocket size={16} aria-hidden="true" /> {t("training.deploy")}</Link>
          )}
          {may && <Link className="btn" to={`/fine-tuning/new?from=${encodeURIComponent(j.id)}`}><IconRepeat size={16} aria-hidden="true" /> {t("training.again")}</Link>}
          {!isFinished(j.status) && <button type="button" className="btn btn-danger" disabled={busy} onClick={() => void cancel()}>{t("training.cancel")}</button>}
        </>} />
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      {j.status === "failed" && j.error && (
        <Notice tone="error"><strong>{t("training.failed", { code: j.error.code })}</strong><pre className="ft-error">{j.error.message}</pre></Notice>
      )}
      {created && <Notice tone="ok"><strong>{t("training.next.title")}</strong> {t("training.next.body")}</Notice>}
      <p className="ft-status-line"><JobStatusChip status={j.status} /> <span>{t(`training.statusHint.${j.status}`)}</span>
        {speed.tokensPerSecond !== null && <span className="ft-pace" data-pace="tokens">{t("training.pace.tokens", { rate: t.num(speed.tokensPerSecond, { maximumFractionDigits: speed.tokensPerSecond < 10 ? 1 : 0 }) })}</span>}
        {speed.secondsLeft !== null && <span className="ft-pace" data-pace="left">{t("training.pace.left", { time: durationText(t, Math.round(speed.secondsLeft)) })}</span>}
      </p>
      {waiting && <Notice><span className="ft-wait"><IconClockPause size={16} aria-hidden="true" /> {eventText(t, waiting)}</span></Notice>}
      {j.status === "succeeded" && adapter && <Notice tone="ok">{t.rich("training.succeeded", { name: <Link to={`/models/${encodeURIComponent(adapter)}`} className="mono">{adapter}</Link> })}</Notice>}

      {/* #602 (Tony, 2026-12-27, layout B): the four numbers a reader asks first, then every setting on demand. */}
      <section className="ft-summary" aria-label={t("training.summary")}>
        <div className="ft-keys">
          <div className="ft-key" data-key="result"><div className="k">{t("training.key.result")}</div>
            <div className="v mono" title={adapter ?? undefined}>{adapter ?? t(`training.status.${j.status}`)}</div></div>
          <div className="ft-key" data-key="base"><div className="k">{t("training.key.base")}</div>
            <div className="v" title={`${j.model} · ${method}`}><span className="mono">{j.model}</span> · {method}</div></div>
          <div className="ft-key" data-key="loss"><div className="k">{lastValid !== null ? t("training.key.lossBoth") : t("training.key.loss")}</div>
            <div className="v mono">{lastTrain === null ? "—" : lastTrain.toFixed(3)}{lastValid !== null && <> / {lastValid.toFixed(3)}</>}</div></div>
          <div className="ft-key" data-key="time"><div className="k">{took.running ? t("training.field.runningFor") : t("training.field.took")}</div>
            <div className="v">{took.seconds === null ? "—" : durationText(t, took.seconds)}</div></div>
        </div>
        <details className="panel ft-more">
          <summary>{t("training.key.more")}</summary>
          <div className="ft-groups">
            {groups.map((g) => (
              <div key={g.key} className="ft-group" data-group={g.key}>
                <h3>{g.title}</h3>
                <dl className="facts">
                  {g.facts.map(([k, v]) => <div key={k} className="req-fact"><dt>{k}</dt><dd>{v}</dd></div>)}
                </dl>
              </div>
            ))}
          </div>
        </details>
      </section>

      <section className="panel" aria-labelledby="ft-loss">
        <h2 id="ft-loss">{t("training.chart.section")}</h2>
        {latest?.step !== undefined && (
          <p className="ft-progress small">
            {latest.total_steps ? t("training.chart.stepOf", { step: t.num(latest.step), total: t.num(latest.total_steps) }) : t("training.chart.step", { step: t.num(latest.step) })}
            {typeof latest.epoch === "number" && <> · {t("training.chart.epoch", { epoch: t.num(latest.epoch, { maximumFractionDigits: 2 }) })}</>}
            {typeof latest.learning_rate === "number" && <> · {t("training.chart.lr", { lr: latest.learning_rate.toExponential(2) })}</>}
          </p>
        )}
        {points.length > 0 ? (
          <>
            <p className="muted small ft-chart-help">{t("training.chart.help")}</p>
            <MetricCharts points={points} totalSteps={latest?.total_steps ?? null} />
          </>
        ) : <p className="ft-chart-empty muted">{isFinished(j.status) ? t("training.chart.none") : t("training.chart.soon")}</p>}
      </section>

      <section className="panel" aria-labelledby="ft-system">
        <h2 id="ft-system">{t("training.system.section")}</h2>
        {system.error && <Notice tone="error">{system.error}</Notice>}
        {samples.length > 0 ? (
          <>
            <p className="muted small ft-chart-help">{t("training.system.help")}</p>
            {system.data?.thinned && <p className="muted small">{t("training.system.thinned", { shown: t.num(samples.length), total: t.num(system.data.total) })}</p>}
            <SystemCharts points={systemPoints(samples, j.started_at)} estimate={j.estimate?.device === "gpu" ? j.estimate.amount : null} />
          </>
        ) : <p className="ft-chart-empty muted">{isFinished(j.status) ? t("training.system.none") : t("training.system.soon")}</p>}
      </section>

      <div className="ft-two">
        <section className="panel" aria-labelledby="ft-hp">
          <h2 id="ft-hp">{t("training.form.hp")}</h2>
          <dl className="ft-hp-list">
            {HP_NAMES.map((n) => (
              <div key={n} className="ft-hp-row">
                <dt>{t(`training.hp.${n}`)}</dt>
                <dd className="mono">{j.hyperparameters?.[n] === "auto" ? t("training.form.auto") : String(j.hyperparameters?.[n] ?? "—")}</dd>
                <dd className="ft-hp-hint muted small">{t(`training.hpHint.${n}`)}</dd>
              </div>
            ))}
          </dl>
          {HP_NAMES.some((n) => j.hyperparameters?.[n] === "auto") && <p className="muted small">{t("training.hpAuto")}</p>}
        </section>
        <section className="panel" aria-labelledby="ft-est">
          <h2 id="ft-est">{t("training.est.title")}</h2>
          {j.estimate ? (
            <>
              <p><strong>{t.bytes(j.estimate.amount)}</strong> {j.estimate.device === "gpu" ? t("training.est.gpu") : t("training.est.cpu")}
                {j.estimate.variant && <span className="muted small"> · {t("training.est.variant", { name: j.estimate.variant })}</span>}</p>
              <table className="table ft-parts">
                <tbody>
                  {j.estimate.parts.map((p) => (
                    <tr key={p.label}><td>{partLabel(t, p)}{p.detail && <div className="muted small">{partDetail(t, p)}</div>}</td>
                      <td className="num">{t.bytes(p.bytes)}</td></tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : <p className="muted small">{t("training.est.notYet")}</p>}
        </section>
      </div>

      <section className="panel" aria-labelledby="ft-events">
        <div className="ft-events-head">
          <h2 id="ft-events">{t("training.events.title")}</h2>
          <label className="check-line small"><input type="checkbox" checked={steps} onChange={(e) => setSteps(e.target.checked)} /> {t("training.events.steps")}</label>
        </div>
        {eventsError && <Notice tone="error">{eventsError}</Notice>}
        <ol className="ft-events">
          {shown.map((e) => (
            <li key={e.id} className={`ft-event ft-event-${e.level}`}>
              <time dateTime={iso(e.created_at) ?? undefined} title={exact(iso(e.created_at))} className="mono small">{t.time(iso(e.created_at)!)}</time>
              {e.level !== "info" && <span className={`chip chip-tone-${e.level === "error" ? "bad" : "run"}`}>{t.maybe(`training.level.${e.level}`, e.level)}</span>}
              <span className="ft-event-text">{eventText(t, e)}</span>
            </li>
          ))}
          {shown.length === 0 && <li className="muted small">{t("training.events.none")}</li>}
        </ol>
      </section>
    </>
  );
}
