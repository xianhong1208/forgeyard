// @vitest-environment jsdom
// Sample answers (1.8.2, #605): the job page's section (base, each step and final as columns; a phone shows one
// question and two picked columns), its empty states, and the new-job form's settings (defaults, limits, the request,
// "create again"). Expected values from the decisions on #605.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router";

import App from "../App";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import { checkSamples, emptySamplesForm, sampleColumns, samplesBody, samplesFormFrom, type SampleRound, type SamplesResponse } from "../lib/samples";
import type { TrainingDataset, TrainingJob } from "../lib/training";

const OPA = { id: 2, username: "opa", email: null, role: "user", status: "active", is_owner: false, has_password: true, created_at: "2026-12-01T00:00:00Z",
  last_login_at: null, is_operator: true, pool_operator: false };
type Reply = { status: number; body: unknown };

function server(route: (url: string, init?: RequestInit) => Reply | undefined) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state"
      ? { status: 200, body: { needs_setup: false, registration: "off", user: OPA } }
      : url.startsWith("/api/advisor") ? { status: 200, body: { findings: [], counts: { error: 0, warning: 0, info: 0 } } }
        : url === "/api/teams" ? { status: 200, body: { teams: [], is_admin: false, month: "2026-12", resets_at: "2027-01-01T00:00:00Z" } }
          : route(url, init) ?? { status: 404, body: { detail: { code: "not_found", message: "Not found" } } };
    return new Response(JSON.stringify(r.body), { status: r.status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function Where() {
  const l = useLocation();
  return <div data-testid="where">{l.pathname}{l.search}</div>;
}

const mount = (path: string) => render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /><Where /></AuthProvider></MemoryRouter>);

function narrowScreen(on: boolean) {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: on && q.includes("760px"), media: q, addEventListener: () => undefined, removeEventListener: () => undefined }));
}

const NOW = Math.floor(Date.now() / 1000);
const HP = { n_epochs: 3, batch_size: 16, learning_rate_multiplier: 1, lora_rank: 16, lora_alpha: 32, lora_dropout: 0.05 };
const job = (over: Partial<TrainingJob> = {}): TrainingJob => ({
  id: "ftjob-aaa111", object: "fine_tuning.job", created_at: NOW - 600, finished_at: null, model: "smollm2-135m", fine_tuned_model: null,
  status: "running", training_file: "ds-sql", validation_file: "ds-valid", hyperparameters: { ...HP },
  method: { type: "supervised", supervised: { adapter: "lora", hyperparameters: { ...HP } } }, trained_tokens: null, error: null,
  seed: 7, suffix: "sums", metadata: null, team: null, created_by: "opa", started_at: NOW - 500, trainer: "trl-lora", preemptible: true,
  estimate: { device: "gpu", amount: 1, parts: [] }, ...over,
});
const dataset = (over: Partial<TrainingDataset> = {}): TrainingDataset => ({
  id: "ds-sql", object: "training.dataset", name: "SQL answers", filename: "sql.jsonl", format: "chat", rows: 40, bytes: 4096,
  sha256: "ab", report: { roles: { system: 1, user: 40, assistant: 40 }, longest_row_chars: 120 }, team: null, created_by: "opa",
  created_at: NOW - 3600, ...over,
});
const SETTINGS = { enabled: null, count: 5, max_tokens: 256, points: 4, prompts: [] };
const round = (step: number, label: SampleRound["label"], texts: string[], over: Partial<SampleRound["answers"][number]> = {}): SampleRound => ({
  label, step, total_steps: 12, seconds: 2.5, at: NOW - 100 + step,
  answers: texts.map((text, i) => ({ i, text, tokens: 10 + i, stop: "eos", cut: false, ...over })),
});
const samples = (over: Partial<SamplesResponse> = {}): SamplesResponse => ({
  object: "fine_tuning.job.samples", settings: SETTINGS, on: true, method: "lora", max_tokens: 256, total_steps: 12, points: [3, 6, 9, 12], quantized: null,
  prompts: [
    { i: 0, messages: [{ role: "system", content: "Answer with SQL." }, { role: "user", content: "Count the users" }], reference: "SELECT count(*) FROM users;", source: "valid", cut: false },
    { i: 1, messages: [{ role: "user", content: "List the tables" }], reference: "SHOW TABLES;", source: "valid", cut: false },
  ],
  rounds: [round(0, "base", ["I think users are people.", "Tables are furniture."]), round(3, "step", ["SELECT users", "SHOW"]), round(6, "step", ["SELECT count(*) FROM users;", "SHOW TABLES;"])],
  ...over,
});
const list = (data: unknown[]) => ({ object: "list", data, has_more: false });

function jobServer(j: TrainingJob, s: SamplesResponse | Reply) {
  return server((url) => {
    if (url === `/api/training/jobs/${j.id}`) return { status: 200, body: j };
    if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
    if (url.startsWith(`/api/training/jobs/${j.id}/events`)) return { status: 200, body: list([]) };
    if (url === `/api/training/jobs/${j.id}/system`) return { status: 200, body: { object: "list", data: [], total: 0, thinned: false } };
    if (url === `/api/training/jobs/${j.id}/samples`) return "status" in s ? s : { status: 200, body: s };
    return undefined;
  });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("the job page's sample answers (#605)", () => {
  it("FY-WEB-1650 a wide screen shows one row per question and the base, each step and final as columns, the final one still to come", async () => {
    narrowScreen(false);
    jobServer(job(), samples());
    mount("/fine-tuning/ftjob-aaa111");
    const section = (await screen.findByRole("heading", { name: "Sample answers", level: 2 })).closest("section") as HTMLElement;
    const table = await within(section).findByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent))
      .toEqual(["Question", "Base model", "Step 3 (25%)", "Step 6 (50%)", "Step 9 (75%)", "Final (step 12)"]);
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByRole("rowheader").textContent).toContain("Count the users");
    expect(within(rows[0]).getByText("From the validation data")).toBeTruthy();
    expect(within(rows[0]).getByText("I think users are people.")).toBeTruthy();
    expect(within(rows[0]).getByText("SELECT count(*) FROM users;", { selector: "td .ft-sample-text" })).toBeTruthy();
    expect(within(rows[0]).getAllByText("Not yet")).toHaveLength(2);   // steps 9 and 12 have not come
    expect(within(rows[0]).getByText("Answer in the dataset")).toBeTruthy();
    expect(within(rows[0]).getByText("Earlier messages (1)")).toBeTruthy();
    expect(within(section).getByText(/seed 7/)).toBeTruthy();
    expect(within(section).getByRole("region", { name: /one row per question/ }).className).toBe("ft-samples-scroll");
  });

  it("FY-WEB-1651 a phone shows one question at a time and the two columns picked from menus, base and the newest by default", async () => {
    narrowScreen(true);
    jobServer(job(), samples());
    mount("/fine-tuning/ftjob-aaa111");
    const section = (await screen.findByRole("heading", { name: "Sample answers", level: 2 })).closest("section") as HTMLElement;
    const pick = await within(section).findByLabelText("Question") as HTMLSelectElement;
    expect(within(section).queryByRole("table")).toBeNull();
    expect(within(pick).getAllByRole("option").map((o) => o.textContent)).toEqual(["Question 1 of 2", "Question 2 of 2"]);
    const cards = () => [...section.querySelectorAll(".ft-sample-card")].map((c) => [c.querySelector("h3")?.textContent, c.querySelector(".ft-sample-text")?.textContent ?? c.textContent]);
    expect(cards()).toEqual([["Base model", "I think users are people."], ["Step 6 (50%)", "SELECT count(*) FROM users;"]]);
    fireEvent.change(pick, { target: { value: "1" } });
    expect(within(section).getByText("List the tables")).toBeTruthy();
    expect(cards()).toEqual([["Base model", "Tables are furniture."], ["Step 6 (50%)", "SHOW TABLES;"]]);
    fireEvent.change(within(section).getByLabelText("Compare"), { target: { value: "3" } });
    fireEvent.change(within(section).getByLabelText("with"), { target: { value: "12" } });
    expect(cards()[0]).toEqual(["Step 3 (25%)", "SHOW"]);
    expect(cards()[1][0]).toBe("Final (step 12)");
    expect(cards()[1][1]).toContain("Not yet");
  });

  it("FY-WEB-1652 an answer that hit the length limit or was shortened says so; a QLoRA job's base is the 4-bit one; training rows are marked as seen", async () => {
    narrowScreen(false);
    const s = samples({
      method: "qlora", quantized: "4bit",
      prompts: [{ i: 0, messages: [{ role: "user", content: "Count the users" }], reference: null, source: "train", cut: false }],
      rounds: [round(0, "base", ["<think>hmm</think> users"], { stop: "length", tokens: 256, cut: true })],
    });
    jobServer(job({ method: { type: "supervised", supervised: { adapter: "qlora", hyperparameters: { ...HP } } } }), s);
    mount("/fine-tuning/ftjob-aaa111");
    const section = (await screen.findByRole("heading", { name: "Sample answers", level: 2 })).closest("section") as HTMLElement;
    const table = await within(section).findByRole("table");
    expect(within(table).getByRole("columnheader", { name: "Base model (4-bit)" })).toBeTruthy();
    expect(within(table).getByText("<think>hmm</think> users")).toBeTruthy();   // raw text, the thinking part included
    expect(within(table).getByText("stopped at 256 tokens")).toBeTruthy();
    expect(within(table).getByText("shortened for display")).toBeTruthy();
    expect(within(table).getByText("From the training data (seen in training)")).toBeTruthy();
    expect(screen.getByText(/the base model here is the 4-bit model/)).toBeTruthy();
    expect(screen.getByText(/the model has seen them/)).toBeTruthy();
    expect(within(table).queryByText("Answer in the dataset")).toBeNull();
  });

  it("FY-WEB-1653 says why there are none: off, a CPU job, not started, soon, and an older agent", async () => {
    narrowScreen(false);
    const says = async (j: TrainingJob, s: SamplesResponse, text: RegExp) => {
      jobServer(j, s);
      mount("/fine-tuning/ftjob-aaa111");
      const section = (await screen.findByRole("heading", { name: "Sample answers", level: 2 })).closest("section") as HTMLElement;
      expect(await within(section).findByText(text)).toBeTruthy();
      expect(within(section).queryByRole("table")).toBeNull();
      cleanup();
    };
    await says(job(), samples({ on: false, settings: { ...SETTINGS, enabled: false }, prompts: null, rounds: [] }), /turned off for this job/);
    await says(job({ estimate: { device: "cpu", amount: 1, parts: [] } }), samples({ on: false, prompts: null, rounds: [] }), /runs on a CPU/);
    await says(job({ status: "queued", started_at: null, estimate: null }), samples({ on: null, prompts: null, rounds: [] }), /once the job starts/);
    await says(job(), samples({ prompts: null, rounds: [] }), /appear when training begins/);
    await says(job({ status: "succeeded", finished_at: NOW }), samples({ prompts: null, rounds: [] }), /older than 1\.8\.2/);
  });

  it("FY-WEB-1654 in Chinese the section and its columns are in Traditional Chinese", async () => {
    narrowScreen(false);
    localStorage.setItem(LANG_KEY, "zh-TW");
    jobServer(job(), samples());
    mount("/fine-tuning/ftjob-aaa111");
    const section = (await screen.findByRole("heading", { name: "範例回答", level: 2 })).closest("section") as HTMLElement;
    const table = await within(section).findByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent))
      .toEqual(["問題", "基礎模型", "第 3 步（25%）", "第 6 步（50%）", "第 9 步（75%）", "最終（第 12 步）"]);
    expect(within(table).getAllByText("還沒有")).toHaveLength(4);
  });
});

describe("the columns and the form's settings (#605)", () => {
  it("FY-WEB-1655 columns: the base first, each point (a round not come yet is empty), the last one final; a round off the points gets its own column", () => {
    const cols = sampleColumns({ rounds: [round(0, "base", ["a"]), round(250, "step", ["b"])], points: [250, 500, 750, 1000], total_steps: 1000 });
    expect(cols.map((c) => [c.step, c.label, c.percent, c.round !== null])).toEqual([
      [0, "base", null, true], [250, "step", 25, true], [500, "step", 50, false], [750, "step", 75, false], [1000, "final", 100, false]]);
    const other = sampleColumns({ rounds: [round(0, "base", ["a"]), round(5, "step", ["b"]), round(7, "final", ["c"])], points: null, total_steps: null });
    expect(other.map((c) => [c.step, c.label])).toEqual([[0, "base"], [5, "step"], [7, "final"]]);
  });

  it("FY-WEB-1656 the request: nothing when every setting is the default; off; on with other numbers and own questions; and back from a job's settings", () => {
    expect(samplesBody(emptySamplesForm())).toEqual({});
    expect(samplesBody({ ...emptySamplesForm(), mode: "off", count: "99" })).toEqual({ samples: { enabled: false } });
    expect(samplesBody({ mode: "on", count: "3", max_tokens: "128", points: "4", prompts: "What is LoRA?\n\n  Why?  \n" }))
      .toEqual({ samples: { enabled: true, count: 3, max_tokens: 128, prompts: ["What is LoRA?", "Why?"] } });
    expect(samplesFormFrom({ enabled: false, count: 2, max_tokens: 64, points: 1, prompts: ["a", "b"] }))
      .toEqual({ mode: "off", count: "2", max_tokens: "64", points: "1", prompts: "a\nb" });
    expect(samplesFormFrom(SETTINGS).mode).toBe("auto");
  });

  it("FY-WEB-1657 the limits: 1-20 questions, 16-1024 tokens, 1-10 points, at most 5 own questions of 1000 characters; nothing checked when off", () => {
    const ok = emptySamplesForm();
    expect(checkSamples(ok)).toEqual([]);
    expect(checkSamples({ ...ok, count: "1", max_tokens: "1024", points: "10" })).toEqual([]);
    expect(checkSamples({ ...ok, count: "21", max_tokens: "15", points: "0" }).map((p) => p.field)).toEqual(["count", "max_tokens", "points"]);
    expect(checkSamples({ ...ok, count: "2.5" }).map((p) => p.field)).toEqual(["count"]);
    expect(checkSamples({ ...ok, prompts: "a\nb\nc\nd\ne\nf" })).toEqual([{ field: "prompts", key: "samples.form.tooMany", vars: { max: 5 } }]);
    expect(checkSamples({ ...ok, prompts: "x".repeat(1001) })[0].key).toBe("samples.form.tooLong");
    expect(checkSamples({ ...ok, mode: "off", count: "0" })).toEqual([]);
  });
});

describe("the new-job form's sample answers (#605)", () => {
  const CATALOG = { models: [{ id: 1, name: "smollm2-135m", title: null, task: "chat", format: "safetensors", kind: "hf", source: "hf", size_bytes: 1 }], recipes: [], can_manage: true, can_deploy: true };
  const TRAINERS = list([{ name: "trl-lora", title: "Forgeyard trainer (TRL + PEFT)", description: null, methods: ["lora", "qlora"], builtin: true,
    defaults: { n_epochs: 3, batch_size: 16, learning_rate: 0.0002, lora_rank: 16, lora_alpha: 0, lora_dropout: 0.05 }, micro_batch: 4, max_length: 2048, save_minutes: 15 }]);
  const formServer = (posts: Record<string, unknown>[], extra?: (url: string) => Reply | undefined) => server((url, init) => {
    if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
    if (url === "/api/models") return { status: 200, body: CATALOG };
    if (url === "/api/training/trainers") return { status: 200, body: TRAINERS };
    if (url === "/api/training/jobs" && init?.method === "POST") {
      posts.push(JSON.parse(String(init.body)));
      return { status: 201, body: job({ id: "ftjob-new999", status: "queued" }) };
    }
    return extra?.(url);
  });

  it("FY-WEB-1658 the settings start at the defaults (automatic), problems open the panel and stop the request, then the request carries them", async () => {
    const posts: Record<string, unknown>[] = [];
    formServer(posts);
    mount("/fine-tuning/new?dataset=ds-sql");
    const base = await screen.findByLabelText("Base model") as HTMLSelectElement;
    await within(base).findByRole("option", { name: "smollm2-135m" });
    fireEvent.change(base, { target: { value: "smollm2-135m" } });
    const panel = screen.getByText("Sample answers", { selector: ".ft-advanced-title" }).closest("details") as HTMLDetailsElement;
    expect(within(panel).getByText("automatic · 5 questions, up to 256 tokens, 4 points")).toBeTruthy();
    expect(within(panel).getByRole("button", { name: "Automatic" }).getAttribute("aria-pressed")).toBe("true");
    expect((within(panel).getByLabelText("Questions") as HTMLInputElement).value).toBe("5");
    expect(within(panel).getByText(/On when the job runs on a GPU/)).toBeTruthy();
    fireEvent.change(within(panel).getByLabelText("Answer length (tokens)"), { target: { value: "2000" } });
    fireEvent.change(within(panel).getByLabelText("Your own questions (optional)"), { target: { value: "a\nb\nc\nd\ne\nf" } });
    panel.open = false;
    fireEvent.click(screen.getByRole("button", { name: "Start training" }));
    expect(await within(panel).findByText("A whole number from 16 to 1,024.")).toBeTruthy();
    expect(within(panel).getByText("At most 5 questions.")).toBeTruthy();
    expect(panel.open).toBe(true);
    expect(within(panel).getByLabelText("Answer length (tokens)").getAttribute("aria-invalid")).toBe("true");
    expect(posts).toHaveLength(0);
    fireEvent.change(within(panel).getByLabelText("Answer length (tokens)"), { target: { value: "128" } });
    fireEvent.change(within(panel).getByLabelText("Your own questions (optional)"), { target: { value: "What is LoRA?" } });
    fireEvent.click(within(panel).getByRole("button", { name: "On" }));
    fireEvent.click(screen.getByRole("button", { name: "Start training" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/fine-tuning/ftjob-new999"));
    expect(posts[0].samples).toEqual({ enabled: true, max_tokens: 128, prompts: ["What is LoRA?"] });
  });

  it("FY-WEB-1659 off hides the numbers and sends enabled false; the server's refusal of a setting opens the panel; create again starts from the job's settings", async () => {
    const posts: Record<string, unknown>[] = [];
    formServer(posts, (url) => {
      if (url === "/api/training/jobs/ftjob-old") return { status: 200, body: job({ id: "ftjob-old", status: "succeeded" }) };
      if (url === "/api/training/jobs/ftjob-old/samples") return { status: 200, body: samples({ settings: { enabled: false, count: 3, max_tokens: 64, points: 2, prompts: [] } }) };
      return undefined;
    });
    mount("/fine-tuning/new?from=ftjob-old");
    const panel = (await screen.findByText("Sample answers", { selector: ".ft-advanced-title" })).closest("details") as HTMLDetailsElement;
    expect(within(panel).getByText("off")).toBeTruthy();
    expect(within(panel).queryByLabelText("Questions")).toBeNull();
    fireEvent.click(within(panel).getByRole("button", { name: "Automatic" }));
    expect((within(panel).getByLabelText("Questions") as HTMLInputElement).value).toBe("3");
    fireEvent.click(within(panel).getByRole("button", { name: "Off" }));
    fireEvent.click(screen.getByRole("button", { name: "Start training" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].samples).toEqual({ enabled: false });
  });
});
