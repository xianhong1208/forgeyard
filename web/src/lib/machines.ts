import { t } from "../i18n/core";
import { formatAgo, formatBytes } from "../i18n/format";
import type { Accelerator, Machine } from "./types";


// 85899345920 -> "80 GiB", 4023779328 -> "3.7 GiB", 536870912 -> "512 MiB" (the number in the reader's language).
export function bytes(n: number | null | undefined): string {
  return formatBytes(n);
}

export function toMs(ts: string): number {
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(ts) ? ts : `${ts}Z`).getTime();
}

// Seconds between two server timestamps (server_time - ts), so the browser's clock does not matter.
export function ageSeconds(serverTime: string, ts: string | null): number | null {
  if (!ts) return null;
  return Math.max(0, Math.round((toMs(serverTime) - toMs(ts)) / 1000));
}

export function ago(seconds: number | null): string {
  return formatAgo(seconds);
}

export function usedFraction(a: Accelerator): number | null {
  if (!a.vram_total || a.vram_free === null) return null;
  return Math.min(1, Math.max(0, 1 - a.vram_free / a.vram_total));
}

export function gpus(m: Machine): Accelerator[] {
  return m.accelerators.filter((a) => a.vendor !== "cpu");
}

// "8 × NVIDIA A100 80GB PCIe", or "AMD Radeon 8060S" — identical cards are counted once.
export function cardSummary(m: Machine): string {
  const counts = new Map<string, number>();
  for (const a of gpus(m)) counts.set(a.model, (counts.get(a.model) ?? 0) + 1);
  if (counts.size === 0) return "CPU only";
  return [...counts].map(([model, n]) => (n > 1 ? `${n} × ${model}` : model)).join(", ");
}

export function memoryTotals(list: Accelerator[]): { total: number; free: number } {
  let total = 0;
  let free = 0;
  for (const a of list) {
    total += a.vram_total ?? 0;
    free += a.vram_free ?? 0;
  }
  return { total, free };
}

// NVIDIA: "8.0" with "sm_80" beside it; AMD: the gfx target; CPU: the machine architecture.
export function archLabel(a: Accelerator): { main: string; sub?: string } {
  if (!a.arch) return { main: "?" };
  if (a.vendor === "nvidia") return { main: a.arch, sub: typeof a.detail.sm === "string" ? a.detail.sm : undefined };
  return { main: a.arch };
}

export const VENDOR_NAME: Record<string, string> = { nvidia: "NVIDIA", amd: "AMD", cpu: "CPU" };

export function isLoopback(address: string): boolean {
  const a = address.trim().toLowerCase().replace(/^\[|\]$/g, "");
  return a === "localhost" || a.endsWith(".localhost") || /^127\.\d+\.\d+\.\d+$/.test(a) || a === "::1";
}

// 1.4.5 (#171): said beside the address a machine publishes its replicas on, when that is a loopback address: fine
// on the server's own host; elsewhere the gateway dials the server's host (the setup advisor says what to do).
export function replicaAddressNote(m: Machine): string | null {
  const info = m.runtime_info;
  if (!info?.address || !isLoopback(info.address)) return null;
  return info.same_host ? t("machine.loopbackSameHost") : t("machine.loopbackElsewhere");
}

// 1.7.1 (#468): what a machine's own agent settings let it run, as its agent reported it. null: no limits (or an
// agent before 1.7.1, which reports none).
export type LimitsView = { hardwareOnly: true } | { hardwareOnly: false; images: string[]; processes: boolean };

export function limitsView(m: Machine): LimitsView | null {
  const l = m.runtime_info?.limits;
  if (!l) return null;
  if (!l.workloads) return { hardwareOnly: true };
  if (!Array.isArray(l.images)) return null;
  return { hardwareOnly: false, images: l.images, processes: l.processes === true };
}
