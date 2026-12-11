// @vitest-environment jsdom
// Extension slots (1.6.8): an extension whose only console entry is an account-menu link still gets GET /api/info
// asked, so the link shows. The other slots are empty here, as in a build that fills userMenuItems alone.
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";

vi.mock("../ext", () => ({
  routes: [], navItems: [], usageTabs: [], setupHealthCards: [], teamPageTabs: [], findingTexts: [], notifyTabs: [],
  userMenuItems: [{ to: "/subscription", feature: "licence", admin: true, label: () => "Subscription", icon: createElement("svg") }],
}));

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

it("FY-WEB-1203 an extension with only an account-menu link gets its feature from /api/info and shows the link", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user: OWNER }
      : url === "/api/info" ? { version: "1.6.8", edition: "enterprise", features: ["licence"], audit_actions: [] } : null;
    return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
  }));
  render(<MemoryRouter initialEntries={["/machines"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: /owner/ }));
  const link = await within(await screen.findByRole("menu")).findByRole("menuitem", { name: "Subscription" });
  expect(link.getAttribute("href")).toBe("/subscription");
});
