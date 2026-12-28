// A training job's charts (1.8.1, #581), made to work like Weights & Biases' run charts without sending anything
// anywhere: one panel per metric the trainer reports (loss: training and validation; learning rate; gradient norm), in
// a grid. Shared above the grid: smoothing (an exponential moving average, the raw line faint behind) and the x axis
// (step or epoch). In each panel: click a legend item to hide or show its line, drag across the plot to zoom into
// that x range (Reset zoom, or a double click, goes back), hover or use the arrow keys for every line's value at a step,
// and "Show the numbers" for the table. The x axis runs to the job's total steps once the trainer reports them, so a
// running job's curve fills from the left. Drawn with the usage charts' parts (LineChart's look).
// The compare page (#599) draws the same panels with one line per job (the first, the baseline, bolder) and one legend
// above them that hides or shows a job in every panel.
import { useId, useState, type KeyboardEvent, type PointerEvent } from "react";

import { useT } from "../i18n/react";
import { keepApart, labelIndexes, textUnits } from "../lib/charts";
import { lossTicks, rangeTicks, smooth, type LossPoint, type SystemPoint } from "../lib/training";
import { useWidth } from "./LineChart";

const HEIGHT = 240;
const SMALL = 190;
const NARROW = 520;
const PAD = { top: 14, right: 14, bottom: 30 };
const DRAG_PX = 8;   // a drag shorter than this is a click, not a zoom

// The x axis: a training step or epoch (the metrics lines, LossPoint), or the minutes since the job started (the
// system samples, SystemPoint, #603).
type Axis = "step" | "epoch" | "time";
type Point = LossPoint | SystemPoint;
// A line: the points it is drawn from (a job's), the value it takes from each, its colour slot, and the job's total
// steps (the axis runs to the largest). On a job's page every line reads the same points; on the compare page (#599)
// each line is one job's, and the baseline's is drawn bolder.
type Series<P extends Point = LossPoint> = {
  id: string; name: string; slot: number; points: P[]; total: number | null;
  pick: (p: P) => number | null | undefined; bold?: boolean;
};
type Panel<P extends Point = LossPoint> = {
  id: string; title: string; yLabel: string; lines: Series<P>[]; value: (v: number) => string; tick: (v: number) => string; wide?: boolean;
};
const stepOf = (p: Point) => ("step" in p ? p.step : 0);
const epochOf = (p: Point) => ("epoch" in p && typeof p.epoch === "number" ? p.epoch : null);

/** One job on the compare page (#599): its name in the legend, its metrics as points, its total steps. */
export type ChartRun = { id: string; name: string; points: LossPoint[]; totalSteps: number | null };

// A job's page: `points` and `totalSteps`, one panel per metric with its own legend. The compare page: `runs`, the
// first one the baseline; one line per job in every panel and one legend for all panels above them.
export function MetricCharts(props: { points: LossPoint[]; totalSteps: number | null } | { runs: ChartRun[] }) {
  const t = useT();
  const [weight, setWeight] = useState(0);
  const [axis, setAxis] = useState<Axis>("step");
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const runs = "runs" in props ? props.runs : null;
  const one = "runs" in props ? null : props;
  const everyPoint = runs ? runs.flatMap((r) => r.points) : (one?.points ?? []);
  const hasEpoch = everyPoint.some((p) => typeof p.epoch === "number");
  const shownAxis: Axis = hasEpoch ? axis : "step";
  const lossFmt = (v: number) => t.num(v, { maximumFractionDigits: 4 });
  const exp = (v: number) => (v === 0 ? "0" : v.toExponential(1));
  const lossTick = (v: number) => t.num(v, { maximumFractionDigits: 3 });
  const twoOrMore = (points: LossPoint[], pick: (p: LossPoint) => number | null | undefined) => points.filter((p) => typeof pick(p) === "number").length > 1;
  // #604: token accuracy as a percentage; perplexity worked out here as exp(loss), never stored
  const pct = (v: number) => t.num(v, { style: "percent", maximumFractionDigits: 1 });
  const pctTick = (v: number) => t.num(v, { style: "percent", maximumFractionDigits: 0 });
  const ppl = (loss: number | null | undefined) => (typeof loss === "number" ? Math.exp(loss) : null);
  const pplFmt = (v: number) => t.num(v, { maximumFractionDigits: 2 });
  const pplTick = (v: number) => t.num(v, { maximumFractionDigits: 1 });
  const panels: Panel[] = [];
  if (runs) {
    // A job that never reported this metric has no line in its panel (its colour stays its own in every panel).
    const perRun = (pick: Series["pick"]): Series[] => runs.map((r, i) => ({ id: r.id, name: r.name, slot: i, points: r.points, total: r.totalSteps, pick, bold: i === 0 }))
      .filter((s) => s.points.some((p) => typeof pick(p) === "number"));
    panels.push({ id: "loss", title: t("training.chart.train"), yLabel: t("training.chart.yLoss"), lines: perRun((p) => p.train), value: lossFmt, tick: lossTick, wide: true });
    if (everyPoint.some((p) => p.valid !== null)) {
      panels.push({ id: "valid", title: t("training.chart.valid"), yLabel: t("training.chart.yLoss"), lines: perRun((p) => p.valid), value: lossFmt, tick: lossTick, wide: true });
    }
    if (runs.some((r) => twoOrMore(r.points, (p) => p.lr))) {
      panels.push({ id: "lr", title: t("training.chart.lrTitle"), yLabel: t("training.chart.yLr"), lines: perRun((p) => p.lr), value: (v) => v.toExponential(2), tick: exp });
    }
    if (runs.some((r) => twoOrMore(r.points, (p) => p.grad))) {
      panels.push({ id: "grad", title: t("training.chart.gradTitle"), yLabel: t("training.chart.yGrad"), lines: perRun((p) => p.grad), value: lossFmt, tick: lossTick });
    }
    if (runs.some((r) => twoOrMore(r.points, (p) => p.acc))) {
      panels.push({ id: "acc", title: t("training.chart.accTrainTitle"), yLabel: t("training.chart.yAcc"), lines: perRun((p) => p.acc), value: pct, tick: pctTick });
    }
    if (runs.some((r) => twoOrMore(r.points, (p) => p.train))) {
      panels.push({ id: "ppl", title: t("training.chart.pplTrainTitle"), yLabel: t("training.chart.yPpl"), lines: perRun((p) => ppl(p.train)), value: pplFmt, tick: pplTick });
    }
  } else if (one) {
    const { points, totalSteps } = one;
    const line = (id: string, name: string, slot: number, pick: Series["pick"]): Series => ({ id, name, slot, points, total: totalSteps, pick });
    const lossLines: Series[] = [line("train", t("training.chart.train"), 0, (p) => p.train)];
    if (points.some((p) => p.valid !== null)) lossLines.push(line("valid", t("training.chart.valid"), 1, (p) => p.valid));
    panels.push({ id: "loss", title: t("training.chart.title"), yLabel: t("training.chart.yLoss"), lines: lossLines, value: lossFmt, tick: lossTick, wide: true });
    if (twoOrMore(points, (p) => p.lr)) {
      panels.push({ id: "lr", title: t("training.chart.lrTitle"), yLabel: t("training.chart.yLr"),
        lines: [line("lr", t("training.chart.lrName"), 2, (p) => p.lr)], value: (v) => v.toExponential(2), tick: exp });
    }
    if (twoOrMore(points, (p) => p.grad)) {
      panels.push({ id: "grad", title: t("training.chart.gradTitle"), yLabel: t("training.chart.yGrad"),
        lines: [line("grad", t("training.chart.gradName"), 3, (p) => p.grad)], value: lossFmt, tick: lossTick });
    }
    if (twoOrMore(points, (p) => p.acc) || twoOrMore(points, (p) => p.vacc)) {
      const accLines = [line("acc", t("training.chart.trainName"), 0, (p) => p.acc)];
      if (points.some((p) => typeof p.vacc === "number")) accLines.push(line("vacc", t("training.chart.validName"), 1, (p) => p.vacc));
      panels.push({ id: "acc", title: t("training.chart.accTitle"), yLabel: t("training.chart.yAcc"), lines: accLines, value: pct, tick: pctTick });
    }
    if (twoOrMore(points, (p) => p.train)) {
      const pplLines = [line("ppl", t("training.chart.trainName"), 0, (p) => ppl(p.train))];
      if (points.some((p) => p.valid !== null)) pplLines.push(line("vppl", t("training.chart.validName"), 1, (p) => ppl(p.valid)));
      panels.push({ id: "ppl", title: t("training.chart.pplTitle"), yLabel: t("training.chart.yPpl"), lines: pplLines, value: pplFmt, tick: pplTick });
    }
  }
  const toggle = (key: string) => setHidden((h) => {
    const next = new Set(h);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
  });
  const id = useId();
  return (
    <div className="mc">
      <div className="mc-toolbar">
        <div className="mc-smooth">
          <label htmlFor={`${id}-smooth`}>{t("training.chart.smoothing")}</label>
          <input id={`${id}-smooth`} type="range" min={0} max={0.99} step={0.01} value={weight}
            onChange={(e) => setWeight(Number(e.target.value))} aria-valuetext={weight ? t.num(weight) : t("training.chart.raw")} />
          <output htmlFor={`${id}-smooth`} className="mono small">{weight ? t.num(weight, { minimumFractionDigits: 2 }) : t("training.chart.raw")}</output>
        </div>
        <div className="mc-axis">
          <span className="field-label" id={`${id}-axis`}>{t("training.chart.xAxis")}</span>
          <div className="segmented" role="group" aria-labelledby={`${id}-axis`}>
            {(["step", "epoch"] as const).map((a) => (
              <button key={a} type="button" className={shownAxis === a ? "on" : ""} aria-pressed={shownAxis === a}
                disabled={a === "epoch" && !hasEpoch} onClick={() => setAxis(a)}>{t(`training.chart.axis.${a}`)}</button>
            ))}
          </div>
        </div>
      </div>
      <p className="muted small mc-howto">{t(runs ? "training.compare.howto" : "training.chart.howto")}</p>
      {runs && (
        <ul className="lc-legend mc-legend mc-runs" aria-label={t("training.compare.legend")}>
          {runs.map((r, i) => {
            const off = hidden.has(r.id);
            return (
              <li key={r.id}>
                <button type="button" className={`mc-key${off ? " off" : ""}${i === 0 ? " mc-key-base" : ""}`} aria-pressed={!off} onClick={() => toggle(r.id)}
                  title={t(off ? "training.chart.showLine" : "training.chart.hideLine", { name: r.name })}>
                  <span className="lc-key" style={{ borderColor: `var(--series-${i + 1})` }} aria-hidden="true" />
                  <span className="lc-legend-name">{r.name}</span>
                  {i === 0 && <span className="chip mc-base-tag">{t("training.compare.baseline")}</span>}
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <div className="mc-grid">
        {panels.map((p) => <StepChart key={`${p.id}-${shownAxis}`} panel={p} axis={shownAxis} weight={weight}
          shared={runs ? { hidden } : null} />)}
      </div>
    </div>
  );
}

// A stop of the crosshair: an x where a shown line has a point.
type Stop = { x: number; p: Point };

function StepChart<P extends Point>({ panel, axis, weight, shared }: {
  panel: Panel<P>; axis: Axis; weight: number;
  // The compare page: which jobs are hidden is chosen in the legend above every panel.
  shared: { hidden: ReadonlySet<string> } | null;
}) {
  const t = useT();
  const [box, width] = useWidth();
  const [active, setActive] = useState<number | null>(null);
  const [ownHidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const [zoom, setZoom] = useState<[number, number] | null>(null);
  const [drag, setDrag] = useState<{ from: number; to: number } | null>(null);
  const id = useId();
  const { title, yLabel, value: fmt, tick } = panel;
  const hidden = shared ? shared.hidden : ownHidden;
  const narrow = width < NARROW;
  const height = narrow || !panel.wide ? SMALL : HEIGHT;
  // A job's page: every line reads the same points, so a stop is one step with each line's value at it. The compare
  // page: each job has its own steps; at a stop each job shows its value at that x or the last one before it.
  const onePoints = panel.lines.every((s) => s.points === panel.lines[0]?.points);

  // x of a point on this axis; each line's points with a value, oldest first, smoothed over all of them (as W&B does).
  const xOf = (p: P): number | null => (axis === "time" ? ("minutes" in p ? p.minutes : null) : axis === "step" ? stepOf(p) : epochOf(p));
  const has = new Map(panel.lines.map((s) => [s.id, s.points.filter((p) => xOf(p) !== null && typeof s.pick(p) === "number")]));
  const pts = (s: Series<P>) => has.get(s.id) ?? [];
  const smoothed = new Map(panel.lines.map((s) => [s.id, smooth(pts(s).map((p) => s.pick(p) as number), weight)]));
  // The end of the axis: the largest of the lines' last step (or total steps once known), of their last epoch, or of
  // their last sample's minute.
  const ends = panel.lines.map((s) => {
    const last = pts(s)[pts(s).length - 1];
    if (!last) return 0;
    if (axis === "time") return xOf(last) ?? 0;
    const step = stepOf(last);
    const epoch = epochOf(last);
    if (axis === "step") return Math.max(s.total ?? 0, step);
    return Math.max(epoch ?? 0, s.total && step && epoch ? (epoch * s.total) / step : 0);
  });
  const end = axis === "step" ? Math.max(1, ...ends) : (Math.max(0, ...ends) || 1);
  const [lo, hi] = zoom ?? [0, end];

  const series = panel.lines.filter((s) => !hidden.has(s.id));
  const inRange = (s: Series<P>) => pts(s).map((p, i) => ({ p, i, x: xOf(p)! })).filter((d) => d.x >= lo && d.x <= hi);
  // The stops in range: the x values where a visible line has a value (a hidden line's steps are not stops).
  const byX = new Map<number, Point>();
  for (const s of series) for (const d of inRange(s)) if (!byX.has(d.x)) byX.set(d.x, d.p);
  const shown: Stop[] = [...byX.entries()].sort((a, b) => a[0] - b[0]).map(([x, p]) => ({ x, p }));
  const n = shown.length;
  // The index (in the line's points) of a line's value at a stop: the point at that x; on the compare page the last
  // point at or before it, as long as the line has not ended before it.
  const at = (s: Series<P>, x: number, exact = onePoints): number | null => {
    const list = pts(s);
    let best: number | null = null;
    for (let i = 0; i < list.length; i++) {
      const v = xOf(list[i])!;
      if (v === x) return i;
      if (v < x) best = i;
    }
    if (exact || best === null || best === list.length - 1) return null;
    return best;
  };
  const raw = (s: Series<P>, i: number | null) => (i === null ? null : (s.pick(pts(s)[i]) ?? null));
  const val = (s: Series<P>, i: number | null) => (i === null ? null : (smoothed.get(s.id)?.[i] ?? null));

  const max = Math.max(0, ...series.flatMap((s) => inRange(s).flatMap((d) => [raw(s, d.i) ?? 0, val(s, d.i) ?? 0])));
  const ticks = lossTicks(max, narrow ? 3 : 4);
  const top = ticks[ticks.length - 1];
  const tickText = ticks.map(tick);
  const left = Math.max(28, 10 + 7 * Math.max(...tickText.map(textUnits)));
  const plotW = Math.max(40, width - left - PAD.right);
  const plotH = height - PAD.top - PAD.bottom;
  const x = (v: number) => left + ((v - lo) / Math.max(1e-9, hi - lo)) * plotW;
  const y = (v: number) => PAD.top + plotH - (top ? (v / top) * plotH : 0);
  const xNum = (v: number) => (axis === "step" ? t.num(v) : t.num(v, { maximumFractionDigits: axis === "time" ? 1 : 2 }));
  // x labels at round numbers, none overlapping (10.5 px Martian Mono: about 7.4 px a character).
  const candidates = (zoom ? rangeTicks(lo, hi, narrow ? 3 : 6) : lossTicks(end, narrow ? 3 : 6))
    .filter((v) => v >= lo && v <= hi && (axis !== "step" || Number.isInteger(v)));
  const room = labelIndexes(candidates.length, Math.floor(plotW / 56)).map((i) => candidates[i]);
  const spans = room.map((v): [number, number] => {
    const w = textUnits(xNum(v)) * 7.4;
    return [x(v) - w / 2, x(v) + w / 2];
  });
  const xLabels = keepApart(spans, 14).map((k) => room[k]);

  // validation loss comes only with evaluation steps: the line joins the steps that have it
  const path = (s: Series<P>, get: (i: number) => number | null) => inRange(s)
    .map((d) => [d.x, get(d.i)] as const).filter(([, v]) => v !== null)
    .map(([px, v], k) => `${k ? "L" : "M"}${x(px).toFixed(1)},${y(v!).toFixed(1)}`).join("");

  const toData = (e: PointerEvent<SVGRectElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const f = Math.min(1, Math.max(0, (e.clientX - r.left) / Math.max(1, r.width)));
    return { px: e.clientX - r.left, v: lo + f * (hi - lo) };
  };
  const nearest = (v: number) => {
    if (!n) return null;
    let best = 0;
    for (let k = 1; k < n; k++) if (Math.abs(shown[k].x - v) < Math.abs(shown[best].x - v)) best = k;
    return best;
  };
  const down = (e: PointerEvent<SVGRectElement>) => {
    const { px } = toData(e);
    e.currentTarget.setPointerCapture?.(e.pointerId);
    setDrag({ from: px, to: px });
    setActive(nearest(toData(e).v));
  };
  const move = (e: PointerEvent<SVGRectElement>) => {
    const d = toData(e);
    if (drag) setDrag({ ...drag, to: d.px });
    setActive(nearest(d.v));
  };
  const up = (e: PointerEvent<SVGRectElement>) => {
    if (!drag) return;
    const r = e.currentTarget.getBoundingClientRect();
    const to = e.clientX - r.left;
    setDrag(null);
    if (Math.abs(to - drag.from) < DRAG_PX) return;
    const at_ = (px: number) => lo + (Math.min(Math.max(px, 0), Math.max(1, r.width)) / Math.max(1, r.width)) * (hi - lo);
    const a = at_(Math.min(drag.from, to));
    const b = at_(Math.max(drag.from, to));
    if (b > a) {
      setZoom([a, b]);
      setActive(null);
    }
  };
  const keys = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!n) return;
    const cur = active ?? n - 1;
    const next = e.key === "ArrowLeft" ? cur - 1 : e.key === "ArrowRight" ? cur + 1 : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : null;
    if (next === null) {
      if (e.key === "Escape") setActive(null);
      return;
    }
    e.preventDefault();
    setActive(Math.max(0, Math.min(n - 1, next)));
  };
  const toggle = (s: Series<P>) => setHidden((h) => {
    const next = new Set(h);
    if (next.has(s.id)) next.delete(s.id);
    else next.add(s.id);
    return next;
  });

  const a = active !== null && active < n ? shown[active] : null;
  const epochText = (p: Point) => {
    const e = epochOf(p);
    return e !== null ? ` · ${t("training.chart.epoch", { epoch: t.num(e, { maximumFractionDigits: 2 }) })}` : "";
  };
  // The tooltip's title: the step (and its epoch) on a job's page; on the compare page the x of the stop alone, since
  // each job reaches an epoch at its own step; on the time axis the minutes since the job started.
  const stopTitle = (d: Stop) => axis === "time" ? t("training.system.at", { minutes: xNum(d.x) })
    : onePoints ? t("training.chart.step", { step: t.num(stepOf(d.p)) }) + epochText(d.p)
    : axis === "step" ? t("training.chart.step", { step: t.num(d.x) }) : t("training.chart.epochAt", { epoch: t.num(d.x, { maximumFractionDigits: 2 }) });
  const both = (s: Series<P>, i: number | null) => {
    const v = val(s, i);
    const r0 = raw(s, i);
    if (v === null) return "—";
    return weight > 0 && r0 !== null ? `${fmt(v)} (${fmt(r0)})` : fmt(v);
  };
  const values = a ? series.map((s) => `${s.name} ${both(s, at(s, a.x))}`).join(t("usage.chart.join")) : "";
  const readout = !a ? "" : axis === "time" ? t("training.system.readout", { time: stopTitle(a), values })
    : t("training.chart.readout", { step: onePoints ? t.num(stepOf(a.p)) + epochText(a.p) : stopTitle(a), values });
  const headKey = axis === "time" ? "training.system.minutesHead" : axis === "epoch" && !onePoints ? "training.chart.epochHead" : "training.chart.stepHead";
  const tipLeft = a ? Math.min(Math.max(x(a.x), 100), width - 100) : 0;
  const colour = (s: Series<P>) => `var(--series-${s.slot + 1})`;

  return (
    <section className={`lc ft-chart mc-panel${panel.wide ? " mc-wide" : ""}`} aria-labelledby={`${id}-title`}>
      <div className="mc-head">
        <h3 id={`${id}-title`}>{title}</h3>
        {zoom && <button type="button" className="btn btn-small" onClick={() => setZoom(null)}>{t("training.chart.resetZoom")}</button>}
      </div>
      <p className="ft-axis ft-axis-y" aria-hidden="true">{yLabel}</p>
      <div ref={box} className="lc-plot" tabIndex={0} role="group" aria-roledescription={t("usage.chart.roledescription")}
        aria-label={t(axis === "time" ? "training.system.keys" : "training.chart.keys", { title })} aria-describedby={`${id}-read`}
        onKeyDown={keys} onFocus={() => setActive((v) => v ?? (n ? n - 1 : null))} onBlur={() => setActive(null)}>
        <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true" focusable="false">
          {ticks.map((v, i) => (
            <g key={v}>
              <line className={i === 0 ? "lc-base" : "lc-grid"} x1={left} x2={left + plotW} y1={y(v)} y2={y(v)} />
              <text className="lc-tick" x={left - 8} y={y(v)} dy="0.32em" textAnchor="end">{tickText[i]}</text>
            </g>
          ))}
          {xLabels.map((v) => (
            <text key={v} className="lc-tick" x={x(v)} y={height - 8} textAnchor="middle">{xNum(v)}</text>
          ))}
          {a && <line className="lc-cross" x1={x(a.x)} x2={x(a.x)} y1={PAD.top} y2={PAD.top + plotH} />}
          {/* The baseline last, so it is drawn on top of the others. */}
          {[...series].sort((p, q) => Number(!!p.bold) - Number(!!q.bold)).map((s) => {
            const with_ = inRange(s).filter((d) => val(s, d.i) !== null);
            const dot = a ? at(s, a.x) : null;
            const dotX = dot === null ? null : xOf(pts(s)[dot]);
            return (
              <g key={s.id} className={`lc-line${s.bold ? " mc-base" : ""}`} data-series={s.id} style={{ stroke: colour(s) }}>
                {weight > 0 && with_.length > 1 && <path className="mc-raw" d={path(s, (i) => raw(s, i))} />}
                {with_.length === 1 ? <circle cx={x(with_[0].x)} cy={y(val(s, with_[0].i)!)} r={s.bold ? 5 : 4} style={{ fill: colour(s) }} />
                  : with_.length > 1 && <path className="mc-main" d={path(s, (i) => val(s, i))} />}
                {dotX !== null && dotX >= lo && dotX <= hi && val(s, dot) !== null && <circle className="lc-dot" cx={x(dotX)} cy={y(val(s, dot)!)} r={4.5} style={{ fill: colour(s) }} />}
              </g>
            );
          })}
          {drag && Math.abs(drag.to - drag.from) >= DRAG_PX && (
            <rect className="mc-select" x={left + Math.min(drag.from, drag.to)} y={PAD.top} width={Math.abs(drag.to - drag.from)} height={plotH} />
          )}
          <rect className="lc-hit mc-hit" x={left} y={PAD.top} width={plotW} height={plotH}
            onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerLeave={() => { if (!drag) setActive(null); }}
            onDoubleClick={() => setZoom(null)} />
        </svg>
        {a && (
          <div className="lc-tip" style={{ left: tipLeft }} aria-hidden="true">
            <div className="lc-tip-title">{stopTitle(a)}</div>
            {series.map((s) => (
              <div key={s.id} className="lc-tip-row"><span className="lc-swatch" style={{ background: colour(s) }} />
                <span className="lc-tip-name">{s.name}</span><span className="lc-tip-value">{both(s, at(s, a.x))}</span></div>
            ))}
          </div>
        )}
        <p id={`${id}-read`} className="sr-only" aria-live="polite">{readout}</p>
      </div>
      <p className="ft-axis ft-axis-x" aria-hidden="true">{t(axis === "step" ? "training.chart.xStep" : axis === "time" ? "training.system.xTime" : "training.chart.xEpoch")}</p>
      {!shared && (
        <ul className="lc-legend mc-legend" aria-label={t("training.chart.legend", { title })}>
          {panel.lines.map((s) => {
            const off = hidden.has(s.id);
            const list = smoothed.get(s.id) ?? [];
            const latest = list.length ? list[list.length - 1] : null;
            return (
              <li key={s.id}>
                <button type="button" className={`mc-key${off ? " off" : ""}`} aria-pressed={!off} onClick={() => toggle(s)}
                  title={t(off ? "training.chart.showLine" : "training.chart.hideLine", { name: s.name })}>
                  <span className="lc-key" style={{ borderColor: colour(s) }} aria-hidden="true" />
                  <span className="lc-legend-name">{s.name}</span>
                  {latest !== null && <span className="lc-legend-value">{fmt(latest)}</span>}
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <details className="lc-numbers">
        <summary>{t("usage.chart.numbers")}</summary>
        <div className="table-wrap">
          <table className="table lc-table">
            <caption className="sr-only">{title}</caption>
            <thead><tr><th scope="col">{t(headKey)}</th>{panel.lines.map((s) => <th key={s.id} scope="col">{s.name}</th>)}</tr></thead>
            <tbody>
              {shown.map((d) => (
                <tr key={d.x}>
                  <th scope="row" data-label={t(headKey)}>{onePoints && axis !== "time" ? t.num(stepOf(d.p)) : xNum(d.x)}</th>
                  {panel.lines.map((s) => {
                    const r0 = raw(s, at(s, d.x, true));
                    return <td key={s.id} data-label={s.name} className="num">{r0 === null ? "—" : fmt(r0)}</td>;
                  })}
                </tr>
              )).reverse()}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}

const GIB = 1024 ** 3;

// The job page's System group (#603): GPU memory (the job's own, its card's used and total, and the estimate it was
// placed with) and GPU utilisation, or a CPU job's machine CPU utilisation, by minutes since the job started. The same
// panels as the training curves (tooltip, zoom, legend, "Show the numbers"), without smoothing or an axis choice.
export function SystemCharts({ points, estimate }: { points: SystemPoint[]; estimate: number | null }) {
  const t = useT();
  const gib = (v: number) => t.num(v, { maximumFractionDigits: v < 10 ? 1 : 0 });
  const memFmt = (v: number) => `${t.num(v, { maximumFractionDigits: 1 })} GiB`;
  const pct = (v: number) => t.num(v / 100, { style: "percent", maximumFractionDigits: 0 });
  const any = (pick: (p: SystemPoint) => number | null) => points.some((p) => pick(p) !== null);
  const line = (id: string, name: string, slot: number, pick: (p: SystemPoint) => number | null): Series<SystemPoint> =>
    ({ id, name, slot, points, total: null, pick });
  const panels: Panel<SystemPoint>[] = [];
  if (any((p) => p.used) || any((p) => p.own)) {
    const lines: Series<SystemPoint>[] = [];
    if (any((p) => p.own)) lines.push(line("own", t("training.system.own"), 0, (p) => (p.own === null ? null : p.own / GIB)));
    if (any((p) => p.used)) lines.push(line("used", t("training.system.cardUsed"), 1, (p) => (p.used === null ? null : p.used / GIB)));
    if (any((p) => p.total)) lines.push(line("total", t("training.system.cardTotal"), 2, (p) => (p.total === null ? null : p.total / GIB)));
    if (estimate) lines.push(line("estimate", t("training.system.estimate"), 3, () => estimate / GIB));
    panels.push({ id: "mem", title: t("training.system.memTitle"), yLabel: t("training.system.yMem"), lines, value: memFmt, tick: gib, wide: true });
  }
  if (any((p) => p.util)) {
    panels.push({ id: "util", title: t("training.system.utilTitle"), yLabel: t("training.system.yUtil"),
      lines: [line("util", t("training.system.utilName"), 4, (p) => p.util)], value: pct, tick: pct });
  }
  if (any((p) => p.cpu)) {
    panels.push({ id: "cpu", title: t("training.system.cpuTitle"), yLabel: t("training.system.yCpu"),
      lines: [line("cpu", t("training.system.cpuName"), 4, (p) => p.cpu)], value: pct, tick: pct });
  }
  // Why the job's own memory has no line: the newest sample's code (an agent before 1.7.2 reports none).
  const code = any((p) => p.own) ? null : ([...points].reverse().find((p) => p.ownCode)?.ownCode ?? null);
  return (
    <div className="mc">
      <p className="muted small mc-howto">{t("training.system.howto")}</p>
      {code && <p className="muted small ft-system-note">{code === "not_reported" ? t("training.system.ownNotReported") : t("training.system.ownNotMeasured", { code })}</p>}
      <div className="mc-grid">
        {panels.map((p) => <StepChart key={p.id} panel={p} axis="time" weight={0} shared={null} />)}
      </div>
    </div>
  );
}
