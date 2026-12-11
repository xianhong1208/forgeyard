// The request log (1.6.3, #40): one row for each request to /v1 and the Playground, newest first, with a filter that
// lives in the address, a row's every field, finding one request by its X-Request-Id, a download of the filter and,
// for admins, the log's settings. Who sees which rows follows Usage (the server decides).
import { IconChevronDown, IconChevronRight, IconDownload, IconRefresh, IconSearch, IconSettings, IconX } from "@tabler/icons-react";
import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";

import { HelpLink, HelpLinks } from "../components/HelpLink";
import { CopyBox, Notice, PageHeader } from "../components/ui";
import { UsageTabs } from "../components/UsageTabs";
import { useT, type Translator } from "../i18n/react";
import { ApiError, api, errorText } from "../lib/api";
import { exact, when } from "../lib/format";
import { ms, num } from "../lib/gateway";
import { usd } from "../lib/prices";
import { apiQuery, isProvider, PERIODS, STATUSES } from "../lib/requests";
import type { DeploymentsResponse, KeysResponse, MachinesResponse, RequestLogSettings, RequestRow, RequestsResponse } from "../lib/types";
import { useApi } from "../lib/useApi";

const MAX_DOWNLOAD = 100_000;
// Rows asked for at a time (#407: 50, the server's default is 100); "Older requests" asks for the next 50.
export const PAGE_ROWS = 50;
const COLUMNS = 8;
const NO_KEY = "none";

// A request refused before a key was checked (1.6.3): no key, no person, no team.
const keyless = (r: RequestRow) => r.source === "api" && !r.key && !r.team && r.user.id === 0;

// The draft of the filter form: the address's values, as text.
type Draft = Record<"key" | "user" | "model" | "deployment" | "machine" | "status" | "error_code" | "batch" | "period" | "since" | "until", string>;
const DRAFT_FIELDS: (keyof Draft)[] = ["key", "user", "model", "deployment", "machine", "status", "error_code", "batch", "period", "since", "until"];

function draftOf(search: URLSearchParams): Draft {
  const d = Object.fromEntries(DRAFT_FIELDS.map((f) => [f, search.get(f) ?? ""])) as Draft;
  if (search.get("errors") === "true") d.status = "errors";
  return d;
}

export function RequestsPage() {
  const t = useT();
  const [search, setSearch] = useSearchParams();
  // "The last hour" is counted from when the filter was applied (or Refresh pressed), not from every render.
  const [now, setNow] = useState(() => Date.now());
  const query = useMemo(() => apiQuery(search, now), [search, now]);
  const path = `/requests?${query}&limit=${PAGE_ROWS}`;
  const { data, error, reload } = useApi<RequestsResponse>(path);
  const everyone = search.get("everyone") === "true";
  const team = search.get("team");
  const admin = !!data?.is_admin;
  const days = data?.settings.retention_days;
  const found = search.get("id");
  // #407: the log's settings (admins) open from a button by the page title, no longer at the end of the rows.
  const [settings, setSettings] = useState(false);

  const apply = (next: URLSearchParams) => {
    setNow(Date.now());
    setSearch(next);
  };
  const pickWhose = (all: boolean, name: string | null) => {
    const next = new URLSearchParams(search);
    next.delete("everyone");
    next.delete("team");
    if (name) next.set("team", name);
    else if (all) next.set("everyone", "true");
    if (!all && !name) next.delete("user");   // a person filter means nothing in your own rows
    apply(next);
  };
  const refresh = () => {
    setNow(Date.now());
    reload();
  };

  return (
    <>
      <PageHeader index={t("requests.index")} title={t("requests.title")}
        lead={data ? (data.team ? t("requests.lead.team", { name: data.team.title ?? data.team.name, kept: kept(t, days) })
          : data.everyone ? t("requests.lead.everyone", { kept: kept(t, days) }) : t("requests.lead.mine", { kept: kept(t, days) }))
          : t("requests.lead.loading")}
        actions={<>
          {admin && (
            <button type="button" className="btn" aria-expanded={settings} onClick={() => setSettings((v) => !v)}>
              <IconSettings size={16} aria-hidden="true" /> {t("requests.settings.open")}
            </button>
          )}
          <button type="button" className="btn" onClick={refresh}>
            <IconRefresh size={16} aria-hidden="true" /> {t("requests.refresh")}
          </button>
        </>} />
      <UsageTabs current="requests" teams={data?.teams.length ?? 0} />
      {admin && settings && <LogSettings onSaved={refresh} onClose={() => setSettings(false)} />}
      <HelpLinks>
        <HelpLink page="how-to" anchor="find-a-request">{t("requests.help.find")}</HelpLink>
        <HelpLink page="concepts" anchor="the-request-log">{t("requests.help.what")}</HelpLink>
      </HelpLinks>
      {error && <Notice tone="error">{error}</Notice>}
      {data && !data.settings.enabled && (
        <Notice tone="warn">{admin ? t("requests.off.admin") : t("requests.off")}</Notice>
      )}
      {data && data.not_logged.dropped > 0 && (
        <Notice tone="warn">
          {t.plural("requests.notLogged", data.not_logged.dropped, {
            from: exact(data.not_logged.first_dropped_at), to: exact(data.not_logged.last_dropped_at) })}
        </Notice>
      )}
      {data?.unkeyed_not_logged && data.unkeyed_not_logged.not_logged > 0 && (
        <Notice tone="warn">
          {t.plural("requests.unkeyed", data.unkeyed_not_logged.not_logged, {
            from: exact(data.unkeyed_not_logged.first_at), to: exact(data.unkeyed_not_logged.last_at),
            max: data.unkeyed_not_logged.per_minute })}
        </Notice>
      )}

      <FindRequest id={found} days={days} onId={(id) => {
        const next = new URLSearchParams(search);
        if (id) next.set("id", id);
        else next.delete("id");
        setSearch(next);
      }} admin={admin} />

      <div className="usage-controls req-whose">
        {admin && (
          <div className="segmented" role="group" aria-label={t("requests.whose")}>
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

      <Filters key={search.toString()} search={search} people={admin && everyone || !!team} everyone={admin && everyone} onApply={apply} />

      {data && (
        <Rows key={path} path={path} first={data} admin={admin} />
      )}

      {data && <Download query={query} />}
    </>
  );
}

// ---------------------------------------------------------------- the filter
function Filters({ search, people, everyone, onApply }: { search: URLSearchParams; people: boolean; everyone: boolean; onApply: (next: URLSearchParams) => void }) {
  const t = useT();
  const [d, setD] = useState<Draft>(() => draftOf(search));
  const set = (f: keyof Draft) => (e: { target: { value: string } }) => setD((x) => ({ ...x, [f]: e.target.value }));
  // The lists the selects offer: keys (everyone's for an admin looking at everyone's rows), deployments, machines.
  const keys = useApi<KeysResponse>(everyone ? "/keys?all=true" : "/keys");
  const deployments = useApi<DeploymentsResponse>("/deployments");
  const machines = useApi<MachinesResponse>("/machines");
  const keyList = keys.data?.keys ?? [];
  // "none": requests refused before a key was checked (admins, in everyone's rows).
  const chosenKey = d.key && d.key !== NO_KEY && !keyList.some((k) => k.id === d.key);
  const chosenDeployment = d.deployment && !(deployments.data?.deployments ?? []).some((x) => String(x.id) === d.deployment);
  const chosenMachine = d.machine && !(machines.data?.machines ?? []).some((x) => String(x.id) === d.machine);
  const custom = d.period === "custom";
  const active = DRAFT_FIELDS.some((f) => search.get(f)) || search.get("errors") === "true";

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const next = new URLSearchParams();
    for (const p of ["everyone", "team", "id"]) {
      const v = search.get(p);
      if (v) next.set(p, v);
    }
    for (const f of DRAFT_FIELDS) {
      const v = d[f].trim();
      if (!v || (f === "user" && !people) || ((f === "since" || f === "until") && !custom)) continue;
      if (f === "status" && v === "errors") next.set("errors", "true");
      else next.set(f, v);
    }
    onApply(next);
  };
  const clear = () => {
    const next = new URLSearchParams();
    for (const p of ["everyone", "team"]) {
      const v = search.get(p);
      if (v) next.set(p, v);
    }
    onApply(next);
  };

  return (
    <form className="panel req-filters" onSubmit={submit} aria-label={t("requests.filter.label")}>
      <div className="req-filter-grid">
        <div className="field">
          <label htmlFor="req-period">{t("requests.filter.period")}</label>
          <select id="req-period" value={d.period} onChange={set("period")}>
            {PERIODS.map((p) => <option key={p} value={p}>{t(`requests.period.${p || "any"}` as "requests.period.any")}</option>)}
          </select>
        </div>
        {custom && (
          <>
            <div className="field">
              <label htmlFor="req-since">{t("requests.filter.since")}</label>
              <input id="req-since" type="datetime-local" value={d.since} onChange={set("since")} />
            </div>
            <div className="field">
              <label htmlFor="req-until">{t("requests.filter.until")}</label>
              <input id="req-until" type="datetime-local" value={d.until} onChange={set("until")} />
            </div>
          </>
        )}
        <div className="field">
          <label htmlFor="req-key">{t("requests.filter.key")}</label>
          <select id="req-key" value={d.key} onChange={set("key")}>
            <option value="">{t("requests.filter.anyKey")}</option>
            {(everyone || d.key === NO_KEY) && <option value={NO_KEY}>{t("requests.filter.noKey")}</option>}
            {chosenKey && <option value={d.key}>{t("requests.filter.thisKey")}</option>}
            {keyList.map((k) => <option key={k.id} value={k.id}>{k.name} ({k.prefix}…){everyone && k.user.username ? ` · ${k.team ? k.team.title : k.user.username}` : ""}</option>)}
          </select>
        </div>
        {people && (
          <div className="field">
            <label htmlFor="req-user">{t("requests.filter.person")}</label>
            <input id="req-user" value={d.user} onChange={set("user")} placeholder={t("requests.filter.personHint")} autoComplete="off" />
          </div>
        )}
        <div className="field">
          <label htmlFor="req-model">{t("requests.filter.model")}</label>
          <input id="req-model" value={d.model} onChange={set("model")} list="req-models" className="mono" autoComplete="off" />
          <datalist id="req-models">
            {[...new Set((deployments.data?.deployments ?? []).map((x) => x.served_name))].map((n) => <option key={n} value={n} />)}
          </datalist>
        </div>
        <div className="field">
          <label htmlFor="req-deployment">{t("requests.filter.deployment")}</label>
          <select id="req-deployment" value={d.deployment} onChange={set("deployment")}>
            <option value="">{t("requests.filter.any")}</option>
            {chosenDeployment && <option value={d.deployment}>{t("requests.filter.thisOne", { id: d.deployment })}</option>}
            {(deployments.data?.deployments ?? []).map((x) => <option key={x.id} value={String(x.id)}>{x.name}</option>)}
          </select>
        </div>
        <div className="field">
          <label htmlFor="req-machine">{t("requests.filter.machine")}</label>
          <select id="req-machine" value={d.machine} onChange={set("machine")}>
            <option value="">{t("requests.filter.any")}</option>
            {chosenMachine && <option value={d.machine}>{t("requests.filter.thisOne", { id: d.machine })}</option>}
            {(machines.data?.machines ?? []).map((x) => <option key={x.id} value={String(x.id)}>{x.name}</option>)}
          </select>
        </div>
        <div className="field">
          <label htmlFor="req-status">{t("requests.filter.status")}</label>
          <select id="req-status" value={d.status} onChange={set("status")}>
            <option value="">{t("requests.filter.any")}</option>
            <option value="errors">{t("requests.filter.errors")}</option>
            {d.status && d.status !== "errors" && !STATUSES.includes(Number(d.status)) && <option value={d.status}>{d.status}</option>}
            {STATUSES.map((s) => <option key={s} value={String(s)}>{s}</option>)}
          </select>
        </div>
        <div className="field">
          <label htmlFor="req-code">{t("requests.filter.errorCode")}</label>
          <input id="req-code" value={d.error_code} onChange={set("error_code")} placeholder="local_busy" className="mono" autoComplete="off" />
        </div>
        <div className="field">
          <label htmlFor="req-batch">{t("requests.filter.batch")}</label>
          <input id="req-batch" value={d.batch} onChange={set("batch")} placeholder="batch_…" className="mono" autoComplete="off" spellCheck={false} />
        </div>
      </div>
      <div className="row-gap">
        <button type="submit" className="btn btn-primary btn-small">{t("requests.filter.apply")}</button>
        {active && <button type="button" className="btn btn-quiet btn-small" onClick={clear}>{t("requests.filter.clear")}</button>}
      </div>
    </form>
  );
}

// ---------------------------------------------------------------- the rows
// Keyed by the API path: a new filter starts again from the newest page.
function Rows({ path, first, admin }: { path: string; first: RequestsResponse; admin: boolean }) {
  const t = useT();
  const [older, setOlder] = useState<RequestsResponse[]>([]);
  const [moreError, setMoreError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const rows = [...first.requests, ...older.flatMap((p) => p.requests)];
  const next = older.length ? older[older.length - 1].next_before : first.next_before;

  const loadMore = async () => {
    if (!next) return;
    setLoading(true);
    try {
      const page = await api<RequestsResponse>(`${path}&before=${next}`);
      setOlder((o) => [...o, page]);
      setMoreError(null);
    } catch (e) {
      setMoreError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      {moreError && <Notice tone="error">{moreError}</Notice>}
      <div className="table-wrap">
        <table className="table req-table">
          <thead>
            <tr>
              <th>{t("requests.col.when")}</th><th>{t("requests.col.model")}</th><th>{t("requests.col.who")}</th>
              <th>{t("requests.col.servedBy")}</th><th>{t("requests.col.status")}</th><th className="num">{t("requests.col.tokens")}</th>
              <th className="num">{t("requests.col.latency")}</th><th><span className="sr-only">{t("requests.col.details")}</span></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <RowView key={r.id} r={r} admin={admin} open={open === r.id} onToggle={() => setOpen(open === r.id ? null : r.id)} />
            ))}
            {rows.length === 0 && (
              <tr><td colSpan={COLUMNS} className="muted">{t("requests.none")}</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {next && (
        <div className="load-more">
          <button type="button" className="btn" disabled={loading} onClick={() => void loadMore()}>{t("requests.older")}</button>
        </div>
      )}
      <p className="muted small usage-foot">{t("requests.foot", { kept: kept(t, first.settings.retention_days) })}</p>
    </>
  );
}

// A body's size: bytes under 1 KiB (most requests), else as everywhere else.
function size(t: Translator, n: number): string {
  return n < 1024 ? t("requests.bytes", { n }) : t.bytes(n);
}

function kept(t: Translator, days: number | undefined): string {
  return t.plural("requests.kept", days ?? 7);
}

function who(t: Translator, r: RequestRow): { main: string; sub: string | null } {
  const person = r.user.username ?? t("requests.deleted");
  if (r.source === "console" && !r.key) return { main: t("requests.playground"), sub: person };
  if (keyless(r)) return { main: t("requests.noKey"), sub: t("requests.noKeySub") };
  const key = r.key?.name ?? t("requests.deletedKey");
  return { main: key, sub: r.team ? t("requests.ofTeam", { name: r.team.title ?? r.team.name ?? "—" }) : person };
}

function servedBy(t: Translator, r: RequestRow): string {
  if (isProvider(r.target)) return r.target_name ?? t("requests.deletedCloud", { id: r.target.slice(3) });
  const parts = [r.deployment?.name ?? (r.deployment ? t("requests.deleted") : null), r.machine?.name ?? (r.machine ? t("requests.deleted") : null)]
    .filter(Boolean);
  return parts.length ? parts.join(" · ") : "—";
}

function StatusChip({ r }: { r: RequestRow }) {
  const tone = r.status < 400 ? "ok" : r.status === 429 || r.status === 499 ? "wait" : "bad";
  return <span className={`chip chip-tone-${tone}`}>{r.status}</span>;
}

function RowView({ r, admin, open, onToggle }: { r: RequestRow; admin: boolean; open: boolean; onToggle: () => void }) {
  const t = useT();
  const w = who(t, r);
  const detailId = `req-detail-${r.id}`;
  return (
    <>
      <tr className={open ? "row-open" : ""}>
        <td data-label={t("requests.col.when")} className="nowrap" title={exact(r.at)}><div>{when(r.at)}</div></td>
        <td data-label={t("requests.col.model")}>
          <div><div className="mono small strong">{r.model}</div><div className="muted small">{r.endpoint}</div></div>
        </td>
        <td data-label={t("requests.col.who")}>
          <div><div className="small">{w.main}</div>{w.sub && <div className="muted small">{w.sub}</div>}</div>
        </td>
        <td data-label={t("requests.col.servedBy")} className="small">
          <div>
            <span className="mono">{servedBy(t, r)}</span>
            {r.spilled && <> <span className="chip chip-tone-run" title={t("requests.field.spilled")}>{t.maybe(`requests.spilled.${r.spilled}`, r.spilled)}</span></>}
          </div>
        </td>
        <td data-label={t("requests.col.status")}>
          <div><StatusChip r={r} />{r.error_code && <div className="mono small muted">{r.error_code}</div>}</div>
        </td>
        <td data-label={t("requests.col.tokensShort")} className="num small"><div>{num(r.prompt_tokens)} → {num(r.completion_tokens)}</div></td>
        <td data-label={t("requests.col.latency")} className="num small"><div>{ms(r.latency_ms)}</div></td>
        <td className="cell-actions">
          <button type="button" className="btn btn-quiet btn-small" aria-expanded={open} aria-controls={detailId} onClick={onToggle}>
            {open ? <IconChevronDown size={14} aria-hidden="true" /> : <IconChevronRight size={14} aria-hidden="true" />} {t("requests.details")}
          </button>
        </td>
      </tr>
      {open && (
        <tr className="row-edit" id={detailId}>
          <td colSpan={COLUMNS}><Detail r={r} admin={admin} /></td>
        </tr>
      )}
    </>
  );
}

// ---------------------------------------------------------------- one request, every field
export function Detail({ r, admin }: { r: RequestRow; admin: boolean }) {
  const t = useT();
  const named = (name: string | null | undefined, to: string | null): ReactNode =>
    name ? (to ? <Link to={to}>{name}</Link> : name) : <span className="muted">{t("requests.deleted")}</span>;
  const rows: [string, ReactNode][] = [
    [t("requests.field.at"), exact(r.at)],
    [t("requests.field.source"), r.source === "console" ? t("requests.playground") : r.source === "batch" ? t("requests.source.batch") : t("requests.source.api")],
    ...(r.batch_id ? [[t("requests.field.batch"), <Link to={`/batches/${r.batch_id}`} className="mono">{r.batch_id}</Link>] as [string, ReactNode]] : []),
    ...(r.key ? [[t("requests.field.key"), <>{named(r.key.name, "/keys")}{r.key.prefix && <span className="mono muted"> {r.key.prefix}…</span>}</>] as [string, ReactNode]] : []),
    ...(keyless(r) ? [[t("requests.field.key"), t("requests.noKeyDetail")] as [string, ReactNode]] : []),
    ...(r.team ? [[t("requests.field.team"), named(r.team.title ?? r.team.name, r.team.name ? `/teams/${encodeURIComponent(r.team.name)}` : null)] as [string, ReactNode]] : []),
    [t("requests.field.person"), r.user.id === 0 ? t("requests.nobody") : r.user.username ?? <span className="muted">{t("requests.deleted")}</span>],
    [t("requests.field.endpoint"), r.endpoint ? <code>/v1/{r.endpoint}</code> : "—"],
    [t("requests.field.model"), r.model ? <code>{r.model}</code> : "—"],
    [t("requests.field.target"), isProvider(r.target)
      ? <>{t("requests.target.provider")} <code>{r.target_name ?? t("requests.deletedCloud", { id: r.target.slice(3) })}</code></>
      : r.deployment || r.machine ? t("requests.target.local") : t("requests.target.none")],
    ...(r.deployment ? [[t("requests.field.deployment"), named(r.deployment.name, `/serving/${r.deployment.id}`)] as [string, ReactNode]] : []),
    ...(r.machine ? [[t("requests.field.machine"), named(r.machine.name, `/machines/${r.machine.id}`)] as [string, ReactNode]] : []),
    ...(r.replica_id !== null ? [[t("requests.field.replica"), `#${r.replica_id}`] as [string, ReactNode]] : []),
    ...(r.tier !== null ? [[t("requests.field.tier"), t("requests.tier", { n: r.tier + 1 })] as [string, ReactNode]] : []),
    [t("requests.field.spilled"), r.spilled ? <>{t.maybe(`requests.spilled.${r.spilled}`, r.spilled)} <code className="muted">{r.spilled}</code></> : "—"],
    [t("requests.field.stream"), r.stream ? t("requests.yes") : t("requests.no")],
    [t("requests.field.status"), <><StatusChip r={r} />{r.error_code && <> <code>{r.error_code}</code></>}</>],
    [t("requests.field.tokens"), t("requests.tokens", { prompt: num(r.prompt_tokens), completion: num(r.completion_tokens),
      cached: num(r.cached_tokens), reasoning: num(r.reasoning_tokens) })],
    [t("requests.field.latency"), t("requests.timings", { total: ms(r.latency_ms), first: ms(r.first_byte_ms), wait: ms(r.wait_ms) })],
    [t("requests.field.sizes"), t("requests.sizes", { in: size(t, r.bytes_in), out: size(t, r.bytes_out) })],
    [t("requests.field.cost"), isProvider(r.target) ? usd(r.cost_micros) : t("requests.costLocal")],
    ...(admin ? [[t("requests.field.ip"), r.ip ? <code>{r.ip}</code> : <span className="muted">{t("requests.ipNotKept")}</span>] as [string, ReactNode]] : []),
  ];
  return (
    <div className="req-detail">
      <div className="req-detail-id">
        <span className="muted small">{t("requests.field.requestId")}</span>
        <CopyBox value={r.request_id} label={t("requests.field.requestId")} />
      </div>
      <dl className="facts req-facts">
        {rows.map(([k, v]) => <div key={k} className="req-fact"><dt>{k}</dt><dd>{v}</dd></div>)}
      </dl>
    </div>
  );
}

// ---------------------------------------------------------------- find one request by its id
function FindRequest({ id, days, admin, onId }: { id: string | null; days: number | undefined; admin: boolean; onId: (id: string | null) => void }) {
  const t = useT();
  const [text, setText] = useState(id ?? "");
  // The answer for an id; shown only while that id is the one in the address.
  const [result, setResult] = useState<{ id: string; row: RequestRow | null; problem: string | null } | null>(null);
  const shown = result && result.id === id ? result : null;
  const row = shown?.row ?? null;
  const problem = shown?.problem ?? null;

  useEffect(() => {
    if (!id) return;
    let alive = true;
    api<{ request: RequestRow }>(`/requests/${encodeURIComponent(id)}`).then(
      (r) => { if (alive) setResult({ id, row: r.request, problem: null }); },
      (e) => {
        if (!alive) return;
        const code = e instanceof ApiError ? e.code : "";
        setResult({ id, row: null, problem: code === "request_not_found" ? t.plural("requests.find.none", days ?? 7)
          : code === "bad_request_id" ? t("requests.find.bad") : errorText(e) });
      },
    );
    return () => { alive = false; };
  }, [id, days, t]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const v = text.trim().toUpperCase();
    onId(v || null);
  };
  return (
    <section className="panel req-find">
      <form className="req-find-form" role="search" onSubmit={submit}>
        <label htmlFor="req-find">{t("requests.find.label")}</label>
        <input id="req-find" className="mono" value={text} onChange={(e) => setText(e.target.value)} placeholder="01JD8M5Q2W7R9X3K4Z6V0B1N2P"
          maxLength={40} autoComplete="off" spellCheck={false} />
        <button type="submit" className="btn btn-small"><IconSearch size={15} aria-hidden="true" /> {t("requests.find.go")}</button>
        {id && (
          <button type="button" className="btn btn-quiet btn-small" onClick={() => { setText(""); onId(null); }}>
            <IconX size={15} aria-hidden="true" /> {t("requests.find.close")}
          </button>
        )}
      </form>
      <p className="muted small">{admin ? t("requests.find.hintAdmin") : t("requests.find.hint")}</p>
      {problem && <Notice tone="warn">{problem}</Notice>}
      {row && <Detail r={row} admin={admin} />}
    </section>
  );
}

// ---------------------------------------------------------------- download the filter
function Download({ query }: { query: URLSearchParams }) {
  const t = useT();
  const href = (format: string) => {
    const q = new URLSearchParams(query);
    q.set("format", format);
    return `/api/requests/download?${q}`;
  };
  return (
    <section className="panel req-download" aria-labelledby="req-download-title">
      <h2 id="req-download-title">{t("requests.download.title")}</h2>
      <p className="muted small">{t("requests.download.lead", { max: num(MAX_DOWNLOAD) })}</p>
      <p className="row-gap">
        <a className="btn btn-small" href={href("csv")} download><IconDownload size={15} aria-hidden="true" /> {t("requests.download.csv")}</a>
        <a className="btn btn-small" href={href("jsonl")} download><IconDownload size={15} aria-hidden="true" /> {t("requests.download.jsonl")}</a>
      </p>
    </section>
  );
}

// ---------------------------------------------------------------- the log's settings (admins)
function LogSettings({ onSaved, onClose }: { onSaved: () => void; onClose: () => void }) {
  const t = useT();
  const { data, reload } = useApi<{ settings: RequestLogSettings; max_retention_days: number }>("/requests/settings");
  const [draft, setDraft] = useState<RequestLogSettings | null>(null);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const s = draft ?? data?.settings ?? null;
  if (!data || !s) return null;
  const changed = draft !== null && (draft.enabled !== data.settings.enabled || draft.retention_days !== data.settings.retention_days || draft.ip !== data.settings.ip);
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!draft) return;
    setSaving(true);
    try {
      await api("/requests/settings", { method: "PUT", body: draft });
      setMessage({ tone: "ok", text: t("requests.settings.saved") });
      setDraft(null);
      reload();
      onSaved();
    } catch (err) {
      setMessage({ tone: "error", text: errorText(err) });
    } finally {
      setSaving(false);
    }
  };
  return (
    <section className="panel req-settings" aria-labelledby="req-settings-title">
      <div className="panel-head">
        <h2 id="req-settings-title">{t("requests.settings.title")}</h2>
        <button type="button" className="btn btn-quiet btn-small" onClick={onClose}><IconX size={14} aria-hidden="true" /> {t("common.close")}</button>
      </div>
      <p className="muted small">{t("requests.settings.lead")}</p>
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <form onSubmit={save} className="req-settings-form">
        <label className="check">
          <input type="checkbox" checked={s.enabled} onChange={(e) => setDraft({ ...s, enabled: e.target.checked })} />
          <span>{t("requests.settings.enabled")}<span className="field-hint">{t("requests.settings.enabledHint")}</span></span>
        </label>
        <div className="field req-days">
          <label htmlFor="req-days">{t("requests.settings.days")}</label>
          <input id="req-days" type="number" min={1} max={data.max_retention_days} value={s.retention_days}
            onChange={(e) => setDraft({ ...s, retention_days: Number(e.target.value) })} />
          <p className="field-hint">{t("requests.settings.daysHint", { max: data.max_retention_days })}</p>
        </div>
        <label className="check">
          <input type="checkbox" checked={s.ip} onChange={(e) => setDraft({ ...s, ip: e.target.checked })} />
          <span>{t("requests.settings.ip")}<span className="field-hint">{t("requests.settings.ipHint")}</span></span>
        </label>
        <div className="row-gap">
          <button type="submit" className="btn btn-primary btn-small" disabled={!changed || saving}>{t("requests.settings.save")}</button>
          {changed && <button type="button" className="btn btn-quiet btn-small" onClick={() => setDraft(null)}>{t("common.cancel")}</button>}
        </div>
      </form>
    </section>
  );
}
