// Add a machine, step by step (#685): where the agent runs and on what hardware, the check command for that
// choice, and the likely causes when the machine has not connected after a while.
import type { DockerKind } from "./dockerAgent";

export type Where = "service" | "docker" | "wsl" | "source";
export type Hardware = "nvidia" | "amd" | "cpu";

export const WHERES: Where[] = ["service", "docker", "wsl", "source"];
export const HARDWARE: Hardware[] = ["nvidia", "amd", "cpu"];

// Without a word from the machine for this long, the live step lists the likely causes.
export const HELP_AFTER_MS = 3 * 60 * 1000;

// Windows runs the agent in Docker inside WSL2, with an NVIDIA GPU only (how-to: Add a Windows machine).
export function hardwareFor(where: Where): Hardware[] {
  return where === "wsl" ? ["nvidia"] : HARDWARE;
}

// The Docker command's GPU kind for a choice; null when the agent does not run in Docker.
export function dockerKind(where: Where, hardware: Hardware): DockerKind | null {
  if (where === "wsl") return "wsl";
  return where === "docker" ? hardware : null;
}

// The one-line install is served over HTTPS only (forgeyard/install/commands.py).
export function serviceAvailable(serverUrl: string | null | undefined): boolean {
  return !serverUrl || serverUrl.startsWith("https://");
}

// A command to run on the machine before installing: does it have what the choice needs, and does it reach this
// server? Every part is a command the guide already uses for that platform.
export function checkCommand(where: Where, hardware: Hardware, serverUrl: string): string {
  const parts: string[] = [];
  if (where === "service") parts.push("uname -sm");   // the installer wants Linux on x86_64 or aarch64
  if (where === "docker" || where === "wsl") {
    if (hardware === "nvidia") parts.push("sudo docker run --rm --gpus all ubuntu nvidia-smi");
    else {
      if (hardware === "amd") parts.push("amd-smi list");
      parts.push("sudo docker info --format '{{.ServerVersion}}'");
    }
  } else {
    if (hardware === "nvidia") parts.push("nvidia-smi");
    if (hardware === "amd") parts.push("amd-smi list");
    if (where === "source") parts.push("uv --version");
  }
  const base = serverUrl.replace(/\/+$/, "");
  // Reachability only: -k because this machine does not trust the server's CA yet; the join command checks it.
  parts.push(`curl -fsS --max-time 5 ${base.startsWith("https://") ? "-k " : ""}${base}/api/health`);
  return parts.join(" && \\\n  ");
}

// The likely causes, as i18n keys under addmachine.cause., for a machine that has not connected.
export type Cause = "loopback" | "reach" | "serviceLog" | "dockerLog" | "dockerNvidia" | "dockerAmd" | "dockerCpu" | "wslShell"
  | "sourceLog" | "cert" | "host";

export function causes(where: Where, hardware: Hardware, loopback: boolean): Cause[] {
  const out: Cause[] = [];
  if (loopback) out.push("loopback");
  out.push("reach");
  if (where === "service") out.push("serviceLog");
  if (where === "docker") out.push("dockerLog", hardware === "nvidia" ? "dockerNvidia" : hardware === "amd" ? "dockerAmd" : "dockerCpu");
  if (where === "wsl") out.push("wslShell", "dockerLog", "dockerNvidia");
  if (where === "source") out.push("sourceLog");
  out.push("cert", "host");
  return out;
}

// What the hardware needs, as an i18n key under addmachine.needs.: in Docker a GPU needs its container support too.
export function hardwareNeed(where: Where, hardware: Hardware): "nvidia" | "amd" | "cpu" | "nvidiaDocker" | "amdDocker" {
  if (hardware === "cpu" || (where !== "docker" && where !== "wsl")) return hardware;
  return hardware === "nvidia" ? "nvidiaDocker" : "amdDocker";
}

// Seconds left on a token, counted on this browser's clock from when the token arrived (so a skewed clock does not
// matter): the server gives its lifetime as created_at..expires_at.
export function secondsLeft(createdAt: string, expiresAt: string, receivedAt: number, now: number): number {
  const life = new Date(expiresAt).getTime() - new Date(createdAt).getTime();
  return Math.max(0, Math.floor((receivedAt + life - now) / 1000));
}

export function clock(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}
