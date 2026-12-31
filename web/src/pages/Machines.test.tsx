// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import fixture from "../test/machines.json";
import type { Deployment, Replica, Workload } from "../lib/types";
import { POLL_MS } from "./Machines";
import { NVIDIA_DEVICES } from "../lib/dockerAgent";
import { openMore } from "../test/detail";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-11-09T00:00:00Z", last_login_at: null };
type Reply = { status: number; body: unknown };

function server(route: (url: string, init?: RequestInit) => Reply | undefined, user = OWNER) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state"
      ? { status: 200, body: { needs_setup: false, registration: "off", user } }
      : route(url, init) ?? { status: 404, body: {} };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

// #685: Add a machine is a drawer in steps. These reach its join command for one choice (step 1's defaults otherwise),
// and change the choice later; the token made the first time is kept while it works.
const pickIn = (d: HTMLElement, group: string, name: RegExp) =>
  fireEvent.click(within(within(d).getByRole("radiogroup", { name: group })).getByRole("radio", { name }));

async function toJoinCommand(d: HTMLElement, choice: { where?: RegExp; hardware?: RegExp }) {
  if (choice.where) pickIn(d, "Where the agent runs", choice.where);
  if (choice.hardware) pickIn(d, "The machine's hardware", choice.hardware);
  fireEvent.click(within(d).getByRole("button", { name: "Next" }));
  await act(async () => fireEvent.click(within(d).getByRole("button", { name: "Get the join command" })));
}

async function joinCommand(choice: { where?: RegExp; hardware?: RegExp } = {}, from?: HTMLElement) {
  fireEvent.click(from ?? screen.getAllByRole("button", { name: "Add a machine" })[0]);
  const d = screen.getByRole("dialog", { name: "Add a machine" });
  await toJoinCommand(d, choice);
  return d;
}

async function changeChoice(d: HTMLElement, choice: { where?: RegExp; hardware?: RegExp }) {
  fireEvent.click(within(d).getByRole("button", { name: "Change: Where it runs, and on what" }));
  await toJoinCommand(d, choice);
}

function mount(path = "/machines") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

const machines = (over: Partial<typeof fixture> = {}) => ({ status: 200, body: { ...fixture, ...over } });

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("machines page", () => {
  it("FY-WEB-398 the summary above the tiles counts machines, singular and plural", async () => {
    const [box] = fixture.machines;
    const cpuOnly = (id: number, name: string) => ({ ...box, id, name, accelerators: box.accelerators.filter((a) => a.vendor === "cpu") });
    server((url) => (url === "/api/machines" ? machines({ machines: [...fixture.machines, cpuOnly(7, "cpu-a"), cpuOnly(8, "cpu-b")] as typeof fixture.machines })
      : url === "/api/machines/join-tokens" ? { status: 200, body: { tokens: [] } } : undefined));
    mount();
    await screen.findByRole("article", { name: "Machine cpu-b" });
    const items = within(screen.getByRole("list", { name: "Kinds of machine" })).getAllByRole("listitem").map((li) => li.textContent?.trim());
    expect(items).toEqual(["1 NVIDIA machine", "1 AMD machine", "2 CPU-only machines", "1 offline"]);
  });

  it("FY-WEB-033 a tile per machine: its kind, cards as slots, free memory; its page has the cards' details", async () => {
    server((url) => (url === "/api/machines" ? machines() : url === "/api/machines/join-tokens" ? { status: 200, body: { tokens: [] } } : undefined));
    const view = mount();
    const box = await screen.findByRole("article", { name: "Machine a100-box" });
    expect(within(box).getByText("NVIDIA GPU · 8 × A100 80GB PCIe")).toBeTruthy();
    expect(within(box).getByRole("img", { name: "NVIDIA GPU" })).toBeTruthy();
    // eight cards and the RAM, each a slot; card 0 has 3.7 GiB free of 80 GiB
    const slots = within(box).getAllByRole("listitem");
    expect(slots.map((x) => x.textContent)).toEqual(["#0", "#1", "#2", "#3", "#4", "#5", "#6", "#7", "RAM"]);
    expect(slots[0].getAttribute("title")).toBe("#0: 3.7 GiB free of 80 GiB");
    expect(within(box).getByText("heartbeat 4 s ago")).toBeTruthy();
    expect(within(box).getByText("agent 0.1.0")).toBeTruthy();
    expect(within(box).getByRole("link", { name: "a100-box" }).getAttribute("href")).toBe("/machines/1");
    view.unmount();

    mount("/machines/1?tab=memory");
    expect(await screen.findByRole("heading", { level: 1, name: "a100-box" })).toBeTruthy();
    expect(screen.getByText("simulated inventory")).toBeTruthy();
    expect(screen.getByText("rack=r2")).toBeTruthy();
    expect(screen.getByText("driver 580.178.04")).toBeTruthy();
    const first = screen.getByRole("group", { name: "GPU #0" });
    expect(first.textContent).toContain("A100 80GB PCIe · 8.0 sm_80");
    expect(first.textContent).toContain("3.7 GiB free");
    expect(first.textContent).toContain("of 80 GiB");
    expect(screen.getAllByRole("group", { name: /^GPU #/ })).toHaveLength(8);
    expect(screen.getByRole("group", { name: "RAM" })).toBeTruthy();
  });

  it("FY-WEB-034 an APU is its own kind and shows gfx1151 and unified memory; an offline machine says since when", async () => {
    server((url) => (url === "/api/machines" ? machines() : url === "/api/machines/join-tokens" ? { status: 200, body: { tokens: [] } } : undefined));
    const view = mount();
    const strix = await screen.findByRole("article", { name: "Machine strix" });
    expect(within(strix).getByText("AMD APU · Radeon 8060S")).toBeTruthy();
    expect(within(strix).getByText("offline")).toBeTruthy();
    expect(within(strix).getByText("offline · last heartbeat 41 s ago")).toBeTruthy();
    expect(within(strix).getByText(/free of .* \(shared\)/)).toBeTruthy();
    // the summary above the tiles counts the kinds and the offline ones
    const summary = screen.getByRole("list", { name: "Kinds of machine" });
    expect(summary.textContent).toContain("1 NVIDIA machine");
    expect(summary.textContent).toContain("1 AMD machine");
    expect(summary.textContent).toContain("1 offline");
    view.unmount();

    mount("/machines/2?tab=memory");
    const card = await screen.findByRole("group", { name: "GPU #0" });
    expect(card.textContent).toContain("gfx1151");
    expect(within(card).getByText("unified memory")).toBeTruthy();
    // An AMD card's driver is the ROCm version, and says so.
    expect(screen.getByText("ROCm 7.0.2")).toBeTruthy();
  });

  it("FY-WEB-035 Add machine shows the join command once", async () => {
    const created = { id: "t1", created_at: "2026-11-09T10:00:00Z", expires_at: "2026-11-09T10:15:00Z", created_by: "owner",
      token: "fyj_secret", server_url: "http://127.0.0.1:7860", valid_minutes: 15,
      command: "uv run --no-sync python -m forgeyard agent --server http://127.0.0.1:7860 --join-token fyj_secret" };
    const fetch = server((url, init) => {
      if (url === "/api/machines") return machines({ machines: [] });
      if (url === "/api/machines/join-tokens" && init?.method === "POST") return { status: 201, body: created };
      if (url === "/api/machines/join-tokens") return { status: 200, body: { tokens: [] } };
      return undefined;
    });
    mount();
    expect(await screen.findByText("No machines yet")).toBeTruthy();
    const [, inEmpty] = screen.getAllByRole("button", { name: "Add a machine" });
    // The empty page's own button opens the same drawer, and the empty page's button goes while it is open.
    const d = await joinCommand({ where: /^From source/ }, inEmpty);
    expect(screen.getAllByRole("button", { name: "Add a machine" })).toHaveLength(1);
    // From source: the manual way, with the flags command too.
    expect((await within(d).findByLabelText("Join command with flags")).textContent).toBe(created.command);
    // Plain HTTP: the token carries no install script (HTTPS only), and the page says so.
    await changeChoice(d, { where: /^Linux service/ });
    expect(within(d).getByText(/served only over HTTPS/)).toBeTruthy();
    expect(within(d).getByText(/only works on this computer/)).toBeTruthy();
    fireEvent.click(within(d).getByRole("button", { name: "I ran it" }));
    expect(within(d).getByText("Waiting for the machine…")).toBeTruthy();
    const post = fetch.mock.calls.filter(([u, i]) => u === "/api/machines/join-tokens" && i?.method === "POST");
    expect(post).toHaveLength(1);
    expect((post[0][1]?.headers as Record<string, string>)["X-Forgeyard"]).toBe("1");
    fireEvent.click(within(d).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText(/fyj_secret/)).toBeNull();
  });

  it("FY-WEB-1260 behind a proxy's certificate the dialog says why the commands carry no fingerprint", async () => {
    // 1.7.0 (#441): the server found another certificate at the address; a publicly trusted one is information,
    // one no trust store accepts is a warning that says what to do. Older servers send no proxy_certificate.
    const base = { id: "t1", created_at: "2026-11-09T10:00:00Z", expires_at: "2026-11-09T10:15:00Z", created_by: "owner",
      token: "fyj_secret", server_url: "https://forge.example.com", valid_minutes: 15, ca_fingerprint: null,
      install_command: "curl -fsS https://forge.example.com/install.sh | sudo sh -s -- --join fyj_secret",
      command: "uv run --no-sync python -m forgeyard agent --server https://forge.example.com --join-token fyj_secret" };
    const open = async (created: object) => {
      server((url, init) => {
        if (url === "/api/machines") return machines({ machines: [] });
        if (url === "/api/machines/join-tokens" && init?.method === "POST") return { status: 201, body: created };
        if (url === "/api/machines/join-tokens") return { status: 200, body: { tokens: [] } };
        return undefined;
      });
      const view = mount();
      await screen.findByText("No machines yet");
      await joinCommand({ where: /^Linux service/ });
      await screen.findByLabelText("Install command");
      return view;
    };
    let view = await open({ ...base, proxy_certificate: { url: "https://forge.example.com", issuer: "Example Edge", publicly_trusted: true } });
    let note = screen.getByText(/is served by a certificate issued by/).closest(".notice")!;
    expect(note.className).toContain("notice-info");
    expect(note.textContent).toContain("https://forge.example.com");
    expect(note.textContent).toContain("Example Edge");
    expect(within(note as HTMLElement).getByRole("link", { name: /Behind a proxy/ })).toBeTruthy();
    // No fingerprint in the command: the install step does not claim to check one.
    expect(screen.getByText(/checked against this machine's own trust store/)).toBeTruthy();
    expect(screen.queryByText(/checks it against the fingerprint/)).toBeNull();
    view.unmount();

    view = await open({ ...base, proxy_certificate: { url: "https://forge.example.com", issuer: null, publicly_trusted: false } });
    note = screen.getByText(/is served by a certificate issued by/).closest(".notice")!;
    expect(note.className).toContain("notice-warn");
    expect(note.textContent).toContain("another CA");
    expect(note.textContent).toContain("--ca-file");
    view.unmount();

    await open(base);   // an older server, or the address is the server's own: no note
    expect(screen.queryByText(/is served by a certificate issued by/)).toBeNull();
  });

  it("FY-WEB-036 operators and users see machines but cannot manage them", async () => {
    const fetch = server((url) => (url === "/api/machines" ? machines({ can_manage: false }) : undefined), { ...OWNER, role: "operator", is_owner: false });
    mount();
    await screen.findByRole("article", { name: "Machine a100-box" });
    expect(screen.queryByRole("button", { name: "Add a machine" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(fetch.mock.calls.some(([u]) => u === "/api/machines/join-tokens")).toBe(false);
  });

  it("FY-WEB-037 the page follows status changes without a reload", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let online = true;
    server((url) => {
      if (url === "/api/machines/join-tokens") return { status: 200, body: { tokens: [] } };
      if (url !== "/api/machines") return undefined;
      const [a, b] = fixture.machines;
      return machines({ machines: [{ ...a, status: online ? "online" : "offline" }, b] });
    });
    mount();
    const box = await screen.findByRole("article", { name: "Machine a100-box" });
    expect(within(box).queryByText("offline")).toBeNull();
    expect(within(box).getByText("heartbeat 4 s ago")).toBeTruthy();
    online = false;
    await act(async () => {
      vi.advanceTimersByTime(POLL_MS + 10);
    });
    await waitFor(() => expect(within(screen.getByRole("article", { name: "Machine a100-box" })).getByText("offline")).toBeTruthy());
  });

  it("FY-WEB-038 revoke is on the machine's page; it asks first, then calls the API", async () => {
    const fetch = server((url, init) => {
      if (url === "/api/machines/1/revoke" && init?.method === "POST") return { status: 200, body: {} };
      if (url === "/api/machines/join-tokens") return { status: 200, body: { tokens: [] } };
      return url === "/api/machines" ? machines() : undefined;
    });
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    const view = mount();
    await screen.findByRole("article", { name: "Machine a100-box" });
    expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull(); // not on the list any more
    view.unmount();
    mount("/machines/1");
    await screen.findByRole("heading", { level: 1, name: "a100-box" });
    fireEvent.click(within(await openMore()).getByRole("menuitem", { name: "Revoke" }));
    expect(confirm).toHaveBeenCalledOnce();
    expect(fetch.mock.calls.some(([u]) => u === "/api/machines/1/revoke")).toBe(false);
    confirm.mockReturnValue(true);
    const menu = await openMore();
    await act(async () => fireEvent.click(within(menu).getByRole("menuitem", { name: "Revoke" })));
    expect(fetch.mock.calls.some(([u, i]) => u === "/api/machines/1/revoke" && i?.method === "POST")).toBe(true);
    expect(await screen.findByText("Revoked a100-box; its agent was disconnected.")).toBeTruthy();
  });

  it("FY-WEB-119 over https the join command pins the CA, and offline agents get the trust command", async () => {
    const fp = "sha256:" + "cd".repeat(32);
    const trustCmd = `uv run --no-sync python -m forgeyard agent trust --server https://forge.lan:7860 --ca-fingerprint ${fp}`;
    const created = { id: "t2", created_at: "2026-11-09T10:00:00Z", expires_at: "2026-11-09T10:15:00Z", created_by: "owner",
      token: "fyj_secret", server_url: "https://forge.lan:7860", valid_minutes: 15, ca_fingerprint: fp, trust_command: trustCmd,
      command: `uv run --no-sync python -m forgeyard agent --server https://forge.lan:7860 --join-token fyj_secret --ca-fingerprint ${fp}`,
      install_command: `curl -fsSk https://forge.lan:7860/api/tls/ca.pem -o forgeyard-ca.pem && \\\n  sudo sh -s -- --join fyj_secret --ca-fingerprint ${fp}`,
      docker_build_command: "docker build -f Dockerfile.agent -t forgeyard-agent:1.1.0 .",
      docker_commands: { nvidia: "docker run … --gpus all … forgeyard-agent:1.1.0", amd: "docker run … --device /dev/kfd … forgeyard-agent:1.1.0", cpu: "docker run … forgeyard-agent:1.1.0" },
      config_file: `server = "https://forge.lan:7860"\nca_fingerprint = "${fp}"\n`,
      manual_commands: ["uv run --no-sync python -m forgeyard agent join --join-token fyj_secret", "uv run --no-sync python -m forgeyard agent"],
      version: "1.1.0" };
    server((url, init) => {
      if (url === "/api/machines") return machines();
      if (url === "/api/tls") return { status: 200, body: { mode: "forgeyard-ca", https: true, admin: { trust_command: trustCmd, server_certificate: null } } };
      if (url === "/api/machines/join-tokens" && init?.method === "POST") return { status: 201, body: created };
      if (url === "/api/machines/join-tokens") return { status: 200, body: { tokens: [] } };
      return undefined;
    });
    mount();
    await screen.findByRole("article", { name: "Machine a100-box" });
    // The fixture has an offline machine: the one-time trust command is offered.
    expect((await screen.findByText("Machines offline since this server switched to HTTPS?")).tagName).toBe("SUMMARY");
    expect(screen.getByLabelText("Trust command").textContent).toBe(trustCmd);
    // Over HTTPS the Linux service is chosen first; every way pins the fingerprint.
    const d = await joinCommand();
    expect((await within(d).findByLabelText("Install command")).textContent).toBe(created.install_command);
    expect(within(d).getByText(/checks it against the fingerprint/)).toBeTruthy();
    expect(within(d).queryByText(/only works on this computer/)).toBeNull();
    // Docker: built in the page from the token, the server's address and version (FY-WEB-123..135).
    await changeChoice(d, { where: /^Docker/, hardware: /^NVIDIA/ });
    expect(screen.getByLabelText("Build command").textContent).toBe("sudo docker build -f Dockerfile.agent -t forgeyard-agent:1.1.0 .");
    const docker = () => screen.getByLabelText("Docker command").textContent ?? "";
    expect(docker()).toMatch(/^sudo docker run -d --name forgeyard-agent .*\n {2}--gpus all \\\n/);
    // FY-WEB-544 (1.4.5, #202): the NVIDIA devices are passed with --device too, listed by the shell, and the page says why.
    expect(docker()).toContain(`--gpus all \\\n  ${NVIDIA_DEVICES} \\\n`);
    expect(screen.getByText(/passes each NVIDIA device of the host \(\/dev\/nvidia\*\) with --device as well, so the agent keeps its GPUs when the host runs systemctl daemon-reload/)).toBeTruthy();
    for (const part of ["-e FORGEYARD_SERVER=https://forge.lan:7860", `-e FORGEYARD_CA_FINGERPRINT=${fp}`, "-e FORGEYARD_JOIN_TOKEN=fyj_secret",
      "-v /srv/forgeyard-models:/srv/forgeyard-models", "-e FORGEYARD_MODEL_CACHE=/srv/forgeyard-models"]) expect(docker()).toContain(part);
    expect(docker().endsWith("\n  forgeyard-agent:1.1.0")).toBe(true);
    expect(screen.queryByText(/^Advanced \/ offline/)).toBeNull(); // nothing published: the build is a step
    await changeChoice(d, { hardware: /^AMD/ });
    expect(docker()).toContain("--device /dev/kfd --device /dev/dri");
    expect(docker()).not.toContain("--gpus");
    expect(screen.getByText(/given by their number on the host: the image has no render group/)).toBeTruthy();
    await changeChoice(d, { hardware: /^CPU only/ });
    expect(docker()).not.toMatch(/--gpus|--device/);
    await changeChoice(d, { where: /^From source/ });
    expect(screen.getByLabelText("Config file").textContent).toBe(created.config_file);
    expect(screen.getByLabelText("Join command").textContent).toBe(created.manual_commands[0]);
    expect(screen.getByLabelText("Start command").textContent).toBe(created.manual_commands[1]);
    expect(screen.getByLabelText("Join command with flags").textContent).toBe(created.command);
    // "How do I…?" links go to the guide.
    expect(screen.getByRole("link", { name: "How do I add a machine?" }).getAttribute("href")).toMatch(/^\/guide\/(en|zh-TW)\/quick-start#3-add-a-machine$/);
  });
  it("FY-WEB-135 the Docker command has a form: the command follows it live, bad values give errors, values are remembered", async () => {
    const fp = "sha256:" + "ab".repeat(32);
    const created = { id: "t3", created_at: "2026-11-09T10:00:00Z", expires_at: "2026-11-09T10:15:00Z", created_by: "owner",
      token: "fyj_secret", server_url: "https://forge.lan:7860", valid_minutes: 15, ca_fingerprint: fp, trust_command: null,
      command: "uv run --no-sync python -m forgeyard agent --join-token fyj_secret", install_command: "curl … | sudo sh",
      docker_build_command: "unused", docker_commands: { nvidia: "unused", amd: "unused", cpu: "unused" }, config_file: "",
      manual_commands: [], version: "1.1.1" };
    const cert = { names: ["localhost", "forge.lan"], ips: ["127.0.0.1", "::1"], expires_at: "2027-11-09T00:00:00Z", issuer: "Forgeyard CA" };
    server((url, init) => {
      if (url === "/api/machines") return machines();
      if (url === "/api/tls") return { status: 200, body: { mode: "forgeyard-ca", https: true, admin: { trust_command: null, server_certificate: cert } } };
      if (url === "/api/machines/join-tokens" && init?.method === "POST") return { status: 201, body: created };
      if (url === "/api/machines/join-tokens") return { status: 200, body: { tokens: [] } };
      return undefined;
    });
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    const view = mount();
    await screen.findByRole("article", { name: "Machine a100-box" });
    const d = await joinCommand({ where: /^Docker/, hardware: /^AMD/ });
    await within(d).findByLabelText("Docker command");
    const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
    const docker = () => screen.getByLabelText("Docker command").textContent ?? "";
    expect((screen.getByLabelText("Server address, as that machine reaches it") as HTMLInputElement).value).toBe("https://forge.lan:7860");

    type("Model directory on that machine", "/data/models");
    type("Machine name", "amd-01");
    type("Server address, as that machine reaches it", "https://127.0.0.1:7860");
    type("Port range", "33000-33002");
    expect(docker().split(" \\\n  ").slice(-8)).toEqual([
      "-v /data/models:/data/models", "-e FORGEYARD_SERVER=https://127.0.0.1:7860", `-e FORGEYARD_CA_FINGERPRINT=${fp}`,
      "-e FORGEYARD_JOIN_TOKEN=fyj_secret", "-e FORGEYARD_MODEL_CACHE=/data/models", "-e FORGEYARD_PORT_RANGE=33000-33002",
      "-e FORGEYARD_NAME=amd-01", "forgeyard-agent:1.1.1"]);
    expect(screen.queryByText(/is not in this server's certificate/)).toBeNull(); // 127.0.0.1 is in it
    // The same values on the other kinds.
    await changeChoice(d, { hardware: /^CPU only/ });
    expect(docker()).toContain("-e FORGEYARD_NAME=amd-01");

    // Copy copies exactly what is shown.
    const block = screen.getByLabelText("Docker command").parentElement!;
    await act(async () => fireEvent.click(within(block).getByRole("button", { name: /Copy/ })));
    expect(writeText).toHaveBeenCalledWith(docker());

    // An address the certificate does not cover: a warning naming TLS_EXTRA_NAMES; the command stays.
    type("Server address, as that machine reaches it", "https://192.168.1.21:7860");
    // The certificate's names come from /api/tls, which may answer after the join command.
    expect((await screen.findByText(/is not in this server's certificate/)).textContent).toContain("192.168.1.21");
    expect(screen.getByText("TLS_EXTRA_NAMES")).toBeTruthy();
    expect(docker()).toContain("-e FORGEYARD_SERVER=https://192.168.1.21:7860");
    fireEvent.click(screen.getByRole("button", { name: "Use this server's address, https://forge.lan:7860" }));
    expect(docker()).toContain("-e FORGEYARD_SERVER=https://forge.lan:7860");
    expect(screen.queryByText(/is not in this server's certificate/)).toBeNull();

    // A bad value: its error, and no command to copy.
    type("Model directory on that machine", "/data/my models");
    expect(screen.getByText("No spaces: the command is pasted into a shell.")).toBeTruthy();
    expect(screen.queryByLabelText("Docker command")).toBeNull();
    expect(screen.getByText("Fix the fields marked above to get the command.")).toBeTruthy();
    type("Model directory on that machine", "/data/models");

    // Remembered in this browser: a new join command starts from the same values.
    view.unmount();
    mount();
    await screen.findByRole("article", { name: "Machine a100-box" });
    await within(await joinCommand({ where: /^Docker/ })).findByLabelText("Docker command");
    expect((screen.getByLabelText("Model directory on that machine") as HTMLInputElement).value).toBe("/data/models");
    expect((screen.getByLabelText("Machine name") as HTMLInputElement).value).toBe("amd-01");
    expect((screen.getByLabelText("Port range") as HTMLInputElement).value).toBe("33000-33002");
    expect(docker()).toContain("-e FORGEYARD_PORT_RANGE=33000-33002");
  });

  it("FY-WEB-267 with a published agent image: pulled by the command, building and carrying it are advanced", async () => {
    const image = "docker.io/forgeyard/forgeyard-agent:1.2.0";
    const created = { id: "t4", created_at: "2026-11-09T10:00:00Z", expires_at: "2026-11-09T10:15:00Z", created_by: "owner",
      token: "fyj_secret", server_url: "https://forge.lan:7860", valid_minutes: 15, ca_fingerprint: null, trust_command: null,
      command: "unused", install_command: "unused", agent_image: { reference: image, published: true, local_tag: image },
      docker_build_command: "unused", docker_commands: { nvidia: "unused", amd: "unused", cpu: "unused" }, config_file: "",
      manual_commands: [], version: "1.2.0" };
    server((url, init) => {
      if (url === "/api/machines") return machines();
      if (url === "/api/tls") return { status: 200, body: { mode: "forgeyard-ca", https: true, admin: { trust_command: null, server_certificate: null } } };
      if (url === "/api/machines/join-tokens" && init?.method === "POST") return { status: 201, body: created };
      if (url === "/api/machines/join-tokens") return { status: 200, body: { tokens: [] } };
      return undefined;
    });
    mount();
    await screen.findByRole("article", { name: "Machine a100-box" });
    const panel = await joinCommand({ where: /^Docker/ });
    await within(panel).findByLabelText("Docker command");
    const docker = screen.getByLabelText("Docker command").textContent ?? "";
    expect(docker.endsWith(`\n  ${image}`)).toBe(true);
    expect(panel.textContent).toContain(`Docker pulls ${image} (linux/amd64 and linux/arm64) the first time`);
    expect(panel.textContent).not.toContain("the image is not published yet");
    // The steps have no build; it is under Advanced / offline, with the save | load path.
    const steps = panel.querySelector("ol.steps")!;
    expect(within(steps as HTMLElement).queryByLabelText("Build command")).toBeNull();
    const offline = screen.getByText(/^Advanced \/ offline/).closest("details")!;
    expect(offline.open).toBe(false);
    expect(within(offline).getByLabelText("Save command").textContent).toBe(
      `sudo docker pull ${image} && \\\n  sudo docker save ${image} | gzip > forgeyard-agent.tar.gz`);
    expect(within(offline).getByLabelText("Load command").textContent).toBe("gunzip -c forgeyard-agent.tar.gz | sudo docker load");
    expect(within(offline).getByLabelText("Build command").textContent).toBe(`sudo docker build -f Dockerfile.agent -t ${image} .`);
    expect(offline.textContent).toContain("Docker finds the image locally and does not pull it.");
    // The engine images go the same way; the guide says how (FY-WEB-170 has the recipe's commands).
    expect(within(offline).getByRole("link", { name: "Offline machines" }).getAttribute("href")).toBe("/guide/en/how-to#offline-machines");
  });
});

describe("what runs on a machine (1.4)", () => {
  const GIB = 1024 ** 3;
  const KEY4 = fixture.machines[0].accelerators[4].key;
  const rep = (over: Partial<Replica> = {}): Replica => ({
    ordinal: 0, id: "r", generation: 1, machine: { id: 1, name: "a100-box", status: "online", connected: true },
    gpus: [{ index: 4, vendor: "nvidia", model: null, key: KEY4 }], state: "healthy", reason: null, exit_code: null, attempt: 0,
    restarts: 0, final: false, pid: null, container: null, ports: [], started_at: null, finished_at: null, updated_at: "", ...over,
  });
  const wl = (id: number, name: string, r: Replica, runtime: Workload["runtime"] = "container"): Workload => ({
    id, name, kind: "service", runtime, desired_state: "running", generation: 1, created_by: null, created_at: "", updated_at: "",
    status: "running", ready: 1, replicas: 1, replica_list: [r],
    spec: { name, kind: "service", runtime: { type: "container", image: "x", command: null, args: [] }, env: {},
      resources: { cpu: null, memory: null, gpus: { count: 1, indices: null, vendor: null } }, ports: [], health: null, restart: "always",
      max_duration: null, retries: 0, retry_backoff: 5, replicas: 1, machine_id: null },
  });
  const dep = (id: number, name: string, w: Workload, task: Deployment["model"]["task"]): Deployment => ({
    id, name, recipe: "vllm", served_name: name, params: {},
    model: { id, name: `${name}-model`, source: "", task, format: "safetensors", revision: null, file: null, size_bytes: 0 },
    estimate: { method: "", device: "gpu", gpus: 1, per_gpu: 9 * GIB, ram: 0, amount: 9 * GIB, kv_tokens: null, notes: [], parts: [] },
    has_token: false, created_by: null, created_at: "", route: null, endpoints: [], workload: w,
  } as unknown as Deployment);
  const tasks: Deployment["model"]["task"][] = ["chat", "embed", "rerank", "asr", "tts", "image"];
  const models = tasks.map((_, i) => wl(20 + i, `m${i}`, rep({ id: `m${i}`, vram: (i + 1) * GIB }), "model"));
  const deps = models.map((w, i) => dep(30 + i, `dep-${tasks[i]}`, w, tasks[i]));
  const notebook = wl(9, "notebook", rep({ gpus: [{ index: 2, vendor: "nvidia", model: null, key: fixture.machines[0].accelerators[2].key }] }));
  const route = (canRun: boolean) => (url: string): Reply | undefined =>
    url === "/api/machines" ? machines({ can_manage: canRun })
      : url === "/api/machines/join-tokens" ? { status: 200, body: { tokens: [] } }
        : url === "/api/workloads" ? { status: 200, body: { workloads: [notebook, ...models], server_time: "", can_manage: canRun } }
          : url === "/api/deployments" ? { status: 200, body: { deployments: deps, server_time: "", can_manage: canRun } } : undefined;

  it("FY-WEB-223 a tile names what runs there, five at most, and counts them", async () => {
    server(route(true));
    mount();
    const box = await screen.findByRole("article", { name: "Machine a100-box" });
    expect(await within(box).findByText("7 running")).toBeTruthy();
    // A workload no deployment lists is named (it holds a card) but not linked (apps: removed in 1.5.3).
    const chips = [...box.querySelectorAll(".holder-chip:not(.holder-more)")];
    expect(chips.map((a) => a.textContent)).toEqual(["notebook", "dep-chat", "dep-embed", "dep-rerank", "dep-asr"]);
    expect(chips[0].tagName).toBe("SPAN");
    expect(chips[0].getAttribute("title")).toMatch(/^Workload notebook: it runs here, but no deployment lists it/);
    expect(chips[1].getAttribute("href")).toBe("/serving/30");
    expect(within(box).getByText("+2 more")).toBeTruthy();
    // nothing runs on the offline APU
    expect(within(screen.getByRole("article", { name: "Machine strix" })).getByText("Nothing runs here yet.")).toBeTruthy();
  });

  it("FY-WEB-224 a machine's memory map splits each card by what holds it, named, with what it reserved", async () => {
    server(route(true));
    mount("/machines/1?tab=memory");
    const four = await screen.findByRole("group", { name: "GPU #4" });
    // Each holder is named by its workload first, then by its deployment once /api/deployments has answered.
    await waitFor(() => expect(within(four).getAllByRole("link").map((a) => a.textContent)).toEqual(
      ["dep-chat1 GiB", "dep-embed2 GiB", "dep-rerank3 GiB", "dep-asr4 GiB", "dep-tts5 GiB", "dep-image6 GiB"]));
    const bar = within(four).getAllByRole("img").find((x) => x.classList.contains("membar"))!;
    expect(bar.getAttribute("aria-label")).toMatch(/^21 GiB reserved by Forgeyard, .* free of 80 GiB$/);
    expect(bar.querySelector('[title="dep-image: 6 GiB"]')).toBeTruthy();
    // a card held by a workload that declared no memory names it without a size, not linked
    const two = screen.getByRole("group", { name: "GPU #2" });
    expect(within(two).queryAllByRole("link")).toHaveLength(0);
    expect(two.querySelector(".holder-chip")?.textContent).toBe("notebook");
    expect(within(four).getAllByRole("link")[0].getAttribute("href")).toBe("/serving/30");
    expect(within(screen.getByRole("group", { name: "GPU #0" })).queryAllByRole("link")).toHaveLength(0);
    fireEvent.click(screen.getByRole("tab", { name: "Running" }));
    const running = screen.getByRole("region", { name: /Running here/ });
    expect(within(running).getAllByRole("listitem")).toHaveLength(7);
    expect(within(running).queryByRole("link", { name: "notebook" })).toBeNull();
    expect(within(running).getByText("notebook").getAttribute("title")).toMatch(/^Workload notebook/);
    expect(within(running).getByRole("link", { name: "dep-chat" }).getAttribute("href")).toBe("/serving/30");
    expect(screen.getByRole("link", { name: "Deploy here" }).getAttribute("href")).toBe("/serving/deploy?machine=1");
    // 1.4 (#81): Apps is an advanced page; nothing but the Apps page itself offers New app.
    expect(screen.queryByRole("link", { name: /New app/ })).toBeNull();
  });

  it("FY-WEB-225 users see a machine's page without Revoke, Remove, Deploy here or New app here", async () => {
    server(route(false), { ...OWNER, role: "user", is_owner: false });
    mount("/machines/1?tab=memory");
    await screen.findByRole("heading", { level: 1, name: "a100-box" });
    await screen.findByRole("group", { name: "GPU #4" });
    for (const name of ["Revoke", "Remove", "Change GPU access"]) expect(screen.queryByRole("button", { name })).toBeNull();
    for (const name of ["Deploy here", "New app here"]) expect(screen.queryByRole("link", { name })).toBeNull();
  });
});
