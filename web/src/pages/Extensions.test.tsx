// @vitest-environment jsdom
// Extension slots (1.6.1, #190; web/src/ext): an extension's pages, menu links, Usage tabs and Setup health cards show
// only while GET /api/info lists their features; its audit prefixes join the audit filter; Setup health names the
// loaded extensions. The slots are filled here the way an extension's build fills web/src/ext/index.ts.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { refreshInfo } from "../lib/info";

vi.mock("../ext", () => ({
  routes: [{ path: "/quotas", feature: "quotas", element: createElement("p", null, "the quotas page") }],
  navItems: [{ to: "/quotas", feature: "quotas", label: () => "Quotas" },
    { to: "/licence", feature: "quotas", admin: true, label: () => "Licence" }],
  // 1.6.8: a link in the account menu, admins only.
  userMenuItems: [{ to: "/subscription", feature: "quotas", admin: true, label: () => "Subscription",
    icon: createElement("svg", { "data-testid": "sub-icon" }) }],
  usageTabs: [{ id: "reports", feature: "reports", label: () => "Reports", render: () => createElement("p", null, "the reports tab") }],
  setupHealthCards: [{ id: "licence", feature: "quotas", render: () => createElement("p", null, "licence valid until 2027-11-26") }],
  teamPageTabs: [{ id: "team-quotas", feature: "quotas", label: () => "Team quotas",
    render: (team: { name: string }) => createElement("p", null, `the quotas of ${team.name}`) }],
  // 1.6.4: a tab on the Notifications page.
  notifyTabs: [{ id: "routing", feature: "routing", label: () => "Routing", render: () => createElement("p", null, "the routing rules") }],
  // 1.6.4: an extension's own finding in the console's language, from its facts (Traditional Chinese only here).
  findingTexts: [{ id: "ee-licence-expiring",
    title: (lang: string, facts: Record<string, unknown>) => (lang === "zh-TW" ? `授權將在 ${String(facts.days)} 天後到期` : null),
    detail: (lang: string, facts: Record<string, unknown>) => (lang === "zh-TW" ? `客戶 ${String(facts.customer)} 的授權即將到期。` : null),
    fix: (lang: string, facts: Record<string, unknown>) => (lang === "zh-TW" ? `為 ${String(facts.customer)} 續約` : null) },
    { id: "ee-broken", title: () => { throw new Error("an extension's bug"); }, detail: () => { throw new Error("an extension's bug"); },
      fix: () => { throw new Error("an extension's bug"); } },
    { id: "ee-plain", title: () => null, detail: () => null }],
}));

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const USER = { ...OWNER, id: 2, username: "ursula", role: "user", is_owner: false };
const REPORT = { findings: [], snoozed: [], counts: { error: 0, warning: 0, info: 0 }, badge: 0, snooze_days: 30,
  checked_at: "2026-11-26T00:00:00Z", extensions: [{ name: "sample", version: "0.1.0" }] };
const CHECKLIST = { kind: "setup", steps: [], done: 0, total: 0, complete: true, hidden: false, gateway_url: "https://fy.lan:7860/v1", example: null };

const TEAM = { id: 4, name: "ml", title: "Machine learning", created_by: "owner", created_at: "2026-11-26T08:00:00Z", my_role: null, can_manage: true,
  members: 0, managers: 0, keys: 0, deployments: 0, budget: { budget_micros: null, spent_micros: 0, reserved_micros: 0, used: null, level: null },
  member_list: [], key_list: [], deployment_list: [] };

function server(features: string[], user: Record<string, unknown> = OWNER, audit: string[] = []) {
  const fetch = vi.fn(async (url: string) => {
    const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user }
      : url === "/api/info" ? { version: "1.6.1", edition: "enterprise", features, audit_actions: audit }
        : url === "/api/advisor" ? REPORT
          : url === "/api/onboarding" ? CHECKLIST
            : url.startsWith("/api/audit") ? { events: [], next_before: null }
              : url === "/api/teams/ml" ? { team: TEAM, month: "2026-11", resets_at: "2026-12-01T00:00:00Z" } : null;
    return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function mount(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("extension slots", () => {
  it("FY-WEB-1202 an account-menu link of a listed feature shows, with its icon, in the account menu and the narrow menu, to admins only; unlisted or for a user, it is in neither", async () => {
    server(["quotas"]);
    mount("/machines");
    fireEvent.click(await screen.findByRole("button", { name: /owner/ }));
    const menu = await screen.findByRole("menu");
    const link = await within(menu).findByRole("menuitem", { name: "Subscription" });
    expect(link.getAttribute("href")).toBe("/subscription");
    expect(within(link).getByTestId("sub-icon")).toBeTruthy();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Subscription" }).getAttribute("href")).toBe("/subscription");
    for (const [features, user] of [[[], OWNER], [["quotas"], USER]] as const) {
      cleanup();
      server([...features], user);
      mount("/machines");
      fireEvent.click(await screen.findByRole("button", { name: new RegExp(user.username) }));
      const m = await screen.findByRole("menu");
      // The account menu has rendered its own entries, and /api/info has been answered.
      await within(m).findByRole("menuitem", { name: "Sign out" });
      await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledWith("/api/info", expect.anything()));
      expect(within(m).queryByRole("menuitem", { name: "Subscription" })).toBeNull();
      expect(within(screen.getByRole("navigation", { name: "Main" })).queryByRole("link", { name: "Subscription" })).toBeNull();
    }
  });

  it("FY-WEB-1031 a listed feature brings its menu link (admin-only ones to admins), its page and its Setup health card", async () => {
    server(["quotas"]);
    mount("/quotas");
    expect(await screen.findByText("the quotas page")).toBeTruthy();
    const nav = screen.getByRole("navigation", { name: "Main" });
    // The menu's links come from another answer than the page's: wait for them too.
    expect((await within(nav).findByRole("link", { name: "Quotas" })).getAttribute("href")).toBe("/quotas");
    expect(await within(nav).findByRole("link", { name: "Licence" })).toBeTruthy();
    cleanup();
    server(["quotas"], USER);
    mount("/machines");
    const nav2 = await screen.findByRole("navigation", { name: "Main" });
    await waitFor(() => expect(within(nav2).getByRole("link", { name: "Quotas" })).toBeTruthy());
    expect(within(nav2).queryByRole("link", { name: "Licence" })).toBeNull();
    cleanup();
    server(["quotas"]);
    mount("/start");
    const panel = await screen.findByRole("region", { name: "Setup health" });
    expect(await within(panel).findByText("licence valid until 2027-11-26")).toBeTruthy();
    expect(within(panel).getByText("Extensions loaded: sample 0.1.0.")).toBeTruthy();
  });

  it("FY-WEB-1032 a feature the server does not list: no link, no card, and its page says it is not available here", async () => {
    server([]);
    mount("/quotas");
    expect(await screen.findByRole("heading", { name: "Not available here" })).toBeTruthy();
    expect(screen.queryByText("the quotas page")).toBeNull();
    expect(within(screen.getByRole("navigation", { name: "Main" })).queryByRole("link", { name: "Quotas" })).toBeNull();
    cleanup();
    server([]);
    mount("/start");
    const panel = await screen.findByRole("region", { name: "Setup health" });
    await within(panel).findByText("Extensions loaded: sample 0.1.0.");
    expect(within(panel).queryByText("licence valid until 2027-11-26")).toBeNull();
  });

  it("FY-WEB-1033 a Usage tab of a listed feature follows the community's tabs (Overview, Cost, GPU hours), before Request log and Batches, and shows its own panel", async () => {
    server(["reports"]);
    mount("/usage");
    const tab = await screen.findByRole("tab", { name: "Reports" });
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Overview", "Cost", "GPU hours", "Reports", "Request log", "Batches"]);
    expect(tab.getAttribute("href")).toBe("/usage?tab=reports");
    fireEvent.click(tab);
    expect(await screen.findByText("the reports tab")).toBeTruthy();
    expect(screen.getByRole("tabpanel").textContent).toBe("the reports tab");
  });

  it("FY-WEB-1034 the audit filter gets the extension's action prefixes, shown as recorded", async () => {
    server([], OWNER, ["quota.", "user."]);
    mount("/audit");
    const select = await screen.findByLabelText("Show");
    await waitFor(() => expect(within(select).getByRole("option", { name: "quota." })).toBeTruthy());
    expect(within(select).getAllByRole("option").filter((o) => o.getAttribute("value") === "user.")).toHaveLength(1);
  });

  it("FY-WEB-1045 a team page section of a listed feature comes after the community's, given the team; none without it", async () => {
    server(["quotas"]);
    mount("/teams/ml");
    const section = await screen.findByRole("region", { name: "Team quotas" });
    expect(within(section).getByText("the quotas of ml")).toBeTruthy();
    cleanup();
    server([]);
    mount("/teams/ml");
    expect(await screen.findByRole("heading", { name: "Machine learning" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Team quotas" })).toBeNull();
  });

  // 1.6.4 (#191): the findingTexts slot.
  const FINDING = (id: string, title: string, facts: Record<string, unknown>) => ({ id, key: `${id}:x`, severity: "warning", title,
    detail: `server detail of ${id}`, fix_url: "", fix_label: "", scope: "server", pages: [], snoozable: true, facts });
  const withFindings = (findings: unknown[], extra: (url: string) => unknown = () => null) => {
    const fetch = vi.fn(async (url: string) => {
      const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
        : url === "/api/advisor" ? { ...REPORT, findings, counts: { error: 0, warning: findings.length, info: 0 }, badge: findings.length }
          : url === "/api/onboarding" ? CHECKLIST
            : url === "/api/info" ? { version: "1.6.4", edition: "enterprise", features: [], audit_actions: [], build: null } : extra(url);
      return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
    });
    vi.stubGlobal("fetch", fetch);
  };
  const LICENCE = FINDING("ee-licence-expiring", "Licence expires in 12 days", { days: 12, customer: "acme" });
  const BROKEN = FINDING("ee-broken", "A finding whose texts fail", {});

  it("FY-WEB-1158 Setup health writes an extension's finding in the reader's language from its facts; English and a failing entry keep the server's words", async () => {
    localStorage.setItem("forgeyard.lang", "zh-TW");
    withFindings([LICENCE, BROKEN]);
    mount("/start");
    const panel = await screen.findByRole("region", { name: "設定健康檢查" });
    expect(await within(panel).findByText("授權將在 12 天後到期")).toBeTruthy();
    expect(within(panel).getByText("客戶 acme 的授權即將到期。")).toBeTruthy();
    expect(within(panel).getByText("A finding whose texts fail")).toBeTruthy();
    expect(within(panel).getByText("server detail of ee-broken")).toBeTruthy();
    cleanup();
    localStorage.clear();
    withFindings([LICENCE]);
    mount("/start");
    const en = await screen.findByRole("region", { name: "Setup health" });
    expect(await within(en).findByText("Licence expires in 12 days")).toBeTruthy();
    expect(within(en).getByText("server detail of ee-licence-expiring")).toBeTruthy();
  });

  it("FY-WEB-1159 the Notifications Events tab names an extension's finding alert with the same words", async () => {
    const alert = { id: 5, key: "ee-licence-expiring@x", kind: "ee-licence-expiring", scope: "x", severity: "warning", state: "firing",
      facts: { finding: "ee-licence-expiring", title: "Licence expires in 12 days", days: 12, customer: "acme", path: "/start" },
      since_at: "2026-11-30T02:00:00Z", fired_at: "2026-11-30T02:02:00Z", resolved_at: null, last_sent_at: null, muted_until: null,
      flapping: false, held: null, sent: "fire" };
    const extra = (url: string) => (url === "/api/notify/alerts" ? { alerts: [alert], evaluated_at: "2026-11-30T02:03:00Z", every_seconds: 15,
      advisor_ms: 40, advisor_every_seconds: 60, channels_on: 1, mute_hours: [1, 8, 24] }
      : url === "/api/notify/kinds" ? { kinds: [], channels: [] } : null);
    localStorage.setItem("forgeyard.lang", "zh-TW");
    withFindings([], extra);
    mount("/notifications?tab=events");
    expect(await screen.findByRole("link", { name: "授權將在 12 天後到期" })).toBeTruthy();
    cleanup();
    localStorage.clear();
    withFindings([], extra);
    mount("/notifications?tab=events");
    expect(await screen.findByRole("link", { name: "Licence expires in 12 days" })).toBeTruthy();
  });

  // 1.6.4 (#191, extension-texts): the fix button's words, and refreshInfo().
  it("FY-WEB-1162 Setup health's fix button takes an extension's words for its finding; without them, null or a failing entry it keeps the server's label", async () => {
    const withFix = (id: string) => ({ ...FINDING(id, `title of ${id}`, { customer: "acme" }), fix_url: "/licence", fix_label: "Renew the licence" });
    localStorage.setItem("forgeyard.lang", "zh-TW");
    withFindings([withFix("ee-licence-expiring"), withFix("ee-broken"), withFix("ee-plain")]);
    mount("/start");
    const panel = await screen.findByRole("region", { name: "設定健康檢查" });
    expect(await within(panel).findByRole("link", { name: "為 acme 續約" })).toBeTruthy();
    expect(within(panel).getAllByRole("link", { name: "Renew the licence" })).toHaveLength(2);    // throws; no fix
    cleanup();
    localStorage.clear();
    withFindings([withFix("ee-licence-expiring")]);
    mount("/start");
    const en = await screen.findByRole("region", { name: "Setup health" });
    expect(await within(en).findByRole("link", { name: "Renew the licence" })).toBeTruthy();       // null in English
  });

  it("FY-WEB-1163 refreshInfo() gives the pages on screen the server's new features: the extension's menu link appears without a reload", async () => {
    let features: string[] = [];
    const fetch = vi.fn(async (url: string) => {
      const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
        : url === "/api/info" ? { version: "1.6.4", edition: "enterprise", features, audit_actions: [] }
          : url === "/api/advisor" ? REPORT : url === "/api/onboarding" ? CHECKLIST : null;
      return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
    });
    vi.stubGlobal("fetch", fetch);
    mount("/start");
    await screen.findByRole("heading", { level: 1 });
    await waitFor(() => expect(fetch.mock.calls.some(([u]) => u === "/api/info")).toBe(true));
    expect(screen.queryByRole("link", { name: "Quotas" })).toBeNull();
    features = ["quotas"];                                  // e.g. a licence was installed on the extension's page
    let answer: unknown = null;
    await act(async () => { answer = await refreshInfo(); });
    expect((answer as { features: string[] }).features).toEqual(["quotas"]);
    expect(await screen.findByRole("link", { name: "Quotas" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Licence" })).toBeTruthy();
  });

  it("FY-WEB-1164 a Notifications tab of a listed feature follows Channels, Events and Sent, opens by ?tab=<id> and shows its own panel; unlisted, there is no tab and ?tab=<id> shows Channels", async () => {
    const answer = (features: string[]) => vi.fn(async (url: string) => {
      const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
        : url === "/api/info" ? { version: "1.6.4", edition: "enterprise", features, audit_actions: [] }
          : url === "/api/advisor" ? REPORT : url === "/api/onboarding" ? CHECKLIST
            : url === "/api/notify/channels" ? { channels: [], kinds: [], languages: ["en", "zh-TW"] } : null;
      return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
    });
    let fetch = answer(["routing"]);
    vi.stubGlobal("fetch", fetch);
    mount("/notifications?tab=routing");
    const tab = await screen.findByRole("tab", { name: "Routing" });
    expect(tab.getAttribute("aria-selected")).toBe("true");
    expect(screen.getAllByRole("tab").map((x) => x.textContent)).toEqual(["Channels", "Events", "Sent", "Routing"]);
    expect(within(screen.getByRole("tabpanel")).getByText("the routing rules")).toBeTruthy();
    expect(fetch.mock.calls.some(([u]) => u === "/api/notify/channels")).toBe(false);   // Channels never shown first
    await act(async () => fireEvent.click(screen.getByRole("tab", { name: "Sent" })));
    expect(screen.queryByText("the routing rules")).toBeNull();
    cleanup();
    fetch = answer([]);
    vi.stubGlobal("fetch", fetch);
    mount("/notifications?tab=routing");
    expect(await screen.findByRole("button", { name: "Add a channel" })).toBeTruthy();
    await waitFor(() => expect(fetch.mock.calls.some(([u]) => u === "/api/info")).toBe(true));
    expect(screen.queryByRole("tab", { name: "Routing" })).toBeNull();
    expect(screen.queryByText("the routing rules")).toBeNull();
  });
});
