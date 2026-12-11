// @vitest-environment jsdom
// Single sign-on in the console (1.6.0, #39, PR 3): "Sign in with <name>", the page the provider sends people back to,
// My account's linked account, the fresh sign-in in place of a password, and the admins' provider settings.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import { ApiError, errorText } from "../lib/api";
import { away, isFresh, listsToMapping, mappingToLists } from "../lib/sso";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, has_mfa: false,
  created_at: "2026-11-09T00:00:00Z", last_login_at: null, mfa_enrolment: null };
const SOLO = { ...OWNER, id: 5, username: "sam", is_owner: false, has_password: false };
const IDP_URL = "https://idp.example.test/realms/forge/protocol/openid-connect/auth?state=s";
const PROVIDER = { id: 1, kind: "oidc", name: "Keycloak", issuer: "https://idp.example.test/realms/forge", client_id: "forgeyard",
  has_client_secret: true, scopes: "openid email profile", role_claim: "groups", role_mapping: { "fy-admins": "admin", "fy-ops": "operator" },
  new_accounts: "approve", allowed_domains: ["example.com"], enabled: true, linked_accounts: 2 };
const KC = { id: 1, name: "Keycloak" };
const LINKED = { id: 9, provider: "Keycloak", provider_id: 1, email: "sam@example.com", created_at: "2026-11-20T00:00:00Z", last_login_at: "2026-11-25T00:00:00Z" };
const soon = () => new Date(Date.now() + 240_000).toISOString();

type Reply = { status: number; body: unknown };
type Route = (url: string, init?: RequestInit) => Reply | undefined;
type State = { user: unknown; sso?: { name: string } | null; sso_providers?: { id: number; name: string }[]; session?: { auth_method: string; fresh_until: string | null } | null };

function server(route: Route, state: State = { user: OWNER, sso: { name: "Keycloak" }, sso_providers: [KC] }) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r: Reply = route(url, init) ?? (url === "/api/auth/state" ? { status: 200, body: { needs_setup: false, registration: "off", ...state } }
      : url === "/api/auth/sessions" ? { status: 200, body: { sessions: [], idle_minutes: 120, max_days: 7 } }
        : url === "/api/auth/mfa/factors" ? { status: 200, body: { factors: [], recovery_codes_left: 0, max_factors: 5 } }
          : url === "/api/users" ? { status: 200, body: { users: [OWNER] } }
            : url === "/api/users/mfa-policy" ? { status: 200, body: { mfa_required: "off", mfa_grace_days: 7, max_grace_days: 90, in_grace_period: 0, setup_overdue: 0 } }
              : url === "/api/machines" ? { status: 200, body: { machines: [] } }
                : { status: 404, body: {} });
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function Where() {
  const l = useLocation();
  return <div data-testid="where">{l.pathname + l.search}</div>;
}

function mount(path: string) {
  return render(<StrictMode><MemoryRouter initialEntries={[path]}><AuthProvider><App /><Where /></AuthProvider></MemoryRouter></StrictMode>);
}

const calls = (fetch: ReturnType<typeof server>, path: string, method = "GET") =>
  fetch.mock.calls.filter(([u, i]) => u === path && (i?.method ?? "GET") === method);
const bodyOf = (call: unknown[]) => JSON.parse(String((call[1] as RequestInit).body));

let went: string[] = [];
beforeEach(() => {
  went = [];
  away.go = (url: string) => { went.push(url); };
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("signing in", () => {
  it("FY-WEB-1018 the sign-in page offers the provider by name and leaves for it with the page to come back to", async () => {
    const fetch = server((url) => (url === "/api/auth/sso/start" ? { status: 200, body: { url: IDP_URL } } : undefined),
      { user: null, sso: { name: "Keycloak" }, sso_providers: [KC] });
    mount("/login?next=%2Fserving");
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with Keycloak" }));
    await waitFor(() => expect(went).toEqual([IDP_URL]));
    expect(bodyOf(calls(fetch, "/api/auth/sso/start", "POST")[0])).toEqual({ purpose: "login", next: "/serving", provider_id: 1 });
    // The password form is still there.
    expect(screen.getByLabelText("Password")).toBeTruthy();
  });

  it("FY-WEB-1019 without a provider there is no such button", async () => {
    server(() => undefined, { user: null, sso: null, sso_providers: [] });
    mount("/login");
    await screen.findByRole("button", { name: "Sign in" });
    expect(screen.queryByRole("button", { name: /Sign in with/ })).toBeNull();
  });

  it("FY-WEB-1020 the callback page sends code and state once (even in StrictMode), drops them from the address and opens next", async () => {
    let signedIn = false;
    const fetch = server((url) => {
      if (url === "/api/auth/sso/finish") {
        signedIn = true;
        return { status: 200, body: { user: OWNER, next: "/serving", purpose: "login" } };
      }
      if (url === "/api/auth/state") return { status: 200, body: { needs_setup: false, registration: "off", user: signedIn ? OWNER : null, sso: { name: "Keycloak" }, sso_providers: [KC] } };
      if (url === "/api/deployments") return { status: 200, body: { deployments: [] } };
      return undefined;
    });
    mount("/sso/callback?code=the-code&state=the-state");
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/serving"));
    const posts = calls(fetch, "/api/auth/sso/finish", "POST");
    expect(posts).toHaveLength(1);
    expect(bodyOf(posts[0])).toEqual({ state: "the-state", code: "the-code", error: null, error_description: null });
  });

  it("FY-WEB-1021 a new account waiting for approval, a refused sign-in, and the page opened by hand", async () => {
    server((url) => (url === "/api/auth/sso/finish"
      ? { status: 403, body: { detail: { code: "pending_approval", message: "Your account is waiting for an admin to approve it.", username: "alice.w" } } }
      : undefined), { user: null, sso: { name: "Keycloak" }, sso_providers: [KC] });
    mount("/sso/callback?code=c&state=s");
    expect(await screen.findByText("Your account alice.w is made and waits for an admin to approve it. Sign in again once they have.")).toBeTruthy();
    expect(screen.getByTestId("where").textContent).toBe("/sso/callback");
    cleanup();
    server((url) => (url === "/api/auth/sso/finish"
      ? { status: 400, body: { detail: { code: "sso_state_invalid", message: "This sign-in took too long or was already used. Start again." } } }
      : undefined), { user: null, sso: { name: "Keycloak" }, sso_providers: [KC] });
    mount("/sso/callback?code=c&state=s");
    expect(await screen.findByRole("heading", { name: "The sign-in did not finish" })).toBeTruthy();
    expect(screen.getByText("This sign-in took too long or was already used. Start again.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Back to sign in" })).toBeTruthy();
    cleanup();
    const fetch = server(() => undefined, { user: null, sso: { name: "Keycloak" }, sso_providers: [KC] });
    mount("/sso/callback");
    expect(await screen.findByText(/Your identity provider opens this page/)).toBeTruthy();
    expect(calls(fetch, "/api/auth/sso/finish", "POST")).toHaveLength(0);
  });
});

describe("My account", () => {
  it("FY-WEB-1022 link: the password (or a code) first, then off to the provider; a linked account shows its e-mail and can be unlinked", async () => {
    let linked = false;
    const fetch = server((url, init) => {
      if (url === "/api/auth/sso/identities") return { status: 200, body: { identities: linked ? [LINKED] : [], provider: { name: "Keycloak" }, providers: [KC], fresh_until: null } };
      if (url === "/api/auth/sso/start") return { status: 200, body: { url: IDP_URL } };
      if (url === "/api/auth/sso/unlink" && init?.method === "POST") {
        linked = false;
        return { status: 200, body: { ok: true } };
      }
      return undefined;
    });
    mount("/account");
    const panel = (await screen.findByRole("heading", { name: "Single sign-on" })).closest("section") as HTMLElement;
    fireEvent.change(within(panel).getByLabelText("Your password, or a code from your authenticator app"), { target: { value: "harbour-lantern-71" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Link Keycloak" }));
    await waitFor(() => expect(went).toEqual([IDP_URL]));
    expect(bodyOf(calls(fetch, "/api/auth/sso/start", "POST")[0])).toEqual({ purpose: "link", next: "/account", provider_id: 1, password: "harbour-lantern-71" });
    cleanup();
    linked = true;
    vi.spyOn(window, "confirm").mockReturnValue(true);
    mount("/account");
    const p2 = (await screen.findByRole("heading", { name: "Single sign-on" })).closest("section") as HTMLElement;
    expect(await within(p2).findByText(/sam@example\.com/)).toBeTruthy();
    fireEvent.click(within(p2).getByRole("button", { name: "Unlink" }));
    expect(await screen.findByText("Your Keycloak account is unlinked.")).toBeTruthy();
    expect(calls(fetch, "/api/auth/sso/unlink", "POST")).toHaveLength(1);
  });

  it("FY-WEB-1023 an account without a password: no password form, the only link cannot be unlinked, two-factor asks for a fresh sign-in first", async () => {
    server((url) => (url === "/api/auth/sso/identities"
      ? { status: 200, body: { identities: [LINKED], provider: { name: "Keycloak" }, providers: [KC], fresh_until: null } }
      : url === "/api/auth/sso/start" ? { status: 200, body: { url: IDP_URL } } : undefined),
    { user: SOLO, sso: { name: "Keycloak" }, sso_providers: [KC], session: { auth_method: "sso", fresh_until: null } });
    mount("/account");
    const panel = (await screen.findByRole("heading", { name: "Single sign-on" })).closest("section") as HTMLElement;
    expect(within(panel).getByRole("button", { name: "Unlink" }).hasAttribute("disabled")).toBe(true);
    expect(screen.queryByRole("heading", { name: "Change password" })).toBeNull();
    expect(screen.getByText("Your account has no password: you sign in through your identity provider.")).toBeTruthy();
    const mfa = (await screen.findByRole("heading", { name: "Two-factor sign-in" })).closest("section") as HTMLElement;
    expect(within(mfa).queryByRole("button", { name: "Add an authenticator app" })).toBeNull();
    fireEvent.click(await within(mfa).findByRole("button", { name: "Sign in again with Keycloak" }));
    await waitFor(() => expect(went).toEqual([IDP_URL]));
    cleanup();
    // Back from the provider: fresh for a few minutes, so adding one needs no password.
    server((url) => (url === "/api/auth/sso/identities"
      ? { status: 200, body: { identities: [LINKED], provider: { name: "Keycloak" }, providers: [KC], fresh_until: soon() } } : undefined),
    { user: SOLO, sso: { name: "Keycloak" }, sso_providers: [KC], session: { auth_method: "sso", fresh_until: soon() } });
    mount("/account");
    const mfa2 = (await screen.findByRole("heading", { name: "Two-factor sign-in" })).closest("section") as HTMLElement;
    expect(await within(mfa2).findByRole("button", { name: "Add an authenticator app" })).toBeTruthy();
  });
});

describe("several providers (1.6.8)", () => {
  const ENTRA = { id: 2, name: "Entra ID" };
  const AT_ENTRA = { ...LINKED, id: 10, provider: "Entra ID", provider_id: 2 };

  it("FY-WEB-1230 the sign-in page offers each enabled provider and starts at the one clicked", async () => {
    const fetch = server((url) => (url === "/api/auth/sso/start" ? { status: 200, body: { url: IDP_URL } } : undefined),
      { user: null, sso: { name: "Keycloak" }, sso_providers: [KC, ENTRA] });
    mount("/login?next=%2Fserving");
    expect(await screen.findByRole("button", { name: "Sign in with Keycloak" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Sign in with Entra ID" }));
    await waitFor(() => expect(went).toEqual([IDP_URL]));
    expect(bodyOf(calls(fetch, "/api/auth/sso/start", "POST")[0])).toEqual({ purpose: "login", next: "/serving", provider_id: 2 });
    expect(screen.getAllByText("or")).toHaveLength(1);
  });

  it("FY-WEB-1231 My account lists the linked provider and links another: a choice only when two are left", async () => {
    let linked: unknown[] = [AT_ENTRA];
    const fetch = server((url) => (url === "/api/auth/sso/identities"
      ? { status: 200, body: { identities: linked, provider: { name: "Keycloak" }, providers: [KC, ENTRA], fresh_until: null } }
      : url === "/api/auth/sso/start" ? { status: 200, body: { url: IDP_URL } } : undefined),
    { user: OWNER, sso: { name: "Keycloak" }, sso_providers: [KC, ENTRA] });
    mount("/account");
    const panel = (await screen.findByRole("heading", { name: "Single sign-on" })).closest("section") as HTMLElement;
    expect(await within(panel).findByText("Entra ID")).toBeTruthy();
    expect(within(panel).queryByLabelText("Provider")).toBeNull();
    fireEvent.change(within(panel).getByLabelText("Your password, or a code from your authenticator app"), { target: { value: "harbour-lantern-71" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Link Keycloak" }));
    await waitFor(() => expect(went).toEqual([IDP_URL]));
    expect(bodyOf(calls(fetch, "/api/auth/sso/start", "POST")[0])).toMatchObject({ purpose: "link", provider_id: 1 });
    cleanup();
    went = [];
    linked = [];
    const fetch2 = server((url) => (url === "/api/auth/sso/identities"
      ? { status: 200, body: { identities: linked, provider: { name: "Keycloak" }, providers: [KC, ENTRA], fresh_until: null } }
      : url === "/api/auth/sso/start" ? { status: 200, body: { url: IDP_URL } } : undefined),
    { user: OWNER, sso: { name: "Keycloak" }, sso_providers: [KC, ENTRA] });
    mount("/account");
    const panel2 = (await screen.findByRole("heading", { name: "Single sign-on" })).closest("section") as HTMLElement;
    fireEvent.change(await within(panel2).findByLabelText("Provider"), { target: { value: "2" } });
    fireEvent.change(within(panel2).getByLabelText("Your password, or a code from your authenticator app"), { target: { value: "harbour-lantern-71" } });
    fireEvent.click(within(panel2).getByRole("button", { name: "Link Entra ID" }));
    await waitFor(() => expect(went).toEqual([IDP_URL]));
    expect(bodyOf(calls(fetch2, "/api/auth/sso/start", "POST")[0])).toMatchObject({ purpose: "link", provider_id: 2 });
  });

  it("FY-WEB-1232 an account without a password signs in again at the provider it is linked to", async () => {
    const fetch = server((url) => (url === "/api/auth/sso/identities"
      ? { status: 200, body: { identities: [AT_ENTRA], provider: { name: "Keycloak" }, providers: [KC, ENTRA], fresh_until: null } }
      : url === "/api/auth/sso/start" ? { status: 200, body: { url: IDP_URL } } : undefined),
    { user: SOLO, sso: { name: "Keycloak" }, sso_providers: [KC, ENTRA], session: { auth_method: "sso", fresh_until: null } });
    mount("/account");
    const mfa = (await screen.findByRole("heading", { name: "Two-factor sign-in" })).closest("section") as HTMLElement;
    fireEvent.click(await within(mfa).findByRole("button", { name: "Sign in again with Entra ID" }));
    await waitFor(() => expect(went).toEqual([IDP_URL]));
    expect(bodyOf(calls(fetch, "/api/auth/sso/start", "POST")[0])).toMatchObject({ purpose: "reauth", provider_id: 2 });
  });
});

describe("admins", () => {
  it("FY-WEB-1024 Users shows the redirect URI and saves the provider: roles from three lists, a kept secret is not sent", async () => {
    let saved: Record<string, unknown> | null = null;
    const fetch = server((url, init) => {
      if (url === "/api/identity-provider/1" && init?.method === "PUT") {
        saved = JSON.parse(String(init.body));
        return { status: 200, body: { provider: PROVIDER, providers: [PROVIDER], max_providers: 1, redirect_uri: "https://forge.example.test/sso/callback", public_url_set: true, available: true, ca_file: false } };
      }
      if (url === "/api/identity-provider") return { status: 200, body: { provider: PROVIDER, providers: [PROVIDER], max_providers: 1, redirect_uri: "https://forge.example.test/sso/callback", public_url_set: true, available: true, ca_file: false } };
      if (url === "/api/identity-provider/check") return { status: 200, body: { ok: true, issuer: PROVIDER.issuer, authorization_endpoint: "a", token_endpoint: "t", jwks_uri: "j", algorithms: ["RS256"] } };
      return undefined;
    });
    mount("/users?tab=sign-in");
    const panel = (await screen.findByRole("heading", { name: "Single sign-on (OIDC)" })).closest("section") as HTMLElement;
    expect(await within(panel).findByText("https://forge.example.test/sso/callback")).toBeTruthy();
    expect((within(panel).getByLabelText("Values that make an admin") as HTMLInputElement).value).toBe("fy-admins");
    expect(within(panel).getByText("A secret is stored. Leave this empty to keep it.")).toBeTruthy();
    fireEvent.click(within(panel).getByRole("button", { name: "Check" }));
    expect(await within(panel).findByText(`Found ${PROVIDER.issuer}: it signs ID tokens with RS256.`)).toBeTruthy();
    fireEvent.change(within(panel).getByLabelText("Values that make an operator"), { target: { value: "fy-ops, ml-team" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Single sign-on is saved.")).toBeTruthy();
    expect(saved).not.toBeNull();
    expect(saved!.role_mapping).toEqual({ "fy-admins": "admin", "fy-ops": "operator", "ml-team": "operator" });
    expect("client_secret" in saved!).toBe(false);
    expect(saved!.allowed_domains).toEqual(["example.com"]);
    expect(calls(fetch, "/api/identity-provider/1", "PUT")).toHaveLength(1);
  });

  it("FY-WEB-1025 the mapping lists and freshness helpers", () => {
    expect(mappingToLists({ a: "admin", b: "operator", c: "admin" })).toEqual({ admin: "a, c", operator: "b", user: "" });
    expect(listsToMapping({ admin: "a", operator: "a, b", user: " " })).toEqual({ a: "admin", b: "operator" });
    expect(isFresh(null)).toBe(false);
    expect(isFresh("2026-11-25T00:05:00Z", Date.parse("2026-11-25T00:04:00Z"))).toBe(true);
    expect(isFresh("2026-11-25T00:05:00Z", Date.parse("2026-11-25T00:06:00Z"))).toBe(false);
  });

  it("FY-WEB-1026 an admin without a password downloads the key backup after a fresh sign-in, with no password field", async () => {
    const info = { kid: "ab12cd34", source: "file", includes_ca: true, tls_mode: "forgeyard-ca", has_password: false, has_mfa: false,
      sso_linked: true, fresh_until: null as string | null, passphrase_min: 12, backed_up: null };
    const reminder = { id: "secret-key-backup", key: "secret-key-backup@secret-key:ab12cd34", severity: "warning",
      title: "Back up the secret key (key id ab12cd34)", detail: "Keep a copy.", fix_url: "/guide/en/how-to#back-up-and-restore",
      fix_label: "How to back up", scope: "secret-key:ab12cd34", pages: [], snoozable: true };
    const advisor = { findings: [reminder], snoozed: [], counts: { error: 0, warning: 1, info: 0 }, badge: 1, snooze_days: 30,
      checked_at: "2026-11-17T00:00:00Z" };
    server((url) => (url === "/api/secret-key" ? { status: 200, body: info } : url === "/api/advisor" ? { status: 200, body: advisor }
      : url === "/api/auth/sso/start" ? { status: 200, body: { url: IDP_URL } }
        : url === "/api/onboarding" ? { status: 200, body: { kind: "setup", steps: [], done: 0, total: 0, complete: true, hidden: false, gateway_url: "", example: null } }
          : undefined),
    { user: { ...SOLO, role: "admin" }, sso: { name: "Keycloak" }, sso_providers: [KC], session: { auth_method: "sso", fresh_until: null } });
    mount("/start");
    fireEvent.click(await screen.findByRole("button", { name: "Download a backup…" }));
    const dialog = await screen.findByRole("dialog", { name: "Back up the secret key" });
    await within(dialog).findByText("ab12cd34");
    expect(within(dialog).queryByLabelText("Your password")).toBeNull();
    expect((within(dialog).getByRole("button", { name: "Download the backup" }) as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(within(dialog).getByRole("button", { name: "Sign in again with Keycloak" }));
    await waitFor(() => expect(went).toEqual([IDP_URL]));
  });

  it("FY-WEB-1027 in Traditional Chinese: the sign-in button, the callback's refusal and the settings", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    server(() => undefined, { user: null, sso: { name: "Keycloak" }, sso_providers: [KC] });
    mount("/login");
    expect(await screen.findByRole("button", { name: "使用 Keycloak 登入" })).toBeTruthy();
    cleanup();
    server((url) => (url === "/api/auth/sso/finish"
      ? { status: 403, body: { detail: { code: "sso_domain_not_allowed", message: "This server does not take new accounts for that e-mail address. Ask an admin." } } }
      : undefined), { user: null, sso: { name: "Keycloak" }, sso_providers: [KC] });
    mount("/sso/callback?code=c&state=s");
    expect(await screen.findByText("這台伺服器不為這個電子郵件地址建立帳號。請洽管理員。")).toBeTruthy();
    cleanup();
    server((url) => (url === "/api/identity-provider"
      ? { status: 200, body: { provider: null, redirect_uri: "http://localhost/sso/callback", public_url_set: false, available: true, ca_file: false } } : undefined));
    mount("/users?tab=sign-in");
    const panel = (await screen.findByRole("heading", { name: "單一登入（OIDC）" })).closest("section") as HTMLElement;
    expect(await within(panel).findByText(/沒有設定 PUBLIC_URL/)).toBeTruthy();
    expect(within(panel).getByLabelText("簽發者 URL")).toBeTruthy();
  });
});

describe("Users: the Sign-in tab (1.6.8)", () => {
  const ANSWER = { redirect_uri: "https://forge.example.test/sso/callback", public_url_set: true, available: true, ca_file: false };

  it("FY-WEB-1233 Users has two tabs: the people (with Add user) and Sign-in (two-factor policy and identity providers)", async () => {
    server((url) => (url === "/api/identity-provider" ? { status: 200, body: { provider: null, providers: [], max_providers: 1, ...ANSWER } } : undefined));
    mount("/users");
    expect(await screen.findByRole("tab", { name: "Users", selected: true })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add user" })).toBeTruthy();
    expect(await screen.findByText("owner")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Single sign-on (OIDC)" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Two-factor sign-in" })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Sign-in" }));
    expect(await screen.findByRole("heading", { name: "Single sign-on (OIDC)" })).toBeTruthy();
    expect(await screen.findByRole("heading", { name: "Two-factor sign-in" })).toBeTruthy();
    expect(screen.getByTestId("where").textContent).toBe("/users?tab=sign-in");
    expect(screen.queryByRole("button", { name: "Add user" })).toBeNull();
    // No provider yet, the community limit: the one form, as before (no list, no "Add a provider").
    expect(screen.queryByRole("button", { name: "Add a provider" })).toBeNull();
    expect(screen.getByLabelText("Issuer URL")).toBeTruthy();
  });

  it("FY-WEB-1234 with a limit above one: a list, Edit opens that provider's form and saves it by id, Add a provider until the limit, Remove by id", async () => {
    const SECOND = { ...PROVIDER, id: 2, name: "Entra ID", issuer: "https://login.example.test/t/v2.0", enabled: false, linked_accounts: 0 };
    let providers = [PROVIDER, SECOND];
    let most = 3;
    const answer = () => ({ status: 200, body: { provider: providers[0] ?? null, providers, max_providers: most, ...ANSWER } });
    const fetch = server((url) => {
      if (url.startsWith("/api/identity-provider") && url !== "/api/identity-provider/check") return answer();
      return undefined;
    });
    mount("/users?tab=sign-in");
    const panel = (await screen.findByRole("heading", { name: "Single sign-on (OIDC)" })).closest("section") as HTMLElement;
    expect(await within(panel).findByText("Entra ID")).toBeTruthy();
    expect(within(panel).queryByLabelText("Issuer URL")).toBeNull();
    fireEvent.click(within(panel).getByRole("button", { name: "Edit Entra ID" }));
    expect((within(panel).getByLabelText("Issuer URL") as HTMLInputElement).value).toBe(SECOND.issuer);
    expect(within(panel).queryByRole("button", { name: "Add a provider" })).toBeNull();
    fireEvent.click(within(panel).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls(fetch, "/api/identity-provider/2", "PUT")).toHaveLength(1));
    expect(calls(fetch, "/api/identity-provider/1", "PUT")).toHaveLength(0);
    fireEvent.click(await within(panel).findByRole("button", { name: "Add a provider" }));
    expect((within(panel).getByLabelText("Issuer URL") as HTMLInputElement).value).toBe("");
    fireEvent.change(within(panel).getByLabelText("Name"), { target: { value: "Okta" } });
    fireEvent.change(within(panel).getByLabelText("Issuer URL"), { target: { value: "https://okta.example.test" } });
    fireEvent.change(within(panel).getByLabelText("Client ID"), { target: { value: "fy" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls(fetch, "/api/identity-provider", "POST")).toHaveLength(1));
    expect(bodyOf(calls(fetch, "/api/identity-provider", "POST")[0])).toMatchObject({ name: "Okta", issuer: "https://okta.example.test", client_id: "fy" });
    // Remove, by id, after the confirmation.
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fireEvent.click(await within(panel).findByRole("button", { name: "Edit Keycloak" }));
    fireEvent.click(within(panel).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(calls(fetch, "/api/identity-provider/1", "DELETE")).toHaveLength(1));
    // At the limit: no "Add a provider".
    cleanup();
    most = 2;
    providers = [PROVIDER, SECOND];
    server((url) => (url === "/api/identity-provider" ? answer() : undefined));
    mount("/users?tab=sign-in");
    const full = (await screen.findByRole("heading", { name: "Single sign-on (OIDC)" })).closest("section") as HTMLElement;
    expect(await within(full).findByText("Entra ID")).toBeTruthy();
    expect(within(full).queryByRole("button", { name: "Add a provider" })).toBeNull();
  });

  it("FY-WEB-1235 an account a directory manages says so and has no Delete; others keep it; the 409 reads in zh-TW", async () => {
    const MANAGED = { ...SOLO, id: 7, username: "erin", email: "erin@contoso.example", managed_by: "Contoso Entra" };
    const PLAIN = { ...SOLO, id: 8, username: "frank", managed_by: null };
    server((url) => (url === "/api/users" ? { status: 200, body: { users: [OWNER, MANAGED, PLAIN] } } : undefined));
    mount("/users");
    const row = (name: string) => (screen.getAllByText(name).map((e) => e.closest("tr")).find(Boolean)) as HTMLElement;
    await screen.findByText("erin");
    expect(within(row("erin")).getByText("Managed by Contoso Entra: delete it there")).toBeTruthy();
    expect(within(row("erin")).queryByRole("button", { name: "Delete" })).toBeNull();
    expect(within(row("erin")).getByRole("button", { name: "Disable" })).toBeTruthy();
    expect(within(row("frank")).getByRole("button", { name: "Delete" })).toBeTruthy();
    expect(within(row("frank")).queryByText(/Managed by/)).toBeNull();
    const refused = new ApiError(409, { code: "managed_by_directory", message: "erin is managed by Contoso Entra: delete it there." });
    expect(errorText(refused, "zh-TW")).toBe("這個帳號由目錄管理：請到身分提供者那裡修改電子郵件或刪除帳號。");
  });

  it("FY-WEB-1236 a sign-in refused by SSO-only reads in zh-TW; English keeps the server's message", () => {
    const refused = new ApiError(403, { code: "sso_only", message: 'This server signs in through single sign-on only: use "Sign in with Keycloak".' });
    expect(errorText(refused, "zh-TW")).toBe("這台伺服器只接受單一登入：請按下方的登入按鈕。");
    expect(errorText(refused, "en")).toBe('This server signs in through single sign-on only: use "Sign in with Keycloak".');
  });
});
