// @vitest-environment jsdom
// Preview (Tony 2026-12-30): the Users page's shared-machines checkbox says what it allows, with the reason in its
// title and as the checkbox's description for screen readers.
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { setLang } from "../i18n/lang";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
const MIA = { ...OWNER, id: 2, username: "mia", role: "user", is_owner: false, pool_operator: false };

function server() {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
      : url === "/api/users" ? { users: [OWNER, MIA] } : {};
    return new Response(JSON.stringify(body), { status: url === "/api/auth/state" || url === "/api/users" ? 200 : 404 });
  }));
}

afterEach(() => {
  cleanup();
  act(() => setLang("en"));
  vi.unstubAllGlobals();
});

async function pool(name: string) {
  render(<MemoryRouter initialEntries={["/users"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
  const box = await screen.findByRole("checkbox", { name });
  const help = document.getElementById(box.getAttribute("aria-describedby")!)?.textContent;
  return { title: box.closest("label")!.getAttribute("title"), help };
}

describe("Users: may deploy on shared machines (preview)", () => {
  it("FY-WEB-1799 en and zh-TW: the new label, and the help in its title and description", async () => {
    server();
    const HELP_EN = "When ticked, this person can see and deploy on machines that belong to no team (shared machines). A team's own machines follow their role in that team; admins always can.";
    expect(await pool("May deploy on shared machines")).toEqual({ title: HELP_EN, help: HELP_EN });
    cleanup();
    act(() => setLang("zh-TW"));
    server();
    const HELP_ZH = "勾選後，這個人可以看到並部署到不屬於任何團隊的機器（共用機器）。團隊自己的機器，看他在那個團隊的角色；管理員一律可以。";
    expect(await pool("可部署到共用機器")).toEqual({ title: HELP_ZH, help: HELP_ZH });
    expect(screen.queryByText(/共用機器的操作員/)).toBeNull();
  });
});
