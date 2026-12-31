import {
  IconArrowUpCircle, IconBrain, IconCpu, IconEngine, IconLock, IconMicrophone, IconMovie, IconPhoto, IconPhotoAi, IconPlus, IconPuzzle, IconScan,
  IconTags, IconVectorBezier2,
} from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, Navigate, useSearchParams } from "react-router";

import { useAuth } from "../auth";
import { AbilityChips } from "../components/AbilityChips";
import { TrialCardChip } from "../components/EngineTrials";
import { DownloadDialog, DownloadList, useDownloads } from "../components/DownloadTo";
import { CheckBar, UpdateBadge } from "../components/EngineUpdates";
import { ModelKindIcon } from "../components/Fleet";
import { HelpLink, HelpLinks } from "../components/HelpLink";
import { RowMenu } from "../components/Menu";
import { CopyBlock, CopyBox, Notice, PageHeader } from "../components/ui";
import { useT } from "../i18n/react";
import { AddModel } from "./AddModel";
import { api, errorText } from "../lib/api";
import {
  type CatalogType, type EngineFilter, type ModelState, cachedOn, catalogType, engineFilterParam, engineMatches, modelState, typeCounts, typeParam,
} from "../lib/catalog";
import { catalogDownloads } from "../lib/downloads";
import { engineCarry } from "../lib/engineImages";
import { imageTag, when } from "../lib/format";
import { abilities } from "../lib/imageEdit";
import { bytes } from "../lib/machines";
import { HARDWARE_LABEL, type Hardware, engineHardware, freeName, groupEngines, newerCount, renameRecipe } from "../lib/engines";
import { catalogKind, engineHref, modelHref } from "../lib/pages";
import { TASK_LABEL, mediaText, params, shortSource, taskLabel } from "../lib/models";
import type { CatalogModel, CatalogResponse, EngineUpdate, EngineUpdatesResponse, Machine, MachineCache, MachinesResponse, ModelDownload, ModelSources,
  Recipe, RecipeVariant } from "../lib/types";
import { useApi } from "../lib/useApi";

// 1.4 (#92): Models is the model library: what can be deployed (Catalog), how each kind of model
// runs (Engines: recipes in the API and in recipe files) and, for admins, where models may come from
// (Sources). What runs now is on Serving.
export type LibraryTab = "catalog" | "engines" | "sources";

// The tab in the address. Sources is for admins: anyone else gets the Catalog. 1.3's Models page
// showed the deployments with no tab or ?tab=deployments and the routes at ?tab=routes: those open
// Serving (null here). The names used only while 1.4 was made (serving, library, model-library) are
// gone, so they land on the Catalog like any unknown tab.
export function libraryTab(raw: string | null, admin: boolean): LibraryTab | null {
  if (raw === "deployments" || raw === "routes") return null;
  if (raw === "engines") return "engines";
  if (raw === "sources" && admin) return "sources";
  return "catalog";
}

export function ModelsPage() {
  const [search] = useSearchParams();
  const { user } = useAuth();
  const tab = libraryTab(search.get("tab"), user?.role === "admin");
  if (tab === null) return <Navigate to="/serving" replace />;
  return <Library tab={tab} />;
}

function Library({ tab }: { tab: LibraryTab }) {
  const [, setSearch] = useSearchParams();
  const { user } = useAuth();
  const admin = user?.role === "admin";
  const t = useT();
  const cat = useApi<CatalogResponse>("/models");
  const tabs: { id: LibraryTab; label: string }[] = [
    { id: "catalog", label: cat.data ? t("library.tab.catalogCount", { count: String(cat.data.models.length) }) : t("library.tab.catalog") },
    { id: "engines", label: t("library.tab.engines") },
    ...(admin ? [{ id: "sources" as const, label: t("library.tab.sources") }] : []),
  ];
  return (
    <>
      <PageHeader
        index={t("library.index")}
        title={t("library.title")}
        lead={t("library.lead")}
        actions={cat.data?.can_deploy && (
          <Link to="/serving/deploy" className="btn btn-primary"><IconPlus size={16} aria-hidden="true" /> {t("library.deploy")}</Link>
        )}
      />
      <HelpLinks>
        <HelpLink page="quick-start" anchor="5-add-a-recommended-model">{t("library.help.first")}</HelpLink>
        <HelpLink page="concepts" anchor="models-engines-and-estimates">{t("library.help.concepts")}</HelpLink>
        <HelpLink page="how-to" anchor="download-a-model-before-deploying-it">{t("library.help.download")}</HelpLink>
      </HelpLinks>
      <div className="tabs" role="tablist" aria-label={t("library.title")}>
        {tabs.map((x) => (
          <button key={x.id} type="button" role="tab" aria-selected={tab === x.id} className={tab === x.id ? "on" : ""}
            onClick={() => setSearch(x.id === "catalog" ? {} : { tab: x.id })}>{x.label}</button>
        ))}
      </div>
      {cat.error ? <Notice tone="error">{cat.error}</Notice>
        : !cat.data ? <p className="muted">{t("common.loading")}</p>
          : tab === "catalog" ? <Catalog data={cat.data} reload={cat.reload} />
            : tab === "engines" ? <Engines data={cat.data} reload={cat.reload} />
              : cat.data.sources ? <Sources sources={cat.data.sources} onSaved={cat.reload} /> : null}
    </>
  );
}

// Preview 2026-12-30 (Tony: "like the Machines pages"): the catalog as cards. Chips on top count the models of each
// type and filter by it (?type=); each card says the model's type, name and source, whether it is deployed, in cache
// or not downloaded yet, one line of facts, one dot per machine (in its cache or not), the engines that run it, and
// Deploy with the rest in "⋯". The downloads ahead of a deployment ("Download to…", 1.4) show on the model's card while
// under way or just failed (1.6.2).
function Catalog({ data, reload }: { data: CatalogResponse; reload: () => void }) {
  const t = useT();
  const [params, setParams] = useSearchParams();
  const type = typeParam(params.get("type"));
  const dl = useDownloads("/downloads");
  const ms = useApi<MachinesResponse>("/machines");
  const machines = useMemo(() => (ms.data?.machines ?? []).filter((m) => m.status !== "revoked"), [ms.data]);
  const caches = useCaches(ms.data ? machines : null);
  const [dialog, setDialog] = useState<CatalogModel | null>(null);
  const [note, setNote] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const reloadDl = dl.reload;
  const byModel = (id: number): ModelDownload[] => catalogDownloads((dl.data?.downloads ?? []).filter((d) => d.model?.id === id));
  const said = (tone: "ok" | "error") => (text: string) => { setNote({ tone, text }); reloadDl(); };
  const pick = (next: CatalogType | null) => {
    const q = new URLSearchParams(params);
    if (next) q.set("type", next); else q.delete("type");
    setParams(q);
  };
  const shown = type ? data.models.filter((m) => catalogType(m) === type) : data.models;
  return (
    <>
      {note && <Notice tone={note.tone}>{note.text}</Notice>}
      {dialog && <DownloadDialog model={dialog} onClose={() => setDialog(null)} onStarted={said("ok")} />}
      {data.can_manage && <AddModel onAdded={reload} empty={data.models.length === 0} />}
      <h2 id="catalog-title" className="sr-only">{t("library.tab.catalog")}</h2>
      {data.models.length === 0 ? (
        <section className="panel" aria-labelledby="catalog-title">
          <p className="muted small catalog-empty">{data.can_manage ? t("library.catalog.emptyManage") : t("library.catalog.emptyUser")}</p>
        </section>
      ) : (
        <>
          <div className="fchips" role="group" aria-label={t("library.cat.types")}>
            <button type="button" className="fchip" aria-pressed={type === null} data-type="all" onClick={() => pick(null)}>
              <span>{t("library.cat.all")}</span> <strong>{t.num(data.models.length)}</strong>
            </button>
            {typeCounts(data.models).map(({ type: x, count }) => (
              <button key={x} type="button" className="fchip" aria-pressed={type === x} data-type={x} onClick={() => pick(x)}>
                <TypeIcon type={x} size={16} /> <span>{t(`library.cat.type.${x}`)}</span> <strong>{t.num(count)}</strong>
              </button>
            ))}
          </div>
          {shown.length === 0 ? <p className="empty-line">{t("library.cat.noneOfType", { type: t(`library.cat.type.${type as CatalogType}`) })}</p> : (
            <div className="tiles lib-tiles" aria-labelledby="catalog-title">
              {shown.map((m) => (
                <ModelCard key={m.id} m={m} machines={machines} caches={caches} canManage={data.can_manage} canDeploy={data.can_deploy} reload={reload}
                  downloads={byModel(m.id)} onDownload={() => setDialog(m)} onChanged={said("ok")} onError={said("error")} />
              ))}
            </div>
          )}
        </>
      )}
    </>
  );
}

// Each machine's model cache as its agent last reported it, for the dots on the cards (one request per machine; a
// machine that cannot answer holds nothing we know of).
function useCaches(machines: Machine[] | null): Record<number, MachineCache | null> {
  const [caches, setCaches] = useState<Record<number, MachineCache | null>>({});
  const ids = machines ? machines.map((m) => m.id).join(",") : null;
  useEffect(() => {
    if (!ids) return;
    let alive = true;
    void Promise.all(ids.split(",").map((id) => api<MachineCache>(`/machines/${id}/cache`).then((c) => [Number(id), c] as const, () => [Number(id), null] as const)))
      .then((list) => { if (alive) setCaches(Object.fromEntries(list)); });
    return () => { alive = false; };
  }, [ids]);
  return caches;
}

const TYPE_ICON: Record<CatalogType, typeof IconBrain> = {
  chat: IconBrain, embed: IconVectorBezier2, classify: IconTags, speech: IconMicrophone, image: IconPhotoAi, video: IconMovie,
  vision: IconScan, adapter: IconPuzzle,
};

function TypeIcon({ type, size }: { type: CatalogType; size: number }) {
  const I = TYPE_ICON[type];
  return <I size={size} stroke={1.7} aria-hidden="true" />;
}

// A model's mark: its type's plate, the icon of its task (text to speech and speech to text differ).
export function ModelMark({ m, size }: { m: CatalogModel; size: number }) {
  const t = useT();
  const type = catalogType(m);
  return (
    <span className={`typemark typemark-${type}`} style={{ width: size, height: size }} role="img" aria-label={t(`library.cat.type.${type}`)}
      title={t(`library.cat.type.${type}`)}>
      {type === "adapter" ? <TypeIcon type="adapter" size={Math.round(size * 0.54)} /> : <ModelKindIcon kind={catalogKind(m)} size={Math.round(size * 0.54)} />}
    </span>
  );
}

const STATE_CHIP: Record<ModelState, string> = { deployed: "chip-tone-ok", cached: "chip-tone-wait", local: "chip-tone-off", none: "" };

function ModelCard({ m, machines, caches, canManage, canDeploy, reload, downloads, onDownload, onChanged, onError }: {
  m: CatalogModel; machines: Machine[]; caches: Record<number, MachineCache | null>; canManage: boolean; canDeploy: boolean; reload: () => void;
  downloads: ModelDownload[]; onDownload: () => void; onChanged: (text: string) => void; onError: (text: string) => void;
}) {
  const t = useT();
  const [error, setError] = useState<string | null>(null);
  const src = shortSource(m);
  const on = cachedOn(caches, m.id);
  const state = modelState(m, on.length);
  const name = m.title ?? m.name;
  const remove = async () => {
    if (!window.confirm(t("library.removeConfirm", { name: m.name }))) return;
    try {
      await api(`/models/${m.id}`, { method: "DELETE" });
      reload();
    } catch (e) {
      setError(errorText(e));
    }
  };
  const stateText = state === "deployed" ? t.plural("library.cat.state.deployed", m.deployments)
    : state === "cached" ? t.plural("library.cat.state.cached", on.length)
    : t(`library.cat.state.${state}`);
  const where = machines.map((x) => ({ id: x.id, name: x.name, cached: on.includes(x.id) }));
  return (
    <article className={`tile lib-tile model-tile model-tile-${state}`} aria-label={t("library.cat.card", { name })} data-state={state}>
      <div className="tile-head">
        <ModelMark m={m} size={44} />
        <div className="tile-name">
          <h2 className="lib-name" title={name}><Link to={modelHref(m.name)} className="tile-link">{name}</Link></h2>
          <span className="mono lib-src" title={src.full}>{src.text}{m.mmproj ? t("library.projector") : ""}</span>
        </div>
      </div>
      <div className="lib-where">
        <span className={`chip lib-state ${STATE_CHIP[state]}`} data-testid="model-state">{stateText}</span>
        {where.length > 0 && (
          <span className="dp-dots lib-dots" role="img" data-testid="cache-dots"
            aria-label={t("library.cat.dots", { yes: where.filter((x) => x.cached).map((x) => x.name).join(", ") || "—",
              no: where.filter((x) => !x.cached).map((x) => x.name).join(", ") || "—" })}>
            {where.map((x) => <span key={x.id} className={`dp-dot${x.cached ? " dp-dot-ok" : ""}`} data-cached={x.cached} title={`${x.name} · ${x.cached ? t("library.cat.inCache") : t("library.cat.notInCache")}`} />)}
          </span>
        )}
      </div>
      <p className="lib-line">
        <span className="mono">{m.format}</span>{" · "}<span>{bytes(m.size_bytes)}</span>
        {m.summary.params ? <>{" · "}<span>{t("library.cat.params", { params: params(m.summary.params) })}</span></> : null}
        {" · "}<span className="mono" title={m.license_from ? t("library.licenceFrom", { source: m.license_from.replace("hf://", "") }) : undefined}>{m.license ?? t("library.cat.noLicence")}{m.license_from ? "*" : ""}</span>
        {m.gated && <>{" · "}<span className="muted"><IconLock size={11} aria-hidden="true" /> {t("library.gated")}</span></>}
      </p>
      {(m.modalities?.length || m.vision?.zero_shot || m.vision?.labels || abilities(m).length > 0) ? (
        <div className="chip-row lib-chips">
          {m.modalities && m.modalities.length > 0 && (
            <span className="chip chip-tone-run" title={t("library.takesTitle")}><IconPhoto size={11} aria-hidden="true" /> {mediaText(m.modalities)}</span>
          )}
          <AbilityChips m={m} />
          {m.vision?.zero_shot ? <span className="chip" title={t("library.zeroShotTitle")}>{t("library.findsWhatYouName")}</span>
            : m.vision?.labels ? <span className="chip" title={m.vision.label_examples?.join(", ")}>{t("library.classes", { count: String(m.vision.labels) })}</span> : null}
        </div>
      ) : null}
      <div className="lib-engines small">
        {m.base
          // 1.7.2 (#471): a LoRA adapter runs in a deployment of its base.
          ? <span>{t.rich("library.cat.adapterOf", { base: <Link to={modelHref(m.base.name)} className="mono lib-link">{m.base.name}</Link> })}</span>
          : m.recipes.length
            ? <><span className="muted">{t("library.cat.runsOn")}</span> {m.recipes.map((r) => <Link key={r} to={engineHref(r)} className="chip mono lib-tag">{r}</Link>)}</>
            : <span className="muted">{t("library.cat.noEngine")}</span>}
      </div>
      {downloads.length > 0 && (
        <div className="lib-dl"><DownloadList list={downloads} show="machine" canCancel={canDeploy} onChanged={onChanged} onError={onError} /></div>
      )}
      {error && <p className="field-error">{error}</p>}
      <div className="tile-foot lib-foot">
        <span className="lib-task">{taskLabel(m)}</span>
        <div className="catalog-actions" role="group" aria-label={t("library.actionsFor", { name: m.name })}>
          {canDeploy && m.recipes.length > 0 && <Link className="btn btn-small" to={`/serving/deploy?model=${encodeURIComponent(m.name)}`}>{t("library.deployShort")}</Link>}
          {/* 1.6 (#407): Download to… and Remove are in the card's "⋯" menu, for the same people as before. */}
          <RowMenu label={t("library.moreFor", { name: m.name })} items={[
            ...(canDeploy && m.kind !== "local" ? [{ key: "download", label: t("library.downloadTo"), onSelect: onDownload,
              title: t("library.downloadToTitle", { name: m.name }) }] : []),
            ...(canManage ? [{ key: "remove", label: t("library.remove"), onSelect: () => void remove(),
              disabledReason: m.deployments > 0 ? t("library.deployedFirst") : undefined }] : []),
          ]} />
        </div>
      </div>
    </article>
  );
}

// The engines (recipes in the API and in recipe files): how each kind of model runs, per hardware.
// Admins add one (from scratch or from a copy of a built-in engine), and change or delete their own.
type EngineFormFor = { mode: "add" } | { mode: "edit"; name: string };

// Preview 2026-12-30: the engines as cards under the kind of model they serve (#686's groups). Chips on top count the
// engines, those with a newer version and those for each kind of hardware, and filter by it (?filter=). #686's
// temporary `?layout=cards` flag is gone: cards are the only layout.
function Engines({ data, reload }: { data: CatalogResponse; reload: () => void }) {
  const t = useT();
  const [form, setForm] = useState<EngineFormFor | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [params, setParams] = useSearchParams();
  const filter = engineFilterParam(params.get("filter"));
  // 1.5.2 (#95): the last check for newer versions (everyone reads it; admins check again).
  const updates = useApi<EngineUpdatesResponse>("/engine-updates");
  const [checked, setChecked] = useState<EngineUpdatesResponse | null>(null);
  const upd = checked ?? updates.data;
  const result = upd?.result;
  const done = (text: string) => { setForm(null); setNote(text); reload(); };
  const onChecked = (r: NonNullable<EngineUpdatesResponse["result"]>) => {
    setChecked({ result: r, can_check: true });
    const newer = Object.values(r.engines).filter((e) => e.candidates.length > 0).length;
    setNote(newer ? t("engineupdates.checked", { count: String(newer) }) : t("engineupdates.checkedNone"));
  };
  const pick = (next: EngineFilter | null) => {
    const q = new URLSearchParams(params);
    if (next) q.set("filter", next); else q.delete("filter");
    setParams(q);
  };
  const newer = newerCount(data.recipes, result);
  const hardware = (["nvidia", "amd", "cpu"] as Hardware[]).map((h) => ({ h, count: data.recipes.filter((r) => engineHardware(r).includes(h)).length }))
    .filter((x) => x.count > 0);
  const shown = data.recipes.filter((r) => engineMatches(r, filter, result));
  return (
    <>
      {note && <Notice tone="ok">{note}</Notice>}
      {data.can_manage && !form && (
        <p className="add-model-open">
          <button type="button" className="btn" onClick={() => { setNote(null); setForm({ mode: "add" }); }}>
            <IconPlus size={16} aria-hidden="true" /> {t("library.addEngine")}
          </button>
        </p>
      )}
      {form && <EngineForm key={form.mode === "edit" ? form.name : "add"} edit={form.mode === "edit" ? form.name : null}
        recipes={data.recipes} onDone={done} onCancel={() => setForm(null)} />}
      <section className="engines-list" aria-labelledby="engines-title">
        <h2 id="engines-title" className="sr-only">{t("library.tab.engines")}</h2>
        <div className="fchips" role="group" aria-label={t("library.eng.filters")}>
          <button type="button" className="fchip" aria-pressed={filter === null} data-filter="all" onClick={() => pick(null)}>
            <IconEngine size={16} stroke={1.7} aria-hidden="true" /> <span>{t.plural("library.engines.count", data.recipes.length)}</span>
          </button>
          {result && (
            <button type="button" className={`fchip${newer ? " fchip-heat" : ""}`} aria-pressed={filter === "newer"} data-filter="newer" onClick={() => pick("newer")}>
              <IconArrowUpCircle size={16} stroke={1.7} aria-hidden="true" /> <span>{t.plural("library.eng.newer", newer)}</span>
            </button>
          )}
          {hardware.map(({ h, count }) => (
            <button key={h} type="button" className="fchip" aria-pressed={filter === h} data-filter={h} onClick={() => pick(h)}>
              <span className={`vendor vendor-${h}`}>{h === "cpu" ? <IconCpu size={11} aria-hidden="true" /> : null}{HARDWARE_LABEL[h]}</span> <strong>{t.num(count)}</strong>
            </button>
          ))}
        </div>
        <div className="engine-summary"><CheckBar data={upd} onChecked={onChecked} compact lead={<span>{t("library.engines.lead")}</span>} /></div>
        {shown.length === 0 && <p className="empty-line">{t("library.eng.noneMatch")}</p>}
        {groupEngines(shown).map(({ group, recipes }) => (
          <section key={group} className="engine-group" aria-labelledby={`engine-group-${group}`}>
            <h3 id={`engine-group-${group}`} className="engine-group-head">
              {t(`library.engines.group.${group}`)} <span className="muted engine-group-count">{recipes.length}</span>
            </h3>
            <ul className="tiles lib-tiles engine-tiles">{recipes.map((r) => (
              <li key={r.name}>
                <EngineCard r={r} canManage={data.can_manage} update={r.builtin ? result?.engines[r.name] : undefined} checked={Boolean(result)}
                  onEdit={() => { setNote(null); setForm({ mode: "edit", name: r.name }); }} onDeleted={done} />
              </li>
            ))}</ul>
          </section>
        ))}
      </section>
    </>
  );
}

// A copy's title already ends with its version ("vLLM 0.34.0"): said once.
export function baseTitle(r: Pick<Recipe, "title" | "version">): string {
  return r.title.endsWith(` ${r.version}`) ? r.title.slice(0, -(r.version.length + 1)) : r.title;
}

// One engine: its mark, name and version, Built-in or Custom, what it serves, the hardware it runs on, and the last
// check's result with Review when there is a newer version. Its image, description, variants and offline commands are
// on its page.
function EngineCard({ r, canManage, update, checked, onEdit, onDeleted }: {
  r: Recipe; canManage: boolean; update?: EngineUpdate; checked: boolean; onEdit: () => void; onDeleted: (text: string) => void;
}) {
  const t = useT();
  const [error, setError] = useState<string | null>(null);
  const serves = r.tasks.map((x) => TASK_LABEL[x]).join(t("library.listSep"));
  const hardware = engineHardware(r);
  const remove = async () => {
    if (!window.confirm(t("library.deleteEngineConfirm", { name: r.name }))) return;
    setError(null);
    try {
      await api(`/recipes/${encodeURIComponent(r.name)}`, { method: "DELETE" });
      onDeleted(t("library.engineDeleted", { name: r.name }));
    } catch (e) { setError(errorText(e)); }
  };
  const review = update && update.candidates.length > 0;
  return (
    <article className={`tile lib-tile engine-tile${review ? " engine-tile-newer" : ""}`} aria-label={t("library.engineLabel", { name: r.name })}>
      <div className="tile-head">
        <span className={`typemark typemark-engine${r.builtin ? "" : " typemark-custom"}`} style={{ width: 44, height: 44 }} aria-hidden="true">
          <IconEngine size={24} stroke={1.6} />
        </span>
        <div className="tile-name">
          <h2 className="mono lib-name" title={r.name}><Link to={engineHref(r.name)} className="tile-link">{r.name}</Link></h2>
          <span className="engine-version" title={`${r.engine} ${r.version}`}><span className="engine-version-title">{baseTitle(r)}</span> <span className="mono engine-version-number">{r.version}</span></span>
        </div>
        <span className={`chip engine-source ${r.builtin ? "chip-tone-off" : "chip-tone-run"}`}>{r.builtin ? t("library.builtin") : t("library.custom")}</span>
      </div>
      <p className="lib-line engine-serves" title={serves}>{t("library.serves", { tasks: serves })}</p>
      <div className="engine-facts" aria-label={t("library.runsOn", { list: hardware.map((h) => HARDWARE_LABEL[h]).join(", ") })}>
        {hardware.map((h) => (
          <span key={h} className={`vendor vendor-${h}`}>{h === "cpu" ? <IconCpu size={11} aria-hidden="true" /> : null}{HARDWARE_LABEL[h]}</span>
        ))}
        {r.share === "vram" && <span className="engine-shares small muted" title={t("library.sharesGpuTitle")}>{t("library.sharesGpu")}</span>}
      </div>
      {error && <p className="field-error engine-error" role="alert">{error}</p>}
      <div className="tile-foot lib-foot engine-update">
        <span className="engine-update-state">
          {update && update.status in UPDATE_SHOWN ? <UpdateBadge u={update} />
            : <span className="muted small engine-update-none">{r.builtin && !checked ? t("library.eng.notChecked") : "—"}</span>}
          <TrialCardChip last={r.last_trial} running={r.trial_running} recipe={r.name} />
        </span>
        <span className="catalog-actions">
          {review && <Link to={`${engineHref(r.name)}#updates`} className="btn btn-small engine-review"
            aria-label={t("library.engines.reviewFor", { name: r.name })}>{t("library.engines.review")}</Link>}
          {canManage && !r.builtin && (
            <RowMenu label={t("library.moreFor", { name: r.name })} items={[
              { key: "edit", label: t("library.edit"), onSelect: onEdit },
              { key: "delete", label: t("library.delete"), danger: true, onSelect: () => void remove() },
            ]} />
          )}
        </span>
      </div>
    </article>
  );
}

const UPDATE_SHOWN: Record<string, true> = { newer: true, newer_build: true, up_to_date: true, partly_checked: true, could_not_check: true };

// The commands that carry a container image to a machine that cannot reach the registry, for the
// variant picked (one at a time: the recipe card is narrow and the commands are long).
export function OfflineImages({ name, variants, open }: { name: string; variants: RecipeVariant[]; open?: boolean }) {
  const t = useT();
  const byImage = new Map<string, { names: string[]; checked: boolean }>();
  for (const v of variants) {
    if (v.runtime !== "container" || !v.image) continue;
    const entry = byImage.get(v.image) ?? { names: [], checked: Boolean(v.image_check) };
    entry.names.push(v.name);
    byImage.set(v.image, entry);
  }
  const images = [...byImage];
  const [picked, setPicked] = useState(0);
  if (images.length === 0) return null;
  const [image, e] = images[Math.min(picked, images.length - 1)];
  const carry = engineCarry(image);
  const what = e.names.join(", ");
  const id = `offline-${name}`;
  return (
    <details className="docker-advanced recipe-offline" open={open}>
      <summary className="small">{t("library.offline.summary")}</summary>
      <p className="small">
        {t.rich("library.offline.lead", { link: (text) => <HelpLink page="how-to" anchor="offline-machines">{text}</HelpLink> })}
      </p>
      {images.length > 1 && (
        <div className="field recipe-offline-pick">
          <label htmlFor={id}>{t("library.offline.variant")}</label>
          <select id={id} value={Math.min(picked, images.length - 1)} onChange={(ev) => setPicked(Number(ev.target.value))}>
            {images.map(([img, x], n) => <option key={img} value={n}>{x.names.join(", ")} · {imageTag(img).split("/").pop()}</option>)}
          </select>
        </div>
      )}
      <p className="small mono muted recipe-offline-image">{imageTag(image)}</p>
      <CopyBlock value={carry.save} label={t("library.offline.save", { what })} />
      <CopyBox value={carry.load} label={t("library.offline.load", { what })} />
      <p className="small muted">
        {e.checked ? t("library.offline.checked") : t.rich("library.offline.unchecked", { digest: <code>@sha256:…</code> })}
      </p>
    </details>
  );
}

// Add a custom engine, or change a custom one: its recipe as YAML. A new one can start from a copy of a
// built-in engine under a free name (`from`: that copy at once, as an engine's page's "Copy as a custom engine" does).
// The server checks the YAML; its message is shown here. onDone gets the message and the engine's name.
export function EngineForm({ edit, from, recipes, onDone, onCancel }: {
  edit: string | null; from?: string; recipes: Recipe[]; onDone: (text: string, name: string) => void; onCancel: () => void;
}) {
  const t = useT();
  const [text, setText] = useState("");
  const [start, setStart] = useState(from ?? "");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(edit !== null);
  const [error, setError] = useState<string | null>(null);
  const builtins = recipes.filter((r) => r.builtin);
  useEffect(() => {
    if (edit === null) return;
    let alive = true;
    api<{ recipe: Recipe }>(`/recipes/${encodeURIComponent(edit)}`).then(
      (r) => { if (alive) { setText(r.recipe.yaml ?? ""); setLoading(false); } },
      (e) => { if (alive) { setError(errorText(e)); setLoading(false); } },
    );
    return () => { alive = false; };
  }, [edit]);
  const copy = async (name: string) => {
    setStart(name);
    setError(null);
    if (!name) { setText(""); return; }
    try {
      const r = await api<{ recipe: Recipe }>(`/recipes/${encodeURIComponent(name)}`);
      setText(renameRecipe(r.recipe.yaml ?? "", freeName(`${name}-custom`, recipes.map((x) => x.name))));
    } catch (e) { setError(errorText(e)); }
  };
  const first = useRef(from);
  useEffect(() => {
    if (edit === null && first.current) void copy(first.current);
    first.current = undefined;
    // Once, when the form opens with a copy to start from.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ recipe: Recipe }>(edit === null ? "/recipes" : `/recipes/${encodeURIComponent(edit)}`,
        { method: edit === null ? "POST" : "PUT", body: { yaml: text } });
      onDone(t(edit === null ? "library.engineAdded" : "library.engineSaved", { name: r.recipe.name }), r.recipe.name);
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  return (
    <section className="panel engine-form" aria-labelledby="engine-form-title">
      <div className="panel-head">
        <h2 id="engine-form-title">{edit === null ? t("library.addEngine") : t("library.form.change", { name: edit })}</h2>
        <button type="button" className="btn btn-quiet btn-small" onClick={onCancel}>{t("common.close")}</button>
      </div>
      {edit === null && <p className="engine-form-lead">{t("library.form.lead")}</p>}
      <p className="muted small">
        {t.rich("library.form.what", { link: (x) => <HelpLink page="reference" anchor="built-in-recipes">{x}</HelpLink> })}
      </p>
      {edit === null && (
        <div className="field">
          <label htmlFor="engine-start">{t("library.form.start")}</label>
          <select id="engine-start" value={start} onChange={(e) => void copy(e.target.value)}>
            <option value="">{t("library.form.empty")}</option>
            {builtins.map((r) => <option key={r.name} value={r.name}>{r.name} ({r.engine} {r.version})</option>)}
          </select>
          <p className="field-hint">{t("library.form.startHint")}</p>
        </div>
      )}
      <div className={`field${error ? " has-error" : ""}`}>
        <label htmlFor="engine-yaml">{t("library.form.yaml")}</label>
        <textarea id="engine-yaml" className="mono" rows={16} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false}
          disabled={loading} aria-invalid={error ? true : undefined} aria-describedby={error ? "engine-yaml-error" : undefined} />
        {error && <p className="field-error" id="engine-yaml-error" role="alert">{error}</p>}
      </div>
      <div className="row-gap">
        <button type="button" className="btn btn-primary" disabled={busy || loading || !text.trim()} onClick={() => void save()}>
          {busy ? t("library.form.saving") : edit === null ? t("library.form.add") : t("library.form.save")}
        </button>
        <button type="button" className="btn btn-quiet" onClick={onCancel}>{t("common.cancel")}</button>
      </div>
    </section>
  );
}

function Sources({ sources, onSaved }: { sources: ModelSources; onSaved: () => void }) {
  const [hosts, setHosts] = useState(sources.url_hosts.join("\n"));
  const [dirs, setDirs] = useState(sources.local_dirs.join("\n"));
  const t = useT();
  const [msg, setMsg] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const save = async () => {
    try {
      await api("/model-sources", { method: "PUT", body: { url_hosts: hosts.split("\n"), local_dirs: dirs.split("\n") } });
      setMsg({ tone: "ok", text: t("library.sources.saved") }); onSaved();
    } catch (e) { setMsg({ tone: "error", text: errorText(e) }); }
  };
  const seeds = sources.env_seeds ?? [];
  return (
    <section className="panel" aria-labelledby="sources-title">
      <h2 id="sources-title">{t("library.tab.sources")}</h2>
      <p className="muted small">{t.rich("library.sources.where", { endpoint: <code>{sources.hf_endpoint}</code>,
        except: sources.allow_private_hosts ? t("library.sources.except") : "" })}</p>
      {seeds.length > 0 && (
        <p className="from-env small" role="note">
          <span className="chip chip-tone-wait">{t("library.sources.fromEnv")}</span>
          <span>{t.rich("library.sources.seeds", { names: seeds.map((n, i) => <span key={n}>{i ? ", " : ""}<code>{n}</code></span>) })}</span>
        </p>
      )}
      <div className="grid-2">
        <div className="field"><label htmlFor="s-hosts">{t("library.sources.hosts")}</label>
          <textarea id="s-hosts" className="mono" rows={3} value={hosts} onChange={(e) => setHosts(e.target.value)} /></div>
        <div className="field"><label htmlFor="s-dirs">{t("library.sources.dirs")}</label>
          <textarea id="s-dirs" className="mono" rows={3} value={dirs} onChange={(e) => setDirs(e.target.value)} />
          <p className="field-hint">{t("library.sources.dirsHint")}</p></div>
      </div>
      {msg && <div style={{ marginTop: 12 }}><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      <div className="row-gap" style={{ marginTop: 12 }}><button type="button" className="btn" onClick={() => void save()}>{t("library.sources.save")}</button></div>
      <HfToken info={sources.hf_token} onSaved={onSaved} />
    </section>
  );
}

// 1.3.1 (D2): one Hugging Face token for the server, for gated models. Write-only: only whether one is
// set and its last four characters ever come back.
function HfToken({ info, onSaved }: { info?: ModelSources["hf_token"]; onSaved: () => void }) {
  const t = useT();
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const send = async (method: "PUT" | "DELETE") => {
    setBusy(true);
    setMsg(null);
    try {
      await api("/hf-token", method === "PUT" ? { method, body: { token: token.trim() } } : { method });
      setToken("");
      setMsg({ tone: "ok", text: t(method === "PUT" ? "library.hf.saved" : "library.hf.removed") });
      onSaved();
    } catch (e) { setMsg({ tone: "error", text: errorText(e) }); } finally { setBusy(false); }
  };
  return (
    <div className="hf-token">
      <h3 id="hf-token-title">{t("library.hf.title")}</h3>
      <p className="muted small">{t("library.hf.lead")}</p>
      <p className="small hf-token-state">
        {info?.set
          ? <>{t.rich("library.hf.set", { chip: (x) => <span className="chip chip-tone-ok">{x}</span>, last4: <code>…{info.last4}</code> })}{info.updated_by ? t("library.hf.by", { name: info.updated_by }) : null}{info.updated_at ? <> · {when(info.updated_at)}</> : null}</>
          : t.rich("library.hf.notSet", { chip: (x) => <span className="chip">{x}</span> })}
      </p>
      <form className="token-row" onSubmit={(e) => { e.preventDefault(); if (token.trim()) void send("PUT"); }}>
        <div className="field">
          <label htmlFor="hf-token">{info?.set ? t("library.hf.replace") : t("library.hf.token")}</label>
          <input id="hf-token" type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} placeholder="hf_…" />
          <p className="field-hint">{t("library.hf.hint")}</p>
        </div>
        <div className="row-gap">
          <button type="submit" className="btn" disabled={busy || !token.trim()}>{t("library.hf.save")}</button>
          {info?.set && <button type="button" className="btn btn-quiet" disabled={busy} onClick={() => void send("DELETE")}>{t("library.hf.remove")}</button>}
        </div>
      </form>
      {msg && <div style={{ marginTop: 10 }}><Notice tone={msg.tone}>{msg.text}</Notice></div>}
    </div>
  );
}
