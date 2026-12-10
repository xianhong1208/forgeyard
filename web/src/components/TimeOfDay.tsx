// A time of day as "HH:MM" on a 24-hour clock, set by click: an hour select and a minute select (steps of `step`
// minutes; a stored minute off the steps stays selectable). No AM/PM, no typing, the same on desktop and phone.
import { useT } from "../i18n/react";

const pad = (n: number) => String(n).padStart(2, "0");

export function TimeOfDay({ id, label, value, onChange, step = 15 }: {
  id: string; label: string; value: string; onChange: (hhmm: string) => void; step?: number;
}) {
  const t = useT();
  const [h, m] = /^\d\d:\d\d$/.test(value) ? [value.slice(0, 2), value.slice(3)] : ["00", "00"];
  const minutes = Array.from({ length: Math.ceil(60 / step) }, (_, i) => pad(i * step));
  if (!minutes.includes(m)) {
    minutes.push(m);
    minutes.sort();
  }
  return (
    <div className="field time-of-day" role="group" aria-labelledby={`${id}-label`}>
      <label id={`${id}-label`} htmlFor={id}>{label}</label>
      <div className="time-of-day-pick">
        <select id={id} aria-label={t("common.timeHour", { label })} value={h} onChange={(e) => onChange(`${e.target.value}:${m}`)}>
          {Array.from({ length: 24 }, (_, i) => <option key={i} value={pad(i)}>{pad(i)}</option>)}
        </select>
        <span aria-hidden="true">:</span>
        <select aria-label={t("common.timeMinute", { label })} value={m} onChange={(e) => onChange(`${h}:${e.target.value}`)}>
          {minutes.map((x) => <option key={x} value={x}>{x}</option>)}
        </select>
      </div>
    </div>
  );
}
