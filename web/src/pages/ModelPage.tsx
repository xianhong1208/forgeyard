// 1.4.3 (#140): a catalog model's page, /models/<name>: what it is, which machines have it and where it fits, its
// deployments, the engines that run it, and its files (folded to one line). Everyone signed in may look; operators
// and admins deploy and download it; admins change its display name and remove it.
import { IconAlertTriangle, IconExternalLink, IconLanguage, IconLock, IconPhoto, IconPlus } from "@tabler/icons-react";
import { AbilityChips } from "../components/AbilityChips";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { DownloadDialog, DownloadList, useDownloads } from "../components/DownloadTo";
import {
  type CardTone, type Figure, HeaderCard, OverviewCard, type PillTone, StatusPill, TabBar, type TabDef, TabPanel, type Tone, useTabs, Verdict,
} from "../components/DetailPage";
import type { RowMenuItem } from "../components/Menu";
import { HelpLink, HelpLinks } from "../components/HelpLink";
import { Crumb, EngineCards, FoldButton, MachineCell, Section } from "../components/LibraryPage";
import { Notice } from "../components/ui";
import { useT } from "../i18n/react";
import { api, errorText } from "../lib/api";
import { isActive, recentDownloads } from "../lib/downloads";
import { bytes } from "../lib/machines";
import { embedSummary, embedsImages, embedsText, englishOnly, languagesLine } from "../lib/encoders";
import { abilities, startImage } from "../lib/imageEdit";
import { API_LABEL, VISION_TASKS, gib, mediaText, params, shortSource, taskLabel } from "../lib/models";
import { MODEL_VERDICT_TONE, type ModelState, modelState, modelVerdict } from "../lib/catalog";
import { cpuMemory, engineHref, filesLine, headlineEstimate, hfRepo, machineFit, modelHref, presenceText, type MachineFit } from "../lib/pages";
import { useDocumentTitle } from "../lib/title";
import { methodName } from "../lib/training";
import type { Accelerator, CatalogModel, Deployment, DeploymentsResponse, Machine, MachinesResponse, ModelPage as Page, ModelPageMachine } from "../lib/types";
import { useApi } from "../lib/useApi";
import { ModelMark } from "./Models";
import { DeploymentRow } from "./Serving";

export function ModelPage() {
  const { name = "" } = useParams();
  const t = useT();
  const page = useApi<Page>(`/models/${encodeURIComponent(name)}`);
  const ms = useApi<MachinesResponse>("/machines");
  const deps = useApi<DeploymentsResponse>("/deployments");
  const m = page.data?.model ?? null;
  useDocumentTitle(m ? (m.title ?? m.name) : t("modelpage.doc"));
  return (
    <>
      <Crumb to="/models" label={t("library.tab.catalog")} />
      {page.error && <Notice tone="error">{page.error}</Notice>}
      {!page.data && !page.error && <p className="muted">{t("common.loading")}</p>}
      {page.data && (
        <ModelView key={page.data.model.id} p={page.data} machines={ms.data?.machines ?? null}
          deployments={deps.data?.deployments ?? null} reload={() => { page.reload(); deps.reload(); }} />
      )}
    </>
  );
}

function apiPath(p: Page): string | null {
  const m = p.model;
  if (VISION_TASKS.includes(m.task)) return `/v1/vision/${m.task === "image-classify" ? "classify" : m.task}`;
  const r = p.recipes[0];
  return r ? API_LABEL[r.api[m.task]] ?? null : null;
}

function ModelView({ p, machines, deployments, reload }: {
  p: Page; machines: Machine[] | null; deployments: Deployment[] | null; reload: () => void;
}) {
  const m = p.model;
  const t = useT();
  const navigate = useNavigate();
  const [recipe, setRecipe] = useState<string | null>(m.recipes[0] ?? null);
  const [dialog, setDialog] = useState<{ machineId?: number } | null>(null);
  const [filesOpen, setFilesOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [note, setNote] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const mine = (deployments ?? []).filter((d) => d.model.id === m.id);
  const cachedOn = p.machines.filter((x) => x.cache.cached).length;
  const est = headlineEstimate(recipe ? p.fits[recipe] : undefined);
  // 1.7.2 (#471): an adapter is deployed with its base model, on the base's engine.
  const deployHref = m.base
    ? `/serving/deploy?model=${encodeURIComponent(m.base.name)}&adapter=${encodeURIComponent(m.name)}`
    : `/serving/deploy?model=${encodeURIComponent(m.name)}`;
  const deployable = m.recipes.length > 0 || !!m.base;
  const canDownload = p.can_deploy && m.kind !== "local";
  // Its downloads to each machine (1.6.2): the one under way, else how the latest ended. The catalog list shows only
  // those under way or just failed, so this is where a finished one is seen.
  const dl = useDownloads(`/downloads?model_id=${m.id}`);
  const downloads = recentDownloads(dl.data?.downloads ?? [], "machine");
  const reloadAll = () => { reload(); dl.reload(); };
  // When the last one ends, the machines' verdicts below are asked again (the model is there now, or not).
  const active = downloads.some(isActive);
  const wasActive = useRef(active);
  useEffect(() => {
    if (wasActive.current && !active) reload();
    wasActive.current = active;
  }, [active, reload]);

  const remove = async () => {
    if (!window.confirm(t("library.removeConfirm", { name: m.name }))) return;
    try {
      await api(`/models/${m.id}`, { method: "DELETE" });
      navigate("/models");
    } catch (e) { setNote({ tone: "error", text: errorText(e) }); }
  };

  // Preview 2026-12-30: the header card (name, status, the memory one copy needs, Deploy and "⋯", key figures), then
  // tabs; the Overview gives a verdict and four cards (fit, cache, deployments, engines).
  const fit = recipe ? p.fits[recipe] : undefined;
  const fitsOn = p.machines.filter((x) => x.status === "online" && machineFit(fit, x.machine_id)?.verdict.fits).length;
  const state = modelState(m, cachedOn);
  const tabs: TabDef[] = [
    { key: "overview", label: t("common.detail.overview") },
    { key: "machines", label: t("modelpage.jump.machines") },
    { key: "deployments", label: t("modelpage.jump.deployments") },
    { key: "engines", label: t("modelpage.jump.engines") },
    { key: "files", label: t("modelpage.jump.files") },
    { key: "details", label: t("common.detail.details") },
  ];
  const tab = useTabs(tabs);
  const label = (key: string) => tabs.find((x) => x.key === key)?.label ?? key;
  const menu: RowMenuItem[] = [
    ...(canDownload ? [{ key: "download", label: t("library.downloadTo"), onSelect: () => setDialog({}), title: t("library.downloadToTitle", { name: m.name }) }] : []),
    ...(p.can_manage ? [{ key: "rename", label: t("modelpage.displayName"), onSelect: () => setRenaming(true) }] : []),
    ...(p.can_manage ? [{ key: "remove", label: t("library.remove"), danger: true, onSelect: () => void remove(),
      disabledReason: m.deployments > 0 ? t("library.deployedFirst") : undefined }] : []),
  ];
  const big: Figure = est && recipe
    ? { key: "need", label: est.device === "gpu" ? t("modelpage.fig.gpuPerCopy") : t("modelpage.fig.ramPerCopy"),
        value: gib(est.device === "gpu" ? est.per_gpu : est.ram),
        sub: est.device === "gpu" && est.gpus > 1 ? t("modelpage.fig.withGpus", { recipe, count: String(est.gpus) }) : t("modelpage.fig.with", { recipe }) }
    : { key: "size", label: t("modelpage.fig.size"), value: bytes(m.size_bytes), sub: m.format };
  const licence = <span className="mono" title={m.license_from ? t("library.licenceFrom", { source: m.license_from.replace("hf://", "") }) : undefined}>
    {m.license ?? t("modelpage.noLicence")}{m.license_from ? "*" : ""}</span>;
  const figures: Figure[] = [
    { key: "task", label: t("modelpage.fact.task"), value: taskLabel(m), title: taskLabel(m) },
    { key: "format", label: t("modelpage.fig.format"), value: <span className="mono">{m.format}</span> },
    { key: "size", label: t("modelpage.fig.size"), value: bytes(m.size_bytes) },
    { key: "params", label: t("modelpage.fig.params"), value: m.summary.params ? params(m.summary.params) : "—" },
    { key: "context", label: t("modelpage.fig.context"), value: m.summary.max_context ? t.num(m.summary.max_context) : "—" },
    { key: "licence", label: t("modelpage.fact.licence"), value: licence, title: m.license ?? t("modelpage.noLicence"), sub: m.gated ? <><IconLock size={11} aria-hidden="true" /> {t("modelpage.gated")}</> : undefined },
    { key: "deployed", label: t("modelpage.fig.deployed"), value: t.num(m.deployments) },
    { key: "cached", label: t("modelpage.fig.inCache"), value: t.num(cachedOn), sub: t.plural("modelpage.fig.ofMachines", p.machines.length) },
  ];
  const hasChips = Boolean((m.modalities && m.modalities.length) || (m.task === "embed" && m.embed) || m.classify?.zero_shot || abilities(m).length
    || (m.languages && m.languages.length));
  const chips = (
    <>
      {m.modalities && m.modalities.length > 0 && <span className="chip chip-tone-run"><IconPhoto size={11} aria-hidden="true" /> {mediaText(m.modalities)}</span>}
      {m.task === "embed" && m.embed && <span className={`chip${embedsImages(m.embed) ? " chip-tone-run" : ""}`}>{embedsImages(m.embed) && <><IconPhoto size={11} aria-hidden="true" />{" "}</>}{embedSummary(m.embed)}</span>}
      {m.classify?.zero_shot && <span className="chip chip-tone-wait">{t("modelpage.zeroShot")}</span>}
      <AbilityChips m={m} />
      {m.languages && m.languages.length > 0 && <LanguagesChip m={m} />}
    </>
  );
  return (
    <>
      <HeaderCard eyebrow={t("modelpage.eyebrow", { task: taskLabel(m) })} mark={<ModelMark m={m} size={52} />} title={m.title ?? m.name}
        status={<StatusPill tone={STATE_TONE[state]}>{state === "deployed" ? t.plural("library.cat.state.deployed", m.deployments)
          : state === "cached" ? t.plural("library.cat.state.cached", cachedOn) : t(`library.cat.state.${state}`)}</StatusPill>}
        lead={<span className="mono small lp-sub" title={shortSource(m).full}>{m.title && m.title !== m.name ? `${m.name} · ` : ""}{shortSource(m).text}</span>}
        primary={p.can_deploy && deployable
          ? <Link className="btn btn-primary" to={deployHref}><IconPlus size={16} aria-hidden="true" /> {m.base ? t("modelpage.deployWithBase", { base: m.base.name }) : t("modelpage.deploy")}</Link>
          : undefined}
        menu={menu} menuLabel={t("common.detail.more")} big={big} figures={figures} figuresLabel={t("common.detail.summary")}
        chips={hasChips ? chips : undefined} />
      {renaming && <RenameForm m={m} onDone={(text) => { setRenaming(false); setNote({ tone: "ok", text }); reload(); }} onCancel={() => setRenaming(false)} />}
      {note && <Notice tone={note.tone}>{note.text}</Notice>}
      {dialog && <DownloadDialog model={m} machineId={dialog.machineId} onClose={() => setDialog(null)}
        onStarted={(text) => { setNote({ tone: "ok", text }); reloadAll(); }} />}
      <LanguageWarning m={m} />
      <PhotosNote m={m} />
      <TabBar tabs={tabs} active={tab.active} onSelect={tab.select} label={t("common.detail.tabs")} idPrefix="md" />

      <TabPanel tab="overview" active={tab.active} idPrefix="md">
        <ModelOverview p={p} recipe={recipe} fitsOn={fitsOn} cachedOn={cachedOn} mine={deployments === null ? null : mine} hrefOf={tab.hrefOf} label={label} />
      </TabPanel>

      <TabPanel tab="machines" active={tab.active} idPrefix="md">
        <Section id="machines" title={t("modelpage.jump.machines")} count={t.plural("modelpage.caches", cachedOn)}
          actions={<RecipePicker m={m} recipe={recipe} setRecipe={setRecipe} />}
          note={t.rich("modelpage.machinesNote", { recipe: recipe ?? t("modelpage.theEngine"),
            link: (x) => <HelpLink page="concepts" anchor="models-engines-and-estimates">{x}</HelpLink> })}>
          {downloads.length > 0 && <DownloadList list={downloads} show="machine" canCancel={p.can_deploy}
            onChanged={(text) => { setNote({ tone: "ok", text }); reloadAll(); }} onError={(text) => setNote({ tone: "error", text })} />}
          <ModelMachines p={p} recipe={recipe} machines={machines} onDownload={(id) => setDialog({ machineId: id })} />
        </Section>
      </TabPanel>

      <TabPanel tab="deployments" active={tab.active} idPrefix="md">
        <Section id="deployments" title={t("modelpage.jump.deployments")} count={m.deployments}
          actions={p.can_deploy && deployable ? <Link className="btn btn-small" to={deployHref}><IconPlus size={14} aria-hidden="true" /> {t("modelpage.deploy")}</Link> : undefined}>
          {m.base ? <p className="empty-line">{t("modelpage.adapterDeploy", { base: m.base.name })}</p>
            : deployments === null ? <p className="muted small">{t("common.loading")}</p> : mine.length === 0
            ? <p className="empty-line">{t("modelpage.notDeployedLine")}{canDownload ? t("modelpage.downloadFirst") : ""}</p>
            : <div className="lp-deps">{mine.map((d) => <DeploymentRow key={d.id} d={d} machines={machines ?? []} cloud={[]} />)}</div>}
        </Section>
      </TabPanel>

      <TabPanel tab="engines" active={tab.active} idPrefix="md">
        <Section id="engines" title={t("modelpage.enginesTitle")} count={m.base ? undefined : p.recipes.length}>
          <EngineCards list={p.recipes} empty={m.base ? t("modelpage.adapterEngine", { base: m.base.name }) : t("modelpage.noEngine")} />
        </Section>
      </TabPanel>

      <TabPanel tab="files" active={tab.active} idPrefix="md">
        <Section id="files" title={t("modelpage.jump.files")} actions={p.files.files.length ? <FoldButton open={filesOpen} setOpen={setFilesOpen} what={t("modelpage.filesWhat")} controls="files-list" /> : undefined}>
          <FilesLine p={p} />
          {filesOpen && <div id="files-list" className="lp-fold-body"><FileTable p={p} /></div>}
        </Section>
      </TabPanel>

      <TabPanel tab="details" active={tab.active} idPrefix="md">
        <Section id="details" title={t("common.detail.details")}><ModelAbout p={p} /></Section>
      </TabPanel>
      <HelpLinks>
        <HelpLink page="concepts" anchor="models-engines-and-estimates">{t("library.help.concepts")}</HelpLink>
        <HelpLink page="how-to" anchor="download-a-model-before-deploying-it">{t("library.help.download")}</HelpLink>
      </HelpLinks>
    </>
  );
}

const STATE_TONE: Record<ModelState, PillTone> = { deployed: "ok", cached: "wait", local: "off", none: "off" };

// The Overview tab: the verdict, then where the model fits (with the engine picked on Machines), which caches hold it,
// its deployments and the engines that run it.
function ModelOverview({ p, recipe, fitsOn, cachedOn, mine, hrefOf, label }: {
  p: Page; recipe: string | null; fitsOn: number; cachedOn: number; mine: Deployment[] | null;
  hrefOf: (tab: string) => string; label: (tab: string) => string;
}) {
  const t = useT();
  const m = p.model;
  const adapter = !!m.base;
  const local = m.kind === "local";
  const fit = recipe ? p.fits[recipe] : undefined;
  const wouldFit = p.machines.filter((x) => x.status !== "online" && machineFit(fit, x.machine_id)?.verdict.fits).length;
  const verdict = modelVerdict({ adapter, engines: m.recipes.length, fits: fitsOn, wouldFit, cached: cachedOn, local });
  const total = p.machines.length;
  const text = verdict === "adapter" ? t("modelpage.ov.v.adapter", { base: m.base?.name ?? "" })
    : verdict === "noEngine" ? t("modelpage.ov.v.noEngine", { format: m.format, task: taskLabel(m) })
    : verdict === "offline" ? t.plural("modelpage.ov.v.offline", wouldFit)
    : verdict === "noFit" ? t("modelpage.ov.v.noFit", { recipe: recipe ?? "" })
    : verdict === "notDownloaded" ? t.plural("modelpage.ov.v.notDownloaded", fitsOn)
    : local ? t.plural("modelpage.ov.v.readyLocal", fitsOn)
    : t.plural("modelpage.ov.v.ready", fitsOn, { cached: String(cachedOn) });
  const fitTone: Tone = adapter ? "neutral" : fitsOn > 0 ? "good" : "bad";
  const cacheTone: Tone = cachedOn > 0 ? "good" : "neutral";
  const depCount = mine?.length ?? m.deployments;
  const depTone: Tone = depCount > 0 ? "good" : "neutral";
  const engTone: Tone = adapter ? "neutral" : p.recipes.length ? "good" : "bad";
  const cards: CardTone[] = [
    { key: "fit", title: t("modelpage.ov.fit"), tone: fitTone },
    { key: "cache", title: t("modelpage.ov.cache"), tone: cacheTone },
    { key: "deployments", title: t("modelpage.jump.deployments"), tone: depTone },
    { key: "engines", title: t("modelpage.jump.engines"), tone: engTone },
  ];
  const fitDots = p.machines.map((x) => {
    const v = machineFit(fit, x.machine_id)?.verdict;
    const tone = v?.fits ? (x.status === "online" ? "ok" : "wait") : "";
    return { key: x.machine_id, name: x.name, tone, word: v?.fits ? (x.status === "online" ? t("modelpage.fits") : t("modelpage.wouldFit")) : t("modelpage.noFit") };
  });
  const fitNames = p.machines.filter((x) => x.status === "online" && machineFit(fit, x.machine_id)?.verdict.fits).map((x) => x.name);
  const cachedBytes = p.machines.find((x) => x.cache.cached && x.cache.bytes !== null)?.cache.bytes ?? null;
  const top = (mine ?? []).slice(0, 3);
  return (
    <>
      <Verdict tone={MODEL_VERDICT_TONE[verdict]} label={t(`modelpage.ov.label.${verdict}`)} text={text} cards={cards} />
      <div className="dp-ovgrid">
        <OverviewCard id="fit" title={cards[0].title} tone={fitTone} tab="machines" tabLabel={label("machines")} href={hrefOf("machines")}
          visual={total ? <Dots label={t("modelpage.ov.fitDots")} dots={fitDots} count={fitsOn} /> : undefined}>
          <p>{adapter ? t("modelpage.ov.fit.adapter", { base: m.base?.name ?? "" })
            : !total ? t("modelpage.ov.noMachines")
            : !recipe ? t("modelpage.ov.fit.noEngine")
            : fitsOn ? t.plural("modelpage.ov.fit.line", fitsOn, { total: String(total), recipe }) : t("modelpage.ov.fit.none", { recipe })}</p>
          {fitNames.length > 0 && <p className="muted">{fitNames.join(", ")}</p>}
        </OverviewCard>
        <OverviewCard id="cache" title={cards[1].title} tone={cacheTone} tab="machines" tabLabel={label("machines")} href={hrefOf("machines")}
          visual={total ? <Dots label={t("modelpage.ov.cacheDots")} count={cachedOn}
            dots={p.machines.map((x) => ({ key: x.machine_id, name: x.name, tone: x.cache.cached ? "ok" : "", word: x.cache.cached ? t("modelpage.inCache") : x.cache.reported ? t("modelpage.notCached") : t("modelpage.noReport") }))} />
            : undefined}>
          <p>{local ? t("modelpage.ov.cache.local")
            : cachedOn ? t.plural("modelpage.ov.cache.line", cachedOn, { total: String(total), size: cachedBytes !== null ? bytes(cachedBytes) : bytes(m.size_bytes) })
            : t("modelpage.ov.cache.none")}</p>
        </OverviewCard>
        <OverviewCard id="deployments" title={cards[2].title} tone={depTone} tab="deployments" tabLabel={label("deployments")} href={hrefOf("deployments")}
          visual={<div className="dp-ovcount"><strong>{mine === null ? "…" : depCount}</strong>
            {top.length > 0 && <ul className="dp-ovtop">{top.map((d) => <li key={d.id}><Link to={`/serving/${d.id}`}>{d.name}</Link></li>)}
              {(mine?.length ?? 0) > top.length && <li className="muted">{t("machine.ov.run.more", { count: (mine?.length ?? 0) - top.length })}</li>}</ul>}</div>}>
          <p>{adapter ? t("modelpage.adapterDeploy", { base: m.base?.name ?? "" }) : depCount ? t.plural("modelpage.ov.dep.line", depCount) : t("modelpage.ov.dep.none")}</p>
        </OverviewCard>
        <OverviewCard id="engines" title={cards[3].title} tone={engTone} tab="engines" tabLabel={label("engines")} href={hrefOf("engines")}
          visual={p.recipes.length ? <span className="chip-row">{p.recipes.map((r) => <Link key={r.name} to={engineHref(r.name)} className="chip mono lib-tag">{r.name}</Link>)}</span> : undefined}>
          <p>{adapter ? t("modelpage.adapterEngine", { base: m.base?.name ?? "" })
            : p.recipes.length ? t.plural("modelpage.ov.eng.line", p.recipes.length, { recipe: recipe ?? p.recipes[0].name }) : t("modelpage.noEngine")}</p>
        </OverviewCard>
      </div>
    </>
  );
}

// One dot per machine (green: yes; blue: would, once online; grey: no), and how many say yes.
function Dots({ dots, count, label }: { dots: { key: number; name: string; tone: string; word: string }[]; count: number; label: string }) {
  return (
    <div className="dp-dots" role="img" aria-label={`${label}: ${dots.map((d) => `${d.name} ${d.word}`).join(", ")}`}>
      {dots.map((d) => <span key={d.key} className={`dp-dot${d.tone ? ` dp-dot-${d.tone}` : ""}`} title={`${d.name} · ${d.word}`} />)}
      <span className="dp-dots-n">{count}/{dots.length}</span>
    </div>
  );
}

// 1.5.4: the languages its card names, beside the task: prominent for a text classifier or an embedding model that
// reads texts (a zero-shot classifier answers in whatever language its labels are, right or wrong).
function LanguagesChip({ m }: { m: CatalogModel }) {
  const t = useT();
  const line = languagesLine(m.languages ?? []);
  const warn = englishOnly(m.languages) && (m.task === "classify" || (m.task === "embed" && embedsText(m.embed)));
  return (
    <span className={`chip${warn ? " chip-tone-run" : m.classify?.zero_shot ? " chip-tone-ok" : ""}`} title={t("modelpage.lang.title", { names: line.full })}>
      <IconLanguage size={11} aria-hidden="true" /> {englishOnly(m.languages) ? t("modelpage.lang.englishOnly") : line.text}
    </span>
  );
}

// 1.5.4: an English-only model that reads texts says so before anyone sends it Chinese: a zero-shot classifier
// answers wrong with confidence (1 or 2 of 12 Traditional Chinese texts in our test), a CLIP-like model puts a
// Chinese text in the wrong place, so text -> image search finds the wrong pictures.
function LanguageWarning({ m }: { m: CatalogModel }) {
  const t = useT();
  if (!englishOnly(m.languages)) return null;
  if (m.task === "classify") {
    return <p className="lang-warn" role="note"><IconAlertTriangle size={16} aria-hidden="true" /> <span>{m.classify?.zero_shot ? t("modelpage.lang.warnZeroShot") : t("modelpage.lang.warnClassify")}</span></p>;
  }
  if (m.task === "embed" && embedsText(m.embed)) {
    return <p className="lang-warn" role="note"><IconAlertTriangle size={16} aria-hidden="true" /> <span>{embedsImages(m.embed) ? t("modelpage.lang.warnClip") : t("modelpage.lang.warnEmbed")}</span></p>;
  }
  return null;
}

// 1.5.5 (#143, Q8): a model that takes people's images (edits, a start image) gets no filter from Forgeyard: say so, and
// point at the model card's responsible-use notes and licence.
function PhotosNote({ m }: { m: CatalogModel }) {
  const t = useT();
  if (!abilities(m).length) return null;
  const repo = hfRepo(m);
  return (
    <p className="lang-warn" role="note"><IconAlertTriangle size={16} aria-hidden="true" /> <span>{t("modelpage.photos")}{repo && (
      <> <a href={`https://huggingface.co/${repo}`} target="_blank" rel="noreferrer" className="lp-ext">{t("modelpage.photosCard")} <IconExternalLink size={12} aria-hidden="true" /></a></>
    )}</span></p>
  );
}

// An admin changes the name the console shows; the catalog name stays, because deployments record it.
function RenameForm({ m, onDone, onCancel }: { m: CatalogModel; onDone: (text: string) => void; onCancel: () => void }) {
  const t = useT();
  const [title, setTitle] = useState(m.title ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ model: CatalogModel }>(`/models/${m.id}`, { method: "PATCH", body: { title: title.trim() } });
      onDone(r.model.title ? t("modelpage.shownAs", { name: m.name, title: r.model.title }) : t("modelpage.shownByName", { name: m.name }));
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  return (
    <form className="panel lp-rename-form" aria-label={t("modelpage.displayName")} onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <div className={`field${error ? " has-error" : ""}`}>
        <label htmlFor="model-title">{t("modelpage.displayName")}</label>
        <input id="model-title" value={title} maxLength={120} placeholder={m.name} onChange={(e) => setTitle(e.target.value)} autoFocus />
        {error ? <p className="field-error" role="alert">{error}</p>
          : <p className="field-hint">{t.rich("modelpage.renameHint", { name: <code>{m.name}</code> })}</p>}
      </div>
      <div className="row-gap">
        <button type="submit" className="btn btn-primary btn-small" disabled={busy}>{busy ? t("modelpage.saving") : t("modelpage.save")}</button>
        <button type="button" className="btn btn-quiet btn-small" onClick={onCancel}>{t("common.cancel")}</button>
      </div>
    </form>
  );
}

function ModelAbout({ p }: { p: Page }) {
  const m = p.model;
  const t = useT();
  const repo = hfRepo(m);
  const path = apiPath(p);
  const added = new Date(m.created_at.endsWith("Z") || m.created_at.includes("+") ? m.created_at : `${m.created_at}Z`);
  return (
    <dl className="facts lp-facts">
      <div className="fact"><dt>{t("modelpage.fact.source")}</dt><dd className="mono small lp-break">{m.source}{m.file ? ` · ${m.file}` : ""}{repo && (
        <> <a href={`https://huggingface.co/${repo}`} target="_blank" rel="noreferrer" className="lp-ext">Hugging Face <IconExternalLink size={12} aria-hidden="true" /></a></>
      )}</dd></div>
      {m.kind !== "local" && <div className="fact"><dt>{t("modelpage.fact.revision")}</dt><dd className="mono small" title={m.revision ?? undefined}>{m.revision ? m.revision.slice(0, 12) : "—"}{m.ref && m.ref !== m.revision ? <span className="muted">{t("modelpage.fact.pinnedFrom", { ref: m.ref })}</span> : null}</dd></div>}
      <div className="fact"><dt>{t("modelpage.fact.licence")}</dt><dd><span className="mono small">{m.license ?? "—"}</span>{m.license_from ? <span className="muted small">{t("modelpage.fact.licenceFrom", { source: m.license_from.replace("hf://", "") })}</span> : null}{m.gated ? <span className="muted small">{t("modelpage.fact.gated")}</span> : null}</dd></div>
      <div className="fact"><dt>{t("modelpage.fact.task")}</dt><dd>{taskLabel(m)}{path && <><span className="muted small">{t("modelpage.fact.at")}</span><code>{path}</code></>}</dd></div>
      {/* 1.7.2 (#471): a LoRA adapter's base (deployed with it) and its rank. */}
      {m.base && <div className="fact"><dt>{t("modelpage.fact.base")}</dt><dd><Link to={modelHref(m.base.name)} className="mono">{m.base.name}</Link>
        {m.adapter && <span className="muted small"> · {t("modelpage.fact.adapterKind", { type: methodName(m.adapter.peft_type), rank: String(m.adapter.rank) })}</span>}</dd></div>}
      {m.task === "chat" && <div className="fact"><dt>{t("modelpage.fact.takes")}</dt><dd>{m.modalities === null || m.modalities === undefined ? <span className="muted">{t("modelpage.fact.notRecorded")}</span> : m.modalities.length ? t("modelpage.fact.textAnd", { media: String(mediaText(m.modalities)?.toLowerCase()) }) : t("modelpage.fact.text")}</dd></div>}
      <div className="fact"><dt>{t("modelpage.fact.architecture")}</dt><dd>{m.summary.architecture ?? m.vision?.architecture ?? "—"}{m.summary.params ? t("modelpage.fact.paramsSuffix", { params: params(m.summary.params) }) : ""}{m.summary.dtype ? ` · ${m.summary.dtype}` : ""}</dd></div>
      {(m.summary.layers || m.summary.max_context) ? (
        <div className="fact"><dt>{t("modelpage.fact.shape")}</dt><dd>{[m.summary.layers && t("modelpage.fact.layers", { count: String(m.summary.layers) }), m.summary.kv_heads && t("modelpage.fact.kvHeads", { count: String(m.summary.kv_heads) }), m.summary.head_dim && t("modelpage.fact.head", { count: String(m.summary.head_dim) }), m.summary.max_context && t("modelpage.fact.context", { count: t.num(m.summary.max_context) })].filter(Boolean).join(" · ")}</dd></div>
      ) : null}
      {m.task === "embed" && m.embed ? <div className="fact"><dt>{t("modelpage.fact.embeds")}</dt><dd>{embedSummary(m.embed)}{embedsImages(m.embed) ? <span className="muted small">{embedsText(m.embed) ? t("modelpage.fact.embedsBoth") : t("modelpage.fact.embedsImages")}</span> : null}</dd></div> : null}
      {m.classify?.zero_shot ? <div className="fact"><dt>{t("modelpage.fact.labels")}</dt><dd>{t("modelpage.fact.labelsAsked")} <span className="muted small">{t.rich("modelpage.fact.labelsAskedHow", { labels: <code>labels</code>, template: <code>hypothesis_template</code> })}</span></dd></div> : null}
      {m.languages && m.languages.length > 0 ? <div className="fact"><dt>{t("modelpage.fact.languages")}</dt><dd>{languagesLine(m.languages, 50).text}</dd></div> : null}
      {!m.classify?.zero_shot && m.classify?.labels ? <div className="fact"><dt>{t("modelpage.fact.labels")}</dt><dd>{m.classify.labels}{m.classify.label_names?.length ? <span className="muted small"> · {m.classify.label_names.slice(0, 8).join(", ")}{m.classify.label_names.length > 8 ? ", …" : ""}</span> : null}{m.classify.problem === "multi_label_classification" ? <span className="muted small">{t("modelpage.fact.multiLabel")}</span> : null}</dd></div> : null}
      {m.vision?.zero_shot ? <div className="fact"><dt>{t("modelpage.fact.classes")}</dt><dd>{t("modelpage.fact.findsWhatYouName")} <span className="muted small">{t.rich("modelpage.fact.zeroShot", { labels: <code>labels</code> })}</span></dd></div> : null}
      {!m.vision?.zero_shot && m.vision?.labels ? <div className="fact"><dt>{t("modelpage.fact.classes")}</dt><dd>{m.vision.labels}{m.vision.label_examples?.length ? <span className="muted small"> · {m.vision.label_examples.slice(0, 6).join(", ")}…</span> : null}</dd></div> : null}
      {m.image?.size ? <div className="fact"><dt>{t("modelpage.fact.nativeSize")}</dt><dd>{t("modelpage.fact.nativeSizeValue", { size: String(m.image.size) })}{m.image.pipeline ? <span className="muted small"> · {m.image.pipeline}</span> : null}</dd></div> : null}
      {m.task === "image" && (m.image?.edit ?? 0) > 0 ? <div className="fact"><dt>{t("modelpage.fact.edits")}</dt><dd>{t.plural("modelpage.fact.editsValue", m.image?.edit ?? 0)}<span className="muted small">{m.image?.generate === false ? t("modelpage.fact.editsOnly") : ""}{t("modelpage.fact.editsHow")}</span></dd></div> : null}
      {m.task === "video" && startImage(m.video?.image_input) !== "none" ? <div className="fact"><dt>{t("modelpage.fact.startImage")}</dt><dd>{startImage(m.video?.image_input) === "required" ? t("modelpage.fact.startRequired") : t("modelpage.fact.startOptional")}<span className="muted small">{t("modelpage.fact.startHow")}</span></dd></div> : null}
      {m.voices && m.voices.length ? <div className="fact"><dt>{t("modelpage.fact.voices")}</dt><dd>{m.voices.join(", ")}</dd></div> : null}
      <div className="fact"><dt>{t("modelpage.fact.added")}</dt><dd>{m.created_by ? t("modelpage.fact.addedBy", { name: m.created_by }) : ""}{t.lang === "en" ? added.toLocaleDateString() : t.date(added)}</dd></div>
    </dl>
  );
}

function RecipePicker({ m, recipe, setRecipe }: { m: CatalogModel; recipe: string | null; setRecipe: (r: string) => void }) {
  const t = useT();
  if (m.recipes.length < 2) return m.recipes.length ? <span className="small muted">{t.rich("modelpage.with", { engine: <Link to={engineHref(m.recipes[0])} className="mono">{m.recipes[0]}</Link> })}</span> : null;
  return (
    <div className="segmented lp-seg" role="radiogroup" aria-label={t("modelpage.engineFor")}>
      {m.recipes.map((r) => (
        <button key={r} type="button" role="radio" aria-checked={recipe === r} className={recipe === r ? "on" : ""} onClick={() => setRecipe(r)}>{r}</button>
      ))}
    </div>
  );
}

function CacheCell({ x }: { x: ModelPageMachine }) {
  const t = useT();
  const c = x.cache;
  if (c.cached) {
    return (
      <div className="cell-stack">
        <span><span className="chip chip-tone-ok">{t("modelpage.inCache")}</span> {c.bytes !== null ? bytes(c.bytes) : ""}</span>
        {c.used_by.length > 0 && <span className="muted">{t("modelpage.usedBy", { names: c.used_by.map((u) => u.name).join(", ") })}</span>}
      </div>
    );
  }
  return <span className="muted">{c.reported ? t("modelpage.notCached") : t("modelpage.noReport")}</span>;
}

function ModelMachines({ p, recipe, machines, onDownload }: {
  p: Page; recipe: string | null; machines: Machine[] | null; onDownload: (machineId: number) => void;
}) {
  const m = p.model;
  const t = useT();
  if (!p.machines.length) return <p className="empty-line">{t.rich("library.noMachines", { link: (x) => <Link to="/machines">{x}</Link> })}</p>;
  const fit = recipe ? p.fits[recipe] : undefined;
  const errors = fit ? Object.values(fit).flatMap((f) => (f?.error ? [f.error] : [])) : [];
  return (
    <>
      {errors.length > 0 && <p className="field-error">{errors.join(" ")}</p>}
      <div className="table-wrap">
        <table className="table lp-machines">
          <thead><tr><th>{t("modelpage.col.machine")}</th><th>{t("modelpage.col.cache")}</th><th>{t("modelpage.col.fits")}</th><th>{t("modelpage.col.engine")}</th>
            <th><span className="sr-only">{t("modelpage.col.actions")}</span></th></tr></thead>
          <tbody>{p.machines.map((x) => {
            const f = machineFit(fit, x.machine_id);
            const v = f?.verdict ?? null;
            const eng = recipe ? x.engines[recipe] : undefined;
            const online = x.status === "online";
            return (
              <tr key={x.machine_id}>
                <td data-label={t("modelpage.col.machine")}><MachineCell id={x.machine_id} name={x.name} status={x.status} machines={machines} /></td>
                <td data-label={t("modelpage.col.cache")} className="small"><CacheCell x={x} /></td>
                <td data-label={t("modelpage.col.fits")} className="small">
                  {!v ? <span className="muted">—</span> : <FitCell f={f!} online={online} need={fit?.cpu?.estimate?.amount}
                    accelerators={machines?.find((mm) => mm.id === x.machine_id)?.accelerators} />}
                </td>
                <td data-label={t("modelpage.col.engine")} className="small">
                  {eng?.variant ? (
                    <div className="cell-stack">
                      <span><Link to={engineHref(recipe!)} className="mono">{recipe}</Link> <span className="muted">· {eng.variant}</span></span>
                      <span className="muted">{presenceText(eng.kind, eng.present, eng.via, eng.size)}</span>
                    </div>
                  ) : <span className="muted" title={eng?.note ?? undefined}>{recipe ? t("modelpage.noVariant") : "—"}</span>}
                </td>
                <td className="cell-actions">
                  <div className="catalog-actions">
                    {p.can_deploy && recipe && v?.fits && online && (
                      <Link className="btn btn-small" to={`/serving/deploy?model=${encodeURIComponent(m.name)}&recipe=${encodeURIComponent(recipe)}&machine=${x.machine_id}${f?.device === "cpu" ? "&device=cpu" : ""}`}>{f?.device === "cpu" ? t("modelpage.deployHereCpu") : t("modelpage.deployHere")}</Link>
                    )}
                    {p.can_deploy && m.kind !== "local" && !x.cache.cached && !x.download && x.connected && (
                      <button type="button" className="btn btn-quiet btn-small" onClick={() => onDownload(x.machine_id)}>{t("modelpage.downloadHere")}</button>
                    )}
                  </div>
                </td>
              </tr>
            );
          })}</tbody>
        </table>
      </div>
    </>
  );
}

// "Fits?": on a GPU, or on the CPU with the system memory it uses (1.5.6, #282: on an APU, not the GPU's part), or why
// not (the CPU's reason on a machine with no GPU the engine can use).
function FitCell({ f, online, need, accelerators }: { f: NonNullable<MachineFit>; online: boolean; need: number | undefined; accelerators: Accelerator[] | undefined }) {
  const t = useT();
  const v = f.verdict;
  const cpu = f.device === "cpu";
  const mem = cpu ? cpuMemory(v, need, accelerators) : null;
  return (
    <div className="cell-stack">
      <span>{v.fits
        ? <span className={`chip ${online ? "chip-tone-ok" : "chip-tone-wait"}`}>{online ? t("modelpage.fits") : t("modelpage.wouldFit")}{cpu ? t("modelpage.onCpu") : ""}</span>
        : v.share_fits ? <span className="chip chip-tone-wait">{t("modelpage.fitsShared")}</span>
          : <span className="chip chip-tone-bad">{cpu ? t("modelpage.noFitCpu") : t("modelpage.noFit")}</span>}
        {v.fits && !cpu && v.leftover != null ? <span className="muted">{v.gpus?.length ? t("modelpage.leftOnGpu", { size: gib(v.leftover), gpus: v.gpus.join(", #") }) : t("modelpage.left", { size: gib(v.leftover) })}</span> : null}</span>
      {mem && v.fits && mem.need !== null && mem.total !== null && (
        <span className="muted">{t("modelpage.cpuUses", { need: gib(mem.need), total: gib(mem.total), free: gib(Math.max(0, mem.free ?? 0)) })}
          {mem.apuGpu ? t("modelpage.cpuApu", { gpu: gib(mem.apuGpu) }) : ""}</span>
      )}
      {(!v.fits || !online) && v.reason && <span className="muted lp-reason" title={v.reason}>{v.reason}</span>}
    </div>
  );
}

function FilesLine({ p }: { p: Page }) {
  const f = p.files;
  const m = p.model;
  const t = useT();
  if (!f.recorded) {
    return <p className="lp-fold-line">{m.kind === "local"
      ? t.rich("modelpage.files.local", { dir: <span className="mono small">{m.source.replace(/^local:\/\//, "")}</span> })
      : t.rich("modelpage.files.notRecorded", { muted: (x) => <span className="muted">{x}</span> })}</p>;
  }
  const line = filesLine(f, m.file);
  return (
    <p className="lp-fold-line">
      <strong>{t.plural("modelpage.files.downloaded", line.count)}</strong> · {bytes(f.downloaded_bytes)}
      {line.used ? t.rich("modelpage.files.uses", { path: <span className="mono small">{line.used.path}</span> }) : null}
      {line.others > 0 ? <span className="muted">{t.plural("modelpage.files.others", line.others)}</span> : null}
    </p>
  );
}

function FileTable({ p }: { p: Page }) {
  const t = useT();
  return (
    <div className="table-wrap">
      <table className="table lp-files">
        <thead><tr><th>{t("modelpage.files.col.file")}</th><th>{t("modelpage.files.col.size")}</th><th>{t("modelpage.files.col.what")}</th></tr></thead>
        <tbody>{p.files.files.map((f) => (
          <tr key={f.path}>
            <td data-label={t("modelpage.files.col.file")} className="mono small lp-break">{f.path}</td>
            <td data-label={t("modelpage.files.col.size")} className="small nowrap">{f.size === null ? "—" : bytes(f.size)}</td>
            <td data-label={t("modelpage.files.col.what")} className="small">
              {f.downloaded
                ? <span className="chip chip-tone-ok">{f.role ? t("modelpage.files.roleDownloaded", { role: f.role }) : t("modelpage.files.downloadedChip")}</span>
                : <span className="muted">{t("modelpage.files.roleNot", { role: f.role ?? "" })}</span>}
            </td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}
