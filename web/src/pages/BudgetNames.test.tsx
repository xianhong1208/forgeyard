// @vitest-environment jsdom
// The four cloud budgets (person, key, team, provider) carry one name each, with whose in front, and one shared note
// (cloud spend only, resets on the 1st at 00:00 UTC), in English and Traditional Chinese. The API keys page says where
// a personal cloud budget is set (a link for admins), and the request log says a budget made a request move on.
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import type { BudgetsResponse } from "../lib/budgets";
import type { ApiKey, KeysResponse, Provider, RequestRow, RequestsResponse, Team, UsageResponse } from "../lib/types";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const USER = { ...OWNER, id: 2, username: "ursula", role: "user", is_owner: false };
type Reply = { status: number; body?: unknown };

function server(route: (url: string, init?: RequestInit) => Reply | undefined, user: Record<string, unknown> = OWNER) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state" ? { status: 200, body: { needs_setup: false, registration: "off", user } } : route(url, init) ?? { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function mount(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

const LANGS = ["en", "zh-TW"] as const;
type Lang = (typeof LANGS)[number];
const use = (lang: Lang) => localStorage.setItem(LANG_KEY, lang);

// The approved wording (2026-12-30).
const NOTE = {
  en: "Counts cloud spend only; local runs are free. Resets on the 1st of each month at 00:00 (UTC).",
  "zh-TW": "只算送到雲端的花費，本機執行不計入；每月 1 日 00:00（UTC）重新計算。",
};
const NOTE_RESET = {
  en: "Counts cloud spend only; local runs are free. Resets on December 1, 00:00 UTC.",
  "zh-TW": "只算送到雲端的花費，本機執行不計入；在 UTC 時間 12月1日 00:00 重新計算。",
};
const FIELD = { en: "Monthly cloud budget (USD)", "zh-TW": "每月雲端預算（美元）" };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const B = (budget: number | null, spent: number, level: "ok" | "warning" | "exhausted" | null) =>
  ({ budget_micros: budget, spent_micros: spent, reserved_micros: 0, used: budget ? spent / budget : null, level });

const usage = (): UsageResponse => {
  const row = { id: "total", name: "Total", requests: 0, errors: 0, limited: 0, prompt_tokens: 0, completion_tokens: 0, tokens: 0,
    latency_avg_ms: null, latency_p50_ms: null, latency_p95_ms: null, cost_micros: 0, unpriced: 0 };
  return { from: "2026-11-05", to: "2026-11-11", days: 7, group_by: "day", total: row, rows: [], everyone: true, is_admin: true };
};
const budgets = (): BudgetsResponse => ({
  month: "2026-11", resets_at: "2026-12-01T00:00:00Z", is_admin: true, everyone: true,
  people: [{ id: 2, username: "ursula", status: "active", ...B(10_000_000, 1_000_000, "ok") }],
  keys: [{ id: "k1", name: "laptop", prefix: "fyk_AbCdEfGh", status: "active", user: { id: 2, username: "ursula" }, locked_by: null, ...B(5_000_000, 1_000_000, "ok") }],
  providers: [{ id: 3, name: "openai", kind: "openai", enabled: true, ...B(100_000_000, 12_000_000, "ok") }],
  teams: [{ id: 4, name: "ml", title: "Machine learning", ...B(50_000_000, 2_000_000, "ok") }],
});

describe("the four cloud budgets on Usage → Cost", () => {
  const WANT = {
    en: { title: "Cloud budgets", groups: ["Personal cloud budgets", "Key cloud budgets", "Team cloud budgets", "Providers' cloud budgets"],
      meters: ["ursula's personal cloud budget", "Key laptop's cloud budget", "Team Machine learning's cloud budget", "openai's cloud budget"],
      tab: "Cost" },
    "zh-TW": { title: "雲端預算", groups: ["個人雲端預算", "金鑰雲端預算", "團隊雲端預算", "供應商的雲端預算"],
      meters: ["ursula 的個人雲端預算", "金鑰 laptop 的雲端預算", "團隊 Machine learning 的雲端預算", "openai 的雲端預算"], tab: "費用" },
  };
  it.each(LANGS)("FY-WEB-1830 names each budget a cloud budget with whose in front, with the shared note (%s)", async (lang) => {
    use(lang);
    server((url) => {
      if (url.startsWith("/api/budgets")) return { status: 200, body: budgets() };
      if (url.startsWith("/api/usage")) return { status: 200, body: usage() };
    });
    mount("/usage?tab=cost");
    const want = WANT[lang];
    const panel = (await screen.findByRole("heading", { level: 2, name: want.title })).closest("section") as HTMLElement;
    expect(within(panel).getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual(want.groups);
    for (const name of want.meters) {
      expect(within(panel).getByRole("meter", { name: new RegExp(`^${name}[:：]`) })).toBeTruthy();
    }
    expect(panel.textContent).toContain(NOTE_RESET[lang]);
    fireEvent.click(within(panel).getByRole("button", { name: lang === "en" ? "Change" : "變更" }));
    expect(within(panel).getByLabelText(FIELD[lang])).toBeTruthy();
  });
});

const key = (over: Partial<ApiKey> = {}): ApiKey => ({
  id: "k1", name: "laptop", prefix: "fyk_AbCdEfGh", models: null, rpm: null, tpm: null, effective_rpm: null, effective_tpm: null,
  expires_at: null, created_at: "2026-11-10T10:00:00Z", last_used_at: null, revoked_at: null, revoked_by: null, status: "active",
  user: { id: 2, username: "ursula" }, this_minute: { requests: 0, tokens: 0 }, cloud: "fallback",
  budget: B(5_000_000, 1_000_000, "ok"), budget_locked_by: null, ...over,
});
const keys = (over: Partial<KeysResponse> = {}): KeysResponse => ({
  keys: [key()], limits: { default_rpm: null, default_tpm: null, max_rpm: null, max_tpm: null }, is_admin: false,
  gateway_url: "https://forge.lan:7860/v1", models: [{ name: "chat", api: "openai-chat" }], cloud: { default: "off", max: "on" },
  month: "2026-11", resets_at: "2026-12-01T00:00:00Z", person_budget: B(20_000_000, 1_250_000, "ok"), ...over,
});

describe("the personal cloud budget on API keys", () => {
  const WHERE = { en: "Set by an admin in Usage → Cost.", "zh-TW": "由管理員在「用量 → 費用」設定。" };
  const LINK = { en: "Usage → Cost", "zh-TW": "「用量 → 費用」" };
  const TITLE = { en: "Personal cloud budget", "zh-TW": "個人雲端預算" };
  const panelOf = async (lang: Lang) =>
    (await screen.findByRole("heading", { level: 2, name: TITLE[lang] })).closest("section") as HTMLElement;

  it.each(LANGS)("FY-WEB-1831 a person who is not an admin reads where it is set, with no link (%s)", async (lang) => {
    use(lang);
    server((url) => (url.startsWith("/api/keys") ? { status: 200, body: keys() } : undefined), USER);
    mount("/keys");
    const panel = await panelOf(lang);
    expect(panel.textContent).toContain(NOTE_RESET[lang]);
    expect(panel.textContent).toContain(WHERE[lang]);
    expect(within(panel).queryByRole("link")).toBeNull();
    expect(within(panel).getByRole("meter", { name: new RegExp(`^${TITLE[lang]}[:：]`) })).toBeTruthy();
  });

  it.each(LANGS)("FY-WEB-1832 an admin gets the same words with a link to the budgets on Usage → Cost (%s)", async (lang) => {
    use(lang);
    server((url) => (url.startsWith("/api/keys") ? { status: 200, body: keys({ is_admin: true }) } : undefined));
    mount("/keys");
    const panel = await panelOf(lang);
    expect(panel.textContent).toContain(WHERE[lang]);
    expect(within(panel).getByRole("link", { name: LINK[lang] }).getAttribute("href")).toBe("/usage?tab=cost");
  });

  it.each(LANGS)("FY-WEB-1833 a key's budget field: the label, and the shared note before the key's own rules (%s)", async (lang) => {
    use(lang);
    server((url) => (url.startsWith("/api/keys") ? { status: 200, body: keys() } : undefined), USER);
    mount("/keys");
    fireEvent.click(await screen.findByRole("button", { name: lang === "en" ? "Limits" : "限制" }));
    const field = screen.getByLabelText(FIELD[lang]);
    const hint = document.getElementById(field.getAttribute("aria-describedby")?.split(" ").find((id) => id.endsWith("-hint")) ?? "");
    expect(hint?.textContent).toBe(lang === "en"
      ? `${NOTE.en} When it is used up, this key stays local. $0 blocks all cloud requests; leave it empty for no budget.`
      : `${NOTE["zh-TW"]}用完後，這把金鑰只走本機。設為 $0 會擋下所有雲端請求；留空表示沒有預算。`);
  });
});

const team = (): Team => ({
  id: 4, name: "ml", title: "Machine learning", created_by: "owner", created_at: "2026-11-26T08:00:00Z", my_role: "member", can_manage: false,
  members: 2, managers: 1, keys: 0, deployments: 0, budget: B(5_000_000, 1_250_000, "ok"),
  member_list: [{ username: "ursula", role: "member", status: "active", added_by: "owner", added_at: "2026-11-26T08:00:00Z" }],
});

describe("a team's and a provider's cloud budget", () => {
  it.each(LANGS)("FY-WEB-1834 a team's page: Team cloud budget, the team's name on its meter, the note with the reset date (%s)", async (lang) => {
    use(lang);
    server((url) => (url === "/api/teams/ml" ? { status: 200, body: { team: team(), month: "2026-11", resets_at: "2026-12-01T00:00:00Z" } } : undefined), USER);
    mount("/teams/ml");
    const panel = (await screen.findByRole("heading", { level: 2, name: lang === "en" ? "Team cloud budget" : "團隊雲端預算" })).closest("section") as HTMLElement;
    const meter = lang === "en" ? "Team Machine learning's cloud budget" : "團隊 Machine learning 的雲端預算";
    expect(within(panel).getByRole("meter", { name: new RegExp(`^${meter}[:：]`) })).toBeTruthy();
    // Chinese sentences join with no space between them.
    expect(panel.textContent).toContain(lang === "en" ? `${NOTE_RESET.en} An admin sets it.` : `${NOTE_RESET["zh-TW"]}由管理員設定。`);
  });

  const PROVIDER: Provider = {
    id: 3, name: "openai", kind: "openai", kind_label: "OpenAI", base_url: "https://api.openai.com/v1", has_key: true, key_hint: "…9f2c",
    external: true, allow_http: false, enabled: true, timeout_s: null, created_by: "owner", created_at: "2026-11-11T00:00:00Z",
    updated_at: "2026-11-11T00:00:00Z", headers: {}, models: [], budget: B(20_000_000, 2_000_000, "ok"),
  };
  const KINDS = [{ kind: "openai", label: "OpenAI", base_url: "https://api.openai.com/v1", base_url_hint: "", auth: "bearer", embeddings: true,
    models_endpoint: true, default_external: true, key_required: true, note: "" }];
  const EGRESS = { proxy: false, allowed_hosts: [], ca_file: false, private_hosts: false, cooldown_s: 30, read_timeout_s: 300 };

  it.each(LANGS)("FY-WEB-1835 a provider's page: {provider}'s cloud budget, the shared note, the field (%s)", async (lang) => {
    use(lang);
    server((url) => (url === "/api/providers/3" ? { status: 200, body: { provider: PROVIDER, kinds: KINDS, egress: EGRESS, is_admin: true } } : undefined));
    mount("/cloud/providers/3");
    const name = lang === "en" ? "openai's cloud budget" : "openai 的雲端預算";
    const panel = (await screen.findByRole("heading", { level: 2, name })).closest("section") as HTMLElement;
    expect(within(panel).getByRole("meter", { name: new RegExp(`^${name}[:：]`) })).toBeTruthy();
    expect(panel.textContent).toContain(NOTE[lang]);
    expect(within(panel).getByLabelText(FIELD[lang])).toBeTruthy();
  });
});

const RID = "01M8MCAXXMJT367D5NXZM4F3AH";
const row = (over: Partial<RequestRow> = {}): RequestRow => ({
  id: 41, at: "2026-11-29T10:00:00Z", request_id: RID, source: "api",
  key: { id: "k1", name: "laptop", prefix: "fyk_abcd1234" }, team: null, user: { id: 2, username: "ursula" },
  endpoint: "chat/completions", model: "qwen3-4b", deployment: { id: 3, name: "chat" }, machine: { id: 2, name: "gpu-box" },
  replica_id: 7, target: "local", target_name: null, tier: 1, spilled: null, stream: true, status: 200, error_code: null,
  prompt_tokens: 12, completion_tokens: 34, cached_tokens: 0, reasoning_tokens: 0, latency_ms: 1250, first_byte_ms: 80,
  wait_ms: 0, bytes_in: 2048, bytes_out: 4096, cost_micros: 0, ip: null, ...over,
});
const page = (rows: RequestRow[]): RequestsResponse => ({
  requests: rows, next_before: null, everyone: false, team: null, teams: [], is_admin: false,
  settings: { enabled: true, retention_days: 7, ip: false }, not_logged: { dropped: 0, first_dropped_at: null, last_dropped_at: null },
  unkeyed_not_logged: null,
});

describe("the request log", () => {
  it.each(LANGS)("FY-WEB-1836 a request a cloud budget sent on to the next tier says so (%s)", async (lang) => {
    use(lang);
    server((url) => {
      if (url.startsWith("/api/requests?")) return { status: 200, body: page([row({ spilled: "budget" })]) };
      if (url.startsWith("/api/keys")) return { status: 200, body: { keys: [], is_admin: false } };
      if (url === "/api/deployments") return { status: 200, body: { deployments: [], server_time: "2026-11-29T10:00:00Z", can_manage: true } };
      if (url === "/api/machines") return { status: 200, body: { machines: [], server_time: "2026-11-29T10:00:00Z" } };
    }, USER);
    mount("/requests");
    await screen.findByRole("table");
    expect(screen.getByText(lang === "en" ? "Moved on: cloud budget used up" : "改走下一層：雲端預算已用完")).toBeTruthy();
  });
});
