// 1.6.9 (#191): a card's health as its agent reports it (agents 1.6.9 on; the server keeps it in `detail.health`):
// uncorrectable ECC errors, row remapping, and the Xid errors of the last 7 days. The alerts gpu.ecc and gpu.xid
// link to the machine's page, so its GPU row says the same.
import { t } from "../i18n/core";
import { formatDateTime } from "../i18n/format";
import type { Accelerator } from "./types";

type Health = { ecc_uncorrected?: number; rows_pending?: boolean; rows_failed?: boolean; xid?: { xid: number; at: string }[] };

function healthOf(a: Accelerator): Health {
  const h = a.detail?.health;
  return h && typeof h === "object" ? (h as Health) : {};
}

// What is wrong with the card's memory, one sentence each; empty when nothing is.
export function memoryProblems(a: Accelerator): string[] {
  const h = healthOf(a);
  const out: string[] = [];
  if ((h.ecc_uncorrected ?? 0) > 0) out.push(t("machine.health.ecc", { n: String(h.ecc_uncorrected) }));
  if (h.rows_pending) out.push(t("machine.health.rowsPending"));
  if (h.rows_failed) out.push(t("machine.health.rowsFailed"));
  return out;
}

// The Xid errors kept for the card: their numbers once each, newest first, and when the newest came.
export function recentXids(a: Accelerator): { xids: number[]; newest: string } | null {
  const list = healthOf(a).xid ?? [];
  if (list.length === 0) return null;
  const xids = [...new Set([...list].reverse().map((x) => x.xid))];
  return { xids, newest: formatDateTime(list[list.length - 1].at) };
}
