// Compare fine-tuning jobs (1.8.1, #599; Tony, 2026-12-27): the jobs ticked in the Fine-tuning list (2 to 8, ids in
// the URL's `jobs`, the first the baseline) with their curves overlaid in the job page's charts (one colour per job, the
// baseline bolder) and their settings side by side, rows that differ marked. Each job and its metric events come from
// the training API the job page reads, so a job the viewer may not see is reported, never shown.
import { IconArrowLeft, IconRefresh } from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";

import { MetricCharts, type ChartRun } from "../components/LossChart";
import { Notice, PageHeader } from "../components/ui";
import { useT, type Translator } from "../i18n/react";
import { api, errorText } from "../lib/api";
import {
  attemptLosses, COMPARE_MAX, COMPARE_MIN, canCompare, compareIds, differs, HP_NAMES, isFinished, jobName, latestMetrics, lossPoints,
  type DatasetsResponse, type JobEvent, type TrainingJob,
} from "../lib/training";
import { useApi } from "../lib/useApi";
import { durationText, jobDuration, JobStatusChip, methodName, readEvents } from "./FineTuning";

type Loaded = { id: string; job: TrainingJob; events: JobEvent[] } | { id: string; job: null; error: string };
type Row = { key: string; label: string; values: string[] };
type Group = { key: string; title: string; rows: Row[] };

// Each job and every page of its events, as the job page reads them; a job that cannot be read keeps its error.
async function load(id: string): Promise<Loaded> {
  try {
    const job = await api<TrainingJob>(`/training/jobs/${encodeURIComponent(id)}`);
    return { id, job, events: await readEvents(id, true) };
  } catch (e) {
    return { id, job: null, error: errorText(e) };
  }
}

export function ComparePage() {
  const t = useT();
  const [search] = useSearchParams();
  const ids = compareIds(search.get("jobs"));
  const key = ids.join(",");
  const ok = canCompare(ids.length);
  const [loaded, setLoaded] = useState<Loaded[] | null>(null);
  const [round, setRound] = useState(0);
  const sets = useApi<DatasetsResponse>("/training/datasets");
  useEffect(() => {
    if (!ok) return;
    let alive = true;
    Promise.all(key.split(",").map(load)).then((got) => { if (alive) setLoaded(got); });
    return () => { alive = false; };
  }, [key, ok, round]);
  const refresh = useCallback(() => setRound((r) => r + 1), []);
  const back = <p className="crumb"><Link to="/fine-tuning"><IconArrowLeft size={14} aria-hidden="true" /> {t("training.back")}</Link></p>;
  const header = (lead?: string) => <PageHeader index={t("training.index")} title={t("training.compare.title")} lead={lead}
    actions={ok ? <button type="button" className="btn btn-small" onClick={refresh}><IconRefresh size={15} aria-hidden="true" /> {t("training.refresh")}</button> : undefined} />;
  if (!ok) {
    return <>{back}{header()}<Notice tone="warn">{t("training.compare.count", { min: COMPARE_MIN, max: COMPARE_MAX, count: t.num(ids.length) })}</Notice></>;
  }
  if (!loaded) return <>{back}{header()}<p className="muted">{t("common.loading")}</p></>;
  const jobs = loaded.filter((x): x is Extract<Loaded, { job: TrainingJob }> => x.job !== null);
  const missing = loaded.filter((x): x is Extract<Loaded, { job: null }> => x.job === null);
  const names = new Map((sets.data?.datasets ?? []).map((d) => [d.id, d.name]));
  const base = jobs[0];
  return (
    <>
      {back}
      {header(base ? t("training.compare.lead", { count: t.num(jobs.length), name: jobName(base.job) }) : undefined)}
      {missing.length > 0 && (
        <Notice tone="warn">
          <strong>{t("training.compare.missing", { count: t.num(missing.length) })}</strong>
          <ul className="cmp-missing">{missing.map((m) => <li key={m.id}><span className="mono">{m.id}</span>: {m.error}</li>)}</ul>
        </Notice>
      )}
      {jobs.length > 0 && jobs.length < COMPARE_MIN && <Notice>{t("training.compare.onlyOne")}</Notice>}
      {jobs.length > 0 && <CompareView t={t} jobs={jobs} names={names} />}
    </>
  );
}

function CompareView({ t, jobs, names }: { t: Translator; jobs: { id: string; job: TrainingJob; events: JobEvent[] }[]; names: Map<string, string> }) {
  const [onlyDiff, setOnlyDiff] = useState(false);
  const runs: ChartRun[] = jobs.map(({ job, events }) => ({
    id: job.id, name: jobName(job), points: lossPoints(events), totalSteps: latestMetrics(events)?.total_steps ?? null,
  }));
  const anyPoints = runs.some((r) => r.points.length > 0);
  const groups = compareGroups(t, jobs.map((x) => x.job), jobs.map((x) => x.events), names);
  const shownGroups = groups.map((g) => ({ ...g, rows: g.rows.filter((r) => !onlyDiff || differs(r.values)) })).filter((g) => g.rows.length > 0);
  // #648: on a narrow screen the table scrolls inside its box; say so while it is wider than the box.
  const box = useRef<HTMLDivElement>(null);
  const [wider, setWider] = useState(false);
  useEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => setWider(el.scrollWidth > el.clientWidth + 1));
    ro.observe(el);
    if (el.firstElementChild) ro.observe(el.firstElementChild);
    return () => ro.disconnect();
  }, []);
  const diffCount = groups.reduce((n, g) => n + g.rows.filter((r) => differs(r.values)).length, 0);
  return (
    <>
      <section className="panel" aria-labelledby="cmp-curves">
        <h2 id="cmp-curves">{t("training.chart.section")}</h2>
        {anyPoints ? <MetricCharts runs={runs} /> : <p className="ft-chart-empty muted">{t("training.chart.none")}</p>}
      </section>
      <section className="panel" aria-labelledby="cmp-settings">
        <div className="cmp-head">
          <h2 id="cmp-settings">{t("training.compare.settings")}</h2>
          <label className="check-line small"><input type="checkbox" checked={onlyDiff} onChange={(e) => setOnlyDiff(e.target.checked)} /> {t("training.compare.onlyDiff")}</label>
        </div>
        <p className="muted small">{t("training.compare.diffCount", { count: t.num(diffCount) })}</p>
        {wider && <p className="muted small cmp-scroll">{t("training.compare.scroll")}</p>}
        <div className="cmp-wrap" tabIndex={0} ref={box}>
          <table className="cmp-table">
            <thead>
              <tr>
                <th scope="col" className="cmp-label"><span className="sr-only">{t("training.compare.setting")}</span></th>
                {jobs.map(({ job }, i) => (
                  <th key={job.id} scope="col" className={i === 0 ? "cmp-base" : undefined}>
                    <span className="cmp-swatch" style={{ background: `var(--series-${i + 1})` }} aria-hidden="true" />
                    <Link to={`/fine-tuning/${encodeURIComponent(job.id)}`} className="cmp-job" title={jobName(job)}>{jobName(job)}</Link>
                    {i === 0 && <span className="chip mc-base-tag">{t("training.compare.baseline")}</span>}
                    <div className="cmp-status"><JobStatusChip status={job.status} /></div>
                  </th>
                ))}
              </tr>
            </thead>
            {shownGroups.map((g) => (
              <tbody key={g.key}>
                <tr className="cmp-group"><th scope="rowgroup" colSpan={jobs.length + 1}>{g.title}</th></tr>
                {g.rows.map((r) => {
                  const diff = differs(r.values);
                  return (
                    <tr key={r.key} className={diff ? "cmp-diff" : undefined} data-row={r.key}>
                      <th scope="row" className="cmp-label">{r.label}{diff && <span className="cmp-mark">{t("training.compare.differs")}</span>}</th>
                      {r.values.map((v, i) => <td key={jobs[i].id} className={diff && i > 0 && v !== r.values[0] ? "cmp-off" : undefined}>{v}</td>)}
                    </tr>
                  );
                })}
              </tbody>
            ))}
          </table>
        </div>
        {onlyDiff && shownGroups.length === 0 && <p className="muted small">{t("training.compare.noDiff")}</p>}
      </section>
    </>
  );
}

// The table's rows in the job page's groups, each value as it is shown (so "differs" means a reader sees a difference).
function compareGroups(t: Translator, jobs: TrainingJob[], events: JobEvent[][], names: Map<string, string>): Group[] {
  const row = (key: string, label: string, get: (j: TrainingJob, i: number) => string): Row => ({ key, label, values: jobs.map(get) });
  const dataset = (ref: string | null) => (ref ? (names.get(ref) ?? ref) : "—");
  // #674: the current attempt's loss, as on the job page (#663); a job not finished yet marks its value "latest".
  const losses = events.map((e) => attemptLosses(e));
  const loss = (j: TrainingJob, v: number | null) => (v === null ? "—"
    : isFinished(j.status) ? v.toFixed(3) : t("training.compare.latestValue", { value: v.toFixed(3) }));
  return [
    { key: "model", title: t("training.group.model"), rows: [
      row("base", t("training.field.base"), (j) => j.model),
      row("adapter", t("training.field.adapter"), (j) => j.fine_tuned_model ?? "—"),
    ] },
    { key: "data", title: t("training.group.data"), rows: [
      row("dataset", t("training.field.dataset"), (j) => dataset(j.training_file)),
      row("validation", t("training.field.validation"), (j) => dataset(j.validation_file)),
      row("tokens", t("training.field.tokens"), (j) => (j.trained_tokens !== null ? t.num(j.trained_tokens) : "—")),
    ] },
    { key: "method", title: t("training.group.method"), rows: [
      row("trainer", t("training.compare.trainer"), (j) => j.trainer),
      row("method", t("training.form.method"), (j) => methodName(j.method?.supervised?.adapter ?? "lora")),
      row("seed", t("training.field.seed"), (j) => String(j.seed)),
    ] },
    { key: "hp", title: t("training.form.hp"), rows: HP_NAMES.map((n) => row(`hp-${n}`, t(`training.hp.${n}`), (j) => {
      const v = j.hyperparameters?.[n];
      return v === "auto" ? t("training.form.auto") : v === undefined || v === null ? "—" : String(v);
    })) },
    { key: "result", title: t("training.compare.result"), rows: [
      row("duration", t("training.compare.duration"), (j) => {
        const took = jobDuration(j);
        return took.seconds === null ? "—" : durationText(t, took.seconds);
      }),
      row("train-loss", t("training.compare.trainLoss"), (j, i) => loss(j, losses[i].train)),
      row("valid-loss", t("training.compare.validLoss"), (j, i) => loss(j, losses[i].valid)),
    ] },
  ];
}
