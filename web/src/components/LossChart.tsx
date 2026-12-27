// A training job's charts (1.8.1, #581), made to work like Weights & Biases' run charts without sending anything
// anywhere: one panel per metric the trainer reports (loss: training and validation; learning rate; gradient norm), in
// a grid. Shared above the grid: smoothing (an exponential moving average, the raw line faint behind) and the x axis
// (step or epoch). In each panel: click a legend item to hide or show its line, drag across the plot to zoom into
// that x range (Reset zoom, or a double click, goes back), hover or use the arrow keys for every line's value at a step,
// and "Show the numbers" for the table. The x axis runs to the job's total steps once the trainer reports them, so a
// running job's curve fills from the left. Drawn with the usage charts' parts (LineChart's look).
import { useId, useState, type KeyboardEvent, type PointerEvent } from "react";

import { useT } from "../i18n/react";
import { keepApart, labelIndexes, textUnits } from "../lib/charts";
import { lossTicks, rangeTicks, smooth, type LossPoint } from "../lib/training";
import { useWidth } from "./LineChart";

const HEIGHT = 240;
const SMALL = 190;
const NARROW = 520;
const PAD = { top: 14, right: 14, bottom: 30 };
const DRAG_PX = 8;   // a drag shorter than this is a click, not a zoom

type Axis = "step" | "epoch";
type Series = { id: string; name: string; slot: number; pick: (p: LossPoint) => number | null | undefined };
type Panel = { id: string; title: string; yLabel: string; lines: Series[]; value: (v: number) => string; tick: (v: number) => string; wide?: boolean };

export function MetricCharts({ points, totalSteps }: { points: LossPoint[]; totalSteps: number | null }) {
  const t = useT();
  const [weight, setWeight] = useState(0);
  const [axis, setAxis] = useState<Axis>("step");
  const hasEpoch = points.some((p) => typeof p.epoch === "number");
  const shownAxis: Axis = hasEpoch ? axis : "step";
  const lossFmt = (v: number) => t.num(v, { maximumFractionDigits: 4 });
  const exp = (v: number) => (v === 0 ? "0" : v.toExponential(1));
  const panels: Panel[] = [];
  const lossLines: Series[] = [{ id: "train", name: t("training.chart.train"), slot: 0, pick: (p) => p.train }];
  if (points.some((p) => p.valid !== null)) lossLines.push({ id: "valid", name: t("training.chart.valid"), slot: 1, pick: (p) => p.valid });
  panels.push({ id: "loss", title: t("training.chart.title"), yLabel: t("training.chart.yLoss"), lines: lossLines, value: lossFmt,
    tick: (v) => t.num(v, { maximumFractionDigits: 3 }), wide: true });
  const twoOrMore = (pick: (p: LossPoint) => number | null | undefined) => points.filter((p) => typeof pick(p) === "number").length > 1;
  if (twoOrMore((p) => p.lr)) {
    panels.push({ id: "lr", title: t("training.chart.lrTitle"), yLabel: t("training.chart.yLr"),
      lines: [{ id: "lr", name: t("training.chart.lrName"), slot: 2, pick: (p) => p.lr }], value: (v) => v.toExponential(2), tick: exp });
  }
  if (twoOrMore((p) => p.grad)) {
    panels.push({ id: "grad", title: t("training.chart.gradTitle"), yLabel: t("training.chart.yGrad"),
      lines: [{ id: "grad", name: t("training.chart.gradName"), slot: 3, pick: (p) => p.grad }], value: lossFmt,
      tick: (v) => t.num(v, { maximumFractionDigits: 3 }) });
  }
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
      <p className="muted small mc-howto">{t("training.chart.howto")}</p>
      <div className="mc-grid">
        {panels.map((p) => <StepChart key={`${p.id}-${shownAxis}`} panel={p} points={points.filter((x) => p.lines.some((s) => typeof s.pick(x) === "number"))}
          totalSteps={totalSteps} axis={shownAxis} weight={weight} />)}
      </div>
    </div>
  );
}

function StepChart({ panel, points, totalSteps, axis, weight }: {
  panel: Panel; points: LossPoint[]; totalSteps: number | null; axis: Axis; weight: number;
}) {
  const t = useT();
  const [box, width] = useWidth();
  const [active, setActive] = useState<number | null>(null);
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const [zoom, setZoom] = useState<[number, number] | null>(null);
  const [drag, setDrag] = useState<{ from: number; to: number } | null>(null);
  const id = useId();
  const { title, yLabel, value: fmt, tick } = panel;
  const narrow = width < NARROW;
  const height = narrow || !panel.wide ? SMALL : HEIGHT;
  const series = panel.lines.filter((s) => !hidden.has(s.id));

  // x of a point on this axis; the end of the axis (the job's last step, or its last epoch, once known).
  const xOf = (p: LossPoint) => (axis === "step" ? p.step : (p.epoch ?? null));
  const all = points.filter((p) => xOf(p) !== null);
  const lastPoint = all[all.length - 1];
  const end = axis === "step"
    ? Math.max(1, totalSteps ?? 0, lastPoint?.step ?? 0)
    : Math.max(lastPoint?.epoch ?? 0, totalSteps && lastPoint?.step && lastPoint.epoch ? (lastPoint.epoch * totalSteps) / lastPoint.step : 0) || 1;
  const [lo, hi] = zoom ?? [0, end];

  // Smoothed values per series over every point it has (not only the zoomed ones), as W&B does.
  const smoothed = new Map(panel.lines.map((s) => [s.id, smooth(all.map((p) => s.pick(p) ?? null), weight)]));
  const raw = (i: number, s: Series) => all[i] ? (s.pick(all[i]) ?? null) : null;
  // The steps in range where a visible line has a value (a hidden line's steps are not stops for the crosshair).
  const shown = all.map((p, i) => ({ p, i, x: xOf(p)! }))
    .filter((d) => d.x >= lo && d.x <= hi && series.some((s) => raw(d.i, s) !== null));
  const n = shown.length;
  const val = (i: number, s: Series) => smoothed.get(s.id)?.[i] ?? null;

  const max = Math.max(0, ...shown.flatMap((d) => series.flatMap((s) => [raw(d.i, s) ?? 0, val(d.i, s) ?? 0])));
  const ticks = lossTicks(max, narrow ? 3 : 4);
  const top = ticks[ticks.length - 1];
  const tickText = ticks.map(tick);
  const left = Math.max(28, 10 + 7 * Math.max(...tickText.map(textUnits)));
  const plotW = Math.max(40, width - left - PAD.right);
  const plotH = height - PAD.top - PAD.bottom;
  const x = (v: number) => left + ((v - lo) / Math.max(1e-9, hi - lo)) * plotW;
  const y = (v: number) => PAD.top + plotH - (top ? (v / top) * plotH : 0);
  const xNum = (v: number) => (axis === "step" ? t.num(v) : t.num(v, { maximumFractionDigits: 2 }));
  // x labels at round numbers, none overlapping (10.5 px Martian Mono: about 7.4 px a character).
  const candidates = (zoom ? rangeTicks(lo, hi, narrow ? 3 : 6) : lossTicks(end, narrow ? 3 : 6))
    .filter((v) => v >= lo && v <= hi && (axis === "epoch" || Number.isInteger(v)));
  const room = labelIndexes(candidates.length, Math.floor(plotW / 56)).map((i) => candidates[i]);
  const spans = room.map((v): [number, number] => {
    const w = textUnits(xNum(v)) * 7.4;
    return [x(v) - w / 2, x(v) + w / 2];
  });
  const xLabels = keepApart(spans, 14).map((k) => room[k]);

  const path = (get: (i: number) => number | null) => {
    let d = "";
    let pen = false;
    for (const s of shown) {
      const v = get(s.i);
      if (v === null) continue;   // validation loss comes only with evaluation steps: join the steps that have it
      d += `${pen ? "L" : "M"}${x(s.x).toFixed(1)},${y(v).toFixed(1)}`;
      pen = true;
    }
    return d;
  };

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
    const at = (px: number) => lo + (Math.min(Math.max(px, 0), Math.max(1, r.width)) / Math.max(1, r.width)) * (hi - lo);
    const a = at(Math.min(drag.from, to));
    const b = at(Math.max(drag.from, to));
    if (b > a) {
      setZoom([a, b]);
      setActive(null);
    }
  };
  const keys = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!n) return;
    const at = active ?? n - 1;
    const next = e.key === "ArrowLeft" ? at - 1 : e.key === "ArrowRight" ? at + 1 : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : null;
    if (next === null) {
      if (e.key === "Escape") setActive(null);
      return;
    }
    e.preventDefault();
    setActive(Math.max(0, Math.min(n - 1, next)));
  };
  const toggle = (s: Series) => setHidden((h) => {
    const next = new Set(h);
    if (next.has(s.id)) next.delete(s.id);
    else next.add(s.id);
    return next;
  });

  const a = active !== null && active < n ? shown[active] : null;
  const epochText = (p: LossPoint) => (typeof p.epoch === "number" ? ` · ${t("training.chart.epoch", { epoch: t.num(p.epoch, { maximumFractionDigits: 2 }) })}` : "");
  const both = (i: number, s: Series) => {
    const v = val(i, s);
    const r0 = raw(i, s);
    if (v === null) return "—";
    return weight > 0 && r0 !== null ? `${fmt(v)} (${fmt(r0)})` : fmt(v);
  };
  const readout = a ? t("training.chart.readout", {
    step: t.num(a.p.step) + epochText(a.p),
    values: series.map((s) => `${s.name} ${both(a.i, s)}`).join(t("usage.chart.join")),
  }) : "";
  const tipLeft = a ? Math.min(Math.max(x(a.x), 100), width - 100) : 0;
  const colour = (s: Series) => `var(--series-${s.slot + 1})`;

  return (
    <section className={`lc ft-chart mc-panel${panel.wide ? " mc-wide" : ""}`} aria-labelledby={`${id}-title`}>
      <div className="mc-head">
        <h3 id={`${id}-title`}>{title}</h3>
        {zoom && <button type="button" className="btn btn-small" onClick={() => setZoom(null)}>{t("training.chart.resetZoom")}</button>}
      </div>
      <p className="ft-axis ft-axis-y" aria-hidden="true">{yLabel}</p>
      <div ref={box} className="lc-plot" tabIndex={0} role="group" aria-roledescription={t("usage.chart.roledescription")}
        aria-label={t("training.chart.keys", { title })} aria-describedby={`${id}-read`}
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
          {series.map((s) => {
            const with_ = shown.filter((d) => val(d.i, s) !== null);
            return (
              <g key={s.id} className="lc-line" data-series={s.id} style={{ stroke: colour(s) }}>
                {weight > 0 && with_.length > 1 && <path className="mc-raw" d={path((i) => raw(i, s))} />}
                {with_.length === 1 ? <circle cx={x(with_[0].x)} cy={y(val(with_[0].i, s)!)} r={4} style={{ fill: colour(s) }} />
                  : <path className="mc-main" d={path((i) => val(i, s))} />}
                {a && val(a.i, s) !== null && <circle className="lc-dot" cx={x(a.x)} cy={y(val(a.i, s)!)} r={4.5} style={{ fill: colour(s) }} />}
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
            <div className="lc-tip-title">{t("training.chart.step", { step: t.num(a.p.step) })}{epochText(a.p)}</div>
            {series.map((s) => (
              <div key={s.id} className="lc-tip-row"><span className="lc-swatch" style={{ background: colour(s) }} />
                <span className="lc-tip-name">{s.name}</span><span className="lc-tip-value">{both(a.i, s)}</span></div>
            ))}
          </div>
        )}
        <p id={`${id}-read`} className="sr-only" aria-live="polite">{readout}</p>
      </div>
      <p className="ft-axis ft-axis-x" aria-hidden="true">{t(axis === "step" ? "training.chart.xStep" : "training.chart.xEpoch")}</p>
      <ul className="lc-legend mc-legend" aria-label={t("training.chart.legend", { title })}>
        {panel.lines.map((s) => {
          const off = hidden.has(s.id);
          const list = smoothed.get(s.id) ?? [];
          let latest: number | null = null;
          for (let i = list.length - 1; i >= 0 && latest === null; i--) latest = list[i];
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
      <details className="lc-numbers">
        <summary>{t("usage.chart.numbers")}</summary>
        <div className="table-wrap">
          <table className="table lc-table">
            <caption className="sr-only">{title}</caption>
            <thead><tr><th scope="col">{t("training.chart.stepHead")}</th>{panel.lines.map((s) => <th key={s.id} scope="col">{s.name}</th>)}</tr></thead>
            <tbody>
              {shown.map((d) => (
                <tr key={d.p.step}>
                  <th scope="row" data-label={t("training.chart.stepHead")}>{t.num(d.p.step)}</th>
                  {panel.lines.map((s) => <td key={s.id} data-label={s.name} className="num">{raw(d.i, s) === null ? "—" : fmt(raw(d.i, s)!)}</td>)}
                </tr>
              )).reverse()}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}
