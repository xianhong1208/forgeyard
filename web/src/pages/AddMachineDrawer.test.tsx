// @vitest-environment jsdom
// #685: Add a machine as a side drawer in four steps (components/AddMachineDrawer.tsx, lib/addMachine.ts).
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import fixture from "../test/machines.json";
import { causes, checkCommand, clock, hardwareFor, HELP_AFTER_MS, secondsLeft } from "../lib/addMachine";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
type Reply = { status: number; body: unknown };

const FP = "sha256:" + "cd".repeat(32);
const SERVER = "https://forge.lan:7860";

function token(n: number) {
  return {
    id: `t${n}`, created_at: "2026-11-09T10:00:00Z", expires_at: "2026-11-09T10:15:00Z", created_by: "owner",
    token: `fyj_secret${n}`, server_url: SERVER, valid_minutes: 15, ca_fingerprint: FP,
    command: `uv run --no-sync python -m forgeyard agent --server ${SERVER} --join-token fyj_secret${n} --ca-fingerprint ${FP}`,
    install_command: `curl -fsS --cacert forgeyard-ca.pem ${SERVER}/install.sh | sudo sh -s -- --join fyj_secret${n} --ca-fingerprint ${FP}`,
    agent_image: { reference: "docker.io/tonyhuang1101/forgeyard-agent:1.8.1", published: true, local_tag: "forgeyard-agent:1.8.1" },
    config_file: `server = "${SERVER}"\n`,
    manual_commands: [`uv run --no-sync python -m forgeyard agent join --join-token fyj_secret${n}`, "uv run --no-sync python -m forgeyard agent"],
    version: "1.8.1",
  };
}

type Status = { state: string; machine: { id: number; name: string } | null };

// A server with machines, its TLS facts and join tokens; `statusOf` answers GET /machines/join-tokens/{id}.
function server(opts: { https?: boolean; statusOf?: (id: string) => Status } = {}) {
  let n = 0;
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    let r: Reply | undefined;
    if (url === "/api/auth/state") r = { status: 200, body: { needs_setup: false, registration: "off", user: OWNER } };
    else if (url === "/api/machines") r = { status: 200, body: fixture };
    else if (url === "/api/tls") {
      const https = opts.https ?? true;
      r = { status: 200, body: { mode: https ? "forgeyard-ca" : "off", https, server_url: https ? SERVER : "http://forge.lan:7860",
        admin: { trust_command: null, server_certificate: null } } };
    } else if (url === "/api/machines/join-tokens" && init?.method === "POST") r = { status: 201, body: token(++n) };
    else if (url === "/api/machines/join-tokens") r = { status: 200, body: { tokens: [] } };
    else if (url.startsWith("/api/machines/join-tokens/")) {
      const id = url.split("/").pop()!;
      const s = opts.statusOf?.(id) ?? { state: "unused", machine: null };
      r = { status: 200, body: { ...token(Number(id.slice(1))), ...s, used_at: s.state === "used" ? "2026-11-09T10:02:00Z" : null } };
    }
    r ??= { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

const posts = (fetch: ReturnType<typeof server>) =>
  fetch.mock.calls.filter(([u, i]) => u === "/api/machines/join-tokens" && i?.method === "POST").length;

function mount(path = "/machines") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

async function openDrawer() {
  mount();
  await screen.findByRole("article", { name: "Machine a100-box" });
  fireEvent.click(screen.getByRole("button", { name: "Add a machine" }));
  return screen.getByRole("dialog", { name: "Add a machine" });
}

const pick = (d: HTMLElement, group: string, name: string | RegExp) =>
  fireEvent.click(within(within(d).getByRole("radiogroup", { name: group })).getByRole("radio", { name }));

async function toCommand(d: HTMLElement) {
  fireEvent.click(within(d).getByRole("button", { name: "Next" }));
  await act(async () => fireEvent.click(within(d).getByRole("button", { name: "Get the join command" })));
}

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("add a machine, step by step", () => {
  it("FY-WEB-1540 the token is made only when step 3 is reached, and the time left counts down from 15 minutes", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fetch = server();
    const d = await openDrawer();
    expect(within(d).getByRole("heading", { name: "Where it runs, and on what" }).closest("li")!.getAttribute("aria-current")).toBe("step");
    fireEvent.click(within(d).getByRole("button", { name: "Next" }));
    expect(within(d).getByRole("heading", { name: "Check the machine (optional)" }).closest("li")!.getAttribute("aria-current")).toBe("step");
    expect(posts(fetch)).toBe(0);   // choosing and checking spend none of the 15 minutes
    await act(async () => fireEvent.click(within(d).getByRole("button", { name: "Skip the check" })));
    expect(posts(fetch)).toBe(1);
    expect(await within(d).findByText("15:00 left")).toBeTruthy();
    await act(async () => { vi.advanceTimersByTime(30_000); });
    expect(within(d).getByText(/^14:[23]\d left$/)).toBeTruthy();
    // Going back to change the choice and forward again keeps the same token while it still works.
    fireEvent.click(within(d).getByRole("button", { name: "Change: Where it runs, and on what" }));
    await toCommand(d);
    expect(posts(fetch)).toBe(1);
  });

  it("FY-WEB-1541 step 3 shows the command for exactly the choice made in step 1", async () => {
    server();
    let d = await openDrawer();
    // Linux service (the default over HTTPS): the one-line install, no Docker command.
    await toCommand(d);
    expect((await within(d).findByLabelText("Install command")).textContent).toBe(token(1).install_command);
    expect(within(d).queryByLabelText("Docker command")).toBeNull();
    cleanup();

    server();
    d = await openDrawer();
    pick(d, "Where the agent runs", /^Docker/);
    pick(d, "The machine's hardware", /AMD/);
    await toCommand(d);
    const docker = (await within(d).findByLabelText("Docker command")).textContent ?? "";
    expect(docker).toContain("--device /dev/kfd --device /dev/dri");
    expect(docker).not.toContain("--gpus");
    expect(docker).toContain("-e FORGEYARD_JOIN_TOKEN=fyj_secret1");
    expect(within(d).queryByLabelText("Install command")).toBeNull();
    cleanup();

    server();
    // Windows runs in Docker under WSL2 with NVIDIA only: the other hardware cannot be picked.
    d = await openDrawer();
    pick(d, "The machine's hardware", /CPU only/);
    pick(d, "Where the agent runs", /^Windows/);
    const hw = within(within(d).getByRole("radiogroup", { name: "The machine's hardware" })).getAllByRole("radio");
    expect(hw.map((r) => [r.textContent?.startsWith("NVIDIA"), (r as HTMLButtonElement).disabled, r.getAttribute("aria-checked")]))
      .toEqual([[true, false, "true"], [false, true, "false"], [false, true, "false"]]);
    await toCommand(d);
    const wsl = (await within(d).findByLabelText("Docker command")).textContent ?? "";
    expect(wsl).toContain("--gpus all");
    expect(wsl).not.toContain("/dev/nvidia");
    expect(within(d).getAllByText(/not in PowerShell/).length).toBeGreaterThan(0);
    cleanup();

    server();
    d = await openDrawer();
    pick(d, "Where the agent runs", /^From source/);
    await toCommand(d);
    expect((await within(d).findByLabelText("Config file")).textContent).toBe(token(1).config_file);
    expect(within(d).getByLabelText("Join command").textContent).toBe(token(1).manual_commands[0]);
  });

  it("FY-WEB-1542 over plain HTTP the Linux service cannot be picked, and Docker is chosen first", async () => {
    server({ https: false });
    const d = await openDrawer();
    const service = within(d).getByRole("radio", { name: /^Linux service/ }) as HTMLButtonElement;
    expect(service.disabled).toBe(true);
    expect(service.textContent).toContain("served over HTTPS only");
    expect(within(d).getByRole("radio", { name: /^Docker/ }).getAttribute("aria-checked")).toBe("true");
  });

  it("FY-WEB-1543 step 2 gives the check command for the choice, copied exactly as shown", async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    server();
    const d = await openDrawer();
    pick(d, "Where the agent runs", /^Docker/);
    fireEvent.click(within(d).getByRole("button", { name: "Next" }));
    const check = within(d).getByLabelText("Check command").textContent;
    expect(check).toBe(`sudo docker run --rm --gpus all ubuntu nvidia-smi && \\\n  curl -fsS --max-time 5 -k ${SERVER}/api/health`);
    await act(async () => fireEvent.click(within(d).getByRole("button", { name: "Copy" })));
    expect(writeText).toHaveBeenCalledWith(check);
  });

  it("FY-WEB-1544 the wait turns into the new machine when its token is used, and Add another machine starts again with the same choice", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let joined = false;
    const fetch = server({ statusOf: (id) => (joined && id === "t1" ? { state: "used", machine: { id: 1, name: "a100-box" } } : { state: "unused", machine: null }) });
    const d = await openDrawer();
    pick(d, "Where the agent runs", /^Docker/);
    await toCommand(d);
    await within(d).findByLabelText("Docker command");
    fireEvent.click(within(d).getByRole("button", { name: "I ran it" }));
    expect(within(d).getByText("Waiting for the machine…")).toBeTruthy();
    await act(async () => { vi.advanceTimersByTime(5_000); });
    expect(within(d).queryByText("a100-box connected.")).toBeNull();
    joined = true;
    await act(async () => { vi.advanceTimersByTime(5_000); });
    expect(await within(d).findByText("a100-box connected.")).toBeTruthy();
    const card = within(d).getByRole("article", { name: "Machine a100-box" });
    expect(card.textContent).toContain("8 × A100 80GB PCIe");
    expect(within(card).getByRole("link", { name: "a100-box" }).getAttribute("href")).toBe("/machines/1");
    expect(within(d).queryByText("Waiting for the machine…")).toBeNull();

    await act(async () => fireEvent.click(within(d).getByRole("button", { name: "Add another machine" })));
    expect(posts(fetch)).toBe(2);
    // A new command, still for Docker: the choice was kept.
    expect((await within(d).findByLabelText("Docker command")).textContent).toContain("FORGEYARD_JOIN_TOKEN=fyj_secret2");
    expect(within(d).queryByText("a100-box connected.")).toBeNull();
  });

  it("FY-WEB-1545 after a few minutes without the machine, the likely causes for that platform", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    server();
    const d = await openDrawer();
    pick(d, "Where the agent runs", /^Docker/);
    await toCommand(d);
    await within(d).findByLabelText("Docker command");
    fireEvent.click(within(d).getByRole("button", { name: "I ran it" }));
    await act(async () => { vi.advanceTimersByTime(HELP_AFTER_MS - 10_000); });
    expect(within(d).queryByText("Not here yet? The likely causes")).toBeNull();
    await act(async () => { vi.advanceTimersByTime(11_000); });
    const help = within(d).getByRole("region", { name: "Not here yet? The likely causes" });
    expect(help.textContent).toContain("sudo docker logs forgeyard-agent");
    expect(help.textContent).toContain("NVIDIA Container Toolkit");
    expect(help.textContent).toContain(SERVER);
    expect(help.textContent).not.toContain("journalctl");   // that is the Linux service's
    expect(within(help).getByRole("link", { name: "An agent shows offline" })).toBeTruthy();
  });

  it("FY-WEB-1546 a token past its time, or cancelled, offers a new command in place and keeps the choice", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let cancelled = false;
    const fetch = server({ statusOf: (id) => ({ state: cancelled && id === "t1" ? "cancelled" : "unused", machine: null }) });
    let d = await openDrawer();
    pick(d, "Where the agent runs", /^From source/);
    await toCommand(d);
    await within(d).findByLabelText("Config file");
    await act(async () => { vi.advanceTimersByTime(15 * 60_000 + 1000); });
    expect(within(d).getByText(/can no longer be used/)).toBeTruthy();
    expect(within(d).queryByLabelText("Config file")).toBeNull();   // the old token is not offered any more
    await act(async () => fireEvent.click(within(d).getByRole("button", { name: "Make a new command" })));
    expect(posts(fetch)).toBe(2);
    expect((await within(d).findByLabelText("Join command")).textContent).toContain("fyj_secret2");
    cleanup();
    vi.useRealTimers();

    // Someone cancelled it on the page: the server says so.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const again = server({ statusOf: (id) => ({ state: cancelled && id === "t1" ? "cancelled" : "unused", machine: null }) });
    d = await openDrawer();
    await toCommand(d);
    await within(d).findByLabelText("Install command");
    cancelled = true;
    await act(async () => { vi.advanceTimersByTime(5_000); });
    await waitFor(() => expect(within(d).getByText(/can no longer be used/)).toBeTruthy());
    expect(posts(again)).toBe(1);
  });

  it("FY-WEB-1547 the drawer is the only way to add a machine: Escape closes it; the preview's ?add=classic opens it too", async () => {
    server();
    const d = await openDrawer();
    expect(d.getAttribute("aria-modal")).toBe("true");
    expect(screen.queryByRole("button", { name: "Create join command" })).toBeNull();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    cleanup();

    server();
    mount("/machines?add=classic");
    await screen.findByRole("article", { name: "Machine a100-box" });
    fireEvent.click(screen.getByRole("button", { name: "Add a machine" }));
    expect(screen.getByRole("dialog", { name: "Add a machine" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Create join command" })).toBeNull();
  });

  it("FY-WEB-1548 zh-TW: the steps, choices and wait read in Chinese", async () => {
    localStorage.setItem("forgeyard.lang", "zh-TW");
    server();
    mount();
    await screen.findByRole("article", { name: "機器 a100-box" });
    fireEvent.click(screen.getByRole("button", { name: "加入機器" }));
    const d = screen.getByRole("dialog", { name: "加入機器" });
    expect(within(d).getByRole("heading", { name: "在哪裡執行、用什麼硬體" })).toBeTruthy();
    expect(within(d).getByRole("radio", { name: /^Linux 服務/ })).toBeTruthy();
    expect(within(d).getByRole("radio", { name: /^Windows 機器（WSL2）/ })).toBeTruthy();
    fireEvent.click(within(d).getByRole("button", { name: "下一步" }));
    await act(async () => fireEvent.click(within(d).getByRole("button", { name: "取得加入指令" })));
    expect(await within(d).findByText("剩下 15:00")).toBeTruthy();
    fireEvent.click(within(d).getByRole("button", { name: "我執行了" }));
    expect(within(d).getByText("正在等待機器連上…")).toBeTruthy();
  });
});

describe("add a machine: the choices' rules", () => {
  it("FY-WEB-1549 check commands use only what the guide uses for each platform, and end with a reachability check", () => {
    expect(checkCommand("service", "amd", "https://h:7860/")).toBe("uname -sm && \\\n  amd-smi list && \\\n  curl -fsS --max-time 5 -k https://h:7860/api/health");
    expect(checkCommand("service", "cpu", "http://h")).toBe("uname -sm && \\\n  curl -fsS --max-time 5 http://h/api/health");
    expect(checkCommand("docker", "cpu", "https://h")).toBe("sudo docker info --format '{{.ServerVersion}}' && \\\n  curl -fsS --max-time 5 -k https://h/api/health");
    expect(checkCommand("docker", "amd", "https://h")).toContain("amd-smi list && \\\n  sudo docker info");
    expect(checkCommand("wsl", "nvidia", "https://h")).toContain("sudo docker run --rm --gpus all ubuntu nvidia-smi");
    expect(checkCommand("source", "nvidia", "https://h")).toBe("nvidia-smi && \\\n  uv --version && \\\n  curl -fsS --max-time 5 -k https://h/api/health");
  });

  it("FY-WEB-1550 causes follow the platform; a loopback address comes first", () => {
    expect(causes("service", "nvidia", false)).toEqual(["reach", "serviceLog", "cert", "host"]);
    expect(causes("docker", "amd", true)).toEqual(["loopback", "reach", "dockerLog", "dockerAmd", "cert", "host"]);
    expect(causes("wsl", "nvidia", false)).toEqual(["reach", "wslShell", "dockerLog", "dockerNvidia", "cert", "host"]);
    expect(causes("source", "cpu", false)).toEqual(["reach", "sourceLog", "cert", "host"]);
    expect(hardwareFor("wsl")).toEqual(["nvidia"]);
    expect(hardwareFor("docker")).toEqual(["nvidia", "amd", "cpu"]);
  });

  it("FY-WEB-1551 time left is counted from when the token arrived, so a browser clock hours off does not matter", () => {
    const arrived = Date.UTC(2030, 0, 1, 3, 0, 0);   // the browser's clock, far from the server's
    expect(secondsLeft("2026-11-09T10:00:00Z", "2026-11-09T10:15:00Z", arrived, arrived)).toBe(900);
    expect(secondsLeft("2026-11-09T10:00:00Z", "2026-11-09T10:15:00Z", arrived, arrived + 61_500)).toBe(838);
    expect(secondsLeft("2026-11-09T10:00:00Z", "2026-11-09T10:15:00Z", arrived, arrived + 16 * 60_000)).toBe(0);
    expect(clock(838)).toBe("13:58");
    expect(clock(5)).toBe("0:05");
  });
});
