// 1.7.2 (#471): the LoRA adapters a deployment serves, on the deploy and edit forms: the catalog's adapters of the
// chosen model, each ticked to serve it and answering under a model name of its own (default: its catalog name).
import { Link } from "react-router";

import { useT } from "../i18n/react";
import type { CatalogModel } from "../lib/types";

export type AdapterPick = { model: string; served_name: string };

// The catalog's adapters of a model (by its id), in name order.
export function adaptersOf(models: CatalogModel[] | undefined, baseId: number | undefined): CatalogModel[] {
  if (baseId === undefined) return [];
  return (models ?? []).filter((m) => m.task === "adapter" && m.base?.id === baseId).sort((a, b) => a.name.localeCompare(b.name));
}

// What the API takes: the adapter's catalog name and, when given, the model name it answers to.
export function adaptersBody(picks: AdapterPick[]): { model: string; served_name?: string }[] {
  return picks.map((p) => (p.served_name.trim() ? { model: p.model, served_name: p.served_name.trim() } : { model: p.model }));
}

export function AdapterPicker({ prefix, choices, value, onChange, engineServes }: {
  prefix: string;                    // the ids' prefix ("d" on the deploy form, "e" on the edit form)
  choices: CatalogModel[];           // the catalog's adapters of the deployment's model
  value: AdapterPick[];
  onChange: (v: AdapterPick[]) => void;
  engineServes: boolean;             // the engine serves LoRA adapters (vLLM)
}) {
  const t = useT();
  if (choices.length === 0 && value.length === 0) return null;
  const picked = (name: string) => value.find((p) => p.model === name);
  const toggle = (name: string, on: boolean) =>
    onChange(on ? [...value, { model: name, served_name: "" }] : value.filter((p) => p.model !== name));
  const rename = (name: string, served: string) =>
    onChange(value.map((p) => (p.model === name ? { ...p, served_name: served } : p)));
  return (
    <section className="panel" aria-labelledby={`${prefix}-adapters-title`}>
      <h2 id={`${prefix}-adapters-title`}>{t("deploy.adapters.title")}</h2>
      <p className="field-hint">{t("deploy.adapters.lead")}</p>
      {!engineServes && <p className="field-error" role="alert">{t("deploy.adapters.engineNo")}</p>}
      <ul className="adapter-picks">
        {choices.map((a) => {
          const p = picked(a.name);
          return (
            <li key={a.id} className="adapter-pick">
              <label className="check-line" htmlFor={`${prefix}-ad-${a.id}`}>
                <input id={`${prefix}-ad-${a.id}`} type="checkbox" checked={!!p} disabled={!engineServes && !p}
                  onChange={(e) => toggle(a.name, e.target.checked)} />
                <span><Link to={`/models/${encodeURIComponent(a.name)}`} className="mono">{a.name}</Link>
                  {a.adapter && <span className="muted small"> · {t("deploy.adapters.rank", { rank: String(a.adapter.rank) })}</span>}</span>
              </label>
              {p && (
                <div className="field adapter-served">
                  <label htmlFor={`${prefix}-ad-${a.id}-name`}>{t("deploy.adapters.served")}</label>
                  <input id={`${prefix}-ad-${a.id}-name`} className="mono" value={p.served_name} placeholder={a.name}
                    onChange={(e) => rename(a.name, e.target.value)} />
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
