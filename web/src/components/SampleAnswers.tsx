// Sample answers (1.8.2, #605): the job page's section (the same questions answered by the base model and at each
// sample point, as columns) and the new-job form's settings. Wide screens: a table that scrolls inside the section;
// narrow ones: one question at a time and two columns picked from menus.
import { useState } from "react";

import { useT, type Translator } from "../i18n/react";
import { useNarrow } from "../lib/useNarrow";
import {
  checkSamples, OWN_CHARS, OWN_MAX, SAMPLE_LIMITS, SAMPLE_NUMBERS, sampleColumns, splitPrompt,
  type SampleColumn, type SampleMode, type SampleNumber, type SamplePrompt, type SamplesForm, type SamplesResponse,
} from "../lib/samples";
import { Notice } from "./ui";

function columnTitle(t: Translator, c: SampleColumn, quantized: boolean): string {
  if (c.label === "base") return quantized ? t("samples.col.base4bit") : t("samples.col.base");
  const step = t.num(c.step);
  if (c.label === "final") return t("samples.col.final", { step });
  return c.percent !== null ? t("samples.col.stepPercent", { step, percent: t.num(c.percent) }) : t("samples.col.step", { step });
}

function Answer({ c, i, maxTokens }: { c: SampleColumn; i: number; maxTokens: number | null }) {
  const t = useT();
  const a = c.round?.answers.find((x) => x.i === i);
  if (!c.round) return <p className="muted small ft-sample-wait">{t("samples.notYet")}</p>;
  if (!a) return <p className="muted small">—</p>;
  return (
    <>
      <div className="ft-sample-text">{a.text || <span className="muted">{t("samples.empty")}</span>}</div>
      <p className="ft-sample-meta muted small">
        {a.tokens !== null && <span>{t("samples.tokens", { count: t.num(a.tokens) })}</span>}
        {a.stop === "length" && <span className="ft-sample-flag" title={t("samples.limitHint")}>{t("samples.limit", { max: t.num(maxTokens ?? a.tokens ?? 0) })}</span>}
        {a.cut && <span className="ft-sample-flag">{t("samples.cut")}</span>}
      </p>
    </>
  );
}

function Question({ p }: { p: SamplePrompt }) {
  const t = useT();
  const { question, earlier } = splitPrompt(p);
  return (
    <div className="ft-sample-q">
      <span className={`chip ft-sample-src ft-sample-src-${p.source ?? "none"}`}>{t.maybe(`samples.source.${p.source}`, t("samples.source.none"))}</span>
      <div className="ft-sample-text ft-sample-question">{question}</div>
      {earlier.length > 0 && (
        <details className="ft-sample-earlier small">
          <summary>{t("samples.earlier", { count: t.num(earlier.length) })}</summary>
          {earlier.map((m, k) => <div key={k} className={`ft-msg ft-msg-${m.role}`}><span className="ft-role">{t.maybe(`training.role.${m.role}`, m.role)}</span><span className="ft-text">{m.content}</span></div>)}
        </details>
      )}
      {p.reference !== null && (
        <details className="ft-sample-ref small">
          <summary>{t("samples.reference")}</summary>
          <div className="ft-sample-text">{p.reference}</div>
        </details>
      )}
      {p.cut && <p className="muted small">{t("samples.promptCut")}</p>}
    </div>
  );
}

function Wide({ d, cols, quantized }: { d: SamplesResponse; cols: SampleColumn[]; quantized: boolean }) {
  const t = useT();
  return (
    <div className="ft-samples-scroll" role="region" aria-label={t("samples.tableLabel")} tabIndex={0}>
      <table className="ft-samples-table">
        <thead>
          <tr>
            <th scope="col" className="ft-sample-qcol">{t("samples.col.question")}</th>
            {cols.map((c) => <th key={c.step} scope="col" data-step={c.step}>{columnTitle(t, c, quantized)}</th>)}
          </tr>
        </thead>
        <tbody>
          {(d.prompts ?? []).map((p) => (
            <tr key={p.i}>
              <th scope="row" className="ft-sample-qcol"><Question p={p} /></th>
              {cols.map((c) => <td key={c.step} data-step={c.step}><Answer c={c} i={p.i} maxTokens={d.max_tokens} /></td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Narrow({ d, cols, quantized }: { d: SamplesResponse; cols: SampleColumn[]; quantized: boolean }) {
  const t = useT();
  const prompts = d.prompts ?? [];
  const [at, setAt] = useState(0);
  const latest = [...cols].reverse().find((c) => c.round && c.step > 0) ?? cols[cols.length - 1];
  const [left, setLeft] = useState<number | null>(null);
  const [right, setRight] = useState<number | null>(null);
  const a = cols.find((c) => c.step === (left ?? 0)) ?? cols[0];
  const b = cols.find((c) => c.step === (right ?? latest.step)) ?? latest;
  const p = prompts[Math.min(at, prompts.length - 1)];
  if (!p) return null;
  const pick = (id: string, label: string, value: number, set: (n: number) => void) => (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <select id={id} value={value} onChange={(e) => set(Number(e.target.value))}>
        {cols.map((c) => <option key={c.step} value={c.step}>{columnTitle(t, c, quantized)}</option>)}
      </select>
    </div>
  );
  return (
    <div className="ft-samples-narrow">
      <div className="field">
        <label htmlFor="ft-sample-pick">{t("samples.pickQuestion")}</label>
        <select id="ft-sample-pick" value={at} onChange={(e) => setAt(Number(e.target.value))}>
          {prompts.map((x, k) => <option key={x.i} value={k}>{t("samples.questionN", { n: t.num(k + 1), total: t.num(prompts.length) })}</option>)}
        </select>
      </div>
      <Question p={p} />
      <div className="ft-samples-pair">
        {pick("ft-sample-a", t("samples.compareA"), a.step, setLeft)}
        <div className="ft-sample-card" data-step={a.step}><h3>{columnTitle(t, a, quantized)}</h3><Answer c={a} i={p.i} maxTokens={d.max_tokens} /></div>
        {pick("ft-sample-b", t("samples.compareB"), b.step, setRight)}
        <div className="ft-sample-card" data-step={b.step}><h3>{columnTitle(t, b, quantized)}</h3><Answer c={b} i={p.i} maxTokens={d.max_tokens} /></div>
      </div>
    </div>
  );
}

/** The job page's "Sample answers" section. `finished`: the job will send no more. */
export function SampleAnswers({ data, error, finished, seed }: { data: SamplesResponse | null; error: string | null; finished: boolean; seed: number }) {
  const t = useT();
  const narrow = useNarrow();
  const quantized = data?.quantized === "4bit" || data?.method === "qlora";
  let body;
  if (!data) body = error ? null : <p className="muted small">{t("common.loading")}</p>;
  else if (data.on === false) body = <p className="ft-chart-empty muted">{data.settings.enabled === false ? t("samples.off") : t("samples.offCpu")}</p>;
  else if (!data.prompts) {
    body = <p className="ft-chart-empty muted">{data.on === null ? t("samples.notStarted") : finished ? t("samples.none") : t("samples.soon")}</p>;
  } else {
    const cols = sampleColumns(data);
    body = (
      <>
        <p className="muted small ft-chart-help">{t("samples.help", { seed: String(seed), max: t.num(data.max_tokens ?? data.settings.max_tokens) })}</p>
        {quantized && <p className="muted small">{t("samples.qlora")}</p>}
        {data.prompts.some((p) => p.source === "train") && <p className="muted small">{t("samples.seenHint")}</p>}
        {narrow ? <Narrow d={data} cols={cols} quantized={quantized} /> : <Wide d={data} cols={cols} quantized={quantized} />}
      </>
    );
  }
  return (
    <section className="panel ft-samples" aria-labelledby="ft-samples">
      <h2 id="ft-samples">{t("samples.section")}</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {body}
    </section>
  );
}

// ---------------------------------------------------------------- the new-job form
export type SampleFieldProblems = Partial<Record<SampleNumber | "prompts", string>>;

/** The form's problems with the settings, as text by field (none: the request may go). */
export function sampleProblems(t: Translator, f: SamplesForm): SampleFieldProblems {
  return Object.fromEntries(checkSamples(f).map((x) => [x.field, x.field === "prompts" ? t(x.key, x.vars) : t(x.key, x.vars)]));
}

/** The form's "Sample answers" settings (open/closed by the caller, so a problem can open it). */
export function SamplesFields({ f, set, problems, open, onToggle }: {
  f: SamplesForm; set: (f: SamplesForm) => void; problems: SampleFieldProblems; open: boolean; onToggle: (open: boolean) => void;
}) {
  const t = useT();
  const modes: SampleMode[] = ["auto", "on", "off"];
  const summary = f.mode === "off" ? t("samples.form.summaryOff")
    : t(f.mode === "auto" ? "samples.form.summaryAuto" : "samples.form.summaryOn", { count: f.count, tokens: f.max_tokens, points: f.points });
  const field = (n: SampleNumber) => {
    const id = `ft-samples-${n}`;
    const bad = problems[n];
    return (
      <div key={n} className="field">
        <label htmlFor={id}>{t(`samples.form.${n}`)}</label>
        <input id={id} className="mono" inputMode="numeric" value={f[n]} onChange={(e) => set({ ...f, [n]: e.target.value })}
          {...(bad ? { "aria-invalid": true, "aria-describedby": `${id}-err` } : {})} />
        {bad ? <p className="field-error" id={`${id}-err`}>{bad}</p>
          : <p className="field-hint">{t(`samples.form.${n}Hint`, { lo: t.num(SAMPLE_LIMITS[n][0]), hi: t.num(SAMPLE_LIMITS[n][1]) })}</p>}
      </div>
    );
  };
  return (
    <details className="panel ft-advanced ft-samples-form" open={open} onToggle={(e) => onToggle(e.currentTarget.open)}>
      <summary><span className="ft-advanced-title">{t("samples.section")}</span> <span className="muted small">{summary}</span></summary>
      <p className="muted small">{t("samples.form.lead")}</p>
      <div className="field">
        <span className="field-label" id="ft-samples-mode-label">{t("samples.form.when")}</span>
        <div className="segmented" role="group" aria-labelledby="ft-samples-mode-label" id="ft-samples-mode">
          {modes.map((m) => <button key={m} type="button" className={f.mode === m ? "on" : ""} aria-pressed={f.mode === m} onClick={() => set({ ...f, mode: m })}>{t(`samples.form.mode.${m}`)}</button>)}
        </div>
        <p className="field-hint">{t(`samples.form.modeHint.${f.mode}`)}</p>
      </div>
      {f.mode !== "off" && (
        <>
          <div className="grid-2">{SAMPLE_NUMBERS.map(field)}</div>
          <div className="field">
            <label htmlFor="ft-samples-prompts">{t("samples.form.prompts")}</label>
            <textarea id="ft-samples-prompts" rows={3} value={f.prompts} onChange={(e) => set({ ...f, prompts: e.target.value })}
              placeholder={t("samples.form.promptsPlaceholder")}
              {...(problems.prompts ? { "aria-invalid": true, "aria-describedby": "ft-samples-prompts-err" } : {})} />
            {problems.prompts ? <p className="field-error" id="ft-samples-prompts-err">{problems.prompts}</p>
              : <p className="field-hint">{t("samples.form.promptsHint", { max: t.num(OWN_MAX), chars: t.num(OWN_CHARS) })}</p>}
          </div>
        </>
      )}
    </details>
  );
}
