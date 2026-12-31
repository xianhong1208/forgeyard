// @vitest-environment jsdom
// Day and night (lib/mode.ts, components/ModeToggle.tsx, public/mode.js): the first visit follows the system, a
// choice is kept in this browser, data-mode on <html>, the button's label and pressed state, and the switch that
// spreads out from the button where the browser can, at once where it cannot or the person asked for less motion
// (FY-WEB-1650..1659).
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { setLang } from "../i18n/lang";
import { initMode, MODE_KEY } from "../lib/mode";
import { ModeToggle } from "./ModeToggle";

const root = () => document.documentElement;
// node's fs, loaded by a name the bundler leaves alone (as FY-WEB-750): the web build has no node types.
async function file(rel: string): Promise<string> {
  const fs = (await import(/* @vite-ignore */ ["node", "fs"].join(":"))) as { readFileSync: (p: string, enc: "utf8") => string };
  const cwd = (globalThis as unknown as { process: { cwd(): string } }).process.cwd();
  return fs.readFileSync(`${cwd}/${rel}`, "utf8");
}

// The system's settings: dark or light, and whether it asks for less motion.
function system({ dark = false, reduce = false } = {}) {
  vi.stubGlobal("matchMedia", (media: string) => ({
    matches: (media.includes("prefers-color-scheme: dark") && dark) || (media.includes("prefers-reduced-motion: reduce") && reduce),
    media, addEventListener: () => undefined, removeEventListener: () => undefined,
  }));
}

// A browser with the View Transitions API: runs the update at once, as browsers do before the new snapshot.
function viewTransitions() {
  // What the page looked like when the old snapshot was taken, and right after the update (the new snapshot).
  const calls: { before: string | null; after: string | null; pressedAfter: string | null | undefined }[] = [];
  const start = vi.fn((update: () => void) => {
    const before = root().getAttribute("data-mode");
    update();
    calls.push({ before, after: root().getAttribute("data-mode"), pressedAfter: document.querySelector(".mode-toggle")?.getAttribute("aria-pressed") });
    return { ready: Promise.resolve(), finished: Promise.resolve(), updateCallbackDone: Promise.resolve() };
  });
  Object.defineProperty(document, "startViewTransition", { value: start, configurable: true, writable: true });
  const animate = vi.fn();
  (root() as unknown as { animate: unknown }).animate = animate;
  return { start, animate, calls };
}

function button() {
  return screen.getByRole("button", { name: /switch to (night|day) mode|切換到(夜間|日間)模式/i });
}

// The button sits at left 100, top 10, 36 x 36: its centre is (118, 28). jsdom's window is 1024 x 768.
function place(el: HTMLElement) {
  vi.spyOn(el, "getBoundingClientRect").mockReturnValue({ left: 100, top: 10, width: 36, height: 36, right: 136, bottom: 46, x: 100, y: 10, toJSON: () => ({}) } as DOMRect);
}

beforeEach(() => {
  localStorage.clear();
  root().removeAttribute("data-mode");
});

afterEach(() => {
  cleanup();
  act(() => setLang("en"));
  localStorage.clear();
  Reflect.deleteProperty(document, "startViewTransition");
  Reflect.deleteProperty(root(), "animate");
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("day and night: the first visit and the kept choice", () => {
  it("FY-WEB-1650 the first visit follows a dark system: data-mode=dark, nothing stored", () => {
    system({ dark: true });
    expect(initMode()).toBe("dark");
    expect(root().getAttribute("data-mode")).toBe("dark");
    expect(localStorage.getItem(MODE_KEY)).toBeNull();
  });

  it("FY-WEB-1651 the first visit follows a light system: data-mode=light", () => {
    system({ dark: false });
    expect(initMode()).toBe("light");
    expect(root().getAttribute("data-mode")).toBe("light");
  });

  it("FY-WEB-1652 a choice is kept: after picking night on a light system, the next visit opens at night", () => {
    system({ dark: false });
    render(<ModeToggle />);
    fireEvent.click(button());
    expect(localStorage.getItem(MODE_KEY)).toBe("dark");
    cleanup();
    root().removeAttribute("data-mode");
    expect(initMode()).toBe("dark");
    expect(root().getAttribute("data-mode")).toBe("dark");
    render(<ModeToggle />);
    expect(button().getAttribute("aria-pressed")).toBe("true");
  });

  it("FY-WEB-1653 before the first paint (public/mode.js): the kept choice wins over the system, else the system", async () => {
    const script = await file("public/mode.js");
    const run = () => new Function(script)();
    system({ dark: true });
    run();
    expect(root().getAttribute("data-mode")).toBe("dark");
    localStorage.setItem(MODE_KEY, "light");
    run();
    expect(root().getAttribute("data-mode")).toBe("light");
    localStorage.setItem(MODE_KEY, "nonsense");
    system({ dark: false });
    run();
    expect(root().getAttribute("data-mode")).toBe("light");
    expect(await file("index.html")).toMatch(/<head>[\s\S]*<script src="\/mode\.js"><\/script>[\s\S]*<\/head>/);
  });
});

describe("day and night: the button", () => {
  it("FY-WEB-1654 label and pressed state say what it switches to, and swap after a click (en)", () => {
    system({ dark: false });
    initMode();
    render(<ModeToggle />);
    expect(button().getAttribute("aria-label")).toBe("Switch to night mode");
    expect(button().getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(button());
    expect(root().getAttribute("data-mode")).toBe("dark");
    expect(button().getAttribute("aria-label")).toBe("Switch to day mode");
    expect(button().getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(button());
    expect(root().getAttribute("data-mode")).toBe("light");
    expect(localStorage.getItem(MODE_KEY)).toBe("light");
    expect(button().getAttribute("aria-pressed")).toBe("false");
  });

  it("FY-WEB-1655 the labels in Traditional Chinese", () => {
    system({ dark: false });
    act(() => setLang("zh-TW"));
    render(<ModeToggle />);
    expect(button().getAttribute("aria-label")).toBe("切換到夜間模式");
    fireEvent.click(button());
    expect(button().getAttribute("aria-label")).toBe("切換到日間模式");
  });

  it("FY-WEB-1656 is in the top bar of every signed-in page", async () => {
    system({ dark: false });
    const user = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const body = url === "/api/auth/state" ? { needs_setup: false, registration: "off", user }
        : url.startsWith("/api/advisor") ? { findings: [], counts: { error: 0, warning: 0, info: 0 } } : {};
      return new Response(JSON.stringify(body), { status: url === "/api/auth/state" || url.startsWith("/api/advisor") ? 200 : 404 });
    }));
    render(<MemoryRouter initialEntries={["/keys"]}><AuthProvider><App /></AuthProvider></MemoryRouter>);
    const b = await screen.findByRole("button", { name: "Switch to night mode" });
    expect(b.closest(".topbar")).not.toBeNull();
  });
});

describe("day and night: the switch", () => {
  it("FY-WEB-1657 without the View Transitions API the look switches at once", () => {
    system({ dark: false });
    const animate = vi.fn();
    (root() as unknown as { animate: unknown }).animate = animate;
    render(<ModeToggle />);
    fireEvent.click(button());
    expect(root().getAttribute("data-mode")).toBe("dark");
    expect(animate).not.toHaveBeenCalled();
  });

  it("FY-WEB-1658 with less motion asked for, the look switches at once and no transition starts", () => {
    system({ dark: false, reduce: true });
    const vt = viewTransitions();
    render(<ModeToggle />);
    fireEvent.click(button());
    expect(root().getAttribute("data-mode")).toBe("dark");
    expect(vt.start).not.toHaveBeenCalled();
    expect(vt.animate).not.toHaveBeenCalled();
  });

  it("FY-WEB-1659 with the API the new look spreads as a circle from the button's centre to the farthest corner", async () => {
    system({ dark: false });
    initMode();
    const vt = viewTransitions();
    render(<ModeToggle />);
    place(button());
    fireEvent.click(button());
    expect(vt.start).toHaveBeenCalledTimes(1);
    // the change happens inside the transition's update, and React re-renders the button inside it too
    expect(vt.calls[0]).toEqual({ before: "light", after: "dark", pressedAfter: "true" });
    await act(async () => { await Promise.resolve(); });
    expect(vt.animate).toHaveBeenCalledTimes(1);
    const [frames, opts] = vt.animate.mock.calls[0];
    const r = Math.hypot(1024 - 118, 768 - 28);
    expect(frames.clipPath[0]).toBe("circle(0px at 118px 28px)");
    expect(frames.clipPath[1]).toBe(`circle(${r}px at 118px 28px)`);
    expect(opts.pseudoElement).toBe("::view-transition-new(root)");
    expect(opts.duration).toBeGreaterThanOrEqual(450);
    expect(opts.duration).toBeLessThanOrEqual(600);
  });
});
