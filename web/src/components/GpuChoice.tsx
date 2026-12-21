// 1.7.0 (#433): the GPU choice of the deploy and edit forms, once one machine is named: Automatic (any card
// Forgeyard may use there, as before) or some of that machine's allowed cards, sent by their keys ("<vendor>:<uuid>").
// And the deployment page's line about it: the cards chosen, and why a chosen card cannot be used any more.
import { useState } from "react";

import { Notice } from "./ui";
import { bytes } from "../lib/machines";
import type { GpuChoiceCard, Machine } from "../lib/types";
import { useT } from "../i18n/react";

type Props = {
  id: string;                     // prefix of the fields' ids ("d" on the deploy form, "e" on the edit form)
  machine: Machine;
  value: string[];                // the chosen keys; [] = Automatic
  onChange: (keys: string[]) => void;
  kept?: GpuChoiceCard[];         // edit form: what the deployment chose, so a card that left still shows
  gpus: number;                   // GPUs one replica needs
};

export function GpuChoiceField({ id, machine, value, onChange, kept = [], gpus }: Props) {
  const t = useT();
  const [choose, setChoose] = useState(value.length > 0);
  const cards = (machine.accelerators ?? []).filter((a) => a.vendor !== "cpu" && a.allowed);
  // A card the deployment chose that is no longer allowed or no longer there: shown, so it can be taken off.
  const left = kept.filter((c) => c.state !== "ok" && value.includes(c.key));
  const toggle = (key: string) => onChange(value.includes(key) ? value.filter((k) => k !== key) : [...value, key]);
  const pick = (on: boolean) => {
    setChoose(on);
    if (!on) onChange([]);
  };
  const short = choose && value.length > 0 && value.length < gpus;
  return (
    <fieldset className="allowlist gpu-choice" aria-describedby={`${id}-gpu-hint`}>
      <legend>{t("deploy.gpu.legend", { name: machine.name })}</legend>
      <label className="card-pick">
        <input type="radio" name={`${id}-gpu-choice`} checked={!choose} onChange={() => pick(false)} /> {t("deploy.gpu.auto")}
      </label>
      <label className="card-pick">
        <input type="radio" name={`${id}-gpu-choice`} checked={choose} disabled={cards.length === 0 && left.length === 0}
          onChange={() => pick(true)} /> {t("deploy.gpu.these")}
      </label>
      {choose && (
        <div className="allowlist-cards" role="group" aria-label={t("deploy.gpu.cards")}>
          {cards.map((a) => (
            <label key={a.key} className="card-pick">
              <input type="checkbox" checked={value.includes(a.key)} onChange={() => toggle(a.key)} />
              <span className="mono">#{a.index}</span>
              <span className="small">{a.model}</span>
              {a.vram_free !== null && <span className="small muted">{t("deploy.gpu.free", { size: bytes(a.vram_free) })}</span>}
              {a.assigned_to && <span className="chip chip-tone-run">{t("machine.inUse", { name: a.assigned_to })}</span>}
            </label>
          ))}
          {left.map((c) => (
            <label key={c.key} className="card-pick">
              <input type="checkbox" checked onChange={() => toggle(c.key)} />
              <span className="mono">{c.index !== null ? `#${c.index}` : c.key}</span>
              <span className="chip chip-tone-bad">{c.state === "gone" ? t("deploy.gpu.gone") : t("deploy.gpu.notAllowed")}</span>
            </label>
          ))}
        </div>
      )}
      <p className="field-hint" id={`${id}-gpu-hint`}>{choose ? t("deploy.gpu.theseHint") : t("deploy.gpu.autoHint")}</p>
      {short && <p className="field-error">{t("deploy.gpu.short", { count: gpus })}</p>}
    </fieldset>
  );
}

// The deployment page: which cards it chose ("GPU #4, #5"), or nothing when it is Automatic.
export function gpuChoiceText(cards: GpuChoiceCard[]): string {
  return cards.map((c) => (c.index !== null ? `#${c.index}` : c.key)).join(", ");
}

// The deployment page: a chosen card that cannot be used any more, and what to do.
export function GpuChoiceNotice({ machine, cards }: { machine: string; cards: GpuChoiceCard[] }) {
  const t = useT();
  const bad = cards.filter((c) => c.state !== "ok");
  if (bad.length === 0) return null;
  return (
    <Notice tone="warn">
      {bad.map((c) => (
        <span key={c.key} className="gpu-choice-left">
          {c.state === "gone"
            ? t("deployment.gpuChoice.gone", { card: c.key, machine })
            : t("deployment.gpuChoice.notAllowed", { card: `#${c.index}`, machine })}{" "}
        </span>
      ))}
      {t("deployment.gpuChoice.what", { count: cards.filter((c) => c.state === "ok").length })}
    </Notice>
  );
}
