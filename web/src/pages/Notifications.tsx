import { IconBell, IconBellOff, IconHeartbeat, IconPencil, IconPlus, IconSend, IconTrash } from "@tabler/icons-react";
import { useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";

import { useAuth } from "../auth";
import { HelpLink, HelpLinks } from "../components/HelpLink";
import { Field, Notice, PageHeader } from "../components/ui";
import { useLang, useT, type Translator } from "../i18n/react";
import { extText } from "../lib/advisor";
import { api, ApiError, errorText } from "../lib/api";
import { exact, when } from "../lib/format";
import { guideHref } from "../lib/guide";
import { useApi } from "../lib/useApi";
import { useLiveAlerts } from "../lib/liveAlerts";
import { shown, useInfo } from "../lib/info";
import { notifyTabs as extTabs } from "../ext";

// 1.6.4 (#191): the admins' Notifications page. Channels (where alerts go: add, change, send a test, delete; a quiet
// window each), Events (the alerts now, with mute; each event kind on or off, its threshold and its channels) and
// Sent (what went out, kept 30 days).

export type ChannelKind = "discord" | "slack" | "telegram" | "line" | "teams" | "email" | "webhook" | "ntfy" | "pagerduty";
export type Channel = {
  id: number; name: string; kind: ChannelKind; kind_label: string; language: string; inside_network: boolean;
  enabled: boolean; config: Record<string, unknown>; secret_hints: Record<string, string>; cap_per_minute: number | null;
  created_by: string | null; created_at: string; updated_at: string; last_ok_at: string | null;
  last_error_at: string | null; last_error: string | null; kinds: string[] | null; quiet: Quiet | null;
};
export type Quiet = { start: string; end: string; tz: string };
type KindInfo = { kind: ChannelKind; label: string; cap_per_minute: number; secrets: string[]; required_secrets: string[];
  defaults: Record<string, unknown> };
type ChannelsResponse = { channels: Channel[]; kinds: KindInfo[]; languages: string[] };
type Delivery = { id: number; channel_id: number; channel: string; kind: ChannelKind; alert_id: number | null;
  alert_kind: string | null; alert_scope: string | null; event: string;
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
  const asked = search.get("tab");
  // 1.6.4 (#191): an extension's tabs after Sent, once /api/info lists their features (none in the community edition).
  const { user } = useAuth();
  // Also whether this server sends at all (FORGEYARD_NOTIFY=off on a copy of a server's data): a banner says so.
  const info = useInfo();
  const moreTabs = extTabs.filter((x) => shown(info, x, user?.role === "admin"));
  const more = moreTabs.find((x) => x.id === asked);
  // An extension's tab asked for by the address: nothing until /api/info answered, rather than Channels for a moment.
  const waiting = !info && extTabs.some((x) => x.id === asked);
  const tab = more ? more.id : asked === "sent" || asked === "events" ? asked : "channels";
  const [adding, setAdding] = useState(false);
  return (
    <>
      <PageHeader index={t("notify.index")} title={t("notify.title")} lead={t("notify.lead")}
        actions={tab === "channels" && (
          <button type="button" className="btn btn-primary" aria-expanded={adding} onClick={() => setAdding((v) => !v)}>
            <IconPlus size={16} aria-hidden="true" /> {t("notify.add")}
          </button>
        )} />
      {info?.notify_sending === false && (
        <Notice tone="warn">
          <strong>{t("notify.off.title")}</strong> {t("notify.off.body")}{" "}
          <HelpLink page="notifications" anchor="copies-of-a-server">{t("notify.off.help")}</HelpLink>
        </Notice>
      )}
      <HelpLinks>
        <HelpLink page="notifications">{t("notify.help.channels")}</HelpLink>
        <HelpLink page="notifications" anchor="limits-and-cost">{t("notify.help.limits")}</HelpLink>
        <HelpLink page="notifications" anchor="check-a-webhooks-signature">{t("notify.help.signing")}</HelpLink>
      </HelpLinks>
      <div className="tabs" role="tablist" aria-label={t("notify.tabs")}>
        <button type="button" role="tab" aria-selected={tab === "channels"} className={tab === "channels" ? "on" : ""}
          onClick={() => setSearch({})}>{t("notify.tab.channels")}</button>
        <button type="button" role="tab" aria-selected={tab === "events"} className={tab === "events" ? "on" : ""}
          onClick={() => setSearch({ tab: "events" })}>{t("notify.tab.events")}</button>
        <button type="button" role="tab" aria-selected={tab === "sent"} className={tab === "sent" ? "on" : ""}
          onClick={() => setSearch({ tab: "sent" })}>{t("notify.tab.sent")}</button>
        {moreTabs.map((x) => (
          <button key={x.id} type="button" role="tab" aria-selected={tab === x.id} className={tab === x.id ? "on" : ""}
            onClick={() => setSearch({ tab: x.id })}>{x.label(t)}</button>
        ))}
      </div>
      {waiting ? null : more ? <div role="tabpanel">{more.render()}</div>
        : tab === "channels" ? <Channels adding={adding} setAdding={setAdding} /> : tab === "events" ? <Events /> : <Sent />}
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
                    onSaved={(saved, dropped) => {
                      setEditing(null);
                      // 1.6.5: an address on another server drops the stored secrets that were not entered again.
                      setMsg({ tone: "ok", text: dropped.length
                        ? t("notify.savedDropped", { name: saved.name, fields: dropped.map((f) => t.maybe(`notify.field.${saved.kind}.${f}`, t.maybe(`notify.field.${f}`, f))).join(", ") })
                        : t("notify.saved", { name: saved.name }) });
                      reload();
                    }} />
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
      <Heartbeat />
    </>
  );
}

// 1.6.4 PR 3: the heartbeat ping URL (forgeyard/notify/heartbeat.py). The server calls it every minute while its
// background work runs; the outside service alerts when the pings stop. The URL is write-only, like channel secrets.
export type HeartbeatInfo = { set: boolean; hint: string | null; inside_network: boolean; updated_by: string | null;
  updated_at: string | null; every_seconds: number; last_ok_at: string | null; last_ms: number | null;
  last_error_at: string | null; last_error: string | null; last_code: string | null; not_sending: string | null };

// The last error in the reader's language: explained by its code, with the server's own words.
export function heartbeatError(t: Translator, hb: HeartbeatInfo): string {
  const msg = hb.last_error ?? "";
  if (t.lang === "en") return msg;
  return t.maybe(hb.last_code === "not_sent" ? "notify.hb.notSent" : `notify.result.${hb.last_code}`, "{message}").replace("{message}", msg);
}

function Heartbeat() {
  const t = useT();
  const lang = useLang();
  const { data, error, reload } = useApi<{ heartbeat: HeartbeatInfo }>("/notify/heartbeat");
  const [editing, setEditing] = useState(false);
  const [url, setUrl] = useState("");
  const [inside, setInside] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<Msg>(null);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const hb = data?.heartbeat;
  const open = () => { setUrl(""); setInside(hb?.inside_network ?? false); setFieldError(null); setEditing(true); };
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFieldError(null);
    try {
      await api("/notify/heartbeat", { method: "PUT", body: { url: url.trim() || null, inside_network: inside } });
      setEditing(false);
      setMsg({ tone: "ok", text: t("notify.hb.saved") });
      reload();
    } catch (err) {
      setFieldError(errorText(err));
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!window.confirm(t("notify.hb.removeConfirm"))) return;
    try {
      await api("/notify/heartbeat", { method: "DELETE" });
      setMsg({ tone: "ok", text: t("notify.hb.removed") });
      reload();
    } catch (err) {
      setMsg({ tone: "error", text: errorText(err) });
    }
  };
  const failing = !!hb?.last_error_at && (!hb.last_ok_at || hb.last_error_at > hb.last_ok_at);
  return (
    <section className="panel notify-heartbeat" aria-labelledby="notify-hb-title">
      <h2 id="notify-hb-title">{t("notify.hb.title")}</h2>
      <p className="muted small">{t("notify.hb.lead")}{" "}
        <a href={guideHref("notifications", "when-the-server-itself-is-down", lang)} target="_blank" rel="noreferrer">{t("notify.hb.howTo")}</a></p>
      {error && <Notice tone="error">{error}</Notice>}
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      {hb && hb.set && !editing && (
        <div className="notify-hb-now">
          <div className="notify-hb-url">
            <span className="mono small cell-url">{hb.hint}</span>
            {hb.inside_network && <span className="chip">{t("notify.hb.inside")}</span>}
          </div>
          <div className="notify-state small">
            {failing ? <span className="chip chip-tone-bad">{hb.last_code === "not_sent" || hb.last_code === "notify_off" ? t("notify.hb.stopped") : t("notify.state.failing")}</span>
              : hb.last_ok_at ? <span className="chip chip-tone-ok">{t("notify.state.ok")}</span>
              : <span className="chip">{t("notify.hb.waiting", { seconds: String(hb.every_seconds) })}</span>}
            {hb.last_ok_at && <div className="muted" title={exact(hb.last_ok_at)}>{t("notify.hb.lastOk", { when: when(hb.last_ok_at), ms: String(hb.last_ms ?? 0) })}</div>}
            {failing && hb.last_error && <div className="notify-error" title={exact(hb.last_error_at)}>{heartbeatError(t, hb)}</div>}
          </div>
          <div className="row-gap">
            <button type="button" className="btn btn-small" onClick={open}><IconPencil size={14} aria-hidden="true" /> {t("notify.edit")}</button>
            <button type="button" className="btn btn-quiet btn-small" onClick={() => void remove()}>
              <IconTrash size={14} aria-hidden="true" /> {t("notify.hb.remove")}</button>
            <button type="button" className="btn btn-quiet btn-small" onClick={reload}>{t("notify.sent.refresh")}</button>
          </div>
        </div>
      )}
      {hb && !hb.set && !editing && (
        <button type="button" className="btn" onClick={open}><IconHeartbeat size={16} aria-hidden="true" /> {t("notify.hb.set")}</button>
      )}
      {editing && (
        <form onSubmit={save} className="notify-hb-form">
          <Field label={t("notify.hb.url")} name="hb-url" id="hb-url" type="password" autoComplete="off" value={url}
            placeholder="https://hc-ping.com/…" onChange={(e) => setUrl(e.target.value)} required={!hb?.set}
            hint={hb?.set && hb.hint ? t("notify.form.keep", { hint: hb.hint }) : t("notify.hb.urlHint")} error={fieldError} />
          <label className="check provider-check">
            <input type="checkbox" checked={inside} onChange={(e) => setInside(e.target.checked)} />
            <span>{t.rich("notify.hb.insideLong", { strong: (s) => <strong>{s}</strong> })}</span>
          </label>
          <div className="row-gap notify-actions">
            <button type="submit" className="btn btn-primary" disabled={busy}>{t("notify.form.save")}</button>
            <button type="button" className="btn btn-quiet" onClick={() => setEditing(false)}>{t("common.cancel")}</button>
          </div>
        </form>
      )}
    </section>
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
      {c.quiet && <div className="muted">{t("notify.quiet.shown", { start: c.quiet.start, end: c.quiet.end, tz: c.quiet.tz })}</div>}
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
  onSaved: (c: Channel, dropped: string[]) => void }) {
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
  const [quietOn, setQuietOn] = useState(Boolean(channel?.quiet));
  const [quietStart, setQuietStart] = useState(channel?.quiet?.start ?? "22:00");
  const [quietEnd, setQuietEnd] = useState(channel?.quiet?.end ?? "07:00");
  const quietTz = channel?.quiet?.tz ?? browserZone();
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
      const quiet = quietOn ? { start: quietStart, end: quietEnd, tz: quietTz } : null;
      const body = { name: name.trim() || kindLabel(t, kind, info?.label ?? kind), language, inside_network: inside, enabled, config, secret, quiet };
      const r = channel
        ? await api<{ channel: Channel; dropped_secrets?: string[] }>(`/notify/channels/${channel.id}`, { method: "PATCH", body })
        : await api<{ channel: Channel; dropped_secrets?: string[] }>("/notify/channels", { method: "POST", body: { ...body, kind } });
      onSaved(r.channel, r.dropped_secrets ?? []);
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
        <fieldset className="notify-quiet">
          <label className="check provider-check">
            <input type="checkbox" checked={quietOn} onChange={(e) => setQuietOn(e.target.checked)} />
            <span>{t.rich("notify.quiet.on", { strong: (x) => <strong>{x}</strong> })}</span>
          </label>
          {quietOn && (
            <div className="notify-quiet-times">
              <div className="field">
                <label htmlFor="nf-quiet-start">{t("notify.quiet.start")}</label>
                <input id="nf-quiet-start" type="time" value={quietStart} required onChange={(e) => setQuietStart(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="nf-quiet-end">{t("notify.quiet.end")}</label>
                <input id="nf-quiet-end" type="time" value={quietEnd} required onChange={(e) => setQuietEnd(e.target.value)} />
              </div>
              <p className="field-hint">{t("notify.quiet.hint", { tz: quietTz })}</p>
            </div>
          )}
          {error?.field === "quiet" && <p className="field-error">{error.text}</p>}
        </fieldset>
        {error && !specs.some((f) => f.name === error.field) && error.field !== "name" && error.field !== "quiet" && <Notice tone="error">{error.text}</Notice>}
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
                  <td data-label={t("notify.sent.what")} className="small">
                    <div>{t.maybe(`notify.event.${d.event}`, d.event)}</div>
                    {d.alert_kind && <div className="muted">{kindName(t, d.alert_kind)}</div>}
                  </td>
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

// The browser's time zone: a channel's quiet window is kept in it (the server compares in that zone).
export function browserZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

// ------------------------------------------------------------------ Events (1.6.4 PR 2)
type EventKind = { kind: string; group: string; severity: Severity; on: boolean; default_on: boolean; threshold: number | null;
  threshold_default: number | null; threshold_range: [number, number] | null; unit: string | null; wait_seconds: number;
  repeat_hours: number | null; resolve: boolean; extension: boolean; channels: number[];
  // An extension's kind: its name and description per language, as it registered them (null: none given).
  label: Texts; description: Texts };
type Texts = Partial<Record<string, string>> | null;
type KindsResponse = { kinds: EventKind[]; channels: { id: number; name: string; kind: ChannelKind; enabled: boolean }[] };
type Severity = "error" | "warning" | "info";
export type Alert = { id: number; key: string; kind: string; scope: string; severity: Severity; state: "pending" | "firing" | "resolved";
  facts: Record<string, unknown>; since_at: string; fired_at: string | null; resolved_at: string | null; last_sent_at: string | null;
  muted_until: string | null; flapping: boolean; held: string | null; sent: string | null;
  // 1.8.2 (#479): an admin's acknowledgement (acked_by null: the account was deleted since); when the row last changed.
  acked_at: string | null; acked_by: string | null; changed_at: string | null };
type AlertsResponse = { alerts: Alert[]; evaluated_at: string | null; every_seconds: number; advisor_ms: number | null;
  advisor_every_seconds: number; channels_on: number; mute_hours: number[] };

const SEVERITY_TONE: Record<Severity, string> = { error: "chip-tone-bad", warning: "chip-tone-run", info: "chip-tone-wait" };
const GROUP_ORDER = ["machines", "deployments", "budgets", "gateway", "setup", "notifications", "extensions"];

// An extension's words in the reader's language, else its English, else null.
function inLang(texts: Texts | undefined, lang: string): string | null {
  return texts?.[lang] || texts?.en || null;
}

// An event kind's name in the reader's language. An extension's kinds are its finding ids: named by the `label` it
// registered (1.6.4, GET /api/notify/kinds), else by the id.
export function kindName(t: Translator, kind: string, label?: Texts): string {
  return t.maybe(`notify.eventKind.${kind}`, inLang(label, t.lang) ?? kind);
}

// How often a firing error is sent again: in days when it is whole days ("every 7 days" / "每 7 天"), else hours.
export function repeatText(t: Translator, hours: number): string {
  if (hours % 24 === 0) return hours === 24 ? t("notify.kinds.repeats.daily") : t("notify.kinds.repeats.days", { n: String(hours / 24) });
  return hours === 1 ? t("notify.kinds.repeats.hourly") : t("notify.kinds.repeats.hours", { n: String(hours) });
}

// A mute's length: "1 h", "8 h", "1 day" / "1 小時", "8 小時", "1 天".
export function muteSpan(t: Translator, hours: number): string {
  return hours > 0 && hours % 24 === 0 ? t.plural("notify.alerts.days", hours / 24) : t("notify.alerts.hours", { n: String(hours) });
}

// What an alert is about, from its facts (names the server sent). A finding's title stays in English, except an
// extension's own finding, which its `findingTexts` entry writes in the reader's language (1.6.4, web/src/ext).
export function alertSubject(t: Translator, a: Pick<Alert, "kind" | "facts">): string {
  const f = a.facts;
  const s = (k: string) => (f[k] === undefined || f[k] === null ? "" : String(f[k]));
  const own = typeof f.finding === "string" ? extText("title", f.finding, t.lang, f) : null;
  if (own !== null) return own;
  switch (a.kind) {
    case "gpu.temperature": return t("notify.subject.gpu", { machine: s("machine"), gpu: s("gpu"), celsius: s("celsius") });
    case "gpu.ecc": case "gpu.xid": return t("notify.subject.card", { machine: s("machine"), gpu: s("gpu") });
    case "budget.80": case "budget.100": return t("notify.subject.budget", { name: s("name"), percent: s("percent") });
    case "provider.errors": return t("notify.subject.rate", { name: s("provider"), percent: s("percent") });
    case "gateway.error_rate": return t("notify.subject.rate", { name: "/v1", percent: s("percent") });
    case "notify.channel_failing": return s("channel");
    case "batch.expired": return t("notify.subject.batch", { batch: s("batch"), left: s("left"), total: s("total") });
    default:
      // A Setup health finding (setup.*, an extension's kind) is named by its title; the rest by what it is about.
      if (a.kind.startsWith("setup.") || f.finding !== undefined) return s("title") || a.kind;
      return s("deployment") || s("machine") || s("title") || a.kind;
  }
}

function Events() {
  const t = useT();
  const alerts = useApi<AlertsResponse>("/notify/alerts");
  // 1.8.2 (#479): the rows live from the shell's stream; this answer still gives when they were checked and the mutes.
  const live = useLiveAlerts();
  const kinds = useApi<KindsResponse>("/notify/kinds");
  const [msg, setMsg] = useState<Msg>(null);
  const labelOf = (kind: string) => kinds.data?.kinds.find((k) => k.kind === kind)?.label;
  const mute = async (a: Alert, hours: number) => {
    setMsg(null);
    try {
      await api(`/notify/alerts/${a.id}/mute`, { method: "POST", body: { hours } });
      setMsg({ tone: "ok", text: hours ? t("notify.alerts.muted", { what: alertSubject(t, a), span: muteSpan(t, hours) })
        : t("notify.alerts.unmuted", { what: alertSubject(t, a) }) });
      alerts.reload();
    } catch (e) {
      setMsg({ tone: "error", text: errorText(e) });
    }
  };
  const ack = async (a: Alert) => {
    setMsg(null);
    try {
      await live?.ack(a);
    } catch (e) {
      setMsg({ tone: "error", text: errorText(e) });
    }
  };
  const data = alerts.data;
  const rows = (live?.alerts ?? data?.alerts ?? []).filter((a) => a.state !== "resolved");
  return (
    <>
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      <section className="panel notify-alerts" aria-labelledby="notify-alerts-title">
        <div className="row-gap notify-alerts-head">
          <h2 id="notify-alerts-title">{t("notify.alerts.title")}</h2>
          <button type="button" className="btn btn-quiet btn-small" onClick={alerts.reload}>{t("notify.sent.refresh")}</button>
        </div>
        {alerts.error && <Notice tone="error">{alerts.error}</Notice>}
        {data && data.channels_on === 0 && <p className="muted">{t("notify.alerts.noChannel")}</p>}
        {data && (
          <p className="muted small">{data.evaluated_at
            ? t("notify.alerts.checked", { when: when(data.evaluated_at), seconds: String(data.every_seconds) })
            : t("notify.alerts.notYet", { seconds: String(data.every_seconds) })}</p>
        )}
        {data && rows.length === 0 && <p className="muted">{t("notify.alerts.none")}</p>}
        {data && rows.length > 0 && (
          <div className="table-wrap">
            <table className="table notify-alerts-table">
              <thead><tr><th>{t("notify.alerts.what")}</th><th>{t("notify.alerts.state")}</th><th>{t("notify.alerts.since")}</th>
                <th>{t("notify.alerts.ack")}</th><th>{t("notify.alerts.mute")}</th></tr></thead>
              <tbody>
                {rows.map((a) => (
                  <tr key={a.id}>
                    <td data-label={t("notify.alerts.what")}>
                      <div className="strong">{typeof a.facts.path === "string" && a.facts.path.startsWith("/")
                        ? <Link to={a.facts.path}>{alertSubject(t, a)}</Link> : alertSubject(t, a)}</div>
                      <div className="muted small">{kindName(t, a.kind, labelOf(a.kind))}</div>
                    </td>
                    <td data-label={t("notify.alerts.state")}>
                      <div className="notify-state">
                        <span className={`chip ${a.state === "firing" ? SEVERITY_TONE[a.severity] : "chip-tone-off"}`}>
                          {t(`notify.alertState.${a.state}`)} · {t(`advisor.severity.${a.severity}`)}</span>
                        {a.flapping && <span className="chip chip-tone-wait">{t("notify.alerts.flapping")}</span>}
                        {a.held && <span className="chip chip-tone-wait" title={a.held}>{t("notify.alerts.held")}</span>}
                      </div>
                    </td>
                    <td data-label={t("notify.alerts.since")} className="small" title={exact(a.since_at)}>{when(a.since_at)}</td>
                    <td data-label={t("notify.alerts.ack")} className="small">
                      {a.acked_at ? (
                        <span title={exact(a.acked_at)}>{a.acked_by ? t("notify.live.ackedBy", { who: a.acked_by, when: when(a.acked_at) })
                          : t("notify.live.acked", { when: when(a.acked_at) })}</span>
                      ) : a.state === "firing" ? (
                        <button type="button" className="btn btn-quiet btn-small" onClick={() => void ack(a)}
                          aria-label={t("notify.live.ackAria", { what: alertSubject(t, a) })}>{t("notify.live.ack")}</button>
                      ) : <span className="muted">—</span>}
                    </td>
                    <td data-label={t("notify.alerts.mute")} className="small">
                      {a.muted_until ? (
                        <div className="notify-state">
                          <span className="muted" title={exact(a.muted_until)}>{t("notify.alerts.mutedUntil", { when: exact(a.muted_until) })}</span>
                          <button type="button" className="btn btn-quiet btn-small" onClick={() => void mute(a, 0)}>{t("notify.alerts.unmute")}</button>
                        </div>
                      ) : (
                        <div className="row-gap notify-mute" role="group" aria-label={t("notify.alerts.muteAria", { what: alertSubject(t, a) })}>
                          <IconBellOff size={14} aria-hidden="true" />
                          {data.mute_hours.map((h) => (
                            <button key={h} type="button" className="btn btn-quiet btn-small" onClick={() => void mute(a, h)}>
                              {muteSpan(t, h)}</button>
                          ))}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {kinds.error && <Notice tone="error">{kinds.error}</Notice>}
      {kinds.data && <KindsTable data={kinds.data} onSaved={(_r, text) => { kinds.reload(); setMsg({ tone: "ok", text }); }}
        onError={(text) => setMsg({ tone: "error", text })} />}
    </>
  );
}

function KindsTable({ data, onSaved, onError }: { data: KindsResponse; onSaved: (r: KindsResponse, text: string) => void;
  onError: (text: string) => void }) {
  const t = useT();
  const groups = GROUP_ORDER.filter((g) => data.kinds.some((k) => k.group === g));
  return (
    <section className="panel notify-kinds" aria-labelledby="notify-kinds-title">
      <h2 id="notify-kinds-title">{t("notify.kinds.title")}</h2>
      <p className="muted small">{t("notify.kinds.lead")}</p>
      {data.channels.length === 0 && <p className="muted">{t("notify.kinds.noChannels")}</p>}
      {groups.map((g) => (
        <div key={g} className="notify-kind-group">
          <h3>{t.maybe(`notify.kindGroup.${g}`, g)}</h3>
          <ul className="notify-kind-list">
            {data.kinds.filter((k) => k.group === g).map((k) => (
              // Keyed by what was saved: a saved change starts the row again from the server's answer.
              <KindRow key={`${k.kind}:${k.on}:${k.threshold}:${k.channels.join(",")}`} k={k} channels={data.channels} onSaved={onSaved} onError={onError} />
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}

function KindRow({ k, channels, onSaved, onError }: { k: EventKind; channels: KindsResponse["channels"];
  onSaved: (r: KindsResponse, text: string) => void; onError: (text: string) => void }) {
  const t = useT();
  const [on, setOn] = useState(k.on);
  const [threshold, setThreshold] = useState(k.threshold === null ? "" : String(k.threshold));
  const [picked, setPicked] = useState<number[]>(k.channels);
  const [busy, setBusy] = useState(false);
  const same = (a: number[], b: number[]) => a.length === b.length && a.every((x) => b.includes(x));
  const dirty = on !== k.on || (k.threshold !== null && Number(threshold) !== k.threshold) || !same(picked, k.channels);
  const save = async () => {
    setBusy(true);
    try {
      const body: Record<string, unknown> = { on, channels: picked };
      if (k.threshold !== null) body.threshold = Number(threshold);
      const r = await api<KindsResponse>(`/notify/kinds/${encodeURIComponent(k.kind)}`, { method: "PATCH", body });
      onSaved(r, t("notify.kinds.saved", { kind: kindName(t, k.kind, k.label) }));
    } catch (e) {
      onError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const id = `kind-${k.kind.replace(/[^a-z0-9]/gi, "-")}`;
  return (
    <li className={`notify-kind${on ? "" : " row-off"}`}>
      <div className="notify-kind-main">
        <label className="check" htmlFor={`${id}-on`}>
          <input id={`${id}-on`} type="checkbox" checked={on} onChange={(e) => setOn(e.target.checked)} />
          <span className="strong">{kindName(t, k.kind, k.label)}</span>
        </label>
        <span className={`chip ${SEVERITY_TONE[k.severity]}`}>{t(`advisor.severity.${k.severity}`)}</span>
        <p className="muted small">{t.maybe(`notify.eventDesc.${k.kind}`, inLang(k.description, t.lang) ?? "")}{t.lang === "zh-TW" ? "" : " "}
          {k.repeat_hours && k.severity === "error" ? repeatText(t, k.repeat_hours) : ""}</p>
      </div>
      {!k.threshold_range && <div className="notify-threshold-none" aria-hidden="true" />}
      {k.threshold_range && (
        <div className="field notify-threshold">
          <label htmlFor={`${id}-threshold`}>{t.maybe(`notify.unit.${k.unit ?? "number"}`, t("notify.unit.number"))}</label>
          <input id={`${id}-threshold`} type="number" min={k.threshold_range[0]} max={k.threshold_range[1]} step="1"
            value={threshold} onChange={(e) => setThreshold(e.target.value)} />
        </div>
      )}
      <fieldset className="notify-kind-channels">
        <legend className="sr-only">{t("notify.kinds.channelsFor", { kind: kindName(t, k.kind, k.label) })}</legend>
        {channels.map((c) => (
          <label key={c.id} className={`check${c.enabled ? "" : " muted"}`}>
            <input type="checkbox" checked={picked.includes(c.id)}
              onChange={(e) => setPicked((p) => (e.target.checked ? [...p, c.id] : p.filter((x) => x !== c.id)))} />
            <span>{c.name}</span>
          </label>
        ))}
      </fieldset>
      <div className="notify-kind-save">
        <button type="button" className="btn btn-small" disabled={!dirty || busy} onClick={() => void save()}>{t("notify.form.save")}</button>
      </div>
    </li>
  );
}
