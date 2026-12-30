// The Overview tab of a machine's and a deployment's page (preview 2026-12-30): which verdict the page gives and the
// status of each of its four cards, from data the page already has. Pure, so each state is tested on its own; the
// sentences are written by the pages.
import type { Tone, VerdictTone } from "../components/DetailPage";
import type { Deployment, MachineCache } from "./types";

// ---------------------------------------------------------------- a machine

export type MachineVerdict = "revoked" | "offline" | "behind" | "memory" | "noGpu" | "healthy";

export const VERDICT_TONE: Record<MachineVerdict, VerdictTone> = {
  revoked: "bad", offline: "bad", behind: "warn", memory: "warn", noGpu: "warn", healthy: "good",
};

export function machineVerdict(x: { status: string; behind: boolean; memoryErrors: number; gpus: number; usable: number }): MachineVerdict {
  if (x.status === "revoked") return "revoked";
  if (x.status === "offline") return "offline";
  if (x.behind) return "behind";
  if (x.memoryErrors > 0) return "memory";
  if (x.gpus > 0 && x.usable === 0) return "noGpu";
  return "healthy";
}

// GPU use (RAM on a machine without GPUs): a card with memory errors or no card Forgeyard may use is bad; less than a
// tenth free is neutral (a new model may not fit); an offline machine's last reading is neutral.
export const NEARLY_FULL = 0.1;

export function memoryTone(x: { online: boolean; memoryErrors: number; gpus: number; usable: number; free: number; total: number }): Tone {
  if (x.memoryErrors > 0 || (x.gpus > 0 && x.usable === 0)) return "bad";
  if (!x.online) return "neutral";
  if (x.total <= 0 || x.free / x.total < NEARLY_FULL) return "neutral";
  return "good";
}

// What runs here: something running is good; nothing is neutral; replicas placed on a machine that is offline are bad.
export function runningTone(x: { online: boolean; running: number }): Tone {
  if (!x.online) return x.running > 0 ? "bad" : "neutral";
  return x.running > 0 ? "good" : "neutral";
}

// The model cache: not reported yet is neutral; unusable or a disk with less than a tenth free is bad; less than a
// fifth free is neutral.
export function cacheTone(c: MachineCache | null): Tone {
  if (!c || !c.reported) return "neutral";
  if (c.ok === false) return "bad";
  const share = diskFreeShare(c);
  if (share === null) return "neutral";
  if (share < 0.1) return "bad";
  if (share < 0.2) return "neutral";
  return "good";
}

export function diskFreeShare(c: MachineCache): number | null {
  if (!c.total_bytes || c.free_bytes === null || c.free_bytes === undefined) return null;
  return c.free_bytes / c.total_bytes;
}

// The agent: behind the server is bad; an unknown version is neutral.
export function agentTone(x: { behind: boolean; version: string | null | undefined }): Tone {
  if (x.behind) return "bad";
  return x.version ? "good" : "neutral";
}

// ---------------------------------------------------------------- a deployment

export type DeploymentVerdict = "asleep" | "waking" | "stopped" | "failing" | "unreachable" | "starting" | "partly" | "serving";

export const DEP_VERDICT_TONE: Record<DeploymentVerdict, VerdictTone> = {
  asleep: "off", waking: "warn", stopped: "off", failing: "bad", unreachable: "bad", starting: "warn", partly: "warn", serving: "good",
};

// Ready counts what the gateway uses; a replica healthy on its machine that the gateway cannot use is "unreachable".
export function deploymentVerdict(d: Deployment, sleeping: "asleep" | "waking" | null, ready: number, healthy = ready): DeploymentVerdict {
  const w = d.workload;
  if (sleeping === "asleep") return "asleep";
  if (sleeping === "waking") return "waking";
  if (w.desired_state !== "running") return "stopped";
  const failed = w.replica_list.some((r) => r.state === "failed" || r.state === "unhealthy" || r.state === "backoff");
  if (w.status === "failed" || w.status === "degraded" || (ready === 0 && failed)) return "failing";
  if (ready === 0 && healthy > 0) return "unreachable";
  if (ready === 0) return "starting";
  if (ready < w.replicas) return "partly";
  return "serving";
}

// Who stopped it and when, from the newest "stopped" event ("Stopped by tony."): null when the events do not say.
export function stoppedBy(events: { at: string; kind: string; message: string }[]): { by: string | null; at: string } | null {
  const e = [...events].sort((a, b) => Date.parse(b.at) - Date.parse(a.at)).find((x) => x.kind === "stopped");
  if (!e) return null;
  const m = /^Stopped by (\S+?)(?:[ .(]|$)/.exec(e.message);
  return { by: m ? m[1] : null, at: e.at };
}

// Traffic: no requests is neutral; a twentieth or more failing is bad, a hundredth or more neutral.
export function trafficTone(u: { requests: number; errors: number } | null | undefined): Tone {
  if (!u || u.requests === 0) return "neutral";
  const share = u.errors / u.requests;
  if (share >= 0.05) return "bad";
  if (share >= 0.01) return "neutral";
  return "good";
}

// Latency, by p95: up to 2 s good, up to 10 s neutral, slower bad; no requests timed is neutral.
export const LATENCY_GOOD_MS = 2000;
export const LATENCY_SLOW_MS = 10000;

export function latencyTone(p95: number | null | undefined): Tone {
  if (p95 === null || p95 === undefined) return "neutral";
  if (p95 <= LATENCY_GOOD_MS) return "good";
  if (p95 <= LATENCY_SLOW_MS) return "neutral";
  return "bad";
}

// Replicas: all ready is good; a failed one (while it should run) is bad; stopped, asleep or some ready is neutral.
export function replicasTone(v: DeploymentVerdict): Tone {
  if (v === "serving") return "good";
  if (v === "failing" || v === "unreachable") return "bad";
  return "neutral";
}

// Memory: what the replicas' processes hold against the estimate. More than 10 % over is bad; within it good; not
// measured (or not placed) neutral.
export function measuredMax(d: Deployment): { used: number; estimate: number } | null {
  let best: { used: number; estimate: number } | null = null;
  for (const r of d.workload.replica_list) {
    const m = r.gpu_memory;
    if (!m || !m.measured || m.used === null || m.used === undefined) continue;
    const estimate = (r.vram ?? d.estimate.amount) * Math.max(1, r.gpus.length);
    if (!best || m.used / estimate > best.used / best.estimate) best = { used: m.used, estimate };
  }
  return best;
}

export function memoryUseTone(x: { used: number; estimate: number } | null): Tone {
  if (!x) return "neutral";
  return x.used > x.estimate * 1.1 ? "bad" : "good";
}
