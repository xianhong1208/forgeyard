// Sample answers of a training job (1.8.2, #605): the settings on the new-job form and the answers on the job's page,
// from GET /api/training/jobs/{id}/samples (forgeyard/training/samples.py).
import type { ChatMessage } from "./training";

export type SampleSettings = { enabled: boolean | null; count: number; max_tokens: number; points: number; prompts: string[] };
export type SamplePrompt = { i: number; messages: ChatMessage[]; reference: string | null; source: "valid" | "train" | "user" | null; cut: boolean };
export type SampleAnswer = { i: number; text: string; tokens: number | null; stop: "eos" | "length" | null; cut: boolean };
export type SampleRound = { label: "base" | "step" | "final"; step: number; total_steps: number | null; seconds: number | null; at: number; answers: SampleAnswer[] };
export type SamplesResponse = {
  object: "fine_tuning.job.samples"; settings: SampleSettings; on: boolean | null; method: string;
  prompts: SamplePrompt[] | null; max_tokens: number | null; total_steps: number | null; points: number[] | null;
  quantized: "4bit" | null; rounds: SampleRound[];
};

// The limits the server takes (decisions on #605).
export const SAMPLE_LIMITS = { count: [1, 20], max_tokens: [16, 1024], points: [1, 10] } as const;
export const SAMPLE_DEFAULTS = { count: 5, max_tokens: 256, points: 4 } as const;
export const OWN_MAX = 5;
export const OWN_CHARS = 1000;
export type SampleNumber = keyof typeof SAMPLE_LIMITS;
export const SAMPLE_NUMBERS: SampleNumber[] = ["count", "max_tokens", "points"];

export type SampleMode = "auto" | "on" | "off";
export type SamplesForm = { mode: SampleMode; count: string; max_tokens: string; points: string; prompts: string };
export const emptySamplesForm = (): SamplesForm => ({ mode: "auto", count: String(SAMPLE_DEFAULTS.count), max_tokens: String(SAMPLE_DEFAULTS.max_tokens), points: String(SAMPLE_DEFAULTS.points), prompts: "" });

/** The form for "Create again": the settings the job was made with. */
export function samplesFormFrom(s: SampleSettings): SamplesForm {
  return {
    mode: s.enabled === null ? "auto" : s.enabled ? "on" : "off",
    count: String(s.count), max_tokens: String(s.max_tokens), points: String(s.points), prompts: s.prompts.join("\n"),
  };
}

/** The person's own prompts: one a line, blank lines left out. */
export const ownPrompts = (text: string) => text.split("\n").map((x) => x.trim()).filter(Boolean);

export type SampleProblem = { field: SampleNumber; key: "samples.form.range"; vars: { lo: number; hi: number } }
  | { field: "prompts"; key: "samples.form.tooMany" | "samples.form.tooLong"; vars: { max: number } };

/** What is wrong with the settings, field by field (nothing to check when they are off). */
export function checkSamples(f: SamplesForm): SampleProblem[] {
  if (f.mode === "off") return [];
  const out: SampleProblem[] = [];
  for (const n of SAMPLE_NUMBERS) {
    const [lo, hi] = SAMPLE_LIMITS[n];
    const v = f[n].trim();
    if (!/^\d+$/.test(v) || Number(v) < lo || Number(v) > hi) out.push({ field: n, key: "samples.form.range", vars: { lo, hi } });
  }
  const own = ownPrompts(f.prompts);
  if (own.length > OWN_MAX) out.push({ field: "prompts", key: "samples.form.tooMany", vars: { max: OWN_MAX } });
  else if (own.some((p) => p.length > OWN_CHARS)) out.push({ field: "prompts", key: "samples.form.tooLong", vars: { max: OWN_CHARS } });
  return out;
}

/** `samples` for POST /api/training/jobs, or nothing when every setting is the default. */
export function samplesBody(f: SamplesForm): Record<string, unknown> {
  if (f.mode === "off") return { samples: { enabled: false } };
  const s: Record<string, unknown> = {};
  if (f.mode === "on") s.enabled = true;
  for (const n of SAMPLE_NUMBERS) if (Number(f[n]) !== SAMPLE_DEFAULTS[n]) s[n] = Number(f[n]);
  const own = ownPrompts(f.prompts);
  if (own.length) s.prompts = own;
  return Object.keys(s).length ? { samples: s } : {};
}

// ---------------------------------------------------------------- the job page
export type SampleColumn = { step: number; label: "base" | "step" | "final"; percent: number | null; round: SampleRound | null };

/** The table's columns: the base, then each sample point (its round, or null while it has not come yet), the last
 * one "final". A round at a step that is not a point (another trainer) gets its own column. */
export function sampleColumns(d: Pick<SamplesResponse, "rounds" | "points" | "total_steps">): SampleColumn[] {
  const byStep = new Map(d.rounds.map((r) => [r.step, r]));
  const points = d.points?.length ? d.points : d.rounds.filter((r) => r.step > 0).map((r) => r.step);
  const steps = [...new Set([0, ...points, ...d.rounds.map((r) => r.step)])].sort((a, b) => a - b);
  const last = steps[steps.length - 1];
  const total = d.total_steps ?? null;
  return steps.map((step) => ({
    step, round: byStep.get(step) ?? null,
    label: step === 0 ? "base" : step === last && (byStep.get(step)?.label === "final" || points.includes(step)) ? "final" : "step",
    percent: step > 0 && total ? Math.round((step / total) * 100) : null,
  }));
}

/** The prompt's last user message (what the model answers), and the messages before it. */
export function splitPrompt(p: SamplePrompt): { question: string; earlier: ChatMessage[] } {
  const k = p.messages.map((m) => m.role).lastIndexOf("user");
  if (k < 0) return { question: p.messages[p.messages.length - 1]?.content ?? "", earlier: p.messages.slice(0, -1) };
  return { question: p.messages[k].content, earlier: p.messages.filter((_, i) => i !== k) };
}
