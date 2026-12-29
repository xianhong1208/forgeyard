// Fine-tuning (1.8.1, #581): the shapes of the training API (forgeyard/api/training.py, OpenAI's field names) and
// what the console works out from them: the loss curve from a job's metrics events, the new-job form's checks and
// the request it sends.
import type { TeamBrief } from "./types";

export type DatasetFormat = "chat" | "alpaca";
export type TrainingDataset = {
  id: string; object: "training.dataset"; name: string; filename: string; format: DatasetFormat; rows: number;
  bytes: number; sha256: string; report: { roles?: Record<string, number>; longest_row_chars?: number };
  team: TeamBrief | null; created_by: string; created_at: number;
};
export type DatasetsResponse = { datasets: TrainingDataset[] };
export type ChatMessage = { role: string; content: string };
export type DatasetRows = { object: "list"; data: { messages: ChatMessage[] }[]; has_more: boolean };

export const HP_NAMES = ["n_epochs", "batch_size", "learning_rate_multiplier", "lora_rank", "lora_alpha", "lora_dropout"] as const;
export type HpName = (typeof HP_NAMES)[number];
export type Hyperparameters = Record<HpName, number | "auto">;

export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled" | "pending_approval";
export const FINISHED: JobStatus[] = ["succeeded", "failed", "cancelled"];
export type EstimatePart = { label: string; bytes: number; detail: string | null; key?: string | null; vars?: Record<string, number> };
export type TrainingJob = {
  id: string; object: "fine_tuning.job"; created_at: number; finished_at: number | null; model: string;
  fine_tuned_model: string | null; status: JobStatus; training_file: string | null; validation_file: string | null;
  hyperparameters: Hyperparameters; method: { type: "supervised"; supervised: { adapter: "lora" | "qlora"; hyperparameters: Hyperparameters } };
  trained_tokens: number | null; error: { code: string; message: string; param: string | null } | null; seed: number;
  suffix: string | null; metadata: Record<string, string> | null; team: TeamBrief | null; created_by: string;
  started_at: number | null; trainer: string; preemptible: boolean;
  // 1.8.1 (#581): the memory the job was placed with; null until it first runs (older servers leave it out).
  estimate?: { device: "gpu" | "cpu"; amount: number; parts: EstimatePart[]; variant?: string } | null;
  // 1.8.1 (#623): where a failed or queued job would resume from (null: from step 0), and why a failed job cannot be
  // retried (its dataset, base model or trainer is gone). Older servers leave them out.
  checkpoint?: JobCheckpoint | null;
  retry_refused?: { code: string; message: string } | null;
  // 1.8.1 (#647): how long the job ran, the sum of its spans of running; null before it first starts.
  run_seconds?: number | null;
};
export type JobCheckpoint = { step: number; machine: string; online: boolean; kept_until: number | null };
export type TrainingSettings = { run_window: { start: string; end: string; tz: string } | null; open: boolean; opens_at: number | null;
  failed_checkpoint_days?: number };
export const KEEP_DAYS_MAX = 90;   // forgeyard/training/retry.py MAX_DAYS

/** A queued job that waits for the machine holding its checkpoint (it can start over on any machine instead). */
export const waitsForCheckpoint = (j: TrainingJob) => j.status === "queued" && !!j.checkpoint;
/** A failed job that may be retried: not when what it needs is gone. */
export const canRetry = (j: TrainingJob) => j.status === "failed" && !j.retry_refused;
export type JobsResponse = { object: "list"; data: TrainingJob[]; has_more: boolean };
export type MetricsData = {
  step: number; total_steps: number | null; train_loss: number | null; valid_loss: number | null; epoch: number | null;
  learning_rate: number | null; grad_norm: number | null;
  // 1.8.1 (#604): the trainer's token accuracy (0 to 1) and tokens seen; null or absent from older agents.
  token_accuracy?: number | null; valid_token_accuracy?: number | null; tokens?: number | null;
};
export type JobEvent = {
  object: "fine_tuning.job.event"; id: string; created_at: number; level: "info" | "warn" | "error";
  type: "message" | "metrics"; message: string; data: (Partial<MetricsData> & Record<string, unknown>) | null;
};
export type EventsResponse = { object: "list"; data: JobEvent[]; has_more: boolean };
export type Trainer = {
  name: string; title: string | null; description: string | null; methods: ("lora" | "qlora")[]; builtin: boolean;
  defaults: { n_epochs: number; batch_size: number; learning_rate: number; lora_rank: number; lora_alpha: number; lora_dropout: number };
  // What the recipe fixes for every job (not settable per job): rows per forward pass, tokens per row, checkpoint age.
  micro_batch?: number; max_length?: number; save_minutes?: number;
};
export type TrainersResponse = { object: "list"; data: Trainer[] };

export const isFinished = (s: JobStatus) => FINISHED.includes(s);
export const jobName = (j: TrainingJob) => j.suffix || j.id;

// The ranks vLLM serves (forgeyard/models/adapters.py VLLM_RANKS): the only ranks a job may ask for.
export const VLLM_RANKS = [1, 8, 16, 32, 64, 128, 256, 320, 512];

// Each hyperparameter besides "auto": whole number or not, its range, the low end included or not
// (forgeyard/training/jobs.py HYPERPARAMETERS, so a mistake shows next to the field before the request).
export const HP_RANGE: Record<HpName, { int: boolean; lo: number; hi: number; loIn: boolean }> = {
  n_epochs: { int: true, lo: 1, hi: 50, loIn: true },
  batch_size: { int: true, lo: 1, hi: 256, loIn: true },
  learning_rate_multiplier: { int: false, lo: 0, hi: 10, loIn: false },
  lora_rank: { int: true, lo: 1, hi: 512, loIn: true },
  lora_alpha: { int: true, lo: 1, hi: 1024, loIn: true },
  lora_dropout: { int: false, lo: 0, hi: 0.5, loIn: true },
};

// What "auto" becomes with a trainer recipe (forgeyard/training/recipes.py resolve): its defaults, the multiplier 1,
// alpha twice the rank when the recipe leaves it at 0.
export function autoValue(name: HpName, tr: Trainer | undefined): number | null {
  if (!tr) return null;
  const d = tr.defaults;
  if (name === "learning_rate_multiplier") return 1;
  if (name === "lora_alpha") return d.lora_alpha || 2 * d.lora_rank;
  return d[name];
}

// A typed hyperparameter: "" is auto; otherwise a number in its range, or why not (an i18n key and its numbers).
export type HpProblem = { key: "training.form.hpWhole" | "training.form.hpNumber" | "training.form.hpAbove" | "training.form.hpRank"; lo: number; hi: number };
export function checkHp(name: HpName, text: string): number | "auto" | HpProblem {
  const s = text.trim();
  if (!s) return "auto";
  const r = HP_RANGE[name];
  const v = Number(s);
  if (name === "lora_rank") return VLLM_RANKS.includes(v) ? v : { key: "training.form.hpRank", lo: r.lo, hi: r.hi };
  const ok = Number.isFinite(v) && (!r.int || Number.isInteger(v)) && (r.loIn ? v >= r.lo : v > r.lo) && v <= r.hi;
  if (ok) return v;
  return { key: r.int ? "training.form.hpWhole" : r.loIn ? "training.form.hpNumber" : "training.form.hpAbove", lo: r.lo, hi: r.hi };
}

export const SUFFIX_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
export const SEED_MAX = 2 ** 31 - 1;

export type JobForm = {
  training_file: string; validation_file: string; model: string; trainer: string; adapter: "lora" | "qlora";
  hp: Record<HpName, string>; suffix: string; seed: string; team: string; preemptible: boolean;
};
export const emptyHp = (): Record<HpName, string> => ({ n_epochs: "", batch_size: "", learning_rate_multiplier: "", lora_rank: "", lora_alpha: "", lora_dropout: "" });
export const emptyJobForm = (): JobForm => ({ training_file: "", validation_file: "", model: "", trainer: "", adapter: "lora", hp: emptyHp(), suffix: "", seed: "", team: "", preemptible: true });

// The form's hyperparameters filled with a trainer recipe's values where the person has not typed one (`keep`:
// the fields they typed). LoRA alpha follows the rank when the recipe leaves it at 0 (twice the rank).
export function fillDefaults(hp: Record<HpName, string>, tr: Trainer | undefined, keep: ReadonlySet<HpName>): Record<HpName, string> {
  if (!tr) return hp;
  const out = { ...hp };
  for (const n of HP_NAMES) {
    if (keep.has(n)) continue;
    if (n === "lora_alpha" && !tr.defaults.lora_alpha) {
      const rank = Number(out.lora_rank) || tr.defaults.lora_rank;
      out[n] = String(2 * rank);
    } else {
      out[n] = String(autoValue(n, tr));
    }
  }
  return out;
}

// "Create again from this job" (OpenAI's rerun): the same datasets, base, trainer, method, numbers, suffix, seed
// and team. A job that ran answers its hyperparameters as the numbers it ran with.
export function formFromJob(j: TrainingJob): JobForm {
  const hp = emptyHp();
  for (const n of HP_NAMES) {
    const v = j.hyperparameters?.[n];
    hp[n] = v === undefined || v === "auto" ? "" : String(v);
  }
  return {
    training_file: j.training_file ?? "", validation_file: j.validation_file ?? "", model: j.model, trainer: j.trainer,
    adapter: j.method?.supervised?.adapter ?? "lora", hp, suffix: j.suffix ?? "", seed: String(j.seed ?? ""),
    team: j.team?.name ?? "", preemptible: j.preemptible,
  };
}

/** LoRA / QLoRA as written in the papers (an adapter's PEFT type, LORA, too); anything else as the server sent it. */
export function methodName(m: string): string {
  return ({ lora: "LoRA", qlora: "QLoRA" } as Record<string, string>)[m.toLowerCase()] ?? m;
}

/** 1.8.1 (#647): "Create again" leaves out what was deleted since the job ran: a dataset no longer in the list, a base
 * model no longer in the catalog. Returns the form without them and which fields were emptied, to say so. */
export type GoneField = "training_file" | "validation_file" | "model";
export function withoutGone(f: JobForm, datasets: { id: string }[], models: string[]): { form: JobForm; gone: GoneField[] } {
  const ids = new Set(datasets.map((d) => d.id));
  const gone: GoneField[] = [];
  if (f.training_file && !ids.has(f.training_file)) gone.push("training_file");
  if (f.validation_file && !ids.has(f.validation_file)) gone.push("validation_file");
  if (f.model && !models.includes(f.model)) gone.push("model");
  const form = { ...f };
  for (const k of gone) form[k] = "";
  return { form, gone };
}

// The field each problem belongs to (ids of the form's inputs), or none: the request may go.
export type FormProblems = Partial<Record<"training_file" | "model" | "suffix" | "seed" | HpName, string>>;

// The request in OpenAI's shape (plus team, trainer and preemptible), after the form's checks.
export function jobBody(f: JobForm, admin: boolean): Record<string, unknown> {
  const hyperparameters: Partial<Record<HpName, number>> = {};
  for (const n of HP_NAMES) {
    const v = checkHp(n, f.hp[n]);
    if (typeof v === "number") hyperparameters[n] = v;
  }
  const body: Record<string, unknown> = {
    model: f.model, training_file: f.training_file,
    method: { type: "supervised", supervised: { adapter: f.adapter, hyperparameters } },
  };
  if (f.validation_file) body.validation_file = f.validation_file;
  if (f.trainer) body.trainer = f.trainer;
  if (f.suffix.trim()) body.suffix = f.suffix.trim();
  if (f.seed.trim()) body.seed = Number(f.seed);
  if (f.team) body.team = f.team;
  if (admin && !f.preemptible) body.preemptible = false;
  return body;
}

// ---------------------------------------------------------------- the loss curve
export type LossPoint = {
  step: number; train: number | null; valid: number | null; lr?: number | null; grad?: number | null; epoch?: number | null;
  acc?: number | null; vacc?: number | null;   // token accuracy, training and validation (#604)
};

// The metrics events as points by step, oldest first. A step can come in two events (the training line and the
// evaluation line of the same step) and again after a resume from a checkpoint: each loss keeps its newest value.
export function lossPoints(events: JobEvent[]): LossPoint[] {
  type Acc = { step: number; train: number | null; valid: number | null; lr: number | null; grad: number | null; epoch: number | null;
    acc: number | null; vacc: number | null; tSeq: number; vSeq: number };
  const byStep = new Map<number, Acc>();
  for (const e of events) {
    if (e.type !== "metrics" || !e.data || typeof e.data.step !== "number") continue;
    const seq = seqOf(e);
    const p = byStep.get(e.data.step) ?? { step: e.data.step, train: null, valid: null, lr: null, grad: null, epoch: null, acc: null, vacc: null, tSeq: -1, vSeq: -1 };
    const train = num(e.data.train_loss);
    const valid = num(e.data.valid_loss);
    if (train !== null && seq > p.tSeq) Object.assign(p, { train, tSeq: seq, lr: num(e.data.learning_rate) ?? p.lr, grad: num(e.data.grad_norm) ?? p.grad,
      acc: num(e.data.token_accuracy) ?? p.acc });
    if (p.epoch === null || seq >= Math.max(p.tSeq, p.vSeq)) p.epoch = num(e.data.epoch) ?? p.epoch;
    if (valid !== null && seq > p.vSeq) Object.assign(p, { valid, vSeq: seq, vacc: num(e.data.valid_token_accuracy) ?? p.vacc });
    byStep.set(e.data.step, p);
  }
  return [...byStep.values()].sort((a, b) => a.step - b.step).map(({ step, train, valid, lr, grad, epoch, acc, vacc }) => ({ step, train, valid, lr, grad, epoch,
      ...(acc !== null && { acc }), ...(vacc !== null && { vacc }) }));   // absent, not null, from an older agent
}

const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);

// The last training and validation loss a job reported (the job page's key number, the compare table's last rows).
export function finalLosses(points: LossPoint[]): { train: number | null; valid: number | null } {
  const last = (pick: (p: LossPoint) => number | null) => [...points].reverse().map(pick).find((v) => v !== null) ?? null;
  return { train: last((p) => p.train), valid: last((p) => p.valid) };
}

// The newest training and validation loss of the job's current attempt (#663: the job page's key number). An attempt
// begins with its "started" event; a start over ("restarted") or a retry with no checkpoint drops what came before,
// so a job started over shows no loss until its new attempt logs one, never the dropped attempt's.
export function attemptLosses(events: JobEvent[]): { train: number | null; valid: number | null } {
  const sorted = [...events].sort((a, b) => seqOf(a) - seqOf(b));
  let train: number | null = null;
  let valid: number | null = null;
  for (const e of sorted) {
    const d = e.data ?? {};
    if (e.type === "message" && (d.code === "started" || d.code === "restarted" || (d.code === "retried" && typeof d.resume_step !== "number"))) {
      train = valid = null;
    } else if (e.type === "metrics") {
      train = num(d.train_loss) ?? train;
      valid = num(d.valid_loss) ?? valid;
    }
  }
  return { train, valid };
}

// ---------------------------------------------------------------- comparing jobs (#599)
// Tony, 2026-12-27: 2 to 8 jobs, ticked in the list; the first ticked is the baseline. The selection is the URL's
// `jobs` (ids in order, comma-separated), so a comparison can be shared.
export const COMPARE_MIN = 2;
export const COMPARE_MAX = 8;
export const canCompare = (count: number) => count >= COMPARE_MIN && count <= COMPARE_MAX;
export const compareHref = (ids: string[]) => `/fine-tuning/compare?jobs=${ids.map(encodeURIComponent).join(",")}`;
/** The ids in the URL's `jobs`, in order, each once. */
export function compareIds(param: string | null): string[] {
  return [...new Set((param ?? "").split(",").map((x) => x.trim()).filter(Boolean))];
}
/** A row of the compare table differs when its jobs do not all show the same value. */
export const differs = (values: string[]) => new Set(values).size > 1;

// The newest metrics event: where training is (step of total steps, epoch).
export function latestMetrics(events: JobEvent[]): Partial<MetricsData> | null {
  let best: JobEvent | null = null;
  for (const e of events) {
    if (e.type === "metrics" && e.data && (!best || seqOf(e) > seqOf(best))) best = e;
  }
  return best?.data ?? null;
}

export const seqOf = (e: JobEvent) => Number(e.id.replace("ftevent-", "")) || 0;

// ---------------------------------------------------------------- pace (#603)
// Tokens per second and time left, worked out from the stored metrics lines (nothing is stored for them): over the
// last PACE_POINTS training lines of the current attempt (a step lower than the one before starts a resumed run
// again), tokens/s = tokens trained between the first and the last of them / the seconds between their events;
// time left = the steps still to go x the mean step time over the same lines. Null when it cannot be worked out:
// fewer than two lines, no time between them, no token counts (an agent before 1.8.1), no total steps.
export const PACE_POINTS = 5;
export function pace(events: JobEvent[]): { tokensPerSecond: number | null; secondsLeft: number | null } {
  const lines = events.filter((e) => e.type === "metrics" && e.data && typeof e.data.step === "number" && num(e.data.train_loss) !== null)
    .sort((a, b) => seqOf(a) - seqOf(b));
  const run: JobEvent[] = [];
  for (const e of lines) {
    const prev = run[run.length - 1];
    if (prev && (e.data!.step as number) < (prev.data!.step as number)) run.length = 0;   // resumed from a checkpoint
    else if (prev && e.data!.step === prev.data!.step) run.pop();                           // the same step again: the newest
    run.push(e);
  }
  const recent = run.slice(-PACE_POINTS);
  const none = { tokensPerSecond: null, secondsLeft: null };
  if (recent.length < 2) return none;
  const first = recent[0];
  const last = recent[recent.length - 1];
  const seconds = last.created_at - first.created_at;
  const steps = (last.data!.step as number) - (first.data!.step as number);
  if (!(seconds > 0) || !(steps > 0)) return none;
  const t0 = num(first.data!.tokens);
  const t1 = num(last.data!.tokens);
  const total = num(last.data!.total_steps);
  const left = total !== null ? total - (last.data!.step as number) : null;
  return {
    tokensPerSecond: t0 !== null && t1 !== null && t1 > t0 ? (t1 - t0) / seconds : null,
    secondsLeft: left !== null && left > 0 ? (left * seconds) / steps : null,
  };
}

// ---------------------------------------------------------------- system samples (#603)
// GET /api/training/jobs/{id}/system (forgeyard/training/system.py): one sample per 15 s of a running job, at most
// 2000 (evenly thinned). A GPU job's: the cards its replica holds and the replica's own GPU memory (null with a code
// when not measured: `not_reported` from an agent before 1.7.2); a CPU job's: the machine's CPU utilisation.
export type SystemGpu = { key: string; index: number | null; used: number | null; total: number | null; utilization: number | null };
export type SystemSample = {
  at: number; device: "gpu" | "cpu"; gpus?: SystemGpu[]; replica_memory?: number | null; replica_memory_code?: string;
  cpu_utilization?: number | null;
};
export type SystemResponse = { object: "list"; data: SystemSample[]; total: number; thinned: boolean };
// A sample on the time axis: minutes since the job started; memory in bytes (the job's own, its cards' used and
// total, summed over its cards), utilisation in percent (GPU: the mean of its cards).
export type SystemPoint = {
  minutes: number; own: number | null; ownCode: string | null; used: number | null; total: number | null; util: number | null; cpu: number | null;
};

export function systemPoints(samples: SystemSample[], startedAt: number | null): SystemPoint[] {
  if (!samples.length) return [];
  const origin = Math.min(startedAt ?? Infinity, samples[0].at);
  const sum = (vs: (number | null)[]) => (vs.length && vs.every((v) => v !== null) ? (vs as number[]).reduce((a, b) => a + b, 0) : null);
  return samples.map((s) => {
    const gpus = s.gpus ?? [];
    const utils = gpus.map((g) => num(g.utilization)).filter((v): v is number => v !== null);
    return {
      minutes: (s.at - origin) / 60,
      own: num(s.replica_memory), ownCode: s.device === "gpu" && num(s.replica_memory) === null ? (s.replica_memory_code ?? "not_reported") : null,
      used: sum(gpus.map((g) => num(g.used))), total: sum(gpus.map((g) => num(g.total))),
      util: utils.length ? utils.reduce((a, b) => a + b, 0) / utils.length : null,
      cpu: num(s.cpu_utilization),
    };
  });
}

// Axis ticks from 0 to above the largest loss: 1, 2 or 5 times a power of ten (a loss is often below 1).
export function lossTicks(max: number, count = 4): number[] {
  if (!(max > 0)) return [0, 1];
  const raw = max / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const norm = raw / mag;
  const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
  const top = Math.ceil(max / step - 1e-9) * step;
  const out: number[] = [];
  for (let i = 0; i * step <= top + step / 2; i++) out.push(Number((i * step).toPrecision(6)));
  return out;
}

// Smoothing as in TensorBoard and Weights & Biases' default: an exponential moving average with weight w (0 = the raw
// values, 0.99 = very smooth) over the values a series has, debiased so the first values are not pulled towards 0:
// last = w * last + (1 - w) * y; shown = last / (1 - w^k) for the k-th value. A missing value stays missing.
export function smooth(values: (number | null)[], weight: number): (number | null)[] {
  if (!(weight > 0)) return values;
  let last = 0;
  let k = 0;
  return values.map((y) => {
    if (y === null) return null;
    last = weight * last + (1 - weight) * y;
    k += 1;
    return last / (1 - weight ** k);
  });
}

// Ticks between lo and hi (a zoomed range): 1, 2 or 5 times a power of ten, inside the range.
export function rangeTicks(lo: number, hi: number, count = 5): number[] {
  if (!(hi > lo)) return [lo];
  const raw = (hi - lo) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const norm = raw / mag;
  const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-6; v += step) out.push(Number(v.toPrecision(6)));
  return out;
}
