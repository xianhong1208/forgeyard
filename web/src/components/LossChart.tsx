// A training job's charts by step (1.8.1, #581): the loss curve (training loss and, when the job has a validation
// file, validation loss) and the learning rate, drawn with the usage charts' parts (LineChart's look, crosshair, keys
// and "Show the numbers" table). The x axis runs to the job's total steps once the trainer reports them, so a running
// job's curve fills from the left.
import { useId, useState, type KeyboardEvent, type PointerEvent } from "react";

import { useT } from "../i18n/react";
import { keepApart, labelIndexes, textUnits } from "../lib/charts";
import { lossTicks, type LossPoint } from "../lib/training";
import { useWidth } from "./LineChart";

const HEIGHT = 240;
const NARROW = 520;
const PAD = { top: 14, right: 14, bottom: 30 };

type Series = { id: string; name: string; slot: number; pick: (p: LossPoint) => number | null | undefined };

export function LossChart({ points, totalSteps }: { points: LossPoint[]; totalSteps: number | null }) {
  const t = useT();
  const lines: Series[] = [{ id: "train", name: t("training.chart.train"), slot: 0, pick: (p) => p.train }];
  if (points.some((p) => p.valid !== null)) lines.push({ id: "valid", name: t("training.chart.valid"), slot: 1, pick: (p) => p.valid });
  return <StepChart points={points.filter((p) => p.train !== null || p.valid !== null)} totalSteps={totalSteps} lines={lines}
    title={t("training.chart.title")} yLabel={t("training.chart.yLoss")}
    value={(v) => t.num(v, { maximumFractionDigits: 4 })} tick={(v) => t.num(v, { maximumFractionDigits: 3 })} />;
}

export function LearningRateChart({ points, totalSteps }: { points: LossPoint[]; totalSteps: number | null }) {
  const t = useT();
  const lines: Series[] = [{ id: "lr", name: t("training.chart.lrName"), slot: 2, pick: (p) => p.lr }];
  const exp = (v: number) => (v === 0 ? "0" : v.toExponential(1));
  return <StepChart points={points.filter((p) => typeof p.lr === "number")} totalSteps={totalSteps} lines={lines}
    title={t("training.chart.lrTitle")} yLabel={t("training.chart.yLr")} value={(v) => v.toExponential(2)} tick={exp} />;
}

function StepChart({ points, totalSteps, lines, title, yLabel, value: fmt, tick }: {
  points: LossPoint[]; totalSteps: number | null; lines: Series[]; title: string; yLabel: string;
  value: (v: number) => string; tick: (v: number) => string;
}) {
  const t = useT();
  const [box, width] = useWidth();
  const [active, setActive] = useState<number | null>(null);
  const id = useId();
  const n = points.length;
  const narrow = width < NARROW;
  const height = narrow ? 200 : HEIGHT;
  const series = lines;
  const loss = fmt;
  const max = Math.max(0, ...points.flatMap((p) => series.map((s) => s.pick(p) ?? 0)));
  const ticks = lossTicks(max, narrow ? 3 : 4);
  const top = ticks[ticks.length - 1];
  const tickText = ticks.map(tick);
  const left = Math.max(28, 10 + 7 * Math.max(...tickText.map(textUnits)));
  const plotW = Math.max(40, width - left - PAD.right);
  const plotH = height - PAD.top - PAD.bottom;
  const last = Math.max(1, totalSteps ?? 0, points[n - 1]?.step ?? 0);
  const x = (step: number) => left + (step / last) * plotW;
  const y = (v: number) => PAD.top + plotH - (top ? (v / top) * plotH : 0);
  // x labels: steps at round numbers, none overlapping (10.5 px Martian Mono: about 7.4 px a character).
  const stepTicks = lossTicks(last, narrow ? 3 : 6).filter((s) => s <= last && Number.isInteger(s));
  const room = labelIndexes(stepTicks.length, Math.floor(plotW / 56)).map((i) => stepTicks[i]);
  const spans = room.map((s): [number, number] => {
    const w = textUnits(t.num(s)) * 7.4;
    return [x(s) - w / 2, x(s) + w / 2];
  });
  const xLabels = keepApart(spans, 14).map((k) => room[k]);

  const path = (pick: (p: LossPoint) => number | null) => {
    let d = "";
    let pen = false;
    for (const p of points) {
      const v = pick(p);
      if (v === null) continue;   // validation loss comes only with evaluation steps: join the steps that have it
      d += `${pen ? "L" : "M"}${x(p.step).toFixed(1)},${y(v).toFixed(1)}`;
      pen = true;
    }
    return d;
  };
  const value = (p: LossPoint, s: Series): number | null => s.pick(p) ?? null;

  const pick = (e: PointerEvent<SVGRectElement>) => {
    if (!n) return;
    const r = e.currentTarget.getBoundingClientRect();
    const step = ((e.clientX - r.left) / Math.max(1, r.width)) * last;
    let best = 0;
    for (let i = 1; i < n; i++) if (Math.abs(points[i].step - step) < Math.abs(points[best].step - step)) best = i;
    setActive(best);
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
  const a = active !== null && active < n ? points[active] : null;
  const epochText = (p: LossPoint) => (typeof p.epoch === "number" ? ` · ${t("training.chart.epoch", { epoch: t.num(p.epoch, { maximumFractionDigits: 2 }) })}` : "");
  const readout = a ? t("training.chart.readout", {
    step: t.num(a.step) + epochText(a),
    values: series.map((s) => `${s.name} ${value(a, s) === null ? "—" : loss(value(a, s)!)}`).join(t("usage.chart.join")),
  }) : "";
  const tipLeft = a ? Math.min(Math.max(x(a.step), 100), width - 100) : 0;
  const colour = (s: Series) => `var(--series-${s.slot + 1})`;

  return (
    <div className="lc ft-chart">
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
          {xLabels.map((s) => (
            <text key={s} className="lc-tick" x={x(s)} y={height - 8} textAnchor="middle">{t.num(s)}</text>
          ))}
          {a && <line className="lc-cross" x1={x(a.step)} x2={x(a.step)} y1={PAD.top} y2={PAD.top + plotH} />}
          {series.map((s) => {
            const pts = points.filter((p) => value(p, s) !== null);
            return (
              <g key={s.id} className="lc-line" style={{ stroke: colour(s) }}>
                {pts.length === 1 ? <circle cx={x(pts[0].step)} cy={y(value(pts[0], s)!)} r={4} style={{ fill: colour(s) }} />
                  : <path d={path((p) => value(p, s))} />}
                {a && value(a, s) !== null && <circle className="lc-dot" cx={x(a.step)} cy={y(value(a, s)!)} r={4.5} style={{ fill: colour(s) }} />}
              </g>
            );
          })}
          <rect className="lc-hit" x={left} y={PAD.top} width={plotW} height={plotH}
            onPointerMove={pick} onPointerDown={pick} onPointerLeave={() => setActive(null)} />
        </svg>
        {a && (
          <div className="lc-tip" style={{ left: tipLeft }} aria-hidden="true">
            <div className="lc-tip-title">{t("training.chart.step", { step: t.num(a.step) })}{epochText(a)}</div>
            {series.map((s) => (
              <div key={s.id} className="lc-tip-row"><span className="lc-swatch" style={{ background: colour(s) }} />
                <span className="lc-tip-name">{s.name}</span><span className="lc-tip-value">{value(a, s) === null ? "—" : loss(value(a, s)!)}</span></div>
            ))}
          </div>
        )}
        <p id={`${id}-read`} className="sr-only" aria-live="polite">{readout}</p>
      </div>
      <p className="ft-axis ft-axis-x" aria-hidden="true">{t("training.chart.xStep")}</p>
      <ul className="lc-legend" aria-label={t("training.chart.legend", { title })}>
        {series.map((s) => {
          const latest = [...points].reverse().find((p) => value(p, s) !== null);
          return (
            <li key={s.id}><span className="lc-key" style={{ borderColor: colour(s) }} aria-hidden="true" />
              <span className="lc-legend-name">{s.name}</span>
              {latest && <span className="lc-legend-value">{loss(value(latest, s)!)}</span>}</li>
          );
        })}
      </ul>
      <details className="lc-numbers">
        <summary>{t("usage.chart.numbers")}</summary>
        <div className="table-wrap">
          <table className="table lc-table">
            <caption className="sr-only">{title}</caption>
            <thead><tr><th scope="col">{t("training.chart.stepHead")}</th>{series.map((s) => <th key={s.id} scope="col">{s.name}</th>)}</tr></thead>
            <tbody>
              {points.map((p) => (
                <tr key={p.step}>
                  <th scope="row" data-label={t("training.chart.stepHead")}>{t.num(p.step)}</th>
                  {series.map((s) => <td key={s.id} data-label={s.name} className="num">{value(p, s) === null ? "—" : loss(value(p, s)!)}</td>)}
                </tr>
              )).reverse()}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}
