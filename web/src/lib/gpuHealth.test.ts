// 1.6.9 (#191): what a GPU row says about the card's health.
import { describe, expect, it } from "vitest";

import { memoryProblems, recentXids } from "./gpuHealth";
import type { Accelerator } from "./types";

const card = (health?: unknown) => ({ vendor: "nvidia", index: 0, detail: health === undefined ? {} : { health } }) as unknown as Accelerator;

describe("GPU health on the machine page", () => {
  it("FY-WEB-1239 memory problems: each reading that is bad, none for a healthy card or an agent older than 1.6.9", () => {
    expect(memoryProblems(card({ ecc_uncorrected: 3, rows_pending: true, rows_failed: true }))).toEqual([
      "3 uncorrectable ECC errors since the driver loaded",
      "A memory row remap is pending: reset the GPU when nothing runs on it",
      "A memory row could not be remapped: the card needs replacing",
    ]);
    expect(memoryProblems(card({ ecc_uncorrected: 0, rows_pending: false, rows_failed: false }))).toEqual([]);
    expect(memoryProblems(card())).toEqual([]);
  });

  it("FY-WEB-1240 Xids: each number once, newest first; none without any", () => {
    const r = recentXids(card({ xid: [{ xid: 79, at: "2026-12-01T10:00:00+00:00" }, { xid: 48, at: "2026-12-01T11:00:00+00:00" },
      { xid: 79, at: "2026-12-01T12:00:00+00:00" }] }));
    expect(r?.xids).toEqual([79, 48]);
    expect(r?.newest).toMatch(/2026/);
    expect(recentXids(card({ ecc_uncorrected: 0 }))).toBeNull();
    expect(recentXids(card())).toBeNull();
  });
});
