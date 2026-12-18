// @vitest-environment jsdom
// The admins' Backups page (1.7.2, issue #195): the passphrase and its emergency kit, the schedule, "Back up now", the
// archives, a restored server's follow-up, and who can open it.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import type { BackupsInfo } from "./Backups";

const ADMIN = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const USER = { ...ADMIN, id: 2, username: "ana", role: "user", is_owner: false };
const PASSPHRASE = "copper-kettle-moon-river";
const KIT = "forgeyard-backup-kit-20261217.txt";
const ARCHIVE = "forgeyard-backup-1.7.2-20261217T030000Z.fybak";

function info(over: Partial<BackupsInfo> = {}): BackupsInfo {
  return {
    passphrase: { set: false, readable: true, set_by: null, set_at: null }, passphrase_min: 12, has_password: true,
    has_mfa: false, schedule: { enabled: true, hour: 3, keep: 7 }, next_run: null, folder: "data/backups",
    database: "sqlite", archives: [], runs: [], running: false, restored: null, outbound_held: false,
    upgrade: { version: "1.7.2", agents_behind: [], command: "python -m forgeyard check-upgrade", docker: "docker run …" },
    ...over,
  };
}

const SET = { set: true, readable: true, set_by: "owner", set_at: "2026-12-17T01:00:00Z" };

type Reply = { status: number; body: unknown; headers?: Record<string, string>; raw?: BodyInit };

function server(user: object, route: (url: string, init?: RequestInit) => Reply | undefined) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r: Reply = url === "/api/auth/state" ? { status: 200, body: { needs_setup: false, registration: "off", user } }
      : route(url, init) ?? (url === "/api/onboarding" ? { status: 200, body: { kind: "setup", steps: [], done: 0, total: 0, complete: true, hidden: false, gateway_url: "", example: null } }
        : { status: 404, body: {} });
    return new Response(r.raw ?? JSON.stringify(r.body), { status: r.status, headers: r.headers });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

const calls = (fetch: ReturnType<typeof server>, url: string, method: string) =>
  fetch.mock.calls.filter(([u, init]) => u === url && (init?.method ?? "GET") === method);

function mount(path = "/backups") {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
}

beforeEach(() => {
  localStorage.setItem("forgeyard.lang", "en");
  URL.createObjectURL = vi.fn(() => "blob:kit");
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("backups page", () => {
  it("FY-WEB-1305 an admin sets the passphrase with their password; the kit is saved and the page shows it set", async () => {
    let current = info();
    const fetch = server(ADMIN, (url, init) => {
      if (url === "/api/backups") return { status: 200, body: current };
      if (url === "/api/backups/passphrase" && init?.method === "POST") {
        current = info({ passphrase: SET });
        return { status: 200, body: null, raw: "kit", headers: { "Content-Disposition": `attachment; filename="${KIT}"` } };
      }
      return undefined;
    });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    mount();
    expect(await screen.findByText(/No passphrase is set/)).toBeTruthy();
    expect((screen.getByRole("button", { name: /Back up now/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Your password"), { target: { value: "pw-of-owner" } });
    fireEvent.change(screen.getByLabelText("Backup passphrase"), { target: { value: PASSPHRASE } });
    fireEvent.change(screen.getByLabelText("Type it again"), { target: { value: PASSPHRASE } });
    expect(screen.queryByLabelText("Code from your authenticator app")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Set the passphrase" }));
    expect(await screen.findByText(new RegExp(`emergency kit ${KIT}`))).toBeTruthy();
    const [[, init]] = calls(fetch, "/api/backups/passphrase", "POST");
    expect(JSON.parse(String(init?.body))).toEqual({ password: "pw-of-owner", passphrase: PASSPHRASE, passphrase_confirm: PASSPHRASE });
    expect(click).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/Set by owner/)).toBeTruthy();
    await waitFor(() => expect((screen.getByRole("button", { name: /Back up now/ }) as HTMLButtonElement).disabled).toBe(false));
  });

  it("FY-WEB-1306 a short or mismatched passphrase is never sent; without a password the MFA code is asked", async () => {
    const fetch = server({ ...ADMIN, has_password: false }, (url) =>
      url === "/api/backups" ? { status: 200, body: info({ has_password: false, has_mfa: true }) } : undefined);
    mount();
    expect(await screen.findByLabelText("Code from your authenticator app")).toBeTruthy();
    expect(screen.queryByLabelText("Your password")).toBeNull();
    const submit = screen.getByRole("button", { name: "Set the passphrase" }) as HTMLButtonElement;
    fireEvent.change(screen.getByLabelText("Backup passphrase"), { target: { value: "short" } });
    fireEvent.change(screen.getByLabelText("Type it again"), { target: { value: "short" } });
    expect(screen.getByRole("alert").textContent).toMatch(/at least 12/);
    expect(submit.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Backup passphrase"), { target: { value: PASSPHRASE } });
    fireEvent.change(screen.getByLabelText("Type it again"), { target: { value: PASSPHRASE + "x" } });
    expect(screen.getByRole("alert").textContent).toMatch(/not the same/);
    expect(submit.disabled).toBe(true);
    fireEvent.submit(submit.closest("form")!);
    expect(calls(fetch, "/api/backups/passphrase", "POST")).toHaveLength(0);
  });

  it("FY-WEB-1307 archives download from the server, Back up now reports its file or its error, the schedule is saved", async () => {
    let fail = false;
    const archive = { name: ARCHIVE, bytes: 5 * 1024 ** 2, created_at: "2026-12-17T03:00:00Z", server_version: "1.7.2", edition: "community", database: true };
    const fetch = server(ADMIN, (url) => {
      if (url === "/api/backups") return { status: 200, body: info({ passphrase: SET, archives: [archive] }) };
      if (url === "/api/backups/run") {
        return { status: 200, body: { run: { id: 4, kind: "manual", started_at: "", finished_at: "", ok: !fail, file: fail ? null : ARCHIVE,
          bytes: 1, by: "owner", detail: fail ? { error: "disk full" } : {} } } };
      }
      if (url === "/api/backups/schedule") return { status: 200, body: { schedule: { enabled: false, hour: 4, keep: 14 } } };
      return undefined;
    });
    mount();
    const link = await screen.findByRole("link", { name: /Download/ });
    expect(link.getAttribute("href")).toBe(`/api/backups/files/${ARCHIVE}`);
    expect(screen.getByText("5.0 MiB")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Back up now/ }));
    expect(await screen.findByText(`Made ${ARCHIVE}.`)).toBeTruthy();
    fail = true;
    fireEvent.click(screen.getByRole("button", { name: /Back up now/ }));
    expect(await screen.findByText("The backup failed: disk full")).toBeTruthy();
    expect(calls(fetch, "/api/backups/run", "POST")).toHaveLength(2);

    fireEvent.click(screen.getByLabelText("Back up every day"));
    fireEvent.change(screen.getByLabelText("At (server time)"), { target: { value: "4" } });
    fireEvent.change(screen.getByLabelText("Archives to keep"), { target: { value: "14" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Saved.")).toBeTruthy();
    const [[, init]] = calls(fetch, "/api/backups/schedule", "PUT");
    expect(JSON.parse(String(init?.body))).toEqual({ enabled: false, hour: 4, keep: 14 });
  });

  it("FY-WEB-1308 a restored copy asks for review and holds notifications until an admin clears each", async () => {
    let restored = { archive: ARCHIVE, created_at: "2026-12-17T03:00:00Z", held: true, copy: true, reviewed: null as null | { by: string; at: string } };
    const fetch = server(ADMIN, (url, init) => {
      if (url === "/api/backups") return { status: 200, body: info({ passphrase: SET, restored, outbound_held: restored.held }) };
      if (url === "/api/backups/restored/reviewed" && init?.method === "POST") {
        restored = { ...restored, reviewed: { by: "owner", at: "2026-12-17T04:00:00Z" } };
        return { status: 200, body: {} };
      }
      if (url === "/api/backups/restored/release" && init?.method === "POST") {
        restored = { ...restored, held: false };
        return { status: 200, body: {} };
      }
      return undefined;
    });
    mount();
    expect(await screen.findByText(new RegExp(`restored from ${ARCHIVE}`))).toBeTruthy();
    expect(screen.getByText(/notifications, the heartbeat and exports are held/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Mark reviewed" }));
    expect(await screen.findByText("Reviewed by owner.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Send notifications from this server" }));
    await waitFor(() => expect(screen.queryByText(/exports are held/)).toBeNull());
    expect(calls(fetch, "/api/backups/restored/reviewed", "POST")).toHaveLength(1);
    expect(calls(fetch, "/api/backups/restored/release", "POST")).toHaveLength(1);
  });

  it("FY-WEB-1309 the user menu links Backups for admins only; a user who opens it is not shown the page", async () => {
    const fetch = server(USER, () => undefined);
    mount();
    await screen.findByText(/admins/i);
    expect(calls(fetch, "/api/backups", "GET")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: /ana/ }));
    expect(within(await screen.findByRole("menu")).queryByRole("menuitem", { name: /Backups/ })).toBeNull();
    cleanup();

    server(ADMIN, (url) => (url === "/api/backups" ? { status: 200, body: info() } : undefined));
    mount("/start");
    fireEvent.click(await screen.findByRole("button", { name: /owner/ }));
    const menu = await screen.findByRole("menu");
    fireEvent.click(within(menu).getByRole("menuitem", { name: /Backups/ }));
    expect(await screen.findByRole("heading", { name: "Backups", level: 1 })).toBeTruthy();
  });
});
