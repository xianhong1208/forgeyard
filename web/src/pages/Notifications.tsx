import { IconBell, IconPencil, IconPlus, IconSend, IconTrash } from "@tabler/icons-react";
import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router";

import { HelpLink, HelpLinks } from "../components/HelpLink";
import { Field, Notice, PageHeader } from "../components/ui";
import { useLang, useT, type Translator } from "../i18n/react";
import { api, ApiError, errorText } from "../lib/api";
import { exact, when } from "../lib/format";
import { guideHref } from "../lib/guide";
import { useApi } from "../lib/useApi";

// 1.6.4 (#191): the admins' Notifications page. Channels (where alerts go: add, change, send a test, delete) and
// Sent (what went out, kept 30 days). The event kinds each channel takes come with the Events tab (PR 2).

export type ChannelKind = "discord" | "slack" | "telegram" | "line" | "teams" | "email" | "webhook" | "ntfy" | "pagerduty";
export type Channel = {
  id: number; name: string; kind: ChannelKind; kind_label: string; language: string; inside_network: boolean;
  enabled: boolean; config: Record<string, unknown>; secret_hints: Record<string, string>; cap_per_minute: number | null;
  created_by: string | null; created_at: string; updated_at: string; last_ok_at: string | null;
  last_error_at: string | null; last_error: string | null;
};
type KindInfo = { kind: ChannelKind; label: string; cap_per_minute: number; secrets: string[]; required_secrets: string[];
  defaults: Record<string, unknown> };
type ChannelsResponse = { channels: Channel[]; kinds: KindInfo[]; languages: string[] };
type Delivery = { id: number; channel_id: number; channel: string; kind: ChannelKind; alert_id: number | null; event: string;
  status: "pending" | "failed" | "sent" | "dropped"; attempts: number; created_at: string; sent_at: string | null;
  next_at: string | null; error: string | null };
type DeliveriesResponse = { deliveries: Delivery[]; next_before: number | null; counts: Record<string, number>; kept_days: number };
export type TestResult = { delivery_id: number; ok: boolean; status: string; code: string | null; error: string | null; ms?: number };

// The fields of each kind: where a value lives (config or secret), how it is typed, and whether it is needed.
type FieldSpec = { name: string; part: "config" | "secret"; type?: "text" | "password" | "number" | "list" | "select" | "headers";
  required?: boolean; advanced?: boolean; options?: string[]; placeholder?: string };
export const FIELDS: Record<ChannelKind, FieldSpec[]> = {
  discord: [{ name: "url", part: "secret", type: "password", required: true, placeholder: "https://discord.com/api/webhooks/…" }],
  slack: [{ name: "url", part: "secret", type: "password", required: true, placeholder: "https://hooks.slack.com/services/…" }],
  teams: [{ name: "url", part: "secret", type: "password", required: true, placeholder: "https://….logic.azure.com/workflows/…" }],
  telegram: [
    { name: "bot_token", part: "secret", type: "password", required: true, placeholder: "123456789:AA…" },
    { name: "chat_id", part: "config", required: true, placeholder: "-1001234567890" },
    { name: "api_url", part: "config", advanced: true, placeholder: "https://api.telegram.org" },
  ],
  line: [
    { name: "access_token", part: "secret", type: "password", required: true },
    { name: "to", part: "config", type: "list", required: true, placeholder: "U0123456789abcdef0123456789abcdef" },
    { name: "api_url", part: "config", advanced: true, placeholder: "https://api.line.me" },
  ],
  email: [
    { name: "host", part: "config", required: true, placeholder: "smtp.example.org" },
    { name: "port", part: "config", type: "number", required: true, placeholder: "587" },
    { name: "security", part: "config", type: "select", options: ["starttls", "tls", "none"] },
    { name: "username", part: "config" },
    { name: "password", part: "secret", type: "password" },
    { name: "sender", part: "config", required: true, placeholder: "forgeyard@example.org" },
    { name: "to", part: "config", type: "list", required: true, placeholder: "ops@example.org" },
  ],
  webhook: [
    { name: "url", part: "config", required: true, placeholder: "https://alerts.example.org/forgeyard" },
    { name: "signing_secret", part: "secret", type: "password", required: true },
    { name: "headers", part: "secret", type: "headers", placeholder: "Authorization: Bearer …" },
  ],
  ntfy: [
    { name: "server", part: "config", placeholder: "https://ntfy.sh" },
    { name: "topic", part: "config", required: true, placeholder: "forgeyard-alerts-7f3k" },
    { name: "token", part: "secret", type: "password", placeholder: "tk_…" },
  ],
  pagerduty: [
    { name: "routing_key", part: "secret", type: "password", required: true },
    { name: "api_url", part: "config", advanced: true, placeholder: "https://events.pagerduty.com/v2/enqueue" },
  ],
};
const KIND_ORDER: ChannelKind[] = ["discord", "slack", "teams", "telegram", "line", "email", "webhook", "ntfy", "pagerduty"];
// The guide's section of each kind (docs/guide/notifications.md; the anchors come from the English headings).
export const GUIDE_ANCHOR: Record<ChannelKind, string> = {
  discord: "discord", slack: "slack", teams: "microsoft-teams", telegram: "telegram", line: "line",
  email: "e-mail-smtp", webhook: "webhook", ntfy: "ntfy", pagerduty: "pagerduty",
};

// A kind's name: the server's (English, a product's own name), or the reader's language where it has a word for it.
export function kindLabel(t: Translator, kind: string, label: string): string {
  return t.maybe(`notify.kindLabel.${kind}`, label);
}

// Where a channel sends, in a few words, from what is not secret.
export function destination(c: Channel): string {
  const cfg = c.config as Record<string, unknown>;
  const list = (v: unknown) => (Array.isArray(v) ? v.join(", ") : "");
  switch (c.kind) {
    case "telegram": return String(cfg.chat_id ?? "");
    case "line": return list(cfg.to);
    case "email": return list(cfg.to);
    case "webhook": return String(cfg.url ?? "");
    case "ntfy": return `${String(cfg.server ?? "")}/${String(cfg.topic ?? "")}`;
    case "pagerduty": return c.secret_hints.routing_key ?? "";
    default: return c.secret_hints.url ?? "";
  }
}

// A test's outcome in the reader's language: the server's own words are kept (they name the service and its answer).
export function testText(t: Translator, r: TestResult): string {
  if (r.ok) return t("notify.test.ok", { ms: String(r.ms ?? 0) });
  const msg = r.error ?? "";
  if (t.lang === "en") return msg;
  return t.maybe(`notify.result.${r.code}`, "{message}").replace("{message}", msg);
}

export function NotificationsPage() {
  const t = useT();
  const [search, setSearch] = useSearchParams();
  const tab = search.get("tab") === "sent" ? "sent" : "channels";
  const [adding, setAdding] = useState(false);
  return (
    <>
      <PageHeader index={t("notify.index")} title={t("notify.title")} lead={t("notify.lead")}
        actions={tab === "channels" && (
          <button type="button" className="btn btn-primary" aria-expanded={adding} onClick={() => setAdding((v) => !v)}>
            <IconPlus size={16} aria-hidden="true" /> {t("notify.add")}
          </button>
        )} />
      <HelpLinks>
        <HelpLink page="notifications">{t("notify.help.channels")}</HelpLink>
        <HelpLink page="notifications" anchor="limits-and-cost">{t("notify.help.limits")}</HelpLink>
        <HelpLink page="notifications" anchor="check-a-webhooks-signature">{t("notify.help.signing")}</HelpLink>
      </HelpLinks>
      <div className="tabs" role="tablist" aria-label={t("notify.tabs")}>
        <button type="button" role="tab" aria-selected={tab === "channels"} className={tab === "channels" ? "on" : ""}
          onClick={() => setSearch({})}>{t("notify.tab.channels")}</button>
        <button type="button" role="tab" aria-selected={tab === "sent"} className={tab === "sent" ? "on" : ""}
          onClick={() => setSearch({ tab: "sent" })}>{t("notify.tab.sent")}</button>
      </div>
      {tab === "channels" ? <Channels adding={adding} setAdding={setAdding} /> : <Sent />}
    </>
  );
}

type Msg = { tone: "ok" | "error"; text: string } | null;

function Channels({ adding, setAdding }: { adding: boolean; setAdding: (v: boolean) => void }) {
  const t = useT();
  const { data, error, reload } = useApi<ChannelsResponse>("/notify/channels");
  const [msg, setMsg] = useState<Msg>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const [testing, setTesting] = useState<number | null>(null);

  const test = async (c: Channel) => {
    setTesting(c.id);
    setMsg(null);
    try {
      const r = await api<TestResult>(`/notify/channels/${c.id}/test`, { method: "POST" });
      setMsg({ tone: r.ok ? "ok" : "error", text: `${c.name}: ${testText(t, r)}` });
    } catch (e) {
      setMsg({ tone: "error", text: `${c.name}: ${errorText(e)}` });
    } finally {
      setTesting(null);
      reload();
    }
  };
  const remove = async (c: Channel) => {
    if (!window.confirm(t("notify.deleteConfirm", { name: c.name }))) return;
    try {
      await api(`/notify/channels/${c.id}`, { method: "DELETE" });
      setMsg({ tone: "ok", text: t("notify.deleted", { name: c.name }) });
      reload();
    } catch (e) {
      setMsg({ tone: "error", text: errorText(e) });
    }
  };

  return (
    <>
      {error && <Notice tone="error">{error}</Notice>}
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      {adding && data && (
        <ChannelForm kinds={data.kinds} onCancel={() => setAdding(false)}
          onSaved={(c) => { setAdding(false); setMsg({ tone: "ok", text: t("notify.added", { name: c.name }) }); reload(); }} />
      )}
      {data && data.channels.length === 0 && !adding && (
        <section className="panel empty-keys">
          <IconBell size={22} aria-hidden="true" />
          <p className="muted">{t("notify.empty")}</p>
        </section>
      )}
      {data && data.channels.length > 0 && (
        <div className="table-wrap">
          <table className="table notify-table">
            <thead><tr><th>{t("notify.col.channel")}</th><th>{t("notify.col.to")}</th><th>{t("notify.col.language")}</th>
              <th>{t("notify.col.state")}</th><th><span className="sr-only">{t("notify.col.actions")}</span></th></tr></thead>
            <tbody>
              {data.channels.map((c) => editing === c.id ? (
                <tr key={c.id}><td colSpan={5}>
                  <ChannelForm kinds={data.kinds} channel={c} onCancel={() => setEditing(null)}
                    onSaved={(saved) => { setEditing(null); setMsg({ tone: "ok", text: t("notify.saved", { name: saved.name }) }); reload(); }} />
                </td></tr>
              ) : (
                <tr key={c.id} className={c.enabled ? "" : "row-off"}>
                  <td data-label={t("notify.col.channel")}><div className="strong">{c.name}</div><div className="muted small">{kindLabel(t, c.kind, c.kind_label)}</div></td>
                  <td data-label={t("notify.col.to")} className="mono small cell-url">{destination(c)}</td>
                  <td data-label={t("notify.col.language")} className="small">{t(c.language === "zh-TW" ? "notify.lang.zh-TW" : "notify.lang.en")}</td>
                  <td data-label={t("notify.col.state")} className="small"><ChannelState c={c} /></td>
                  <td className="cell-actions">
                    <button type="button" className="btn btn-small" disabled={testing === c.id} onClick={() => void test(c)}>
                      <IconSend size={14} aria-hidden="true" /> {testing === c.id ? t("notify.testing") : t("notify.test")}
                    </button>
                    <button type="button" className="btn btn-quiet btn-small" onClick={() => setEditing(c.id)}>
                      <IconPencil size={14} aria-hidden="true" /> {t("notify.edit")}
                    </button>
                    <button type="button" className="btn btn-quiet btn-small" onClick={() => void remove(c)}
                      aria-label={t("notify.deleteAria", { name: c.name })}>
                      <IconTrash size={14} aria-hidden="true" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function ChannelState({ c }: { c: Channel }) {
  const t = useT();
  const failing = c.last_error_at && (!c.last_ok_at || c.last_error_at > c.last_ok_at);
  return (
    <div className="notify-state">
      {!c.enabled ? <span className="chip chip-tone-off">{t("notify.state.off")}</span>
        : failing ? <span className="chip chip-tone-bad">{t("notify.state.failing")}</span>
        : c.last_ok_at ? <span className="chip chip-tone-ok">{t("notify.state.ok")}</span>
        : <span className="chip">{t("notify.state.untested")}</span>}
      {c.last_ok_at && <div className="muted" title={exact(c.last_ok_at)}>{t("notify.lastOk", { when: when(c.last_ok_at) })}</div>}
      {failing && c.last_error && <div className="notify-error" title={exact(c.last_error_at)}>{c.last_error}</div>}
    </div>
  );
}

function fieldLabel(t: Translator, f: FieldSpec, kind: ChannelKind): string {
  return t.maybe(`notify.field.${kind}.${f.name}`, t.maybe(`notify.field.${f.name}`, f.name));
}

function initial(f: FieldSpec, c: Channel | undefined, kind: KindInfo | undefined): string {
  if (f.part === "secret") return "";
  const v = c ? c.config[f.name] : kind?.defaults[f.name];
  if (v === undefined || v === null) return "";
  return Array.isArray(v) ? v.join("\n") : String(v);
}

function ChannelForm({ kinds, channel, onCancel, onSaved }: { kinds: KindInfo[]; channel?: Channel; onCancel: () => void;
  onSaved: (c: Channel) => void }) {
  const t = useT();
  const lang = useLang();
  const [kind, setKind] = useState<ChannelKind>(channel?.kind ?? "discord");
  const info = kinds.find((k) => k.kind === kind);
  const specs = FIELDS[kind];
  const blank = (k: ChannelKind) => Object.fromEntries(FIELDS[k].map((f) => [f.name, initial(f, channel, kinds.find((x) => x.kind === k))]));
  const [values, setValues] = useState<Record<string, string>>(() => blank(kind));
  const [name, setName] = useState(channel?.name ?? "");
  const [language, setLanguage] = useState(channel?.language ?? (lang === "zh-TW" ? "zh-TW" : "en"));
  const [inside, setInside] = useState(channel?.inside_network ?? false);
  const [enabled, setEnabled] = useState(channel?.enabled ?? true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ text: string; field?: string } | null>(null);

  const pick = (k: ChannelKind) => { setKind(k); setValues(blank(k)); setError(null); };
  const set = (n: string, v: string) => setValues((old) => ({ ...old, [n]: v }));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const config: Record<string, unknown> = {};
    const secret: Record<string, unknown> = {};
    for (const f of specs) {
      const raw = values[f.name] ?? "";
      if (f.part === "secret") {
        // Editing: an empty box keeps what is stored; a value replaces it.
        if (raw.trim()) secret[f.name] = f.type === "headers" ? parseHeaders(raw) : raw.trim();
        continue;
      }
      if (!raw.trim()) continue;
      config[f.name] = f.type === "list" ? raw.split(/[\s,;]+/).filter(Boolean) : f.type === "number" ? Number(raw) : raw.trim();
    }
    try {
      const body = { name: name.trim() || kindLabel(t, kind, info?.label ?? kind), language, inside_network: inside, enabled, config, secret };
      const r = channel
        ? await api<{ channel: Channel }>(`/notify/channels/${channel.id}`, { method: "PATCH", body })
        : await api<{ channel: Channel }>("/notify/channels", { method: "POST", body: { ...body, kind } });
      onSaved(r.channel);
    } catch (err) {
      const field = err instanceof ApiError ? (err.detail.field as string | undefined) : undefined;
      setError({ text: errorText(err), field });
    } finally {
      setBusy(false);
    }
  };

  const shown = specs.filter((f) => !f.advanced);
  const advanced = specs.filter((f) => f.advanced);
  const input = (f: FieldSpec) => {
    const id = `nf-${f.name}`;
    const label = fieldLabel(t, f, kind);
    const hint = f.part === "secret" && channel?.secret_hints[f.name]
      ? t("notify.form.keep", { hint: channel.secret_hints[f.name] })
      : t.maybe(`notify.hint.${kind}.${f.name}`, "") || undefined;
    const err = error?.field === f.name ? error.text : null;
    if (f.type === "list" || f.type === "headers") {
      return (
        <div key={f.name} className={`field${err ? " has-error" : ""}`}>
          <label htmlFor={id}>{label}</label>
          <textarea id={id} className="mono" rows={2} value={values[f.name] ?? ""} placeholder={f.placeholder}
            onChange={(e) => set(f.name, e.target.value)} />
          {hint && !err && <p className="field-hint">{hint}</p>}
          {err && <p className="field-error">{err}</p>}
        </div>
      );
    }
    if (f.type === "select") {
      return (
        <div key={f.name} className="field">
          <label htmlFor={id}>{label}</label>
          <select id={id} value={values[f.name] || f.options?.[0]} onChange={(e) => set(f.name, e.target.value)}>
            {f.options?.map((o) => <option key={o} value={o}>{t.maybe(`notify.security.${o}`, o)}</option>)}
          </select>
          {hint && <p className="field-hint">{hint}</p>}
        </div>
      );
    }
    return (
      <Field key={f.name} label={label} name={`nf-${f.name}`} id={id} type={f.type === "password" ? "password" : f.type === "number" ? "number" : "text"}
        autoComplete="off" value={values[f.name] ?? ""} placeholder={f.placeholder} onChange={(e) => set(f.name, e.target.value)}
        required={f.required && !(f.part === "secret" && channel?.secret_hints[f.name])} hint={hint} error={err} />
    );
  };

  return (
    <section className="panel panel-link notify-form" aria-labelledby="notify-form-title">
      <h2 id="notify-form-title">{channel ? t("notify.form.editTitle", { name: channel.name }) : t("notify.form.title")}</h2>
      <form onSubmit={submit}>
        {!channel && (
          <fieldset className="allowlist">
            <legend>{t("notify.form.kind")}</legend>
            <div className="kind-picks" role="radiogroup" aria-label={t("notify.form.kind")}>
              {KIND_ORDER.map((k) => (
                <label key={k} className={`card-pick kind-pick${k === kind ? " on" : ""}`}>
                  <input type="radio" name="channel-kind" checked={k === kind} onChange={() => pick(k)} />
                  <span className="strong">{kindLabel(t, k, kinds.find((x) => x.kind === k)?.label ?? k)}</span>
                </label>
              ))}
            </div>
          </fieldset>
        )}
        <p className="muted small kind-note">
          {t.maybe(`notify.kind.${kind}`, "")}{" "}
          <a href={guideHref("notifications", GUIDE_ANCHOR[kind], lang)} target="_blank" rel="noreferrer">{t("notify.form.howTo")}</a>
        </p>
        <div className="grid-2">
          <Field label={t("notify.form.name")} name="nf-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={64}
            placeholder={kindLabel(t, kind, info?.label ?? kind)} error={error?.field === "name" ? error.text : null} />
          <div className="field">
            <label htmlFor="nf-language">{t("notify.form.language")}</label>
            <select id="nf-language" value={language} onChange={(e) => setLanguage(e.target.value)}>
              <option value="en">{t("notify.lang.en")}</option>
              <option value="zh-TW">{t("notify.lang.zh-TW")}</option>
            </select>
            <p className="field-hint">{t("notify.form.languageHint")}</p>
          </div>
          {shown.map(input)}
        </div>
        {advanced.length > 0 && (
          <details className="gw-advanced">
            <summary>{t("notify.form.advanced")}</summary>
            <div className="grid-2">{advanced.map(input)}</div>
          </details>
        )}
        <label className="check provider-check">
          <input type="checkbox" checked={inside} onChange={(e) => setInside(e.target.checked)} />
          <span>{t.rich("notify.form.inside", { strong: (s) => <strong>{s}</strong> })}</span>
        </label>
        <label className="check provider-check">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
          <span>{t("notify.form.enabled")}</span>
        </label>
        {error && !specs.some((f) => f.name === error.field) && error.field !== "name" && <Notice tone="error">{error.text}</Notice>}
        <div className="row-gap notify-actions">
          <button type="submit" className="btn btn-primary" disabled={busy}>{channel ? t("notify.form.save") : t("notify.form.add")}</button>
          <button type="button" className="btn btn-quiet" onClick={onCancel}>{t("common.cancel")}</button>
        </div>
      </form>
    </section>
  );
}

// "Name: value" lines.
export function parseHeaders(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of text.split("\n")) {
    const i = line.indexOf(":");
    if (i > 0) out[line.slice(0, i).trim()] = line.slice(i + 1).trim();
  }
  return out;
}

const STATUS_TONE: Record<Delivery["status"], string> = { sent: "chip-tone-ok", pending: "chip-tone-wait", failed: "chip-tone-run", dropped: "chip-tone-bad" };

function Sent() {
  const t = useT();
  const [status, setStatus] = useState("");
  const [channel, setChannel] = useState("");
  const [before, setBefore] = useState<number[]>([]);
  const params = new URLSearchParams();
  if (status) params.set("status", status);
  if (channel) params.set("channel_id", channel);
  if (before.length) params.set("before", String(before[before.length - 1]));
  const { data, error, reload } = useApi<DeliveriesResponse>(`/notify/deliveries?${params.toString()}`);
  const channels = useApi<ChannelsResponse>("/notify/channels");
  return (
    <>
      <div className="notify-filters" role="group" aria-label={t("notify.sent.filter")}>
        <label className="field">
          <span>{t("notify.sent.channel")}</span>
          <select value={channel} onChange={(e) => { setChannel(e.target.value); setBefore([]); }}>
            <option value="">{t("notify.sent.all")}</option>
            {channels.data?.channels.map((c) => <option key={c.id} value={String(c.id)}>{c.name}</option>)}
          </select>
        </label>
        <label className="field">
          <span>{t("notify.sent.status")}</span>
          <select value={status} onChange={(e) => { setStatus(e.target.value); setBefore([]); }}>
            <option value="">{t("notify.sent.all")}</option>
            {(["sent", "failed", "pending", "dropped"] as const).map((s) => <option key={s} value={s}>{t(`notify.status.${s}`)}</option>)}
          </select>
        </label>
        <button type="button" className="btn btn-quiet" onClick={reload}>{t("notify.sent.refresh")}</button>
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      {data && <p className="muted small">{t("notify.sent.kept", { days: String(data.kept_days) })}</p>}
      {data && data.deliveries.length === 0 && (
        <section className="panel empty-keys"><IconSend size={22} aria-hidden="true" /><p className="muted">{t("notify.sent.empty")}</p></section>
      )}
      {data && data.deliveries.length > 0 && (
        <div className="table-wrap">
          <table className="table notify-sent">
            <thead><tr><th>{t("notify.sent.when")}</th><th>{t("notify.col.channel")}</th><th>{t("notify.sent.what")}</th>
              <th>{t("notify.sent.status")}</th><th>{t("notify.sent.detail")}</th></tr></thead>
            <tbody>
              {data.deliveries.map((d) => (
                <tr key={d.id}>
                  <td data-label={t("notify.sent.when")} className="small" title={exact(d.created_at)}>{when(d.created_at)}</td>
                  <td data-label={t("notify.col.channel")}><div className="strong">{d.channel}</div></td>
                  <td data-label={t("notify.sent.what")} className="small">{t.maybe(`notify.event.${d.event}`, d.event)}</td>
                  <td data-label={t("notify.sent.status")}>
                    <span className={`chip ${STATUS_TONE[d.status]}`}>{t(`notify.status.${d.status}`)}</span>
                    {d.attempts > 1 && <div className="muted small">{t("notify.sent.attempts", { n: String(d.attempts) })}</div>}
                  </td>
                  <td data-label={t("notify.sent.detail")} className="small">
                    {d.error && <div className="notify-error">{d.error}</div>}
                    {d.next_at && <div className="muted" title={exact(d.next_at)}>{t("notify.sent.next", { when: when(d.next_at) })}</div>}
                    {d.sent_at && !d.error && <span className="muted" title={exact(d.sent_at)}>{t("notify.sent.at", { when: when(d.sent_at) })}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="row-gap notify-actions">
        {before.length > 0 && <button type="button" className="btn btn-quiet" onClick={() => setBefore(before.slice(0, -1))}>{t("notify.sent.newer")}</button>}
        {data?.next_before && <button type="button" className="btn btn-quiet" onClick={() => setBefore([...before, data.next_before!])}>{t("notify.sent.older")}</button>}
      </div>
    </>
  );
}
