// The Models catalog and Engines lists as cards, and the Overview of a model's and an engine's page (preview
// 2026-12-30): the type a catalog model is filed under, the filters in the address, where a model is in cache, the
// state a card shows and the verdict a page gives. Pure, so each state is tested on its own; the words are the pages'.
import type { VerdictTone } from "../components/DetailPage";
import { engineHardware, type Hardware } from "./engines";
import { isVisionTask } from "./models";
import type { CatalogModel, EngineUpdatesResult, MachineCache, Recipe } from "./types";

// ---------------------------------------------------------------- the catalog's types

export type CatalogType = "chat" | "embed" | "classify" | "speech" | "image" | "video" | "vision" | "adapter";
export const CATALOG_TYPES: CatalogType[] = ["chat", "embed", "classify", "speech", "image", "video", "vision", "adapter"];

export function catalogType(m: Pick<CatalogModel, "task">): CatalogType {
  if (m.task === "adapter") return "adapter";
  if (m.task === "embed" || m.task === "rerank") return "embed";
  if (m.task === "asr" || m.task === "tts") return "speech";
  if (isVisionTask(m.task)) return "vision";
  if (m.task === "classify" || m.task === "image" || m.task === "video") return m.task;
  return "chat";
}

// How many models of each type, in the fixed order, the empty ones left out.
export function typeCounts(models: Pick<CatalogModel, "task">[]): { type: CatalogType; count: number }[] {
  return CATALOG_TYPES.map((type) => ({ type, count: models.filter((m) => catalogType(m) === type).length })).filter((x) => x.count > 0);
}

// The type in the address (?type=): a known one, else none (All).
export function typeParam(raw: string | null): CatalogType | null {
  return raw && (CATALOG_TYPES as string[]).includes(raw) ? (raw as CatalogType) : null;
}

// ---------------------------------------------------------------- where a model is in cache

// The machines whose model cache holds this catalog model (a whole model, or one of its files), as their agents
// last reported. A machine that has not reported (null) holds nothing we know of.
export function cachedOn(caches: Record<number, MachineCache | null>, modelId: number): number[] {
  return Object.entries(caches).filter(([, c]) => c && c.reported && c.ok !== false && c.models.some((x) =>
    x.catalog.some((ref) => ref.id === modelId) || (x.parts ?? []).some((p) => p.catalog.some((ref) => ref.id === modelId))))
    .map(([id]) => Number(id));
}

// What a card says first: deployed (how many), else in cache (on how many machines), else a local folder (nothing to
// download), else not downloaded.
export type ModelState = "deployed" | "cached" | "local" | "none";

export function modelState(m: Pick<CatalogModel, "deployments" | "kind">, cached: number): ModelState {
  if (m.deployments > 0) return "deployed";
  if (cached > 0) return "cached";
  if (m.kind === "local") return "local";
  return "none";
}

// ---------------------------------------------------------------- a model's Overview

export type ModelVerdict = "adapter" | "noEngine" | "offline" | "noFit" | "notDownloaded" | "ready";

export const MODEL_VERDICT_TONE: Record<ModelVerdict, VerdictTone> = {
  adapter: "off", noEngine: "bad", offline: "warn", noFit: "bad", notDownloaded: "warn", ready: "good",
};

// An adapter is deployed with its base. Otherwise: no engine runs it; it would fit only on machines that are offline
// now (wouldFit); it fits nowhere; it fits but no machine has it yet (a local folder needs no download); else it is ready to deploy.
export function modelVerdict(x: { adapter: boolean; engines: number; fits: number; wouldFit?: number; cached: number; local: boolean }): ModelVerdict {
  if (x.adapter) return "adapter";
  if (x.engines === 0) return "noEngine";
  if (x.fits === 0) return (x.wouldFit ?? 0) > 0 ? "offline" : "noFit";
  if (x.cached === 0 && !x.local) return "notDownloaded";
  return "ready";
}

// ---------------------------------------------------------------- the Engines list's filters

export type EngineFilter = "newer" | Hardware;
const ENGINE_FILTERS: EngineFilter[] = ["newer", "nvidia", "amd", "cpu"];

export function engineFilterParam(raw: string | null): EngineFilter | null {
  return raw && (ENGINE_FILTERS as string[]).includes(raw) ? (raw as EngineFilter) : null;
}

// A built-in engine the last check found a newer version (or build) of.
export function hasNewer(r: Pick<Recipe, "name" | "builtin">, result: EngineUpdatesResult | null | undefined): boolean {
  return Boolean(r.builtin && (result?.engines[r.name]?.candidates.length ?? 0) > 0);
}

export function engineMatches(r: Recipe, filter: EngineFilter | null, result: EngineUpdatesResult | null | undefined): boolean {
  if (!filter) return true;
  if (filter === "newer") return hasNewer(r, result);
  return engineHardware(r).includes(filter);
}

// ---------------------------------------------------------------- an engine's Overview

export type EngineVerdict = "newer" | "noHardware" | "notThere" | "ready";

export const ENGINE_VERDICT_TONE: Record<EngineVerdict, VerdictTone> = {
  newer: "warn", noHardware: "bad", notThere: "off", ready: "good",
};

// A newer version first (it is the one thing to act on); then no machine has hardware a variant is for; then no machine
// has its image or program yet (the first deployment fetches it); else ready.
export function engineVerdict(x: { newer: boolean; runnable: number; present: number }): EngineVerdict {
  if (x.newer) return "newer";
  if (x.runnable === 0) return "noHardware";
  if (x.present === 0) return "notThere";
  return "ready";
}
