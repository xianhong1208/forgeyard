// @vitest-environment jsdom
// Fine-tuning (1.8.1, #581): the menu entry, the Jobs and Datasets tabs (cancel, preview, upload, delete), the new-job
// form (its checks, the request it sends, the server's refusals next to their field, admins' preemptible), "create
// again", and a job's page (loss curve, progress, events, estimate, deploy, failure, waiting), also in Chinese.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router";

import App from "../App";
import { durationText, jobDuration } from "./FineTuning";
import { AuthProvider } from "../auth";
import { LANG_KEY } from "../i18n/lang";
import { compareHref, compareIds, lossPoints, lossTicks, pace, rangeTicks, smooth, systemPoints, type JobEvent, type SystemSample, type TrainingDataset, type TrainingJob } from "../lib/training";

const OWNER = { id: 1, username: "owner", email: null, role: "admin", status: "active", is_owner: true, has_password: true, created_at: "2026-12-01T00:00:00Z", last_login_at: null };
const OPA = { ...OWNER, id: 2, username: "opa", role: "user", is_owner: false, is_operator: true, pool_operator: false };
const UWE = { ...OWNER, id: 3, username: "uwe", role: "user", is_owner: false, is_operator: false, pool_operator: false };
type Reply = { status: number; body: unknown };

function server(user: Record<string, unknown>, route: (url: string, init?: RequestInit) => Reply | undefined) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const r = url === "/api/auth/state"
      ? { status: 200, body: { needs_setup: false, registration: "off", user } }
      : url.startsWith("/api/advisor") ? { status: 200, body: { findings: [], counts: { error: 0, warning: 0, info: 0 } } }
        : url === "/api/teams" ? { status: 200, body: { teams: [], is_admin: user.role === "admin", month: "2026-12", resets_at: "2027-01-01T00:00:00Z" } }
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

function mount(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><AuthProvider><App /><Where /></AuthProvider></MemoryRouter>);
}

const NOW = Math.floor(Date.now() / 1000);
const HP_AUTO = { n_epochs: "auto", batch_size: "auto", learning_rate_multiplier: "auto", lora_rank: "auto", lora_alpha: "auto", lora_dropout: "auto" } as const;
const job = (over: Partial<TrainingJob> = {}): TrainingJob => ({
  id: "ftjob-aaa111", object: "fine_tuning.job", created_at: NOW - 600, finished_at: null, model: "smollm2-135m", fine_tuned_model: null,
  status: "running", training_file: "ds-sql", validation_file: null, hyperparameters: { ...HP_AUTO },
  method: { type: "supervised", supervised: { adapter: "lora", hyperparameters: { ...HP_AUTO } } }, trained_tokens: null, error: null,
  seed: 7, suffix: "sums", metadata: null, team: null, created_by: "opa", started_at: NOW - 500, trainer: "trl-lora", preemptible: true,
  estimate: null, ...over,
});
const dataset = (over: Partial<TrainingDataset> = {}): TrainingDataset => ({
  id: "ds-sql", object: "training.dataset", name: "SQL answers", filename: "sql.jsonl", format: "chat", rows: 40, bytes: 4096,
  sha256: "ab", report: { roles: { system: 1, user: 40, assistant: 40 }, longest_row_chars: 120 }, team: null, created_by: "opa",
  created_at: NOW - 3600, ...over,
});
const ev = (seq: number, over: Partial<JobEvent> = {}): JobEvent => ({
  object: "fine_tuning.job.event", id: `ftevent-${seq}`, created_at: NOW - 400 + seq, level: "info", type: "message", message: `event ${seq}`, data: null, ...over,
});
const metric = (seq: number, step: number, loss: number, valid: number | null = null): JobEvent =>
  ev(seq, { type: "metrics", message: `Step ${step}/20, loss ${loss}`, data: { step, total_steps: 20, train_loss: loss, valid_loss: valid, epoch: step / 10, learning_rate: 0.0002, grad_norm: 1 } });
const list = (data: unknown[], has_more = false) => ({ object: "list", data, has_more });
const TRAINERS = list([
  { name: "trl-lora", title: "Forgeyard trainer (TRL + PEFT)", description: "LoRA and QLoRA fine-tuning of text chat models, with TRL and PEFT. NVIDIA (LoRA and QLoRA), AMD and CPU (LoRA).", methods: ["lora", "qlora"], builtin: true,
    defaults: { n_epochs: 3, batch_size: 16, learning_rate: 0.0002, lora_rank: 16, lora_alpha: 0, lora_dropout: 0.05 },
    micro_batch: 4, max_length: 2048, save_minutes: 15 },
  { name: "lab-cpu", title: "Lab CPU", description: null, methods: ["lora"], builtin: false,
    defaults: { n_epochs: 2, batch_size: 4, learning_rate: 0.0002, lora_rank: 8, lora_alpha: 0, lora_dropout: 0.05 } },
]);
const model = (id: number, name: string, task: string, format: string) => ({ id, name, title: null, task, format, kind: "hf", source: "hf", size_bytes: 1 });
const CATALOG = { models: [model(1, "smollm2-135m", "chat", "safetensors"), model(2, "qwen-gguf", "chat", "gguf"), model(3, "bge-m3", "embed", "safetensors")], recipes: [], can_manage: true, can_deploy: true };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("the fine-tuning page", () => {
  it("FY-WEB-1400 is in the menu for admins and operators, not for a user who cannot train", async () => {
    for (const [user, shown] of [[OWNER, true], [OPA, true], [UWE, false]] as const) {
      server(user, () => undefined);
      mount("/account");
      const nav = await screen.findByRole("navigation", { name: "Main" });
      await within(nav).findByRole("link", { name: "Usage" });
      expect(!!within(nav).queryByRole("link", { name: "Fine-tuning" })).toBe(shown);
      cleanup();
      vi.unstubAllGlobals();
    }
  });

  it("FY-WEB-1401 lists jobs with status, base, adapter and dataset; cancels an unfinished one and shows a refusal's message", async () => {
    let cancelled = false;
    const fetch = server(OPA, (url, init) => {
      if (url === "/api/training/jobs") return { status: 200, body: list([job({ status: cancelled ? "cancelled" : "running" }), job({ id: "ftjob-bbb222", suffix: null, status: "succeeded", fine_tuned_model: "smollm2-135m-ft-bbb222", finished_at: NOW - 60 })]) };
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
      if (url === "/api/training/jobs/ftjob-aaa111/cancel" && init?.method === "POST") {
        if (cancelled) return { status: 409, body: { detail: { code: "job_finished", message: "The job has already cancelled." } } };
        cancelled = true;
        return { status: 200, body: job({ status: "cancelled" }) };
      }
      return undefined;
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    mount("/fine-tuning");
    const table = await screen.findByRole("table");
    const [, first, second] = within(table).getAllByRole("row");
    expect(within(first).getByRole("link", { name: "sums" }).getAttribute("href")).toBe("/fine-tuning/ftjob-aaa111");
    expect(within(first).getByText("running")).toBeTruthy();
    await within(first).findByText("SQL answers");
    expect(within(second).getByRole("link", { name: "ftjob-bbb222" })).toBeTruthy();
    expect(within(second).getByText("smollm2-135m → smollm2-135m-ft-bbb222")).toBeTruthy();
    expect(within(second).getByText("succeeded")).toBeTruthy();
    expect(within(second).queryByRole("button", { name: "Cancel job" })).toBeNull();
    fireEvent.click(within(first).getByRole("button", { name: "Cancel job" }));
    expect(await screen.findByText("Cancelled the job sums.")).toBeTruthy();
    expect(fetch.mock.calls.some(([u, i]) => u === "/api/training/jobs/ftjob-aaa111/cancel" && (i as RequestInit)?.method === "POST")).toBe(true);
    expect(screen.getByRole("link", { name: "New job" }).getAttribute("href")).toBe("/fine-tuning/new");
  });

  it("FY-WEB-1402 a user who cannot train sees no New job and an empty list that says who trains", async () => {
    server(UWE, (url) => (url === "/api/training/jobs" ? { status: 200, body: list([]) } : url === "/api/training/datasets" ? { status: 200, body: { datasets: [] } } : undefined));
    mount("/fine-tuning");
    const empty = await screen.findByRole("region", { name: "No training jobs yet" });
    expect(within(empty).getByText("Admins and operators train models. Jobs you can see show up here, like the example.")).toBeTruthy();
    expect(empty.querySelector(".xempty-action")).toBeNull();
    expect(screen.queryByRole("link", { name: "New job" })).toBeNull();
  });

  it("FY-WEB-1403 the datasets tab lists datasets, previews the first rows, starts a job from one and shows a refused delete", async () => {
    const fetch = server(OPA, (url, init) => {
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset({ format: "alpaca", rows: 12 })] } };
      if (url === "/api/training/datasets/ds-sql/rows?limit=5") {
        return { status: 200, body: { object: "list", has_more: true, data: [{ messages: [{ role: "system", content: "Be brief." }, { role: "user", content: "Say 0" }, { role: "assistant", content: "0" }] }] } };
      }
      if (url === "/api/training/datasets/ds-sql" && init?.method === "DELETE") {
        return { status: 409, body: { detail: { code: "dataset_in_use", message: "1 training jobs that are not finished use this dataset. Cancel them first.", jobs: ["ftjob-aaa111"] } } };
      }
      return undefined;
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    mount("/fine-tuning?tab=datasets");
    expect(await screen.findByRole("heading", { name: "Upload a dataset" })).toBeTruthy();
    const table = await screen.findByRole("table");
    const row = within(table).getAllByRole("row")[1];
    expect(within(row).getByText("SQL answers")).toBeTruthy();
    expect(within(row).getByText("alpaca")).toBeTruthy();
    expect(within(row).getByText("12")).toBeTruthy();
    expect(within(row).getByRole("link", { name: "Train on it" }).getAttribute("href")).toBe("/fine-tuning/new?dataset=ds-sql");
    fireEvent.click(within(row).getByRole("button", { name: "Preview" }));
    const preview = await screen.findByRole("region", { name: "First examples of SQL answers" });
    expect(await within(preview).findByText("Say 0")).toBeTruthy();
    expect(within(preview).getByText("Be brief.")).toBeTruthy();
    expect(within(preview).getByText(/the alpaca rows were converted to chat/)).toBeTruthy();
    expect(within(preview).getByText("The first 1 of 12 examples.")).toBeTruthy();
    fireEvent.click(within(row).getByRole("button", { name: "Delete SQL answers" }));
    expect(await screen.findByText("1 training jobs that are not finished use this dataset. Cancel them first.")).toBeTruthy();
    expect(fetch.mock.calls.some(([u, i]) => u === "/api/training/datasets/ds-sql" && (i as RequestInit)?.method === "DELETE")).toBe(true);
  });
});

// XMLHttpRequest as the upload uses it: the test reads what was sent and gives the answer.
class FakeXHR {
  static last: FakeXHR | null = null;
  method = ""; url = ""; headers: Record<string, string> = {}; body: unknown = null; status = 0; responseText = "";
  upload: { onprogress: ((e: { loaded: number }) => void) | null } = { onprogress: null };
  onload: (() => void) | null = null; onerror: (() => void) | null = null;
  constructor() { FakeXHR.last = this; }
  open(method: string, url: string) { this.method = method; this.url = url; }
  setRequestHeader(k: string, v: string) { this.headers[k] = v; }
  send(body: unknown) { this.body = body; }
  answer(status: number, body: unknown) { this.status = status; this.responseText = JSON.stringify(body); this.onload?.(); }
}

describe("uploading a dataset", () => {
  it("FY-WEB-1404 sends the file with its name, shows a refused line's message, then the stored dataset", async () => {
    let uploaded = false;
    server(OPA, (url) => (url === "/api/training/datasets" ? { status: 200, body: { datasets: uploaded ? [dataset()] : [] } } : undefined));
    vi.stubGlobal("XMLHttpRequest", FakeXHR);
    mount("/fine-tuning?tab=datasets");
    await screen.findByText("No datasets yet. Upload a JSONL file above.");
    fireEvent.click(screen.getByRole("button", { name: /Upload$/ }));
    expect(await screen.findByText("Choose a JSONL file first.")).toBeTruthy();
    expect(FakeXHR.last).toBeNull();
    const file = new File(['{"messages": []}\n'], "my sql.jsonl", { type: "application/jsonl" });
    fireEvent.change(screen.getByLabelText("JSONL file"), { target: { files: [file] } });
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "SQL answers" } });
    fireEvent.click(screen.getByRole("button", { name: /Upload$/ }));
    const x = FakeXHR.last!;
    expect([x.method, x.url]).toEqual(["POST", "/api/training/datasets?name=SQL+answers"]);
    expect(x.headers["X-Filename"]).toBe("my%20sql.jsonl");
    expect(x.headers["X-Forgeyard"]).toBe("1");
    expect(x.body).toBe(file);
    act(() => x.answer(400, { detail: { code: "invalid_messages", message: "Line 1: messages must be a list of objects.", line: 1 } }));
    expect(await screen.findByText("Line 1: messages must be a list of objects.")).toBeTruthy();
    uploaded = true;
    fireEvent.click(screen.getByRole("button", { name: /Upload$/ }));
    act(() => FakeXHR.last!.answer(201, dataset()));
    expect(await screen.findByText("Uploaded SQL answers: 40 examples.")).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Delete SQL answers" })).toBeTruthy();
  });
});

describe("the new-job form", () => {
  const formServer = (user: Record<string, unknown>, onPost: (body: Record<string, unknown>) => Reply, extra?: (url: string) => Reply | undefined) =>
    server(user, (url, init) => {
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset(), dataset({ id: "ds-valid", name: "Held out", rows: 10 })] } };
      if (url === "/api/models") return { status: 200, body: CATALOG };
      if (url === "/api/training/trainers") return { status: 200, body: TRAINERS };
      if (url === "/api/training/jobs" && init?.method === "POST") return onPost(JSON.parse(String(init.body)));
      return extra?.(url);
    });

  it("FY-WEB-1405 starts from the dataset, offers safetensors chat bases only, checks the fields, then sends OpenAI's request", async () => {
    const posts: Record<string, unknown>[] = [];
    formServer(OPA, (b) => { posts.push(b); return { status: 201, body: job({ id: "ftjob-new999", status: "queued" }) }; });
    mount("/fine-tuning/new?dataset=ds-sql");
    const train = await screen.findByLabelText("Training dataset") as HTMLSelectElement;
    await waitFor(() => expect(train.value).toBe("ds-sql"));
    const base = screen.getByLabelText("Base model") as HTMLSelectElement;
    await within(base).findByRole("option", { name: "smollm2-135m" });
    expect(within(base).queryByRole("option", { name: "qwen-gguf" })).toBeNull();
    expect(within(base).queryByRole("option", { name: "bge-m3" })).toBeNull();
    await screen.findByRole("option", { name: "Forgeyard trainer (TRL + PEFT) · built in" });
    // Every hyperparameter starts at the recipe's value; alpha follows the rank (twice it) until it is typed.
    const value = (label: string) => (screen.getByLabelText(label) as HTMLInputElement).value;
    expect(["Epochs", "Batch size", "Learning rate multiplier", "LoRA rank", "LoRA alpha", "LoRA dropout"].map(value)).toEqual(["3", "16", "1", "16", "32", "0.05"]);
    expect(screen.queryByLabelText("Never stop this job for a deployment")).toBeNull();
    fireEvent.change(screen.getByLabelText("Epochs"), { target: { value: "2.5" } });
    fireEvent.change(screen.getByLabelText("Learning rate multiplier"), { target: { value: "0" } });
    fireEvent.change(screen.getByLabelText("Suffix"), { target: { value: "-bad" } });
    fireEvent.click(screen.getByRole("button", { name: "Start training" }));
    expect(await screen.findByText("Choose the base model.")).toBeTruthy();
    expect(screen.getByText("A whole number from 1 to 50.")).toBeTruthy();
    expect(screen.getByText("A number above 0, up to 10.")).toBeTruthy();
    expect(screen.getByText(/^1 to 64 letters, digits/)).toBeTruthy();
    expect(screen.getByLabelText("Epochs").getAttribute("aria-invalid")).toBe("true");
    expect(posts).toHaveLength(0);
    fireEvent.change(base, { target: { value: "smollm2-135m" } });
    fireEvent.change(screen.getByLabelText("Epochs"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Learning rate multiplier"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("LoRA rank"), { target: { value: "8" } });
    fireEvent.change(screen.getByLabelText("Suffix"), { target: { value: "sums" } });
    fireEvent.change(screen.getByLabelText("Seed"), { target: { value: "42" } });
    fireEvent.change(screen.getByLabelText("Validation dataset"), { target: { value: "ds-valid" } });
    fireEvent.click(screen.getByRole("button", { name: "QLoRA" }));
    fireEvent.click(screen.getByRole("button", { name: "Start training" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/fine-tuning/ftjob-new999"));
    // The numbers shown are the numbers sent; the emptied learning rate multiplier is left to the recipe.
    expect(posts).toEqual([{
      model: "smollm2-135m", training_file: "ds-sql", validation_file: "ds-valid", trainer: "trl-lora", suffix: "sums", seed: 42,
      method: { type: "supervised", supervised: { adapter: "qlora", hyperparameters: { n_epochs: 2, batch_size: 16, lora_rank: 8, lora_alpha: 16, lora_dropout: 0.05 } } },
    }]);
  });

  it("FY-WEB-1406 a refusal shows the server's message next to the field it names, and QLoRA is off for a trainer without it", async () => {
    formServer(OPA, () => ({ status: 422, body: { detail: { code: "model_not_trainable", message: "smollm2-135m does not come from Hugging Face: its adapter could not name the model it was trained on", param: "model" } } }));
    mount("/fine-tuning/new?dataset=ds-sql");
    const base = await screen.findByLabelText("Base model") as HTMLSelectElement;
    await within(base).findByRole("option", { name: "smollm2-135m" });
    fireEvent.change(base, { target: { value: "smollm2-135m" } });
    await screen.findByRole("option", { name: "Lab CPU" });
    fireEvent.change(screen.getByLabelText("Trainer recipe"), { target: { value: "lab-cpu" } });
    expect((screen.getByRole("button", { name: "QLoRA" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByLabelText("Epochs") as HTMLInputElement).value).toBe("2");
    expect((screen.getByLabelText("LoRA alpha") as HTMLInputElement).value).toBe("16");
    fireEvent.click(screen.getByRole("button", { name: "Start training" }));
    const said = await screen.findAllByText(/does not come from Hugging Face/);
    expect(said).toHaveLength(2);   // the notice and under the field
    expect(base.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByTestId("where").textContent).toBe("/fine-tuning/new?dataset=ds-sql");
  });

  it("FY-WEB-1407 an admin may make a job that is never stopped (preemptible false)", async () => {
    const posts: Record<string, unknown>[] = [];
    formServer(OWNER, (b) => { posts.push(b); return { status: 201, body: job({ id: "ftjob-adm" }) }; });
    mount("/fine-tuning/new?dataset=ds-sql");
    const base = await screen.findByLabelText("Base model") as HTMLSelectElement;
    await within(base).findByRole("option", { name: "smollm2-135m" });
    fireEvent.change(base, { target: { value: "smollm2-135m" } });
    fireEvent.click(screen.getByLabelText("Never stop this job for a deployment"));
    fireEvent.click(screen.getByRole("button", { name: "Start training" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].preemptible).toBe(false);
  });

  it("FY-WEB-1408 Create again fills the form from a job and sends the same request", async () => {
    const posts: Record<string, unknown>[] = [];
    const ran = { n_epochs: 4, batch_size: 2, learning_rate_multiplier: 0.5, lora_rank: 32, lora_alpha: 8, lora_dropout: 0.1 };   // not lab-cpu's defaults
    formServer(OPA, (b) => { posts.push(b); return { status: 201, body: job({ id: "ftjob-again" }) }; },
      (url) => (url === "/api/training/jobs/ftjob-aaa111" ? { status: 200, body: job({ status: "succeeded", validation_file: "ds-valid", trainer: "lab-cpu", hyperparameters: ran }) } : undefined));
    mount("/fine-tuning/new?from=ftjob-aaa111");
    expect(await screen.findByText("The settings of sums, ready to change and start again.")).toBeTruthy();
    await waitFor(() => expect((screen.getByLabelText("Base model") as HTMLSelectElement).value).toBe("smollm2-135m"));
    expect((screen.getByLabelText("Epochs") as HTMLInputElement).value).toBe("4");
    await waitFor(() => expect((screen.getByLabelText("Trainer recipe") as HTMLSelectElement).value).toBe("lab-cpu"));
    expect((screen.getByLabelText("LoRA alpha") as HTMLInputElement).value).toBe("8");
    expect((screen.getByLabelText("Suffix") as HTMLInputElement).value).toBe("sums");
    fireEvent.click(screen.getByRole("button", { name: "Start training" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      model: "smollm2-135m", training_file: "ds-sql", validation_file: "ds-valid", trainer: "lab-cpu", suffix: "sums", seed: 7,
      method: { type: "supervised", supervised: { adapter: "lora", hyperparameters: ran } },
    });
  });
  it("FY-WEB-1448 Create again from a job whose datasets and base model were deleted leaves them out, says what is missing, and asks for them", async () => {
    // #647: the job's training and validation datasets are no longer in the list, its base no longer in the catalog
    const posts: Record<string, unknown>[] = [];
    formServer(OPA, (b) => { posts.push(b); return { status: 201, body: job({ id: "ftjob-again" }) }; },
      (url) => (url === "/api/training/jobs/ftjob-aaa111" ? { status: 200, body: job({ status: "succeeded", training_file: "ds-gone", validation_file: "ds-gone-valid", model: "qwen-gone" }) } : undefined));
    mount("/fine-tuning/new?from=ftjob-aaa111");
    const notice = (await screen.findByText("Some settings of that job were not filled in: what they name was deleted.")).closest(".notice") as HTMLElement;
    expect(within(notice).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Its training dataset was deleted. Choose another.",
      "Its validation dataset was deleted. Choose another, or none.",
      "Its base model qwen-gone is no longer in the catalog. Choose another.",
    ]);
    const train = screen.getByLabelText("Training dataset") as HTMLSelectElement;
    const base = screen.getByLabelText("Base model") as HTMLSelectElement;
    expect([train.value, (screen.getByLabelText("Validation dataset") as HTMLSelectElement).value, base.value]).toEqual(["", "", ""]);
    const offered = (sel: HTMLSelectElement) => Array.from(sel.options).map((o) => o.value);
    expect(offered(train)).toEqual(["", "ds-sql", "ds-valid"]);
    expect(offered(base)).toEqual(["", "smollm2-135m"]);
    expect((screen.getByLabelText("Suffix") as HTMLInputElement).value).toBe("sums");   // the rest is still filled in
    fireEvent.click(screen.getByRole("button", { name: "Start training" }));
    expect(await screen.findByText("Choose the dataset to train on.")).toBeTruthy();
    expect(screen.getByText("Choose the base model.")).toBeTruthy();
    expect(posts).toHaveLength(0);
    cleanup();
    vi.unstubAllGlobals();
    // nothing deleted: no notice
    formServer(OPA, () => ({ status: 201, body: job() }), (url) => (url === "/api/training/jobs/ftjob-aaa111" ? { status: 200, body: job({ status: "succeeded" }) } : undefined));
    mount("/fine-tuning/new?from=ftjob-aaa111");
    await waitFor(() => expect((screen.getByLabelText("Base model") as HTMLSelectElement).value).toBe("smollm2-135m"));
    expect((screen.getByLabelText("Training dataset") as HTMLSelectElement).value).toBe("ds-sql");
    expect(screen.queryByText(/were not filled in/)).toBeNull();
  });

  it("FY-WEB-1415 every hyperparameter has a plain hint; the advanced part is closed at first, says what is in it and what the recipe fixes", async () => {
    formServer(OPA, () => ({ status: 201, body: job() }));
    mount("/fine-tuning/new?dataset=ds-sql");
    await screen.findByRole("option", { name: "Forgeyard trainer (TRL + PEFT) · built in" });
    const hintOf = (label: string) => document.getElementById(screen.getByLabelText(label).id)!.closest(".field")!.querySelector(".field-hint")!.textContent;
    expect(hintOf("Epochs")).toMatch(/^How many times the model reads the whole dataset\. More epochs/);
    expect(hintOf("Batch size")).toMatch(/^How many examples it learns from before each update/);
    expect(hintOf("Learning rate multiplier")).toMatch(/^How big each update is/);
    expect(hintOf("LoRA rank")).toMatch(/^How much the adapter can learn/);
    expect(hintOf("LoRA alpha")).toMatch(/^How strongly the adapter changes the base model/);
    expect(hintOf("LoRA dropout")).toMatch(/^Randomly drops part of the adapter/);
    const adv = screen.getByText("Advanced settings").closest("details") as HTMLDetailsElement;
    expect(adv.open).toBe(false);
    expect(within(adv).getByText("recipe, batch size, learning rate, LoRA size, name and owner")).toBeTruthy();
    expect(within(adv).getByLabelText("Batch size")).toBeTruthy();
    expect(screen.getByText("Basics").closest("section")!.contains(screen.getByLabelText("Epochs"))).toBe(true);
    expect(within(adv).getByText(/^Set by the recipe Forgeyard trainer \(TRL \+ PEFT\): 4 examples go through the model at a time.*cut at 2,048 tokens.*every 15 minutes\.$/)).toBeTruthy();
    // A changed number says what the recipe would use; the hint stays.
    fireEvent.change(screen.getByLabelText("Batch size"), { target: { value: "8" } });
    expect(hintOf("Batch size")).toMatch(/ Recipe value: 16\.$/);
    fireEvent.change(screen.getByLabelText("Batch size"), { target: { value: "16" } });
    expect(hintOf("Batch size")).not.toMatch(/Recipe value/);
    expect(hintOf("Epochs")).not.toMatch(/Recipe value/);
    fireEvent.change(screen.getByLabelText("LoRA rank"), { target: { value: "8" } });
    expect((screen.getByLabelText("LoRA alpha") as HTMLInputElement).value).toBe("16");
    expect(hintOf("LoRA alpha")).not.toMatch(/Recipe value/);
    expect(screen.getByText(/^After you start: the job waits in the queue, runs when a GPU or CPU machine is free/)).toBeTruthy();
  });

  it("FY-WEB-1416 a problem in an advanced field, found here or by the server, opens the advanced part", async () => {
    formServer(OPA, () => ({ status: 422, body: { detail: { code: "invalid_hyperparameter", message: "lora_rank must be one of the ranks vLLM serves", param: "lora_rank" } } }));
    mount("/fine-tuning/new?dataset=ds-sql");
    const base = await screen.findByLabelText("Base model") as HTMLSelectElement;
    await within(base).findByRole("option", { name: "smollm2-135m" });
    fireEvent.change(base, { target: { value: "smollm2-135m" } });
    const adv = screen.getByText("Advanced settings").closest("details") as HTMLDetailsElement;
    fireEvent.change(screen.getByLabelText("Batch size"), { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "Start training" }));
    expect(await screen.findByText("A whole number from 1 to 256.")).toBeTruthy();
    expect(adv.open).toBe(true);
    adv.open = false;
    fireEvent(adv, new Event("toggle"));
    expect(adv.open).toBe(false);
    fireEvent.change(screen.getByLabelText("Batch size"), { target: { value: "8" } });
    fireEvent.click(screen.getByRole("button", { name: "Start training" }));
    expect(await screen.findAllByText("lora_rank must be one of the ranks vLLM serves")).toHaveLength(2);
    expect(adv.open).toBe(true);
    expect(screen.getByLabelText("LoRA rank").getAttribute("aria-invalid")).toBe("true");
  });

  it("FY-WEB-1417 the hints and the advanced part read in Chinese; a new job's page says what happens next", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    formServer(OPA, () => ({ status: 201, body: job({ id: "ftjob-new999", status: "queued", started_at: null }) }), (url) => {
      if (url === "/api/training/jobs/ftjob-new999") return { status: 200, body: job({ id: "ftjob-new999", status: "queued", started_at: null }) };
      if (url.startsWith("/api/training/jobs/ftjob-new999/events")) return { status: 200, body: list([ev(1, { message: "Job created." })]) };
      return undefined;
    });
    mount("/fine-tuning/new?dataset=ds-sql");
    const base = await screen.findByLabelText("基礎模型") as HTMLSelectElement;
    await within(base).findByRole("option", { name: "smollm2-135m" });
    expect(screen.getByText("整份資料集要讀幾遍。次數越多，模型越貼近你的範例；太多則會開始照抄訓練資料。")).toBeTruthy();
    expect(screen.getByText("進階設定")).toBeTruthy();
    expect((screen.getByLabelText("Epoch 數") as HTMLInputElement).value).toBe("3");
    fireEvent.change(base, { target: { value: "smollm2-135m" } });
    fireEvent.click(screen.getByRole("button", { name: "開始訓練" }));
    expect(await screen.findByText("已建立訓練工作。")).toBeTruthy();
    expect(screen.getByText(/^接下來：工作先在佇列中排隊/)).toBeTruthy();
    expect(screen.getByText("正在排隊，等有空的 GPU 或足夠記憶體的機器，輪到時會自動開始。")).toBeTruthy();
  });
});

describe("a job's page", () => {
  const jobServer = (user: Record<string, unknown>, j: TrainingJob, pages: JobEvent[][]) =>
    server(user, (url) => {
      if (url === `/api/training/jobs/${j.id}`) return { status: 200, body: j };
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
      if (url.startsWith(`/api/training/jobs/${j.id}/events?limit=100`)) {
        const after = new URL(url, "https://x").searchParams.get("after");
        const i = after ? pages.findIndex((p) => p[0] && Number(p[0].id.slice(8)) < Number(after.slice(8))) : 0;
        return { status: 200, body: list(pages[i] ?? [], i >= 0 && i < pages.length - 1) };
      }
      return undefined;
    });

  it("FY-WEB-1409 a running job draws its loss curve from every page of metrics events, with progress and the event log", async () => {
    const newest = [metric(9, 20, 0.85, 0.9), metric(8, 14, 0.93), ev(7, { message: "Back in the queue: the trainer was stopped; it resumes from step 10.", level: "warn" })];
    const older = [metric(6, 12, 1.5), metric(5, 1, 1.84), ev(4, { message: "Started on gpu-box (trl-lora cuda)." }), ev(1, { message: "Job created: LoRA on smollm2-135m with 40 examples." })];
    const fetch = jobServer(OPA, job(), [newest, older]);
    const { container } = mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByRole("heading", { name: "sums" })).toBeTruthy();
    expect(await screen.findByText(/Step 20 of 20/)).toBeTruthy();
    expect(fetch.mock.calls.some(([u]) => u === "/api/training/jobs/ftjob-aaa111/events?limit=100&after=ftevent-7")).toBe(true);
    const legend = await screen.findByRole("list", { name: "Loss legend" });
    expect(within(legend).getByText("Training loss")).toBeTruthy();
    expect(within(legend).getByText("0.85")).toBeTruthy();
    expect(within(legend).getByText("Validation loss")).toBeTruthy();
    expect(within(legend).getByText("0.9")).toBeTruthy();
    const [lossChart, lrChart] = container.querySelectorAll(".ft-chart");
    expect(lossChart.querySelectorAll(".lc-line path").length).toBe(1);   // training: four steps; validation: one point
    expect(lrChart.querySelectorAll(".lc-line path").length).toBe(1);
    const lossTable = screen.getAllByRole("table").find((x) => x.querySelector("caption")?.textContent === "Loss") as HTMLElement;
    const rows = within(lossTable).getAllByRole("row").slice(1).map((r) => r.querySelector("th")?.textContent);
    expect(rows).toEqual(["20", "14", "12", "1"]);
    expect(screen.getByText("Loss (lower is better)")).toBeTruthy();
    expect(screen.getAllByText("Training step")).toHaveLength(4);   // loss, learning rate, gradient norm, perplexity
    expect(screen.getByRole("list", { name: "Gradient norm legend" })).toBeTruthy();
    expect(screen.getByText(/^Loss measures how far the model's answers are from your examples/)).toBeTruthy();
    const lr = await screen.findByRole("list", { name: "Learning rate legend" });
    expect(within(lr).getByText("2.00e-4")).toBeTruthy();
    expect(screen.getByText("Training now. The chart below updates every few seconds.")).toBeTruthy();
    expect(screen.queryByText("Training job created.")).toBeNull();
    const log = screen.getByRole("heading", { name: "Events" }).closest("section") as HTMLElement;
    expect(within(log).getByText("Back in the queue: the trainer was stopped; it resumes from step 10.")).toBeTruthy();
    expect(within(log).getByText("warning")).toBeTruthy();
    expect(within(log).queryByText("Step 14/20, loss 0.93")).toBeNull();
    fireEvent.click(within(log).getByLabelText("Show step lines"));
    expect(within(log).getByText("Step 14/20, loss 0.93")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel job" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Deploy the adapter" })).toBeNull();
    expect(screen.getByText("Worked out when the job is placed on a machine.")).toBeTruthy();
  });

  it("FY-WEB-1436 token accuracy is charted as a percentage for training and validation, and perplexity as exp(loss); a job from an older agent has no accuracy chart", async () => {
    // #604: the trainer reports token accuracy (0 to 1); perplexity is worked out in the console, never stored.
    const acc = (seq: number, step: number, loss: number, a: number, valid: number | null = null, va: number | null = null) => {
      const e = metric(seq, step, loss, valid);
      return { ...e, data: { ...e.data, token_accuracy: a, valid_token_accuracy: va, tokens: step * 512 } } as JobEvent;
    };
    jobServer(OPA, job(), [[acc(9, 20, 0.85, 0.62, 0.9, 0.555), acc(8, 14, 0.93, 0.6), acc(6, 12, 1.5, 0.41), acc(5, 1, 1.84, 0.2)]]);
    mount("/fine-tuning/ftjob-aaa111");
    const accLegend = await screen.findByRole("list", { name: "Token accuracy legend" });
    expect(within(accLegend).getByText("Training")).toBeTruthy();
    expect(within(accLegend).getByText("62%")).toBeTruthy();
    expect(within(accLegend).getByText("Validation")).toBeTruthy();
    expect(within(accLegend).getByText("55.5%")).toBeTruthy();
    expect(screen.getByText("Share of next tokens guessed right (higher is better)")).toBeTruthy();
    const ppl = screen.getByRole("list", { name: "Perplexity legend" });
    expect(within(ppl).getByText("2.34")).toBeTruthy();   // exp(0.85)
    expect(within(ppl).getByText("2.46")).toBeTruthy();   // exp(0.9)
    cleanup();
    jobServer(OPA, job(), [[metric(9, 20, 0.85, 0.9), metric(8, 14, 0.93), metric(6, 12, 1.5)]]);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByRole("list", { name: "Perplexity legend" })).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Token accuracy legend" })).toBeNull();
  });

  it("FY-WEB-1410 a succeeded job links its adapter to the catalog and the deploy form, and shows its estimate", async () => {
    const j = job({ status: "succeeded", fine_tuned_model: "smollm2-135m-sums-aaa111", finished_at: NOW - 30, trained_tokens: 2882,
      hyperparameters: { n_epochs: 2, batch_size: 4, learning_rate_multiplier: 1, lora_rank: 8, lora_alpha: 16, lora_dropout: 0.05 },
      estimate: { device: "cpu", amount: 3 * 1024 ** 3, variant: "cpu", parts: [{ label: "Base weights", bytes: 2 * 1024 ** 3, detail: "float32 on a CPU" }, { label: "Overhead", bytes: 1024 ** 3, detail: null }] } });
    const noRate = ev(4, { type: "metrics", data: { step: 20, total_steps: 20, train_loss: 0.85, valid_loss: null } });
    jobServer(OPA, j, [[ev(5, { message: "The job has finished: the adapter is in the catalog as smollm2-135m-sums-aaa111." }), noRate, metric(3, 10, 1.1)]]);
    mount("/fine-tuning/ftjob-aaa111");
    const deploy = await screen.findByRole("link", { name: "Deploy the adapter" });
    expect(deploy.getAttribute("href")).toBe("/serving/deploy?model=smollm2-135m&adapter=smollm2-135m-sums-aaa111");
    expect(screen.getByRole("link", { name: "Create again" }).getAttribute("href")).toBe("/fine-tuning/new?from=ftjob-aaa111");
    expect(screen.queryByRole("button", { name: "Cancel job" })).toBeNull();
    const catalogLinks = screen.getAllByRole("link", { name: "smollm2-135m-sums-aaa111" }).map((a) => a.getAttribute("href"));
    expect(new Set(catalogLinks)).toEqual(new Set(["/models/smollm2-135m-sums-aaa111"]));
    const est = screen.getByRole("heading", { name: "Memory estimate" }).closest("section") as HTMLElement;
    expect(within(est).getByText("3 GiB")).toBeTruthy();
    expect(within(est).getByText("Base weights")).toBeTruthy();
    expect(within(est).getByText("float32 on a CPU")).toBeTruthy();
    expect(screen.getByText("2,882")).toBeTruthy();
    expect(screen.getByRole("list", { name: "Loss legend" })).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Learning rate legend" })).toBeNull();   // one rate is no line
    expect(screen.queryByText("Auto values become numbers when the job starts.")).toBeNull();
    expect(screen.getByText("Finished. The adapter is on the Models page, ready to deploy.")).toBeTruthy();
  });

  it("FY-WEB-1411 a failed job shows its error code and the trainer's message; a queued one says why it waits", async () => {
    jobServer(OPA, job({ status: "failed", finished_at: NOW, error: { code: "training_failed", message: "exited with code 1\nTraceback: CUDA out of memory", param: null } }), [[ev(3, { level: "error", message: "Failed: exited with code 1" })]]);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByText("The job failed (training_failed).")).toBeTruthy();
    expect(screen.getByText(/CUDA out of memory/, { selector: "pre" })).toBeTruthy();
    expect(screen.getByText("No loss values were reported.")).toBeTruthy();
    // #647: the error box is above the status line, and the hint says so
    expect(screen.getByText("Stopped because of an error; the message above says why.")).toBeTruthy();
    expect(screen.getByText("The job failed (training_failed).").compareDocumentPosition(screen.getByText(/the message above says why/)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    cleanup();
    vi.unstubAllGlobals();
    jobServer(OPA, job({ status: "queued", started_at: null }), [[ev(2, { message: "Waiting for a machine: lab: needs 2 free GPUs", data: { code: "waiting", reason: "lab: needs 2 free GPUs" } }), ev(1, { message: "Job created." })]]);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findAllByText("Waiting for a machine: lab: needs 2 free GPUs")).toHaveLength(2);
    // #647: the notice gives the real reason, so the general hint steps aside
    expect(screen.queryByText("Waiting in line for a machine with a free GPU or enough memory. It starts on its own.")).toBeNull();
    expect(screen.getByText(/^The chart fills in once the trainer logs its first step/)).toBeTruthy();
    expect(screen.getByText("Auto values become numbers when the job starts.")).toBeTruthy();
  });

  it("FY-WEB-1447 the time a job trained counts only its runs: Trained so far while it runs or waits again, Training time once finished", async () => {
    // #647: a job that ran 6 minutes, failed, sat and was retried; the server's run_seconds is 360 (not the hours it sat)
    const shown = async (j: TrainingJob) => {
      jobServer(OPA, j, [[]]);
      mount("/fine-tuning/ftjob-aaa111");
      const key = (await screen.findByRole("region", { name: "About this job" })).querySelector('[data-key="time"]') as HTMLElement;
      const got = [key.querySelector(".k")!.textContent, key.querySelector(".v")!.textContent];
      cleanup();
      vi.unstubAllGlobals();
      return got;
    };
    expect(await shown(job({ status: "queued", started_at: NOW - 86400, run_seconds: 360 }))).toEqual(["Trained so far", "6 min 00 s"]);
    expect(await shown(job({ status: "queued", started_at: null, run_seconds: null }))).toEqual(["Trained so far", "—"]);
    expect(await shown(job({ status: "running", started_at: NOW - 86400, run_seconds: 425 }))).toEqual(["Trained so far", "7 min 05 s"]);
    expect(await shown(job({ status: "failed", started_at: NOW - 86400, finished_at: NOW, run_seconds: 1147 }))).toEqual(["Training time", "19 min 07 s"]);
  });

  it("FY-WEB-1449 a queued job's hint gives way to the real reason: the training window, the machine with its checkpoint; with no reason yet it says it waits in line", async () => {
    const LINE = "Waiting in line for a machine with a free GPU or enough memory. It starts on its own.";
    const windowWait = ev(3, { message: "Waiting for the training window: it opens at 22:00 (UTC).", data: { code: "window_waiting", opens: "22:00", tz: "UTC" } });
    jobServer(OPA, job({ status: "queued", started_at: null }), [[windowWait, ev(2, { message: "Job created.", data: { code: "created" } })]]);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findAllByText("Waiting for the training window: it opens at 22:00 (UTC).")).toHaveLength(2);   // notice + event
    expect(screen.queryByText(LINE)).toBeNull();
    cleanup();
    vi.unstubAllGlobals();
    // retried, waiting for the machine that holds its checkpoint: the panel says so (an operator sees it), no hint
    const holder = ev(4, { message: "Waiting for gpu-box, which holds its checkpoint at step 49: it is offline.", data: { code: "checkpoint_waiting", machine: "gpu-box", step: 49, online: false, until: null, reason: null } });
    jobServer(OPA, job({ status: "queued", checkpoint: { step: 49, machine: "gpu-box", online: false, kept_until: null } }), [[holder]]);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByRole("heading", { name: "Waiting for gpu-box" })).toBeTruthy();
    expect(screen.queryByText(LINE)).toBeNull();
    cleanup();
    vi.unstubAllGlobals();
    // just retried, no waiting event yet: the newest message is not a reason, so the general hint shows and no notice
    jobServer(OPA, job({ status: "queued" }), [[ev(5, { message: "Retried by opa; it resumes from step 49 on gpu-box.", data: { code: "retried", by: "opa", resume_step: 49, machine: "gpu-box" } })]]);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByText(LINE)).toBeTruthy();
    expect(screen.getAllByText("Retried by opa; it resumes from step 49 on gpu-box.")).toHaveLength(1);   // the event only
  });

  it("FY-WEB-1462 the loss key says Latest while the job runs or waits and Final once it is over, from the current attempt only; in Chinese too", async () => {
    // #663: after a start over the page showed the dropped attempt's loss (0.110) as "Final training loss" next to step 1
    const shown = async (j: TrainingJob, evs: JobEvent[]) => {
      jobServer(OPA, j, [evs]);
      mount("/fine-tuning/ftjob-aaa111");
      const key = (await screen.findByRole("region", { name: /About this job|這次訓練/ })).querySelector('[data-key="loss"]') as HTMLElement;
      const got = [key.querySelector(".k")!.textContent, key.querySelector(".v")!.textContent];
      cleanup();
      vi.unstubAllGlobals();
      return got;
    };
    const started = (seq: number) => ev(seq, { message: "Started on lab.", data: { code: "started", machine: "lab" } });
    const first = [started(1), metric(2, 930, 0.2), metric(3, 931, 0.11)];
    const over = ev(4, { message: "Started over by opa.", data: { code: "restarted", by: "opa", dropped_step: 931 } });
    // running, its new attempt at step 1: its own loss, never the dropped 0.110
    expect(await shown(job({ status: "running" }), [...first, over, started(5), metric(6, 1, 2.5)])).toEqual(["Latest training loss", "2.500"]);
    // started over, the new attempt has not logged a step yet: no loss
    expect(await shown(job({ status: "running" }), [...first, over, started(5)])).toEqual(["Latest training loss", "—"]);
    // started over and back in the queue, not placed yet: no loss either
    expect(await shown(job({ status: "queued" }), [...first, over])).toEqual(["Latest training loss", "—"]);
    // queued between two attempts of the same run (stopped by the window, resumes from its checkpoint): the last attempt's
    expect(await shown(job({ status: "queued" }), first)).toEqual(["Latest training loss", "0.110"]);
    // a retry with no checkpoint left starts from step 0: the failed attempt's loss is not the new one's
    const fresh = ev(7, { message: "Retried by opa; no checkpoint left, it starts from step 0.", data: { code: "retried", by: "opa", resume_step: null } });
    expect(await shown(job({ status: "queued" }), [...first, fresh])).toEqual(["Latest training loss", "—"]);
    expect(await shown(job({ status: "succeeded", finished_at: NOW }), [...first, over, started(5), metric(6, 20, 0.3, 0.42)])).toEqual(["Final loss (training / validation)", "0.300 / 0.420"]);
    localStorage.setItem(LANG_KEY, "zh-TW");
    expect(await shown(job({ status: "running" }), [started(5), metric(6, 1, 2.5, 2.75)])).toEqual(["目前的 loss（訓練／驗證）", "2.500 / 2.750"]);
    expect(await shown(job({ status: "running" }), [started(5), metric(6, 1, 2.5)])).toEqual(["目前的訓練 loss", "2.500"]);
  });

  it("FY-WEB-1463 a job holding a checkpoint while the training window is closed names the window, with the checkpoint panel below it; in Chinese too", async () => {
    // #664: the checkpoint panel hid the window notice; the newest event and the API said the reason was the window
    const holderJob = job({ status: "queued", checkpoint: { step: 49, machine: "gpu-box", online: true, kept_until: null } });
    const windowWait = ev(6, { message: "Waiting for the training window: it opens at 22:00 (UTC).", data: { code: "window_waiting", opens: "22:00", tz: "UTC" } });
    jobServer(OPA, holderJob, [[windowWait, ev(5, { message: "Back in the queue: the training window closed; it resumes from step 49.", data: { code: "requeued", why: "window_closed", resume_step: 49 } })]]);
    mount("/fine-tuning/ftjob-aaa111");
    const panel = (await screen.findByRole("heading", { name: "Waiting for gpu-box" })).closest("section") as HTMLElement;
    const notice = screen.getAllByText("Waiting for the training window: it opens at 22:00 (UTC).")[0];
    expect(screen.getAllByText("Waiting for the training window: it opens at 22:00 (UTC).")).toHaveLength(2);   // notice + event
    expect(notice.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();   // the reason first
    expect(within(panel).getByRole("button", { name: "Start over on any machine" })).toBeTruthy();
    cleanup();
    vi.unstubAllGlobals();
    // the machine is the reason: the panel says it, and no notice repeats it
    const holderWait = ev(7, { message: "Waiting for gpu-box, which holds its checkpoint at step 49.", data: { code: "checkpoint_waiting", machine: "gpu-box", step: 49, online: true, until: null, reason: null } });
    jobServer(OPA, holderJob, [[holderWait]]);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByRole("heading", { name: "Waiting for gpu-box" })).toBeTruthy();
    expect(screen.getAllByText("Waiting for gpu-box, which holds its checkpoint at step 49.")).toHaveLength(1);   // the event only
    cleanup();
    vi.unstubAllGlobals();
    localStorage.setItem(LANG_KEY, "zh-TW");
    jobServer(OPA, holderJob, [[windowWait]]);
    mount("/fine-tuning/ftjob-aaa111");
    const zhPanel = (await screen.findByRole("heading", { name: "等待 gpu-box" })).closest("section") as HTMLElement;
    const zhNotice = screen.getAllByText(/^等待訓練時段/)[0];
    expect(zhNotice.compareDocumentPosition(zhPanel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("FY-WEB-1450 a succeeded job whose adapter was deleted says so instead of pointing to the Models page; a queued job's run time reads in Chinese", async () => {
    jobServer(OPA, job({ status: "succeeded", fine_tuned_model: null, finished_at: NOW - 30, run_seconds: 120 }), [[]]);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByText("Finished. Its adapter has since been removed from the catalog.")).toBeTruthy();
    expect(screen.queryByText("Finished. The adapter is on the Models page, ready to deploy.")).toBeNull();
    expect(screen.queryByRole("link", { name: "Deploy the adapter" })).toBeNull();
    cleanup();
    vi.unstubAllGlobals();
    localStorage.setItem(LANG_KEY, "zh-TW");
    jobServer(OPA, job({ status: "queued", run_seconds: 360 }), [[]]);
    mount("/fine-tuning/ftjob-aaa111");
    const key = (await screen.findByRole("region", { name: "這次訓練" })).querySelector('[data-key="time"]') as HTMLElement;
    expect(key.querySelector(".k")!.textContent).toBe("目前已訓練");
  });

  it("FY-WEB-1412 an unknown job shows the server's answer", async () => {
    server(OPA, (url) => (url.startsWith("/api/training/jobs/ftjob-none") ? { status: 404, body: { detail: { code: "job_not_found", message: "No such training job." } } } : undefined));
    mount("/fine-tuning/ftjob-none");
    expect(await screen.findByText("No such training job.")).toBeTruthy();
  });
});

describe("in Traditional Chinese", () => {
  it("FY-WEB-1413 the jobs list and a job's page read in Chinese", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    server(OPA, (url) => {
      if (url === "/api/training/jobs") return { status: 200, body: list([job()]) };
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
      return undefined;
    });
    mount("/fine-tuning");
    expect(await screen.findByRole("heading", { name: "微調" })).toBeTruthy();
    expect(await screen.findByText("執行中")).toBeTruthy();
    expect(screen.getByRole("tab", { name: "資料集" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "建立訓練工作" })).toBeTruthy();
  });
});

describe("the loss curve's numbers", () => {
  it("FY-WEB-1414 a step reported again after a resume keeps its newest values, its evaluation line adds the validation loss; ticks go below 1", () => {
    // Newest first, as the page holds them: step 10 again after a resume (event 9 over event 3), and step 12's
    // evaluation line (event 11, no training loss) beside its training line (event 10), then step 12's training line
    // again after a resume (event 12, no validation loss: the evaluation's value stays); step 10's evaluation line comes
    // last (event 13, no training loss: the training value stays).
    const evalLine = ev(11, { type: "metrics", data: { step: 12, total_steps: 20, train_loss: null, valid_loss: 0.65 } });
    const eval10 = ev(13, { type: "metrics", data: { step: 10, total_steps: 20, train_loss: null, valid_loss: 0.8 } });
    const pts = lossPoints([eval10, metric(12, 12, 0.55), evalLine, metric(10, 12, 0.6), metric(9, 10, 0.7), ev(4), metric(3, 10, 1.1), metric(2, 5, 1.5)]);
    expect(pts).toEqual([{ step: 5, train: 1.5, valid: null, lr: 0.0002, grad: 1, epoch: 0.5 }, { step: 10, train: 0.7, valid: 0.8, lr: 0.0002, grad: 1, epoch: 1 },
      { step: 12, train: 0.55, valid: 0.65, lr: 0.0002, grad: 1, epoch: 1.2 }]);
    expect(lossTicks(0.08, 4)).toEqual([0, 0.02, 0.04, 0.06, 0.08]);
    expect(lossTicks(1.84, 4)).toEqual([0, 0.5, 1, 1.5, 2]);
    expect(lossTicks(0)).toEqual([0, 1]);
  });
});

describe("the charts' controls (as in Weights & Biases)", () => {
  it("FY-WEB-1418 smoothing is a debiased exponential moving average; 0 leaves the values; a missing value stays missing", () => {
    // By hand, weight 0.5: k=1 last 0.5, shown 0.5/0.5 = 1; k=2 last 0.25+1 = 1.25, shown 1.25/0.75 = 1.6667;
    // k=3 last 0.625+1.5 = 2.125, shown 2.125/0.875 = 2.428571.
    const got = smooth([1, 2, 3], 0.5);
    expect(got[0]).toBeCloseTo(1, 6);
    expect(got[1]).toBeCloseTo(5 / 3, 6);
    expect(got[2]).toBeCloseTo(2.125 / 0.875, 6);
    // [2, null, 4]: k=1 last 1, shown 2; the gap stays; k=2 last 0.5+2 = 2.5, shown 2.5/0.75 = 3.3333.
    const gap = smooth([2, null, 4], 0.5);
    expect(gap[0]).toBeCloseTo(2, 6);
    expect(gap[1]).toBeNull();
    expect(gap[2]).toBeCloseTo(10 / 3, 6);
    expect(smooth([3, 1, 2], 0)).toEqual([3, 1, 2]);
    expect(rangeTicks(3, 17, 5)).toEqual([5, 10, 15]);
    expect(rangeTicks(0.25, 1.1, 4)).toEqual([0.5, 1]);   // 0.2125 a tick rounds up to 0.5
  });

  const steps = [metric(6, 4, 1.2, 1.3), metric(5, 3, 0.8), metric(4, 2, 1.6, 1.7), metric(3, 1, 2.0)];
  const chartPage = () => {
    server(OPA, (url) => {
      if (url === "/api/training/jobs/ftjob-aaa111") return { status: 200, body: job() };
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
      if (url.startsWith("/api/training/jobs/ftjob-aaa111/events")) return { status: 200, body: list(steps) };
      return undefined;
    });
    return mount("/fine-tuning/ftjob-aaa111");
  };
  const lossPanel = () => screen.getByRole("heading", { name: "Loss", level: 3 }).closest("section") as HTMLElement;

  it("FY-WEB-1419 the smoothing slider smooths every line, keeps the raw one faint behind, and the tooltip shows both", async () => {
    const { container } = chartPage();
    const legend = await screen.findByRole("list", { name: "Loss legend" });
    expect(within(legend).getByText("1.2")).toBeTruthy();   // raw: the newest training loss (step 4)
    expect(container.querySelectorAll(".mc-raw").length).toBe(0);
    expect(screen.getByText("off")).toBeTruthy();
    const plain = within(lossPanel()).getByRole("group", { name: /^Loss by step/ });
    fireEvent.focus(plain);
    fireEvent.keyDown(plain, { key: "ArrowLeft" });   // step 3 without smoothing: the raw value alone
    expect(within(lossPanel().querySelector(".lc-tip") as HTMLElement).getByText("0.8")).toBeTruthy();
    fireEvent.blur(plain);
    fireEvent.change(screen.getByLabelText("Smoothing"), { target: { value: "0.5" } });
    // Training loss 2.0, 1.6, 0.8, 1.2 at weight 0.5: last 1, 1.3, 1.05, 1.125; shown 2, 1.7333, 1.2, 1.2 (1.125 / 0.9375).
    expect(within(legend).getByText("1.2")).toBeTruthy();
    // Validation loss 1.7, 1.3: last 0.85, 1.075; shown 1.7, 1.4333.
    expect(within(legend).getByText("1.4333")).toBeTruthy();
    expect(lossPanel().querySelectorAll(".mc-raw").length).toBe(2);
    const plot = within(lossPanel()).getByRole("group", { name: /^Loss by step/ });
    fireEvent.focus(plot);
    fireEvent.keyDown(plot, { key: "ArrowLeft" });   // step 3: training 0.8 raw, 1.2 smoothed
    const tip = lossPanel().querySelector(".lc-tip") as HTMLElement;
    expect(within(tip).getByText("Step 3 · epoch 0.3")).toBeTruthy();
    expect(within(tip).getByText("1.2 (0.8)")).toBeTruthy();
    expect(within(tip).getByText("—")).toBeTruthy();   // no validation loss at step 3
  });

  it("FY-WEB-1420 a legend item hides and shows its line; the x axis switches between step and epoch", async () => {
    chartPage();
    const legend = await screen.findByRole("list", { name: "Loss legend" });
    const valid = within(legend).getByRole("button", { name: /Validation loss/ });
    expect(valid.getAttribute("aria-pressed")).toBe("true");
    expect(lossPanel().querySelectorAll('[data-series="valid"]').length).toBe(1);
    fireEvent.click(valid);
    expect(valid.getAttribute("aria-pressed")).toBe("false");
    expect(lossPanel().querySelectorAll('[data-series="valid"]').length).toBe(0);
    expect(lossPanel().querySelectorAll('[data-series="train"]').length).toBe(1);
    fireEvent.click(valid);
    expect(lossPanel().querySelectorAll('[data-series="valid"]').length).toBe(1);
    expect(within(lossPanel()).getByText("Training step")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Epoch" }));
    expect(screen.getByRole("button", { name: "Epoch" }).getAttribute("aria-pressed")).toBe("true");
    expect(within(lossPanel()).getByText("Epoch")).toBeTruthy();
    expect(within(lossPanel()).queryByText("Training step")).toBeNull();
  });

  it("FY-WEB-1427 with a line hidden, its own steps are no longer stops: the crosshair lands where a shown line has a value", async () => {
    const evalOnly = ev(9, { type: "metrics", data: { step: 3, total_steps: 20, train_loss: null, valid_loss: 0.9, epoch: 0.3 } });
    server(OPA, (url) => {
      if (url === "/api/training/jobs/ftjob-aaa111") return { status: 200, body: job() };
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
      if (url.startsWith("/api/training/jobs/ftjob-aaa111/events")) return { status: 200, body: list([evalOnly, metric(8, 2, 1.6), metric(7, 1, 2.0)]) };
      return undefined;
    });
    mount("/fine-tuning/ftjob-aaa111");
    const legend = await screen.findByRole("list", { name: "Loss legend" });
    const rows = () => lossPanel().querySelectorAll(".lc-table tbody tr").length;
    expect(rows()).toBe(3);
    fireEvent.click(within(legend).getByRole("button", { name: /Validation loss/ }));
    expect(rows()).toBe(2);
    const plot = within(lossPanel()).getByRole("group", { name: /^Loss by step/ });
    fireEvent.focus(plot);   // the newest stop: step 2, where the training loss is
    const tip = lossPanel().querySelector(".lc-tip") as HTMLElement;
    expect(within(tip).getByText("Step 2 · epoch 0.2")).toBeTruthy();
    expect(within(tip).getByText("1.6")).toBeTruthy();
  });

  it("FY-WEB-1421 dragging across a chart zooms into that range; Reset zoom and a double click go back", async () => {
    chartPage();
    await screen.findByRole("list", { name: "Loss legend" });
    const hit = lossPanel().querySelector(".mc-hit") as SVGRectElement;
    hit.getBoundingClientRect = () => ({ left: 0, width: 400, top: 0, height: 100, right: 400, bottom: 100, x: 0, y: 0, toJSON: () => ({}) });
    const rows = () => lossPanel().querySelectorAll(".lc-table tbody tr").length;
    expect(rows()).toBe(4);
    expect(within(lossPanel()).queryByRole("button", { name: "Reset zoom" })).toBeNull();
    // The axis runs 0-20 (total steps): 0-200 px of 400 is steps 0-10, which hold all four; 0-80 px is 0-4.
    fireEvent.pointerDown(hit, { clientX: 0, pointerId: 1 });
    fireEvent.pointerMove(hit, { clientX: 3, pointerId: 1 });
    fireEvent.pointerUp(hit, { clientX: 3, pointerId: 1 });   // shorter than 8 px: a click, no zoom
    expect(within(lossPanel()).queryByRole("button", { name: "Reset zoom" })).toBeNull();
    fireEvent.pointerDown(hit, { clientX: 0, pointerId: 1 });
    fireEvent.pointerMove(hit, { clientX: 50, pointerId: 1 });
    fireEvent.pointerUp(hit, { clientX: 50, pointerId: 1 });   // steps 0 to 2.5: steps 1 and 2
    expect(rows()).toBe(2);
    fireEvent.click(within(lossPanel()).getByRole("button", { name: "Reset zoom" }));
    expect(rows()).toBe(4);
    expect(within(lossPanel()).queryByRole("button", { name: "Reset zoom" })).toBeNull();
    fireEvent.pointerDown(hit, { clientX: 100, pointerId: 1 });
    fireEvent.pointerUp(hit, { clientX: 70, pointerId: 1 });    // right to left works too: steps 3.5 to 5: step 4
    expect(rows()).toBe(1);
    fireEvent.doubleClick(hit);
    expect(rows()).toBe(4);
  });

  it("FY-WEB-1422 in Chinese, the server's events, the estimate's parts, the built-in recipe and the hyperparameters' hints read in Chinese", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    const est: NonNullable<TrainingJob["estimate"]> = { device: "cpu", amount: 3 * 1024 ** 3, variant: "cpu", parts: [
      { label: "Base weights", bytes: 2 * 1024 ** 3, detail: "0.13 B parameters in float32", key: "weights_cpu", vars: { params: 134515008 } },
      { label: "Overhead", bytes: 1024 ** 3, detail: "the trainer's runtime and allocator", key: "overhead", vars: {} },
      { label: "Something new", bytes: 1024, detail: "an older or newer server's part", key: null, vars: {} },
    ] };
    const j = job({ status: "succeeded", fine_tuned_model: "smollm2-135m-sums-aaa111", finished_at: NOW, estimate: est,
      hyperparameters: { n_epochs: 2, batch_size: 4, learning_rate_multiplier: 1, lora_rank: 8, lora_alpha: 16, lora_dropout: 0.05 } });
    const evs = [
      ev(8, { level: "warn", message: "Back in the queue: it is held; it resumes from step 6.", data: { code: "requeued", why: "held", resume_step: 6 } }),
      ev(7, { level: "warn", message: "Stopping: team ml trains 20:00-08:00 (Asia/Taipei); ...", data: { code: "hold_stopping", stopped_for: "hold", reason: "team ml trains 20:00-08:00 (Asia/Taipei)", resume_step: 4 } }),
      ev(6, { message: "The job has finished: the adapter is in the catalog as smollm2-135m-sums-aaa111.", data: { code: "finished", model: "smollm2-135m-sums-aaa111", model_id: 9 } }),
      ev(5, { level: "warn", message: "Back in the queue: a deployment needed its machine; it resumes from step 10.", data: { code: "requeued", why: "deployment", resume_step: 10 } }),
      ev(4, { message: "Started on gpu-box (trl-lora cuda, GPU #1, #4).", data: { code: "started", machine: "gpu-box", trainer: "trl-lora", variant: "cuda", gpus: [1, 4], resume_step: null } }),
      ev(3, { message: "Something an older server said." }),
      ev(1, { message: "Job created: LoRA on smollm2-135m with 40 examples.", data: { code: "created", method: "lora", base: "smollm2-135m", rows: 40 } }),
    ];
    server(OPA, (url) => {
      if (url === "/api/training/jobs/ftjob-aaa111") return { status: 200, body: j };
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
      if (url.startsWith("/api/training/jobs/ftjob-aaa111/events")) return { status: 200, body: list(evs) };
      return undefined;
    });
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByText("已建立工作：在 smollm2-135m 上用 LoRA 訓練，共 40 筆範例。")).toBeTruthy();
    expect(screen.getByText("已在 gpu-box 開始（trl-lora cuda，GPU #1, #4）。")).toBeTruthy();
    expect(screen.getByText("回到佇列：有部署需要它的機器，從第 10 步接續。")).toBeTruthy();
    expect(screen.getByText("工作已完成：adapter 已加進目錄，名稱是 smollm2-135m-sums-aaa111。")).toBeTruthy();
    expect(screen.getByText("Something an older server said.")).toBeTruthy();   // no code: as the server wrote it
    expect(screen.getByText("停止中：team ml trains 20:00-08:00 (Asia/Taipei)；工作回到佇列，不再暫緩時繼續，從第 4 步接續。")).toBeTruthy();   // #582
    expect(screen.getByText("回到佇列：它被暫緩，從第 6 步接續。")).toBeTruthy();
    const box = screen.getByRole("heading", { name: "記憶體估算" }).closest("section") as HTMLElement;
    expect(within(box).getByText("基礎模型權重")).toBeTruthy();
    expect(within(box).getByText("0.13 B 個參數，float32")).toBeTruthy();
    expect(within(box).getByText("額外開銷")).toBeTruthy();
    expect(within(box).getByText("Something new")).toBeTruthy();
    const hp = screen.getByRole("heading", { name: "超參數" }).closest("section") as HTMLElement;
    expect(within(hp).getByText("整份資料集要讀幾遍。次數越多，模型越貼近你的範例；太多則會開始照抄訓練資料。")).toBeTruthy();
    expect(hp.querySelectorAll(".ft-hp-hint").length).toBe(6);
  });

  it("FY-WEB-1428 the job page says what the job is first (its result, base and method, final loss and how long it took), with every setting one click away, then the curves", async () => {
    // #602 (Tony, 2026-12-27): opening a job showed the chart before anything said what the job was; layout B chosen.
    localStorage.setItem(LANG_KEY, "zh-TW");
    const j = job({ status: "succeeded", fine_tuned_model: "smollm2-135m-sums-aaa111", started_at: NOW - 150, finished_at: NOW, trained_tokens: 20880, run_seconds: 150 });
    const evs = [metric(7, 12, 0.19, 1.4377), metric(6, 12, 1.5), metric(5, 1, 1.84)];
    server(OPA, (url) => {
      if (url === "/api/training/jobs/ftjob-aaa111") return { status: 200, body: j };
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
      if (url.startsWith("/api/training/jobs/ftjob-aaa111/events")) return { status: 200, body: list(evs) };
      return undefined;
    });
    mount("/fine-tuning/ftjob-aaa111");
    const summary = await screen.findByRole("region", { name: "這次訓練" });
    const chart = screen.getByRole("heading", { name: "訓練曲線" }).closest("section") as HTMLElement;
    expect(summary.compareDocumentPosition(chart) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();   // summary above the curves
    const key = (k: string) => summary.querySelector(`[data-key="${k}"]`) as HTMLElement;
    expect(within(key("result")).getByText("smollm2-135m-sums-aaa111")).toBeTruthy();
    expect(key("base").textContent).toContain("LoRA");
    expect(within(key("loss")).getByText("最後的 loss（訓練／驗證）")).toBeTruthy();
    expect(key("loss").textContent).toContain("0.190 / 1.438");
    expect(within(key("time")).getByText("訓練時間")).toBeTruthy();
    expect(within(key("time")).getByText("2 分 30 秒")).toBeTruthy();
    // every setting, in four groups, behind "完整設定"
    const more = within(summary).getByText("完整設定").closest("details") as HTMLElement;
    expect(within(more).getAllByRole("heading", { level: 3, hidden: true }).map((h) => h.textContent)).toEqual(["模型", "資料", "方法", "時間與建立者"]);
    expect(within(more.querySelector('[data-group="data"]') as HTMLElement).getByText("20,880")).toBeTruthy();
    // the explanation of loss comes before the charts, so a reader knows what they look at
    const help = within(chart).getByText(/Loss 代表模型的回答/);
    expect(help.compareDocumentPosition(chart.querySelector("svg") as Element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("FY-WEB-1429 a running job says how long it has run so far; durations read in seconds, minutes, or hours", () => {
    // #647, #663: the time is the server's run_seconds (the spans the job trained); "Training time" once it is over
    expect(jobDuration({ status: "queued", run_seconds: null })).toEqual({ seconds: null, label: "trainedSoFar" });
    expect(jobDuration({ status: "running", run_seconds: 3725 })).toEqual({ seconds: 3725, label: "trainedSoFar" });
    expect(jobDuration({ status: "succeeded", run_seconds: 45 })).toEqual({ seconds: 45, label: "trainingTime" });
    const en = (k: string, v?: Record<string, string>) => `${k}:${JSON.stringify(v)}`;
    expect(durationText(en as never, 45)).toBe('training.duration.s:{"s":"45"}');
    expect(durationText(en as never, 150)).toBe('training.duration.m:{"m":"2","s":"30"}');
    expect(durationText(en as never, 3725)).toBe('training.duration.h:{"h":"1","m":"02"}');
  });

  it("FY-WEB-1423 the built-in recipe's title and description are in Chinese; a custom recipe keeps its own words", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    server(OPA, (url) => {
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
      if (url === "/api/models") return { status: 200, body: CATALOG };
      if (url === "/api/training/trainers") return { status: 200, body: list([TRAINERS.data[0], { ...(TRAINERS.data[1] as Record<string, unknown>), description: "Our own CPU recipe." }]) };
      return undefined;
    });
    mount("/fine-tuning/new?dataset=ds-sql");
    expect(await screen.findByRole("option", { name: "Forgeyard 訓練程式（TRL + PEFT） · 內建" })).toBeTruthy();
    expect(screen.getByText(/^用 TRL 和 PEFT 對文字對話模型做 LoRA 與 QLoRA 微調/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("訓練配方"), { target: { value: "lab-cpu" } });
    expect(screen.getByText("Our own CPU recipe.")).toBeTruthy();
    expect(screen.getByRole("option", { name: "Lab CPU" })).toBeTruthy();
  });
});

describe("the training window", () => {
  const OPENS = Date.UTC(2026, 11, 27, 12, 0) / 1000;   // 20:00 in Asia/Taipei
  const page = (user: Record<string, unknown>, first: unknown, puts: unknown[] = [], answer?: Reply) => {
    let settings = first;   // what a GET answers: the last saved window
    return server(user, (url, init) => {
      if (url === "/api/training/jobs") return { status: 200, body: list([]) };
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [] } };
      if (url === "/api/training/settings" && init?.method === "PUT") {
        const b = JSON.parse(String(init.body));
        puts.push(b);
        if (answer) return answer;
        settings = { run_window: b.run_window, open: true, opens_at: null };
        return { status: 200, body: settings };
      }
      if (url === "/api/training/settings") return { status: 200, body: settings };
      return undefined;
    });
  };

  it("FY-WEB-1424 a closed window shows when training runs and when it opens; an open or absent window shows nothing", async () => {
    const win = { start: "20:00", end: "08:00", tz: "Asia/Taipei" };
    page(OPA, { run_window: win, open: false, opens_at: OPENS });
    mount("/fine-tuning");
    expect(await screen.findByText(/^Training runs between 20:00 and 08:00 \(Asia\/Taipei\); the window opens next at 20:00/)).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Training window" })).toBeNull();   // the setting is for admins
    for (const settings of [{ run_window: win, open: true, opens_at: null }, { run_window: null, open: true, opens_at: null }]) {
      cleanup();
      vi.unstubAllGlobals();
      page(OPA, settings);
      mount("/fine-tuning");
      expect(await screen.findByRole("region", { name: "No training jobs yet" })).toBeTruthy();
      expect(screen.queryByText(/^Training runs between/)).toBeNull();
    }
  });

  it("FY-WEB-1425 an admin sets the window from a quick pick and a time zone, sees it in words, saves it, and sees a refusal", async () => {
    const puts: unknown[] = [];
    page(OWNER, { run_window: null, open: true, opens_at: null }, puts);
    mount("/fine-tuning");
    const box = (await screen.findByRole("heading", { name: "Training window" })).closest("section") as HTMLElement;
    expect(within(box).getByText(/^Outside these hours no job starts; running jobs that can be paused save a checkpoint/)).toBeTruthy();
    expect(within(box).getByText("Training jobs may run at any time.")).toBeTruthy();
    expect((within(box).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(within(box).getByRole("button", { name: "Set hours" }));
    expect((within(box).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(within(box).getByRole("button", { name: "Any time" }));   // back to what is saved: nothing to save
    expect((within(box).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(within(box).getByRole("button", { name: "Set hours" }));
    fireEvent.click(within(box).getByRole("button", { name: "Small hours 00:00–06:00" }));
    fireEvent.change(within(box).getByLabelText("Time zone"), { target: { value: "UTC" } });
    expect(within(box).getByText(/^Training jobs run between 00:00 and 06:00 \(UTC\): 6 h a day\./)).toBeTruthy();
    fireEvent.click(within(box).getByRole("button", { name: "Save" }));
    expect(await within(box).findByText("Saved the training window.")).toBeTruthy();
    expect(puts).toEqual([{ run_window: { start: "00:00", end: "06:00", tz: "UTC" } }]);
    fireEvent.click(within(box).getByRole("button", { name: "Any time" }));
    fireEvent.click(within(box).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts).toHaveLength(2));
    expect(puts[1]).toEqual({ run_window: null });
    cleanup();
    vi.unstubAllGlobals();
    page(OWNER, { run_window: null, open: true, opens_at: null }, [],
      { status: 422, body: { detail: { code: "bad_run_window", message: "start and end must differ", field: "run_window" } } });
    mount("/fine-tuning");
    const again = (await screen.findByRole("heading", { name: "Training window" })).closest("section") as HTMLElement;
    fireEvent.click(within(again).getByRole("button", { name: "Set hours" }));
    fireEvent.click(within(again).getByRole("button", { name: "Save" }));
    expect(await within(again).findByText("start and end must differ")).toBeTruthy();
  });

  it("FY-WEB-1426 a job waiting for the window and one stopped by it read in Chinese", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    const evs = [
      ev(4, { message: "Waiting for the training window: it opens at 20:00 (Asia/Taipei).", data: { code: "window_waiting", opens: "20:00", tz: "Asia/Taipei", opens_at: "x" } }),
      ev(3, { level: "warn", message: "Back in the queue: the training window closed; it resumes from step 6.", data: { code: "requeued", why: "window_closed", resume_step: 6 } }),
      ev(2, { level: "warn", message: "Stopping: ...", data: { code: "window_stopping", end: "08:00", start: "20:00", tz: "Asia/Taipei", resume_step: 4 } }),
    ];
    server(OPA, (url) => {
      if (url === "/api/training/jobs/ftjob-aaa111") return { status: 200, body: job({ status: "queued" }) };
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
      if (url.startsWith("/api/training/jobs/ftjob-aaa111/events")) return { status: 200, body: list(evs) };
      return undefined;
    });
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findAllByText("等待訓練時段：20:00（Asia/Taipei）開始。")).toHaveLength(2);   // the notice and the log
    expect(screen.getByText("回到佇列：訓練時段結束了，從第 6 步接續。")).toBeTruthy();
    expect(screen.getByText("停止中：訓練時段（20:00 到 08:00，Asia/Taipei）目前已關閉，工作回到佇列，等 20:00 時段開始，從第 4 步接續。")).toBeTruthy();
  });
});


// #599 (Tony, 2026-12-27): tick 2 to 8 jobs in the list and press Compare; the first ticked is the baseline, drawn
// bolder; curves overlaid one colour per job; settings side by side with differing rows marked; the selection in the URL.
describe("comparing jobs", () => {
  const HP = { n_epochs: 2, batch_size: 4, learning_rate_multiplier: 1, lora_rank: 8, lora_alpha: 16, lora_dropout: 0.05 };
  const done = (id: string, over: Partial<TrainingJob> = {}) => job({ id, suffix: `run-${id.slice(6)}`, status: "succeeded", finished_at: NOW - 100,
    started_at: NOW - 400, hyperparameters: { ...HP }, ...over });
  const curve = (base: number, valid: boolean): JobEvent[] => [4, 3, 2, 1].map((step) =>
    metric(10 + step, step, base - step / 10, valid && step % 2 === 0 ? base - step / 10 + 0.1 : null));
  // A server with these jobs (and their events); any other job id answers 404 like the API does for a job one may not see.
  const compareServer = (jobs: TrainingJob[], events: Record<string, JobEvent[]> = {}) => server(OPA, (url) => {
    if (url === "/api/training/jobs") return { status: 200, body: list(jobs) };
    if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset(), dataset({ id: "ds-chat", name: "Chat set" })] } };
    for (const j of jobs) {
      if (url === `/api/training/jobs/${j.id}`) return { status: 200, body: j };
      if (url.startsWith(`/api/training/jobs/${j.id}/events`)) return { status: 200, body: list(events[j.id] ?? curve(2, false)) };
    }
    return undefined;
  });

  it("FY-WEB-1430 Compare is enabled only with 2 to 8 jobs ticked, and opens them in the order they were ticked", async () => {
    const jobs = Array.from({ length: 9 }, (_, i) => done(`ftjob-j${i + 1}`));
    compareServer(jobs);
    mount("/fine-tuning");
    const table = await screen.findByRole("table");
    const compare = screen.getByRole("button", { name: "Compare" });
    const tick = (n: number) => fireEvent.click(within(table).getByRole("checkbox", { name: `Compare run-j${n}` }));
    expect((compare as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Tick 2 to 8 jobs to compare them.")).toBeTruthy();
    tick(3);
    expect((compare as HTMLButtonElement).disabled).toBe(true);   // one job: nothing to compare with
    tick(1);
    expect((compare as HTMLButtonElement).disabled).toBe(false);
    for (const n of [2, 4, 5, 6, 7, 8]) tick(n);
    expect((compare as HTMLButtonElement).disabled).toBe(false);   // eight
    tick(9);
    expect((compare as HTMLButtonElement).disabled).toBe(true);    // nine: over the limit
    expect(screen.getByText("9 ticked: compare at most 8 at a time.")).toBeTruthy();
    for (const n of [9, 2, 4, 5, 6, 7, 8]) tick(n);                // untick back to j3 then j1
    expect((compare as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(compare);
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/fine-tuning/compare?jobs=ftjob-j3,ftjob-j1"));
  });

  it("FY-WEB-1431 the compare page draws one line per job in every chart, the baseline (first ticked) bolder, with one legend naming each job", async () => {
    const jobs = [done("ftjob-a1"), done("ftjob-b2"), done("ftjob-c3")];
    compareServer(jobs, { "ftjob-a1": curve(2, true), "ftjob-b2": curve(3, true), "ftjob-c3": curve(2.5, false) });
    const { container } = mount("/fine-tuning/compare?jobs=ftjob-b2,ftjob-a1,ftjob-c3");
    expect(await screen.findByRole("heading", { name: "Compare jobs", level: 1 })).toBeTruthy();
    const legend = await screen.findByRole("list", { name: "Jobs" });
    const names = within(legend).getAllByRole("button").map((b) => b.querySelector(".lc-legend-name")?.textContent);
    expect(names).toEqual(["run-b2", "run-a1", "run-c3"]);
    expect(within(legend).getAllByText("baseline")).toHaveLength(1);
    expect(within(legend).getAllByRole("button")[0].textContent).toContain("baseline");
    const panels = [...container.querySelectorAll(".mc-panel")] as HTMLElement[];
    expect(panels.map((p) => p.querySelector("h3")?.textContent)).toEqual(["Training loss", "Validation loss", "Learning rate", "Gradient norm", "Training perplexity"]);
    const train = panels[0];
    expect([...train.querySelectorAll(".lc-line")].map((g) => g.getAttribute("data-series")).sort()).toEqual(["ftjob-a1", "ftjob-b2", "ftjob-c3"]);
    expect([...container.querySelectorAll(".lc-line.mc-base")].map((g) => g.getAttribute("data-series"))).toEqual(["ftjob-b2", "ftjob-b2", "ftjob-b2", "ftjob-b2", "ftjob-b2"]);
    expect(panels[1].querySelectorAll(".lc-line").length).toBe(2);   // c3 has no validation loss
    expect(screen.queryByRole("list", { name: "Loss legend" })).toBeNull();   // one legend for all charts, not one each
    // The tooltip at the newest step reads every job's value there.
    const plot = within(train).getByRole("group", { name: /^Training loss by step/ });
    fireEvent.focus(plot);
    const tip = train.querySelector(".lc-tip") as HTMLElement;
    expect(within(tip).getByText("Step 4")).toBeTruthy();
    expect(within(tip).getByText("2.6")).toBeTruthy();   // b2: 3 - 0.4
    expect(within(tip).getByText("1.6")).toBeTruthy();   // a1: 2 - 0.4
    expect(within(tip).getByText("2.1")).toBeTruthy();   // c3: 2.5 - 0.4
    // Hiding a job in the legend takes it out of every chart.
    fireEvent.click(within(legend).getByRole("button", { name: /run-a1/ }));
    for (const p of panels) expect(p.querySelector('[data-series="ftjob-a1"]')).toBeNull();
    expect(train.querySelector('[data-series="ftjob-b2"]')).toBeTruthy();
  });

  it("FY-WEB-1451 the settings table says it scrolls sideways only while it is wider than its box", async () => {
    // #648: at 390 px the third job's column was cut off with no cue. jsdom lays nothing out: the box's widths are set here.
    let wide = true;
    const watchers: (() => void)[] = [];
    vi.stubGlobal("ResizeObserver", class { constructor(cb: () => void) { watchers.push(cb); } observe() { watchers.at(-1)!(); } disconnect() {} });
    vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("cmp-wrap") && wide ? 568 : 322; });
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(() => 322);
    compareServer([done("ftjob-a1"), done("ftjob-b2"), done("ftjob-c3")]);
    mount("/fine-tuning/compare?jobs=ftjob-a1,ftjob-b2,ftjob-c3");
    expect(await screen.findByText("The table is wider than the screen: scroll it sideways to see every job.")).toBeTruthy();
    wide = false;
    act(() => watchers.forEach((w) => w()));
    expect(screen.queryByText(/scroll it sideways/)).toBeNull();
  });

  it("FY-WEB-1432 the settings table marks the rows that differ, and Only differences hides the rows that are equal", async () => {
    const jobs = [done("ftjob-a1"), done("ftjob-b2", { hyperparameters: { ...HP, lora_rank: 16 }, training_file: "ds-chat" })];
    compareServer(jobs);
    mount("/fine-tuning/compare?jobs=ftjob-a1,ftjob-b2");
    const box = (await screen.findByRole("heading", { name: "Settings side by side" })).closest("section") as HTMLElement;
    const rowOf = (label: string) => within(box).queryByRole("rowheader", { name: new RegExp(`^${label}`) })?.closest("tr") ?? null;
    expect(rowOf("Base model")!.className).not.toContain("cmp-diff");
    expect(within(rowOf("Base model")!).getAllByText("smollm2-135m")).toHaveLength(2);
    expect(rowOf("LoRA rank")!.className).toContain("cmp-diff");
    expect(within(rowOf("LoRA rank")!).getByText("differs")).toBeTruthy();
    expect(within(rowOf("LoRA rank")!).getByText("16").className).toBe("cmp-off");   // differs from the baseline's 8
    expect(within(rowOf("LoRA rank")!).getByText("8").className).toBe("");
    expect(rowOf("Training dataset")!.className).toContain("cmp-diff");
    expect(within(rowOf("Training dataset")!).getByText("Chat set")).toBeTruthy();
    expect(rowOf("Epochs")!.className).not.toContain("cmp-diff");
    expect(screen.getByText("Rows that differ: 2. A value that differs from the baseline is highlighted.")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Only differences"));
    expect(rowOf("Base model")).toBeNull();
    expect(rowOf("Epochs")).toBeNull();
    expect(rowOf("LoRA rank")).toBeTruthy();
    expect(rowOf("Training dataset")).toBeTruthy();
    expect(within(box).queryByRole("rowheader", { name: "Model" })).toBeNull();   // a group with no differing row goes too
    fireEvent.click(screen.getByLabelText("Only differences"));
    expect(rowOf("Base model")).toBeTruthy();
  });

  it("FY-WEB-1466 the compare table's loss rows show each job's current attempt only, never an attempt Start over dropped", async () => {
    // #674: a failed job started over and waiting in the queue showed the dropped attempt's 0.107 in the compare table,
    // while its own page said "Latest training loss —".
    const started = (seq: number) => ev(seq, { message: "Started on lab.", data: { code: "started", machine: "lab" } });
    const dropped = [started(1), metric(2, 5, 0.3, 0.35), metric(3, 6, 0.107, 0.2)];
    const over = ev(4, { message: "Started over by opa.", data: { code: "restarted", by: "opa", dropped_step: 6 } });
    const jobs = [done("ftjob-a1"), done("ftjob-b2", { status: "queued", finished_at: null }), done("ftjob-c3", { status: "running", finished_at: null })];
    compareServer(jobs, { "ftjob-a1": [started(1), metric(2, 9, 0.25, 0.4)], "ftjob-b2": [...dropped, over],
      "ftjob-c3": [...dropped, over, started(5), metric(6, 1, 2.5)] });
    mount("/fine-tuning/compare?jobs=ftjob-a1,ftjob-b2,ftjob-c3");
    const box = (await screen.findByRole("heading", { name: "Settings side by side" })).closest("section") as HTMLElement;
    const cells = (label: string) => [...within(box).getByRole("rowheader", { name: new RegExp(`^${label}`) }).closest("tr")!.querySelectorAll("td")]
      .map((td) => td.textContent);
    expect(cells("Training loss")).toEqual(["0.250", "—", "2.500 (latest)"]);
    expect(cells("Validation loss")).toEqual(["0.400", "—", "—"]);
  });

  it("FY-WEB-1467 the compare table marks a loss \"latest\" for a job that runs or waits and shows a finished job's as it is; in Chinese too", async () => {
    // #674: a running or waiting job's newest loss was listed under "Final training loss".
    const jobs = [done("ftjob-a1"), done("ftjob-b2", { status: "running", finished_at: null }), done("ftjob-c3", { status: "queued", finished_at: null }),
      done("ftjob-d4", { status: "failed" }), done("ftjob-e5", { status: "cancelled" })];
    const evs = (loss: number) => [metric(2, 4, loss, loss + 0.1)];
    compareServer(jobs, { "ftjob-a1": evs(0.5), "ftjob-b2": evs(0.6), "ftjob-c3": evs(0.7), "ftjob-d4": evs(0.8), "ftjob-e5": evs(0.9) });
    const table = async (path: string, heading: string) => {
      mount(path);
      const box = (await screen.findByRole("heading", { name: heading })).closest("section") as HTMLElement;
      const rows = [...box.querySelectorAll('tr[data-row$="-loss"]')].map((tr) => [tr.querySelector("th")!.textContent, ...[...tr.querySelectorAll("td")].map((td) => td.textContent)]);
      cleanup();
      return rows;
    };
    const path = "/fine-tuning/compare?jobs=ftjob-a1,ftjob-b2,ftjob-c3,ftjob-d4,ftjob-e5";
    expect(await table(path, "Settings side by side")).toEqual([
      ["Training lossdiffers", "0.500", "0.600 (latest)", "0.700 (latest)", "0.800", "0.900"],
      ["Validation lossdiffers", "0.600", "0.700 (latest)", "0.800 (latest)", "0.900", "1.000"],
    ]);
    localStorage.setItem(LANG_KEY, "zh-TW");
    expect(await table(path, "設定對照")).toEqual([
      ["訓練 loss不同", "0.500", "0.600（目前）", "0.700（目前）", "0.800", "0.900"],
      ["驗證 loss不同", "0.600", "0.700（目前）", "0.800（目前）", "0.900", "1.000"],
    ]);
  });

  it("FY-WEB-1433 the selection round-trips through the URL: ids in order, each once, the first the baseline", async () => {
    expect(compareIds("ftjob-b2,ftjob-a1")).toEqual(["ftjob-b2", "ftjob-a1"]);
    expect(compareIds(" ftjob-b2 ,,ftjob-a1,ftjob-b2")).toEqual(["ftjob-b2", "ftjob-a1"]);
    expect(compareIds(null)).toEqual([]);
    const ids = ["ftjob-c3", "ftjob-a1", "ftjob-b2"];
    const href = compareHref(ids);
    expect(href).toBe("/fine-tuning/compare?jobs=ftjob-c3,ftjob-a1,ftjob-b2");
    expect(compareIds(new URL(href, "https://x").searchParams.get("jobs"))).toEqual(ids);
    compareServer([done("ftjob-a1"), done("ftjob-b2"), done("ftjob-c3")]);
    mount(href);
    const legend = await screen.findByRole("list", { name: "Jobs" });
    expect(within(legend).getAllByRole("button").map((b) => b.querySelector(".lc-legend-name")?.textContent)).toEqual(["run-c3", "run-a1", "run-b2"]);
    const heads = within(screen.getByRole("heading", { name: "Settings side by side" }).closest("section") as HTMLElement).getAllByRole("columnheader").slice(1);
    expect(heads.map((h) => within(h).getByRole("link").textContent)).toEqual(["run-c3", "run-a1", "run-b2"]);
    expect(within(heads[0]).getByText("baseline")).toBeTruthy();
    expect(within(heads[0]).getByRole("link").getAttribute("href")).toBe("/fine-tuning/ftjob-c3");
  });

  it("FY-WEB-1434 a job the viewer cannot load is reported by id, the others are still compared; a link with too few or too many jobs says so", async () => {
    compareServer([done("ftjob-a1"), done("ftjob-b2")]);
    mount("/fine-tuning/compare?jobs=ftjob-a1,ftjob-hidden,ftjob-b2");
    expect(await screen.findByText("Jobs not shown: 1. Each was not found, or you may not see it.")).toBeTruthy();
    expect(screen.getByText("ftjob-hidden")).toBeTruthy();
    const legend = await screen.findByRole("list", { name: "Jobs" });
    expect(within(legend).getAllByRole("button")).toHaveLength(2);
    cleanup();
    compareServer([done("ftjob-a1")]);
    mount("/fine-tuning/compare?jobs=ftjob-a1,ftjob-gone");
    expect(await screen.findByText("Only one job could be loaded, so there is nothing to compare it with.")).toBeTruthy();
    cleanup();
    const fetch = compareServer([done("ftjob-a1")]);
    mount("/fine-tuning/compare?jobs=ftjob-a1");
    expect(await screen.findByText("Comparing needs 2 to 8 jobs; this link names 1. Tick the jobs in the Fine-tuning list.")).toBeTruthy();
    cleanup();
    mount(`/fine-tuning/compare?jobs=${Array.from({ length: 9 }, (_, i) => `ftjob-x${i}`).join(",")}`);
    expect(await screen.findByText("Comparing needs 2 to 8 jobs; this link names 9. Tick the jobs in the Fine-tuning list.")).toBeTruthy();
    expect(fetch.mock.calls.some(([u]) => String(u).startsWith("/api/training/jobs/ftjob-x"))).toBe(false);
  });

  it("FY-WEB-1435 in Chinese, the list's Compare control and the compare page read in Chinese", async () => {
    localStorage.setItem(LANG_KEY, "zh-TW");
    const jobs = [done("ftjob-a1"), done("ftjob-b2", { hyperparameters: { ...HP, n_epochs: 3 } })];
    compareServer(jobs);
    mount("/fine-tuning");
    const table = await screen.findByRole("table");
    expect(screen.getByText("勾選 2 到 8 個工作就能比較。")).toBeTruthy();
    fireEvent.click(within(table).getByRole("checkbox", { name: "勾選 run-b2 來比較" }));
    fireEvent.click(within(table).getByRole("checkbox", { name: "勾選 run-a1 來比較" }));
    expect(screen.getByText("已勾選 2 個，第一個勾選的是基準。")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "比較" }));
    expect(await screen.findByRole("heading", { name: "比較訓練工作", level: 1 })).toBeTruthy();
    expect(await screen.findByText("共 2 個工作，基準是 run-b2（第一個勾選的，線條較粗）。")).toBeTruthy();
    const legend = await screen.findByRole("list", { name: "訓練工作" });
    expect(within(legend).getByText("基準")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "設定對照" })).toBeTruthy();
    expect(screen.getByLabelText("只看不同處")).toBeTruthy();
    expect(screen.getByText("不同")).toBeTruthy();
    expect(screen.getByText("有 1 列不同；和基準不同的值會特別標示。")).toBeTruthy();
  });

  it("FY-WEB-1437 the compare page charts each job's training token accuracy and perplexity; a job that reported no accuracy has no line there", async () => {
    const withAcc = (base: number, a: number): JobEvent[] => curve(base, false).map((e) =>
      ({ ...e, data: { ...e.data, token_accuracy: a + (e.data?.step as number) / 100 } }) as JobEvent);
    const jobs = [done("ftjob-a1"), done("ftjob-b2"), done("ftjob-c3")];
    compareServer(jobs, { "ftjob-a1": withAcc(2, 0.5), "ftjob-b2": withAcc(3, 0.3), "ftjob-c3": curve(2.5, false) });
    const { container } = mount("/fine-tuning/compare?jobs=ftjob-b2,ftjob-a1,ftjob-c3");
    await screen.findByRole("list", { name: "Jobs" });
    const panel = (title: string) => ([...container.querySelectorAll(".mc-panel")] as HTMLElement[]).find((p) => p.querySelector("h3")?.textContent === title) as HTMLElement;
    const acc = panel("Training token accuracy");
    expect([...acc.querySelectorAll(".lc-line")].map((g) => g.getAttribute("data-series")).sort()).toEqual(["ftjob-a1", "ftjob-b2"]);
    fireEvent.focus(within(acc).getByRole("group", { name: /^Training token accuracy by step/ }));
    const tip = acc.querySelector(".lc-tip") as HTMLElement;
    expect(within(tip).getByText("34%")).toBeTruthy();   // b2 at step 4: 0.3 + 0.04
    expect(within(tip).getByText("54%")).toBeTruthy();   // a1 at step 4: 0.5 + 0.04
    const ppl = panel("Training perplexity");
    expect(ppl.querySelectorAll(".lc-line").length).toBe(3);
    fireEvent.focus(within(ppl).getByRole("group", { name: /^Training perplexity by step/ }));
    expect(within(ppl.querySelector(".lc-tip") as HTMLElement).getByText("4.95")).toBeTruthy();   // a1: exp(2 - 0.4)
  });
});

describe("the job's system charts and pace (#603)", () => {
  const GIB = 1024 ** 3;
  const START = NOW - 500;   // job().started_at
  const gpuSample = (sec: number, over: Partial<SystemSample> = {}): SystemSample => ({
    at: START + sec, device: "gpu", gpus: [{ key: "nvidia:GPU-1", index: 1, used: 30 * GIB, total: 80 * GIB, utilization: 87 }],
    replica_memory: 21 * GIB, ...over,
  });
  const systemServer = (j: TrainingJob, samples: SystemSample[], events: JobEvent[] = [], extra: Partial<{ total: number; thinned: boolean }> = {}) =>
    server(OPA, (url) => {
      if (url === `/api/training/jobs/${j.id}`) return { status: 200, body: j };
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
      if (url.startsWith(`/api/training/jobs/${j.id}/events`)) return { status: 200, body: list(events) };
      if (url === `/api/training/jobs/${j.id}/system`) return { status: 200, body: { object: "list", data: samples, total: samples.length, thinned: false, ...extra } };
      return undefined;
    });
  // A legend item's latest value, by the line's name.
  const legendValue = (scope: HTMLElement, name: string) =>
    ([...scope.querySelectorAll(".mc-key")] as HTMLElement[]).find((b) => b.querySelector(".lc-legend-name")?.textContent === name)
      ?.querySelector(".lc-legend-value")?.textContent ?? null;
  const panelOf = (container: HTMLElement, title: string) =>
    ([...container.querySelectorAll(".mc-panel")] as HTMLElement[]).find((p) => p.querySelector("h3")?.textContent === title) as HTMLElement | undefined;

  it("FY-WEB-1438 a GPU job's memory and utilisation are charted by minutes since the job started, with the job's own memory, the card's used and total, and the estimate", async () => {
    const j = job({ estimate: { device: "gpu", amount: 24 * GIB, parts: [] } });
    const fetch = systemServer(j, [gpuSample(60, { replica_memory: 20 * GIB }), gpuSample(75), gpuSample(90, { gpus: [{ key: "nvidia:GPU-1", index: 1, used: 31 * GIB, total: 80 * GIB, utilization: 64 }] })]);
    const { container } = mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByRole("heading", { name: "System", level: 2 })).toBeTruthy();
    const mem = panelOf(container, "GPU memory")!;
    expect(within(mem).getByText("Minutes since the job started")).toBeTruthy();
    expect(within(mem).queryByText("Training step")).toBeNull();
    const legend = within(mem).getByRole("list", { name: "GPU memory legend" });
    expect(legendValue(legend, "This job")).toBe("21 GiB");
    expect(legendValue(legend, "Whole card in use")).toBe("31 GiB");
    expect(legendValue(legend, "Card's memory")).toBe("80 GiB");
    expect(legendValue(legend, "Estimate")).toBe("24 GiB");
    const plot = within(mem).getByRole("group", { name: /^GPU memory by time/ });
    fireEvent.focus(plot);   // the newest sample: 90 s after the start
    const tip = mem.querySelector(".lc-tip") as HTMLElement;
    expect(within(tip).getByText("Minute 1.5")).toBeTruthy();
    fireEvent.keyDown(plot, { key: "Home" });   // the first: 60 s, the job's own 20 GiB
    expect(within(mem.querySelector(".lc-tip") as HTMLElement).getByText("Minute 1")).toBeTruthy();
    expect(within(mem.querySelector(".lc-tip") as HTMLElement).getByText("20 GiB")).toBeTruthy();
    const table = within(mem).getByRole("table");
    expect(within(table).getByRole("columnheader", { name: "Minute" })).toBeTruthy();
    expect(within(table).getAllByRole("row").slice(1).map((r) => r.querySelector("th")?.textContent)).toEqual(["1.5", "1.3", "1"]);
    const util = panelOf(container, "GPU utilisation")!;
    expect(within(within(util).getByRole("list", { name: "GPU utilisation legend" })).getByText("64%")).toBeTruthy();
    expect(within(util).getByText("Share of the time the GPU was computing (higher is better)")).toBeTruthy();
    expect(panelOf(container, "CPU utilisation")).toBeUndefined();
    expect(fetch.mock.calls.some(([u]) => u === "/api/training/jobs/ftjob-aaa111/system")).toBe(true);
    // a requeued job's earlier samples come before its latest start: minutes count from the first sample then
    expect(systemPoints([gpuSample(-120), gpuSample(0)], START).map((p) => p.minutes)).toEqual([0, 2]);
  });

  it("FY-WEB-1439 an older agent's samples chart the card and say the job's own memory is not reported; a CPU job charts the machine's CPU; no samples says when they come", async () => {
    const old = (sec: number) => gpuSample(sec, { replica_memory: null, replica_memory_code: "not_reported" });
    systemServer(job(), [old(30), old(45)]);
    let view = mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByText("This job's own GPU memory is not shown: the machine's agent does not report it (agents before 1.7.2).")).toBeTruthy();
    const mem = panelOf(view.container, "GPU memory")!;
    expect(within(mem).queryByRole("button", { name: /This job/ })).toBeNull();
    expect(legendValue(mem, "Whole card in use")).toBe("30 GiB");
    cleanup();
    systemServer(job(), [gpuSample(30, { replica_memory: null, replica_memory_code: "pid_namespace" })]);
    view = mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByText("This job's own GPU memory is not shown: the agent could not measure it (pid_namespace).")).toBeTruthy();
    cleanup();
    const cpu = (sec: number, u: number): SystemSample => ({ at: START + sec, device: "cpu", cpu_utilization: u });
    systemServer(job(), [cpu(15, 40), cpu(30, 72)], [], { total: 5000, thinned: true });
    view = mount("/fine-tuning/ftjob-aaa111");
    await screen.findByRole("heading", { name: "System", level: 2 });
    const c = await waitFor(() => panelOf(view.container, "CPU utilisation")!);
    expect(within(within(c).getByRole("list", { name: "CPU utilisation legend" })).getByText("72%")).toBeTruthy();
    expect(panelOf(view.container, "GPU memory")).toBeUndefined();
    expect(screen.getByText("Showing 2 of 5,000 samples, spread evenly over the job's time.")).toBeTruthy();
    cleanup();
    systemServer(job(), []);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByText("Samples appear every 15 seconds once the job runs on a machine.")).toBeTruthy();
    cleanup();
    systemServer(job({ status: "succeeded", finished_at: NOW - 10 }), []);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByText("No system samples were recorded for this job.")).toBeTruthy();
  });

  // Training lines every 10 s, 512 tokens a step, 20 steps in all.
  const line = (seq: number, step: number, at: number, tokens: number | null = step * 512): JobEvent =>
    ev(seq, { type: "metrics", created_at: at, data: { step, total_steps: 20, train_loss: 1, valid_loss: null, tokens } });
  const T = NOW - 100;

  it("FY-WEB-1440 tokens per second and time left come from the last five training lines and show in a running job's status line", async () => {
    // step 1 at -20 s (a slow first step), steps 2-6 at 10 … 50 s: the last five (steps 2-6) span 40 s, 2,048 tokens:
    // 51.2 tokens/s; 14 steps left at 10 s. (All six would say 36.6 tokens/s.)
    const evs = [1, 2, 3, 4, 5, 6].map((s) => line(s, s, s === 1 ? T - 20 : T + (s - 1) * 10)).reverse();
    expect(pace(evs)).toEqual({ tokensPerSecond: 51.2, secondsLeft: 140 });
    systemServer(job(), [], evs);
    const { container } = mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByText("51 tokens/s")).toBeTruthy();
    expect(screen.getByText("about 2 min 20 s left")).toBeTruthy();
    expect(container.querySelector(".ft-status-line")?.textContent).toContain("51 tokens/s");
    cleanup();
    systemServer(job({ status: "succeeded", finished_at: NOW - 5 }), [], evs);
    mount("/fine-tuning/ftjob-aaa111");
    await screen.findByRole("list", { name: "Loss legend" });
    expect(screen.queryByText(/tokens\/s/)).toBeNull();   // only while the job runs
    expect(screen.queryByText(/left$/)).toBeNull();
  });

  it("FY-WEB-1441 pace starts again after a resume, keeps the newest of a repeated step, and is hidden when it cannot be worked out", () => {
    // ran to step 8, resumed from step 5: only the lines from the resume on count (steps 5, 6, 7 at 100, 110, 130 s)
    const resumed = [line(1, 6, T), line(2, 7, T + 10), line(3, 8, T + 20), line(4, 5, T + 100), line(5, 6, T + 110), line(6, 7, T + 130)];
    expect(pace(resumed)).toEqual({ tokensPerSecond: 1024 / 30, secondsLeft: 13 * 15 });
    // step 5 again at 50 s (a report that repeats a stored line): it replaces the first, so the window is steps 1-5
    // over 0-50 s; counted twice it would push step 1 out of the window
    const repeated = [1, 2, 3, 4, 5].map((s) => line(s, s, T + (s - 1) * 10)).concat([line(6, 5, T + 50)]);
    expect(pace(repeated)).toEqual({ tokensPerSecond: 2048 / 50, secondsLeft: 15 * 12.5 });
    expect(pace([line(1, 1, T)])).toEqual({ tokensPerSecond: null, secondsLeft: null });                  // one line
    expect(pace([line(1, 1, T), line(2, 2, T)])).toEqual({ tokensPerSecond: null, secondsLeft: null });   // no time between
    const older = [line(1, 1, T, null), line(2, 3, T + 20, null)];   // an agent before 1.8.1 counts no tokens
    expect(pace(older)).toEqual({ tokensPerSecond: null, secondsLeft: 17 * 10 });
    const updated = [line(1, 1, T, null), line(2, 3, T + 20)];   // the first line without a count: no rate from it
    expect(pace(updated).tokensPerSecond).toBeNull();
    const noTotal = [line(1, 1, T), line(2, 2, T + 10)].map((e) => ({ ...e, data: { ...e.data, total_steps: null } }) as JobEvent);
    expect(pace(noTotal)).toEqual({ tokensPerSecond: 51.2, secondsLeft: null });
    const done = [line(1, 19, T), line(2, 20, T + 10)];
    expect(pace(done).secondsLeft).toBeNull();   // nothing left
  });
});

// #623, #624 (Tony, 2026-12-28): retry a failed job by hand, from its checkpoint while it is kept; start over from
// step 0 on any machine; a job waits for the machine that holds its checkpoint; admins set the days it is kept.
describe("retry and start over", () => {
  const KEPT = Date.UTC(2027, 0, 4, 9, 30) / 1000;
  const FAILED = { status: "failed" as const, finished_at: NOW - 60, error: { code: "training_failed", message: "exited with code 1", param: null } };
  const actions = (user: Record<string, unknown>, j: TrainingJob, posts: string[], evs: JobEvent[] = []) =>
    server(user, (url, init) => {
      if (init?.method === "POST") {
        posts.push(url);
        return { status: 200, body: { ...j, status: "queued", checkpoint: null } };
      }
      if (url === `/api/training/jobs/${j.id}`) return { status: 200, body: j };
      if (url === "/api/training/jobs") return { status: 200, body: list([j]) };
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
      if (url.startsWith(`/api/training/jobs/${j.id}/events`)) return { status: 200, body: list(evs) };
      return undefined;
    });

  it("FY-WEB-1442 a failed job with a checkpoint says where Retry resumes and until when it is kept; Retry and Start over ask first and send their request", async () => {
    const posts: string[] = [];
    const j = job({ ...FAILED, checkpoint: { step: 12, machine: "gpu-box", online: true, kept_until: KEPT }, retry_refused: null });
    actions(OPA, j, posts);
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    mount("/fine-tuning/ftjob-aaa111");
    const box = (await screen.findByRole("heading", { name: "Try again" })).closest("section") as HTMLElement;
    expect(within(box).getByText(/^Retry resumes from step 12 on gpu-box, where its checkpoint is\. The checkpoint is kept until /)).toBeTruthy();
    expect(within(box).getByText("Start over runs from step 0 on any free machine: the 12 steps already trained are dropped.")).toBeTruthy();
    fireEvent.click(within(box).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("sums is back in the queue.")).toBeTruthy();
    expect(confirm.mock.calls[0][0]).toBe("Retry the job sums? Retry resumes from step 12 on gpu-box, where its checkpoint is.");
    fireEvent.click(within(box).getByRole("button", { name: "Start over" }));
    expect(await screen.findByText("sums starts over from step 0.")).toBeTruthy();
    expect(confirm.mock.calls[1][0]).toBe("Start sums over from step 0? The 12 steps already trained are dropped.");
    expect(posts).toEqual(["/api/training/jobs/ftjob-aaa111/retry", "/api/training/jobs/ftjob-aaa111/restart"]);
  });

  it("FY-WEB-1443 without a checkpoint Retry starts from step 0 and there is no Start over; a job whose dataset is gone says why and offers no Retry, here or in the list; nothing is sent when the question is declined", async () => {
    const posts: string[] = [];
    actions(OPA, job({ ...FAILED, checkpoint: null, retry_refused: null }), posts);
    vi.spyOn(window, "confirm").mockReturnValue(false);
    mount("/fine-tuning/ftjob-aaa111");
    const box = (await screen.findByRole("heading", { name: "Try again" })).closest("section") as HTMLElement;
    expect(within(box).getByText("No checkpoint left: Retry starts from step 0.")).toBeTruthy();
    expect(within(box).queryByRole("button", { name: "Start over" })).toBeNull();
    fireEvent.click(within(box).getByRole("button", { name: "Retry" }));
    expect(posts).toEqual([]);
    cleanup();
    vi.unstubAllGlobals();
    const gone = job({ ...FAILED, checkpoint: null, retry_refused: { code: "dataset_gone", message: "The dataset SQL answers was deleted." } });
    actions(OPA, gone, posts);
    mount("/fine-tuning/ftjob-aaa111");
    const refused = (await screen.findByRole("heading", { name: "Try again" })).closest("section") as HTMLElement;
    expect(within(refused).getByText("Retry is not possible: a dataset of this job was deleted. Use Create again with another dataset.")).toBeTruthy();
    expect(within(refused).queryByRole("button", { name: "Retry" })).toBeNull();
    cleanup();
    vi.unstubAllGlobals();
    actions(OPA, gone, posts);
    mount("/fine-tuning");
    const row = within(await screen.findByRole("table")).getAllByRole("row")[1];
    await within(row).findByText("SQL answers");
    expect(within(row).queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("FY-WEB-1444 the list offers Retry on a failed job with the line of where it resumes; a user who cannot train gets no Retry", async () => {
    const posts: string[] = [];
    const j = job({ ...FAILED, checkpoint: { step: 40, machine: "gpu-box", online: false, kept_until: KEPT }, retry_refused: null });
    actions(OPA, j, posts);
    vi.spyOn(window, "confirm").mockReturnValue(true);
    mount("/fine-tuning");
    const row = within(await screen.findByRole("table")).getAllByRole("row")[1];
    const button = within(row).getByRole("button", { name: "Retry" });
    expect(button.getAttribute("title")).toBe("Retry resumes from step 40 on gpu-box, where its checkpoint is.");
    fireEvent.click(button);
    expect(await screen.findByText("sums is back in the queue.")).toBeTruthy();
    expect(posts).toEqual(["/api/training/jobs/ftjob-aaa111/retry"]);
    cleanup();
    vi.unstubAllGlobals();
    actions(UWE, j, posts);
    mount("/fine-tuning");
    const viewer = within(await screen.findByRole("table")).getAllByRole("row")[1];
    expect(within(viewer).queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("FY-WEB-1445 a queued job waiting for its offline machine says so and until when; Start over on any machine warns that the steps are dropped; its events read in Chinese", async () => {
    const posts: string[] = [];
    const j = job({ status: "queued", checkpoint: { step: 12, machine: "gpu-box", online: false, kept_until: KEPT }, retry_refused: null });
    const evs = [
      ev(5, { message: "Waiting for gpu-box ...", data: { code: "checkpoint_waiting", machine: "gpu-box", step: 12, online: false, until: "2027-01-04T09:30:00+00:00", reason: null } }),
      ev(4, { message: "Retried by opa; it resumes from step 12 on gpu-box.", data: { code: "retried", by: "opa", resume_step: 12, machine: "gpu-box", reason: null } }),
      ev(3, { message: "a was away ...", level: "warn", data: { code: "checkpoint_lost", reason: "expired", machine: "a", step: 5, days: 7 } }),
      ev(2, { message: "Started over by opa; ...", data: { code: "restarted", by: "opa", dropped_step: 8 } }),
    ];
    actions(OPA, j, posts, evs);
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    mount("/fine-tuning/ftjob-aaa111");
    const box = (await screen.findByRole("heading", { name: "Waiting for gpu-box" })).closest("section") as HTMLElement;
    expect(within(box).getByText(/^gpu-box holds this job's checkpoint at step 12 and is offline; the job runs there when it is back\. If gpu-box is not back by /)).toBeTruthy();
    expect(within(box).getByText("Start over runs from step 0 on any free machine: the 12 steps already trained are dropped.")).toBeTruthy();
    fireEvent.click(within(box).getByRole("button", { name: "Start over on any machine" }));
    expect(await screen.findByText("sums starts over from step 0.")).toBeTruthy();
    expect(confirm.mock.calls[0][0]).toBe("Start sums over from step 0? The 12 steps already trained are dropped.");
    expect(posts).toEqual(["/api/training/jobs/ftjob-aaa111/restart"]);
    expect(screen.queryByRole("heading", { name: "Try again" })).toBeNull();
    cleanup();
    vi.unstubAllGlobals();
    localStorage.setItem(LANG_KEY, "zh-TW");
    actions(OPA, j, posts, evs);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByRole("heading", { name: "等待 gpu-box" })).toBeTruthy();
    expect((await screen.findAllByText(/^等待 gpu-box，第 12 步的 checkpoint 在那台機器上，但它目前離線。如果到 .+ 還沒回來，工作會改在任何機器從第 0 步開始。$/)).length).toBe(1);
    expect(screen.getByText("opa 重試了這個工作；會在 gpu-box 從第 12 步接續。")).toBeTruthy();
    expect(screen.getByText("a 離線超過 checkpoint 保留的 7 天（第 5 步）；工作改在任何機器從第 0 步開始。")).toBeTruthy();
    expect(screen.getByText("opa 讓工作從頭開始；捨棄已訓練的 8 步，會在任何機器從第 0 步跑起。")).toBeTruthy();
    expect(screen.getByRole("button", { name: "改在任何機器從頭開始" })).toBeTruthy();
  });

  it("FY-WEB-1446 an admin sets how many days a failed job's checkpoints are kept: 0 to 90, explained, saved alone; others see no setting", async () => {
    const puts: unknown[] = [];
    let days = 7;
    const page = (user: Record<string, unknown>) => server(user, (url, init) => {
      if (url === "/api/training/jobs") return { status: 200, body: list([]) };
      if (url === "/api/training/datasets") return { status: 200, body: { datasets: [] } };
      if (url === "/api/training/settings" && init?.method === "PUT") {
        const b = JSON.parse(String(init.body));
        puts.push(b);
        days = b.failed_checkpoint_days;
        return { status: 200, body: { run_window: null, open: true, opens_at: null, failed_checkpoint_days: days } };
      }
      if (url === "/api/training/settings") return { status: 200, body: { run_window: null, open: true, opens_at: null, failed_checkpoint_days: days } };
      return undefined;
    });
    page(OWNER);
    mount("/fine-tuning");
    const box = (await screen.findByRole("heading", { name: "Checkpoints of failed jobs" })).closest("section") as HTMLElement;
    const input = within(box).getByLabelText("Keep a failed job's checkpoints for") as HTMLInputElement;
    expect(input.value).toBe("7");
    expect(within(box).getByText("Retry resumes from the checkpoint for 7 days after a job fails; then the checkpoint is deleted.")).toBeTruthy();
    const save = within(box).getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(input, { target: { value: "91" } });
    expect(within(box).getByText("A whole number from 0 to 90.")).toBeTruthy();
    expect(save.disabled).toBe(true);
    fireEvent.change(input, { target: { value: "0" } });
    expect(within(box).getByText("0: checkpoints are deleted as soon as a job fails, and Retry starts from step 0.")).toBeTruthy();
    fireEvent.change(input, { target: { value: "14" } });
    fireEvent.click(save);
    expect(await within(box).findByText("Saved.")).toBeTruthy();
    expect(puts).toEqual([{ failed_checkpoint_days: 14 }]);
    cleanup();
    vi.unstubAllGlobals();
    page(OPA);
    mount("/fine-tuning");
    await screen.findByText(/No training jobs yet/);
    expect(screen.queryByRole("heading", { name: "Checkpoints of failed jobs" })).toBeNull();
  });
});

describe("what a job's page says around a stop, a failure and the first start (#656)", () => {
  const jobPage = (j: TrainingJob, evs: JobEvent[]) => server(OPA, (url) => {
    if (url === `/api/training/jobs/${j.id}`) return { status: 200, body: j };
    if (url === "/api/training/datasets") return { status: 200, body: { datasets: [dataset()] } };
    if (url.startsWith(`/api/training/jobs/${j.id}/events`)) return { status: 200, body: list(evs) };
    return undefined;
  });
  const tail = ["exited with code 1", "Traceback (most recent call last):",
    ...Array.from({ length: 18 }, (_, i) => `  File "/app/x.py", line ${i}, in forward`), "RuntimeError: Failed to find C compiler"].join("\n");

  it("FY-WEB-1460 a failed job's error shows the log's last line first, above the whole text", async () => {
    jobPage(job({ status: "failed", finished_at: NOW, error: { code: "training_failed", message: tail, param: null } }), []);
    mount("/fine-tuning/ftjob-aaa111");
    const head = await screen.findByText("The job failed (training_failed).");
    const box = head.closest(".notice, [role=alert], div") as HTMLElement;
    const last = within(box).getByText("RuntimeError: Failed to find C compiler", { selector: "code" });
    const whole = box.querySelector("pre") as HTMLElement;
    expect(whole.textContent).toBe(tail);
    expect(last.compareDocumentPosition(whole) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();   // the line comes first
    expect(within(box).getByText("Last line:")).toBeTruthy();
    cleanup();
    vi.unstubAllGlobals();
    jobPage(job({ status: "failed", finished_at: NOW, error: { code: "estimate_failed", message: "the model's config.json has no vocab_size, which the training estimate needs", param: "model" } }), []);
    mount("/fine-tuning/ftjob-aaa111");
    await screen.findByText("The job failed (estimate_failed).");
    expect(screen.queryByText("Last line:")).toBeNull();   // one line: shown once
  });

  it("FY-WEB-1461 a stop without a checkpoint says where the job resumes from, and the first start's download and pull are events, in both languages", async () => {
    const evs = [
      ev(6, { level: "warn", message: "Stopping: ...", data: { code: "stopping", deployment: "chat", machine: "gpu-box", resume_step: null, resume_from: "start" } }),
      ev(5, { level: "warn", message: "Stopping: ...", data: { code: "window_stopping", end: "08:00", start: "20:00", tz: "Asia/Taipei", resume_step: null, resume_from: "stop" } }),
      ev(4, { message: "Pulling the trainer image on gpu-box before the first step.", data: { code: "preparing", phase: "image", machine: "gpu-box", bytes: null } }),
      ev(3, { message: "Downloading the base model on gpu-box (3.8 GiB) before the first step.", data: { code: "preparing", phase: "model", machine: "gpu-box", bytes: 4080218931 } }),
      ev(2, { message: "Started on gpu-box (trl-lora cuda, GPU #4).", data: { code: "started", machine: "gpu-box", trainer: "trl-lora", variant: "cuda", gpus: [4], resume_step: null } }),
    ];
    jobPage(job(), evs);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByText("Stopping: deployment chat needs gpu-box; the job goes back to the queue, starting again from step 0 (it has no checkpoint yet).")).toBeTruthy();
    expect(screen.getByText("Stopping: the training window (20:00 to 08:00, Asia/Taipei) is closed now; the job goes back to the queue and continues when it opens at 20:00, resuming from the checkpoint it saves as it stops.")).toBeTruthy();
    expect(screen.getByText("Downloading the base model on gpu-box (3.8 GiB) before the first step.")).toBeTruthy();
    expect(screen.getByText("Pulling the trainer image on gpu-box before the first step.")).toBeTruthy();
    cleanup();
    vi.unstubAllGlobals();
    localStorage.setItem(LANG_KEY, "zh-TW");
    jobPage(job(), evs);
    mount("/fine-tuning/ftjob-aaa111");
    expect(await screen.findByText("停止中：部署 chat 需要 gpu-box，工作會回到佇列，從第 0 步重新開始（還沒有 checkpoint）。")).toBeTruthy();
    expect(screen.getByText("停止中：訓練時段（20:00 到 08:00，Asia/Taipei）目前已關閉，工作回到佇列，等 20:00 時段開始，從停止時存下的 checkpoint 接續。")).toBeTruthy();
    expect(screen.getByText(/^第一步之前，正在 gpu-box 下載基礎模型（3\.8 GiB）。$/)).toBeTruthy();
    expect(screen.getByText("第一步之前，正在 gpu-box 拉取訓練映像檔。")).toBeTruthy();
  });
});
