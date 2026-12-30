// Adding a model: the recommended list, Hugging Face search (run by the server) and the
// inspection with its suggestion (recipe, estimate, where it fits).

import { t } from "../i18n/core";
import { formatNumber, spaceCjkNumbers } from "../i18n/format";
import { getLang } from "../i18n/lang";
import { clipLike } from "./encoders";
import { PERMISSIVE, TASK_LABEL, VISION_TASKS } from "./models";
import type { CatalogModel, EmbedModel, Estimate, Medium, Task, TextClassifier } from "./types";

export type RecommendedGroup = { id: string; title: string; description: string };

export type RecommendedModel = {
  name: string; title: string; source: string; revision: string | null; file: string | null; group: string;
  task: Task; format: string; recipe: string; device: "gpu" | "cpu"; download_gib: number; memory_gib: number;
  gated: boolean; engine_args: Record<string, string[]>; note: string; in_catalog: string | null;
  license: string; inputs: Medium[]; mmproj: string | null;
  // Text to speech (1.3): the languages it speaks; the original model whose licence it is, for a conversion.
  languages?: string[]; license_from?: string | null;
  // Image models for stable-diffusion.cpp (1.3): the files beside the model file.
  components?: Record<string, string>;
  // 1.5.5 (#143): what it does with images given to it (edits; a video from a start image).
  can?: ("edit" | "image-to-video")[];
  // #684: the machines one replica would fit on now (the server's placement check, as for a suggestion); absent
  // when the server could not tell.
  fits_on?: { name: string; gpus: number[] }[] | null;
};

export type RecommendedResponse = { groups: RecommendedGroup[]; models: RecommendedModel[] };

export type SearchResult = {
  id: string; source: string; downloads: number; likes: number; last_modified: string | null; gated: boolean;
  gated_mode: string | null; private: boolean; pipeline_tag: string | null; library: string | null; task: Task | null;
  format: string; params: number | null; weights_bytes: number | null; in_catalog: string | null; recipes: string[];
  // 1.4: the licence its tags state (vision models are added with a permissive licence only).
  license?: string | null;
};

export type SearchResponse = { results: SearchResult[]; cached: boolean; endpoint: string };

export type FitMachine = { name: string; status: string; fits: boolean; reason: string; gpus: number[]; short_by: number | null };

export type Suggestion = {
  recipe: string | null; recipes: string[]; device?: "gpu" | "cpu"; devices?: ("gpu" | "cpu")[]; error?: string;
  params?: Record<string, unknown>; estimate?: Estimate; fits?: boolean; machines?: FitMachine[]; summary?: string;
};

export type InspectMeta = {
  format: string; revision?: string; ref?: string; task_hint?: Task | null; size_bytes: number; file?: string; file_count: number;
  gated?: boolean; gguf_files?: { path: string; size: number }[];
  license?: string | null; modalities?: Medium[] | null; mmproj?: { path: string; size: number } | null;
  mmproj_files?: { path: string; size: number }[];
  config?: { layers: number; kv_heads: number; max_context: number; dtype: string };
  weights?: { params: Record<string, number> }; gguf?: { layers: number; architecture: string; elements: number };
  // 1.3, image models: the native size and the files beside the model file (stable-diffusion.cpp), or a
  // diffusers pipeline's components.
  image?: { size: number; multiple: number; components?: Record<string, string>; single?: boolean };
  // 1.4, vision models: the task its config.json is for, its architecture and classes.
  vision?: CatalogModel["vision"];
  diffusers?: { pipeline: string | null; components: Record<string, { class: string; params: number; dtype: string | null }> };
  // 1.3, video models: the pipeline's own size, frame rate and the multiple its sizes take.
  video?: { size: [number, number]; multiple: number; fps: number };
  // 1.5.4 (#141, #144): an embedding model's modalities and vector size, a text classifier's labels (zero_shot: an NLI
  // model), and the languages its card names.
  embed?: EmbedModel; classify?: TextClassifier; languages?: string[];
  // 1.7.2 (#471): a LoRA adapter (it runs in a deployment of its base model).
  adapter?: AdapterInfo;
};

// 1.7.2 (#471): what adapter_config.json says: its kind, rank, alpha, the layers it changes and the base it was trained on.
export type AdapterInfo = { peft_type: string; rank: number; alpha: number | null; target_modules: string[]; base_model: string };

// suggestion: null and bases (the catalog models it can be added for) for an adapter.
export type InspectResponse = { meta: InspectMeta; recipes: string[]; suggestion: Suggestion | null; bases?: string[] };

// What is being added: picked from the list or the search, or typed in.
export type Pick = {
  source: string; revision: string; file: string; name: string; title: string; task: string; token: string;
  // GGUF vision models: the projector file; "" the default (F16, if the repository has one), "none" none.
  mmproj: string;
  recipe: string; device: "" | "gpu" | "cpu"; engine_args: Record<string, string[]>; gated: boolean; from: "list" | "search" | "source";
  // local:// models only: the server cannot look at them, so the format is given.
  format: string;
  // 1.7.2 (#471): a LoRA adapter's base, a catalog model's name.
  base?: string;
};

export function emptyPick(): Pick {
  return { source: "", revision: "", file: "", mmproj: "", name: "", title: "", task: "", token: "", recipe: "", device: "",
    engine_args: {}, gated: false, from: "source", format: "" };
}

export function pickFromList(m: RecommendedModel): Pick {
  return { source: m.source, revision: m.revision ?? "", file: m.file ?? "", mmproj: m.mmproj ?? "", name: m.name, title: m.title, task: m.task,
    token: "", recipe: m.recipe, device: m.device, engine_args: m.engine_args, gated: m.gated, from: "list", format: "" };
}

// A catalog name from a repository id: "Qwen/Qwen3-4B" -> "qwen3-4b".
export function nameFor(source: string): string {
  const last = source.replace(/^hf:\/\//, "").split("/").pop() ?? "";
  return last.toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^[^a-z0-9]+|[^a-z0-9]+$/g, "").slice(0, 64);
}

export function pickFromSearch(r: SearchResult): Pick {
  return { ...emptyPick(), source: r.source, name: nameFor(r.source), task: r.task ?? "", gated: r.gated, from: "search" };
}

// 1234567 -> "1.2 M"; in Chinese Intl's compact form with 萬 and 億 ("123.5 萬").
export function compact(n: number): string {
  const lang = getLang();
  if (lang !== "en") return spaceCjkNumbers(formatNumber(n, lang, { notation: "compact", maximumFractionDigits: 1 }));
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)} B`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)} M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(n >= 1e4 ? 0 : 1)} k`;
  return String(n);
}

export function fitsLine(s: Suggestion): string | null {
  const yes = (s.machines ?? []).filter((m) => m.fits);
  if (!yes.length) return null;
  const sep = t("library.listSep");
  return yes.map((m) => (m.gpus.length ? t("addmodel.fit.gpu", { name: m.name, gpus: m.gpus.map((g) => `#${g}`).join(sep) })
    : t("addmodel.fit.cpu", { name: m.name }))).join(sep);
}

// #684: the types the recommended list is filtered by, in the order of the chips. A chat model that takes images is
// both Chat and Vision.
export const REC_TYPES = ["all", "chat", "vision", "embed", "asr", "tts", "image", "video", "detect"] as const;
export type RecType = (typeof REC_TYPES)[number];
const TYPE_OF_TASK: Partial<Record<Task, RecType>> = {
  chat: "chat", embed: "embed", rerank: "embed", asr: "asr", tts: "tts", image: "image", video: "video",
  detect: "detect", segment: "detect", depth: "detect", classify: "detect", "image-classify": "detect",
};

export function inType(m: RecommendedModel, type: RecType): boolean {
  if (type === "all") return true;
  if (type === "vision") return m.task === "chat" && m.inputs.includes("image");
  return TYPE_OF_TASK[m.task] === type;
}

// How many entries each type has; the chips show the types with at least one, and All.
export function typeCounts(models: RecommendedModel[]): Record<RecType, number> {
  return Object.fromEntries(REC_TYPES.map((k) => [k, models.filter((m) => inType(m, k)).length])) as Record<RecType, number>;
}

// "a100 (GPU #4), cpu-box (CPU)": where an entry fits now, or null when nowhere (or the server could not tell).
export function fitsOnLine(m: RecommendedModel): string | null {
  if (!m.fits_on?.length) return null;
  const sep = t("library.listSep");
  return m.fits_on.map((f) => (f.gpus.length ? t("addmodel.fit.gpu", { name: f.name, gpus: f.gpus.map((g) => `#${g}`).join(sep) })
    : t("addmodel.fit.cpu", { name: f.name }))).join(sep);
}

// Where to go to deploy a model just added, with the suggested recipe and device.
export function deployLink(name: string, s: Suggestion | null | undefined): string {
  const q = new URLSearchParams({ model: name });
  if (s?.recipe) q.set("recipe", s.recipe);
  if (s?.device) q.set("device", s.device);
  return `/serving/deploy?${q.toString()}`;
}

// 1.7.2 (#471): an adapter is deployed with its base: the base's deploy page, the adapter chosen.
export function deployAdapterLink(adapter: string, base: string): string {
  return `/serving/deploy?${new URLSearchParams({ model: base, adapter }).toString()}`;
}

// 1.4: why a vision model cannot be added as `task` (the server's rule, said before it is asked), or null.
// Only for vision tasks, and only for what the inspection read (a local model is not read).
export function visionProblem(meta: { vision?: InspectMeta["vision"]; license?: string | null }, task: Task | "" | null | undefined): string | null {
  if (!task || !VISION_TASKS.includes(task)) return null;
  const v = meta.vision;
  if (!v) return t("addmodel.vision.notVision", { task: TASK_LABEL[task].toLowerCase() });
  if (v.task !== task) return t("addmodel.vision.otherTask", { actual: TASK_LABEL[v.task].toLowerCase(), task: TASK_LABEL[task].toLowerCase() });
  if (v.problem) return t("addmodel.vision.cannotRun", { problem: v.problem });
  if (!meta.license || !PERMISSIVE.includes(meta.license)) {
    return t("addmodel.vision.licence", { licence: meta.license ?? t("addmodel.vision.notStated") });
  }
  return null;
}

// A search result of a vision task whose tags state a licence that is not permissive (null: fine, or not
// known until it is inspected).
export function searchLicenceProblem(r: SearchResult): string | null {
  if (!r.task || !VISION_TASKS.includes(r.task) || !r.license) return null;
  return PERMISSIVE.includes(r.license) ? null : t("addmodel.search.licence", { licence: r.license });
}

// 1.5.4 (Q5): a CLIP-like repository (CLIP, SigLIP, SigLIP 2) does two jobs, one catalog entry (and one deployment)
// each: zero-shot image classification and image embeddings. The add form says so when it reads one.
export function twoJobs(meta: { vision?: InspectMeta["vision"]; embed?: InspectMeta["embed"] }): boolean {
  return (meta.vision?.task === "image-classify" && !!meta.vision.zero_shot) || clipLike(meta.embed);
}
