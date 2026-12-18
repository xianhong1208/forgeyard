// 1.7.2 (#195): the admins' Backups page. The backup passphrase (set with the admin's password again; the emergency
// kit is downloaded right after), the daily schedule, "Back up now", the archives in the backup folder and the last
// runs, a restored server's follow-up (review keys and machines; a copy's held notifications), and the check to run
// before an upgrade.
import { IconArchive, IconDownload, IconPlayerPlay } from "@tabler/icons-react";
import { useState, type FormEvent } from "react";

import { HelpLink } from "../components/HelpLink";
import { CopyBox, Notice, PageHeader } from "../components/ui";
import { useT } from "../i18n/react";
import { api, ApiError, errorText, notifyUnauthorized, type ErrorDetail } from "../lib/api";
import { exact, when } from "../lib/format";
import { useApi } from "../lib/useApi";

type Run = { id: number; kind: string; started_at: string; finished_at: string | null; ok: boolean | null;
  file: string | null; bytes: number | null; by: string | null; detail: { error?: string } };
type ArchiveInfo = { name: string; bytes: number; created_at: string; server_version: string; edition: string;
  database: boolean };
type Restored = { archive: string; created_at: string; held: boolean; copy: boolean;
  reviewed: { by: string; at: string } | null };
export type BackupsInfo = {
  passphrase: { set: boolean; readable: boolean; set_by: string | null; set_at: string | null };
  passphrase_min: number;
  has_password: boolean;
  has_mfa: boolean;
  schedule: { enabled: boolean; hour: number; keep: number };
  next_run: string | null;
  folder: string;
  database: "sqlite" | "postgresql";
  archives: ArchiveInfo[];
  runs: Run[];
  running: boolean;
  restored: Restored | null;
  outbound_held: boolean;
  upgrade: { version: string; agents_behind: { machine: string; agent: string | null }[]; command: string; docker: string };
};

export function size(n: number | null | undefined): string {
  if (n === null || n === undefined) return "–";
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KiB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MiB`;
  return `${(n / 1024 ** 3).toFixed(2)} GiB`;
}

// POST the form and hand the answer (the kit, a text file) to the browser. Not api(): the answer is a file, and a 401
// here is a wrong password unless the session really ended.
async function setPassphrase(body: Record<string, string>): Promise<string> {
  let res: Response;
  try {
    res = await fetch("/api/backups/passphrase", {
      method: "POST", credentials: "same-origin",
      headers: { "X-Forgeyard": "1", "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, { code: "network", message: "Cannot reach the Forgeyard server." });
  }
  if (!res.ok) {
    let detail: ErrorDetail = {};
    try {
      const raw = (JSON.parse(await res.text()) as { detail?: unknown }).detail;
      if (raw && typeof raw === "object" && !Array.isArray(raw)) detail = raw as ErrorDetail;
    } catch {
      detail = {};
    }
    if (res.status === 401 && detail.code !== "wrong_password") notifyUnauthorized(detail.reason);
    throw new ApiError(res.status, detail);
  }
  const file = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? "forgeyard-backup-kit.txt";
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = file;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
  return file;
}

function PassphraseForm({ info, onDone }: { info: BackupsInfo; onDone: () => void }) {
  const t = useT();
  const [open, setOpen] = useState(!info.passphrase.set);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [passphrase, setPassphraseText] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const min = info.passphrase_min;
  const problem = passphrase.length < min ? t("backups.passphrase.short", { min })
    : passphrase !== confirm ? t("backups.passphrase.mismatch") : null;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (problem || busy) return;
    setBusy(true);
    setError(null);
    try {
      const file = await setPassphrase({ ...(info.has_password ? { password } : {}), passphrase,
        passphrase_confirm: confirm, ...(code.trim() ? { code: code.replace(/\s+/g, "") } : {}) });
      setDone(file);
      setOpen(false);
      setPassword("");
      setCode("");
      setPassphraseText("");
      setConfirm("");
      onDone();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel backups-part">
      <h2>{t("backups.passphrase.title")}</h2>
      {done && <Notice tone="ok">{t("backups.passphrase.done", { file: done })}</Notice>}
      {!info.passphrase.readable ? <Notice tone="error">{t("backups.passphrase.unreadable")}</Notice>
        : info.passphrase.set ? <p>{t("backups.passphrase.set", { user: info.passphrase.set_by ?? "?", when: when(info.passphrase.set_at) })}</p>
          : <Notice tone="warn">{t("backups.passphrase.unset")}</Notice>}
      {!open ? (
        <button type="button" className="btn" onClick={() => setOpen(true)}>{t("backups.passphrase.change")}</button>
      ) : (
        <form onSubmit={(e) => void submit(e)} noValidate className="backups-form">
          <p className="small muted">{t("backups.passphrase.lead")}</p>
          {info.has_password && (
            <div className="field">
              <label htmlFor="bk-password">{t("backups.passphrase.password")}</label>
              <input id="bk-password" type="password" autoComplete="current-password" value={password}
                onChange={(e) => setPassword(e.target.value)} />
            </div>
          )}
          {(info.has_mfa || !info.has_password) && (
            <div className="field">
              <label htmlFor="bk-code">{t("backups.passphrase.code")}</label>
              <input id="bk-code" inputMode="numeric" autoComplete="one-time-code" maxLength={7} value={code}
                aria-describedby="bk-code-hint" onChange={(e) => setCode(e.target.value)} />
              <p className="field-hint" id="bk-code-hint">{t("backups.passphrase.codeHint")}</p>
            </div>
          )}
          <div className="field">
            <label htmlFor="bk-passphrase">{t("backups.passphrase.passphrase")}</label>
            <input id="bk-passphrase" type="password" autoComplete="new-password" value={passphrase}
              aria-describedby="bk-passphrase-hint" onChange={(e) => setPassphraseText(e.target.value)} />
            <p className="field-hint" id="bk-passphrase-hint">{t("backups.passphrase.hint", { min })}</p>
          </div>
          <div className="field">
            <label htmlFor="bk-confirm">{t("backups.passphrase.confirm")}</label>
            <input id="bk-confirm" type="password" autoComplete="new-password" value={confirm}
              onChange={(e) => setConfirm(e.target.value)} />
          </div>
          {passphrase && confirm && problem && <p className="field-error" role="alert">{problem}</p>}
          {error && <Notice tone="error">{error}</Notice>}
          <button type="submit" className="btn btn-primary" disabled={busy || problem !== null}>
            {busy ? t("backups.passphrase.busy") : t("backups.passphrase.submit")}
          </button>
        </form>
      )}
    </section>
  );
}

function Schedule({ info, onDone }: { info: BackupsInfo; onDone: () => void }) {
  const t = useT();
  const [enabled, setEnabled] = useState(info.schedule.enabled);
  const [hour, setHour] = useState(info.schedule.hour);
  const [keep, setKeep] = useState(String(info.schedule.keep));
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaved(false);
    try {
      await api("/backups/schedule", { method: "PUT", body: { enabled, hour, keep: Number(keep) } });
      setSaved(true);
      onDone();
    } catch (err) {
      setError(errorText(err));
    }
  };

  return (
    <section className="panel backups-part">
      <h2>{t("backups.schedule.title")}</h2>
      <form className="backups-schedule" onSubmit={(e) => void save(e)}>
        <label className="check">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> {t("backups.schedule.enabled")}
        </label>
        <div className="field">
          <label htmlFor="bk-hour">{t("backups.schedule.hour")}</label>
          <select id="bk-hour" value={hour} onChange={(e) => setHour(Number(e.target.value))}>
            {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{`${String(h).padStart(2, "0")}:00`}</option>)}
          </select>
        </div>
        <div className="field">
          <label htmlFor="bk-keep">{t("backups.schedule.keep")}</label>
          <input id="bk-keep" type="number" min={1} max={365} value={keep} onChange={(e) => setKeep(e.target.value)} />
        </div>
        <button type="submit" className="btn">{t("backups.schedule.save")}</button>
      </form>
      {saved && <Notice tone="ok">{t("backups.schedule.saved")}</Notice>}
      {error && <Notice tone="error">{error}</Notice>}
      <p className="small">{info.next_run ? t("backups.schedule.next", { when: exact(info.next_run) }) : t("backups.schedule.none")}</p>
      <dl className="facts">
        <dt>{t("backups.schedule.folder")}</dt>
        <dd><code className="wrap">{info.folder}</code> <span className="small muted">{t("backups.schedule.folderHint")}</span></dd>
      </dl>
      {info.database === "postgresql" && <Notice tone="warn">{t("backups.schedule.postgres")}</Notice>}
    </section>
  );
}

function RunNow({ info, onDone }: { info: BackupsInfo; onDone: () => void }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const run = async () => {
    setBusy(true);
    setResult(null);
    try {
      const r = await api<{ run: Run }>("/backups/run", { method: "POST" });
      setResult(r.run.ok ? { tone: "ok", text: t("backups.nowDone", { file: r.run.file ?? "" }) }
        : { tone: "error", text: t("backups.nowFailed", { error: r.run.detail.error ?? "" }) });
      onDone();
    } catch (err) {
      setResult({ tone: "error", text: errorText(err) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <button type="button" className="btn btn-primary" disabled={busy || info.running || !info.passphrase.set} onClick={() => void run()}>
        <IconPlayerPlay size={16} aria-hidden="true" /> {busy || info.running ? t("backups.nowBusy") : t("backups.now")}
      </button>
      {result && <Notice tone={result.tone}>{result.text}</Notice>}
    </>
  );
}

function RestoredNotice({ info, onDone }: { info: BackupsInfo; onDone: () => void }) {
  const t = useT();
  const [error, setError] = useState<string | null>(null);
  const r = info.restored;
  if (!r) return null;
  const post = async (what: "reviewed" | "release") => {
    setError(null);
    try {
      await api(`/backups/restored/${what}`, { method: "POST" });
      onDone();
    } catch (err) {
      setError(errorText(err));
    }
  };
  return (
    <Notice tone={r.reviewed && !r.held ? "info" : "warn"}>
      <strong>{t("backups.restored.title", { archive: r.archive, created: exact(r.created_at) })}</strong>
      {r.reviewed ? <p className="small">{t("backups.restored.reviewedBy", { user: r.reviewed.by })}</p> : (
        <p className="small">{t("backups.restored.review")}{" "}
          <button type="button" className="btn btn-small" onClick={() => void post("reviewed")}>{t("backups.restored.reviewed")}</button>
        </p>
      )}
      {r.held && (
        <p className="small">{t("backups.restored.held")}{" "}
          <button type="button" className="btn btn-small" onClick={() => void post("release")}>{t("backups.restored.release")}</button>
        </p>
      )}
      {error && <span className="field-error">{error}</span>}
    </Notice>
  );
}

export default function BackupsPage() {
  const t = useT();
  const { data, error, reload } = useApi<BackupsInfo>("/backups");
  return (
    <div className="page backups">
      <PageHeader index={t("backups.index")} title={t("backups.title")} lead={t("backups.lead")}
        actions={<HelpLink page="how-to" anchor="back-up-and-restore">{t("backups.help")}</HelpLink>} />
      {error && <Notice tone="error">{error}</Notice>}
      {data && (
        <>
          <RestoredNotice info={data} onDone={reload} />
          <div className="backups-grid">
            <PassphraseForm info={data} onDone={reload} />
            <Schedule info={data} onDone={reload} />
          </div>
          <section className="panel backups-part">
            <div className="backups-head">
              <h2><IconArchive size={18} aria-hidden="true" /> {t("backups.archives.title")}</h2>
              <RunNow info={data} onDone={reload} />
            </div>
            {data.archives.length === 0 ? <p className="muted">{t("backups.archives.empty")}</p> : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>{t("backups.archives.made")}</th>
                      <th>{t("backups.archives.version")}</th>
                      <th>{t("backups.archives.size")}</th>
                      <th>{t("backups.archives.database")}</th>
                      <th><span className="sr-only">{t("backups.archives.download")}</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.archives.map((a) => (
                      <tr key={a.name}>
                        <td title={a.name}>{exact(a.created_at)}</td>
                        <td>{a.server_version}</td>
                        <td>{size(a.bytes)}</td>
                        <td>{a.database ? t("backups.archives.yes") : t("backups.archives.no")}</td>
                        <td>
                          <a className="btn btn-small" href={`/api/backups/files/${encodeURIComponent(a.name)}`} download={a.name}>
                            <IconDownload size={14} aria-hidden="true" /> {t("backups.archives.download")}
                          </a>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {data.runs.length > 0 && (
              <>
                <h3>{t("backups.runs.title")}</h3>
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr><th>{t("backups.runs.started")}</th><th>{t("backups.runs.kind")}</th><th>{t("backups.runs.result")}</th></tr>
                    </thead>
                    <tbody>
                      {data.runs.map((r) => (
                        <tr key={r.id}>
                          <td title={exact(r.started_at)}>{when(r.started_at)}</td>
                          <td>{t.maybe(`backups.runs.kind.${r.kind}`, r.kind)}</td>
                          <td className={r.ok === false ? "bad" : undefined}>
                            {r.ok === null ? t("backups.runs.running") : r.ok ? `${t("backups.runs.ok")} · ${size(r.bytes)}`
                              : `${t("backups.runs.failed")}: ${r.detail.error ?? ""}`}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </section>
          <div className="backups-grid">
            <section className="panel backups-part">
              <h2>{t("backups.restore.title")}</h2>
              <p className="small">{t("backups.restore.how")}</p>
              <CopyBox label={t("backups.restore.title")} value="python -m forgeyard restore <archive>.fybak" />
              <p className="small">{t("backups.restore.check")}</p>
              <CopyBox label={t("backups.restore.check")} value="python -m forgeyard restore --check <archive>.fybak" />
            </section>
            <section className="panel backups-part">
              <h2>{t("backups.upgrade.title")}</h2>
              <p className="small">{t("backups.upgrade.lead")}</p>
              <CopyBox label={t("backups.upgrade.title")} value={data.upgrade.command} />
              <CopyBox label={t("backups.upgrade.title")} value={data.upgrade.docker} />
              <p className="small">{data.upgrade.agents_behind.length
                ? t("backups.upgrade.agents", { names: data.upgrade.agents_behind.map((a) => a.machine).join(", ") })
                : t("backups.upgrade.agentsNone")}</p>
            </section>
          </div>
        </>
      )}
    </div>
  );
}

