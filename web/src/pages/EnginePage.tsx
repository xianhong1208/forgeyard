// 1.4.3 (#140): an engine's page, /models/engines/<name>: what it serves, its variants (image or program per kind of
// hardware, and how each is pinned), which machines have that image or program, its parameters (folded to one line),
// and the deployments and catalog models that use it. Admins edit and delete a custom engine, and copy a built-in one
// as a custom engine. 1.5.2 (#95): operators and admins download the engine alone to machines ahead of time.
import { IconCpu, IconEngine, IconRefresh } from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { DownloadList, EngineDownloadDialog } from "../components/DownloadTo";
import { isActive } from "../lib/downloads";
import { CopySection, TryButton } from "../components/EngineTry";
import { TrialButton, TrialDialog, TrialsSection } from "../components/EngineTrials";
import { CheckBar, EngineUpdates } from "../components/EngineUpdates";
import {
  type CardTone, type Figure, HeaderCard, OverviewCard, StatusPill, TabBar, type TabDef, TabPanel, type Tone, useTabs, Verdict,
} from "../components/DetailPage";
import { HelpLink, HelpLinks } from "../components/HelpLink";
import { EngineImage } from "../components/EngineImage";
import type { RowMenuItem } from "../components/Menu";
import { Crumb, FoldButton, MachineCell, ModelCards, Section } from "../components/LibraryPage";
import { Notice } from "../components/ui";
import { useT } from "../i18n/react";
import { api, errorText } from "../lib/api";
import { exact, imageTag, when } from "../lib/format";
import { ENGINE_VERDICT_TONE, engineVerdict, hasNewer } from "../lib/catalog";
import { HARDWARE_LABEL, engineDescription, engineHardware, engineRuns } from "../lib/engines";
import { API_LABEL, TASK_LABEL, mediaText } from "../lib/models";
import { digestOf, engineHref, modelHref, pinned, stale, whereText } from "../lib/pages";
import { useDocumentTitle } from "../lib/title";
import type { CatalogResponse, Deployment, DeploymentsResponse, EnginePage as Page, EngineUpdate, EngineUpdatesResponse, Machine, MachinesResponse, Recipe,
  RecipeParam } from "../lib/types";
import { useApi } from "../lib/useApi";
import { EngineForm, OfflineImages, baseTitle } from "./Models";
import { DeploymentRow } from "./Serving";

const DOWNLOAD_POLL_MS = 3000;

export function EnginePage() {
  const { name = "" } = useParams();
  // Another engine's page starts afresh (its own listing, asked once).
  return <EngineLoader key={name} name={name} />;
}

function EngineLoader({ name }: { name: string }) {
  const t = useT();
  const page = useApi<Page>(`/recipes/${encodeURIComponent(name)}`);
  const cat = useApi<CatalogResponse>("/models");
  const ms = useApi<MachinesResponse>("/machines");
  const deps = useApi<DeploymentsResponse>("/deployments");
  // The page again after the connected machines listed their images (?refresh=true): kept, it wins over the first.
  const [fresh, setFresh] = useState<Page | null>(null);
  const [listing, setListing] = useState(false);
  const asked = useRef(false);
  const list = useCallback(() => api<Page>(`/recipes/${encodeURIComponent(name)}?refresh=true`).then(
    (r) => { setFresh(r); setListing(false); }, () => setListing(false)), [name]);
  const data = fresh ?? page.data;
  useDocumentTitle(data ? data.recipe.name : t("enginepage.doc"));
  // Once per page: the connected machines whose listing is missing or old list their images again.
  useEffect(() => {
    if (!page.data || asked.current) return;
    asked.current = true;
    if (stale(page.data, Date.now())) void list();
  }, [page.data, list]);
  return (
    <>
      <Crumb to="/models?tab=engines" label={t("library.tab.engines")} />
      {page.error && <Notice tone="error">{page.error}</Notice>}
      {!data && !page.error && <p className="muted">{t("common.loading")}</p>}
      {data && (
        <EngineView key={data.recipe.name} p={data} recipes={cat.data?.recipes ?? []} catalog={cat.data}
          machines={ms.data?.machines ?? null} deployments={deps.data?.deployments ?? null} listing={listing}
          relist={() => { setListing(true); void list(); }}
          reload={() => { setFresh(null); page.reload(); cat.reload(); }} />
      )}
    </>
  );
}

function EngineView({ p, recipes, catalog, machines, deployments, listing, relist, reload }: {
  p: Page; recipes: Recipe[]; catalog: CatalogResponse | null; machines: Machine[] | null; deployments: Deployment[] | null;
  listing: boolean; relist: () => void; reload: () => void;
}) {
  const r = p.recipe;
  const t = useT();
  const navigate = useNavigate();
  // 1.5.2 (#95): newer versions of a built-in engine, as the last check found them.
  const updates = useApi<EngineUpdatesResponse>(r.builtin ? "/engine-updates" : null);
  const [checked, setChecked] = useState<EngineUpdatesResponse | null>(null);
  const upd = checked ?? updates.data;
  // A link to a section (#updates from a card's badge, #trials from Serving or a chip) opens its tab (useTabs).
  const [form, setForm] = useState<"edit" | "copy" | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [paramsOpen, setParamsOpen] = useState(false);
  const [note, setNote] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  // 1.5.2: while a download of this engine runs, the page follows it.
  const running = (p.downloads ?? []).some(isActive);
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(reload, DOWNLOAD_POLL_MS);
    return () => window.clearInterval(timer);
  }, [running, reload]);
  const paramList = Object.values(r.params);
  const advanced = paramList.filter((x) => x.advanced).length;
  const mine = (deployments ?? []).filter((d) => d.recipe === r.name);
  const models = (catalog?.models ?? []).filter((m) => p.models.some((x) => x.id === m.id));
  const here = p.machines.filter((x) => x.present === true).length;
  const canList = p.machines.some((x) => x.can_list && x.kind === "image");

  const remove = async () => {
    if (!window.confirm(t("library.deleteEngineConfirm", { name: r.name }))) return;
    try {
      await api(`/recipes/${encodeURIComponent(r.name)}`, { method: "DELETE" });
      navigate("/models?tab=engines");
    } catch (e) { setNote({ tone: "error", text: errorText(e) }); }
  };

  // Preview 2026-12-30: the header card (name, update state, version, Review when newer, "⋯", key figures), then tabs;
  // the Overview gives a verdict and four cards (variants, machines, models, updates).
  const u = r.builtin ? upd?.result?.engines[r.name] : undefined;
  const newer = hasNewer(r, upd?.result);
  const runs = engineRuns(r.variants);
  const canTrial = p.models.length > 0 && p.machines.some((x) => x.variant) && !p.trial_running;
  const [trial, setTrial] = useState(false);
  const tabs: TabDef[] = [
    { key: "overview", label: t("common.detail.overview") },
    { key: "variants", label: t("enginepage.jump.variants"), anchors: ["machines"] },
    { key: "models", label: t("enginepage.tab.models"), anchors: ["deployments"] },
    { key: "updates", label: r.builtin ? t("enginepage.tab.updates") : t("enginetrial.title"), anchors: ["trials", "copy"] },
    { key: "offline", label: t("enginepage.tab.offline") },
    { key: "details", label: t("common.detail.details"), anchors: ["params"] },
  ];
  const tab = useTabs(tabs);
  const label = (key: string) => tabs.find((x) => x.key === key)?.label ?? key;
  const menu: RowMenuItem[] = [
    ...(p.can_download ? [{ key: "trial", label: t("enginetrial.button"), onSelect: () => setTrial(true), title: t("enginetrial.buttonTitle"),
      disabledReason: canTrial ? undefined : p.trial_running ? t("enginetrial.runningLine", { model: p.trial_running.model, machine: p.trial_running.machine,
        phase: t.maybe(`enginetrial.phase.${p.trial_running.phase}`, String(p.trial_running.phase)) }) : t("enginepage.trialWhyNot") }] : []),
    ...(p.can_download && p.machines.length > 0 ? [{ key: "download", label: t("enginepage.dl.button"), title: t("enginepage.dl.buttonTitle"),
      onSelect: () => { setNote(null); setDownloading(true); } }] : []),
    ...(p.can_manage && !r.builtin ? [{ key: "edit", label: t("library.edit"), onSelect: () => { setNote(null); setForm("edit"); } }] : []),
    ...(p.can_manage && r.builtin ? [{ key: "copy", label: t("enginepage.copy"), title: t("enginepage.copyTitle"), onSelect: () => { setNote(null); setForm("copy"); } }] : []),
    ...(p.can_manage && !r.builtin ? [{ key: "delete", label: t("library.delete"), danger: true, onSelect: () => void remove(),
      disabledReason: p.deployments.length ? t("enginepage.inUse") : undefined }] : []),
  ];
  const pill = !r.builtin ? <StatusPill tone="run">{t("library.custom")}</StatusPill>
    : newer ? <StatusPill tone="warn">{t("enginepage.pill.newer")}</StatusPill>
    : u?.status === "up_to_date" ? <StatusPill tone="ok">{t("engineupdates.badge.up_to_date")}</StatusPill>
    : <StatusPill tone="off">{t("library.builtin")}</StatusPill>;
  const big: Figure = { key: "version", label: t("enginepage.fig.version"), value: <span className="mono">{r.version}</span>, title: `${r.engine} ${r.version}`,
    sub: u?.status === "newer" && u.candidates[0] ? <span className="dp-tile-warn">{t("engineupdates.badge.newer", { version: u.candidates[0].version })}</span>
      : u && u.status in UPDATE_WORD ? t(UPDATE_WORD[u.status]) : r.builtin ? (upd?.result ? "—" : t("library.eng.notChecked")) : baseTitle(r) };
  const hardware = engineHardware(r);
  const serves = r.tasks.map((x) => TASK_LABEL[x]).join(t("library.listSep"));
  const figures: Figure[] = [
    { key: "serves", label: t("enginepage.fact.serves"), value: serves, title: serves },
    { key: "hardware", label: t("enginepage.fig.hardware"), value: hardware.map((h) => HARDWARE_LABEL[h]).join(" · ") || "—",
      sub: r.share === "vram" ? t("library.sharesGpu") : t("enginepage.ownCard") },
    { key: "image", label: t("enginepage.fig.image"), value: runs.length ? <EngineImage runs={runs} /> : "—" },
    { key: "variants", label: t("enginepage.jump.variants"), value: t.num(r.variants.length),
      sub: t("enginepage.fig.present", { count: String(here), total: String(p.machines.length) }) },
    ...(r.builtin ? [{ key: "checked", label: t("enginepage.fig.checked"), value: upd?.result ? t.relative(upd.result.checked_at) : t("enginepage.fig.never"),
      title: upd?.result ? exact(upd.result.checked_at) : undefined, sub: upd?.result?.checked_by }] : []),
  ];
  return (
    <>
      <HeaderCard eyebrow={t("enginepage.eyebrow", { kind: r.builtin ? t("enginepage.builtin") : t("enginepage.custom") })}
        mark={<span className={`typemark typemark-engine${r.builtin ? "" : " typemark-custom"}`} style={{ width: 52, height: 52 }} aria-hidden="true"><IconEngine size={28} stroke={1.6} /></span>}
        title={r.name} status={pill} lead={<span className="lp-sub">{`${baseTitle(r)} ${r.version}`}</span>}
        primary={newer ? <Link to={tab.hrefOf("updates")} className="btn btn-primary">{t("enginepage.review")}</Link> : undefined}
        menu={menu} menuLabel={t("common.detail.more")} big={big} figures={figures} figuresLabel={t("common.detail.summary")} />
      {note && <Notice tone={note.tone}>{note.text}</Notice>}
      {trial && <TrialDialog r={r} page={p} onClose={() => setTrial(false)}
        onStarted={() => { setTrial(false); setNote({ tone: "ok", text: t("enginetrial.started", { name: r.name }) }); reload(); }} />}
      {downloading && <EngineDownloadDialog recipe={r.name} onClose={() => setDownloading(false)}
        onStarted={(text) => { setNote({ tone: "ok", text }); reload(); }} />}
      {form && (
        <EngineForm key={form} edit={form === "edit" ? r.name : null} from={form === "copy" ? r.name : undefined} recipes={recipes}
          onCancel={() => setForm(null)}
          onDone={(text, name) => {
            setForm(null);
            if (name !== r.name) navigate(engineHref(name));
            else { setNote({ tone: "ok", text }); reload(); }
          }} />
      )}
      <TabBar tabs={tabs} active={tab.active} onSelect={tab.select} label={t("common.detail.tabs")} idPrefix="ed" />

      <TabPanel tab="overview" active={tab.active} idPrefix="ed">
        <EngineOverview p={p} u={u} newer={newer} mine={deployments === null ? null : mine} hrefOf={tab.hrefOf} label={label} />
      </TabPanel>

      <TabPanel tab="variants" active={tab.active} idPrefix="ed">
        <Section id="variants" title={t("enginepage.jump.variants")} count={r.variants.length} note={t("enginepage.variantsNote")}>
          <EngineVariants r={r} />
        </Section>
        <Section id="machines" title={t("enginepage.jump.machines")} count={t("enginepage.thereOn", { count: String(here) })}
          actions={canList ? <button type="button" className="btn btn-quiet btn-small" onClick={relist} disabled={listing}
            title={t("enginepage.listTitle")}>
            <IconRefresh size={14} aria-hidden="true" /> {listing ? t("enginepage.listing") : t("enginepage.listAgain")}</button> : undefined}
          note={t("enginepage.machinesNote")}>
          <EngineMachines p={p} machines={machines} />
          {(p.downloads ?? []).length > 0 && (
            <div className="et-block">
              <h3 className="small">{t("enginepage.dl.listTitle")}</h3>
              <DownloadList list={p.downloads ?? []} show="machine" canCancel={Boolean(p.can_download)}
                onChanged={(text) => { setNote({ tone: "ok", text }); reload(); }} onError={(text) => setNote({ tone: "error", text })} />
            </div>
          )}
        </Section>
      </TabPanel>

      <TabPanel tab="models" active={tab.active} idPrefix="ed">
        <Section id="models" title={t("enginepage.modelsTitle")} count={p.models.length}>
          <ModelCards list={models} empty={t("enginepage.noModel")} />
        </Section>
        <Section id="deployments" title={t("enginepage.deployments")} count={p.deployments.length}>
          {deployments === null ? <p className="muted small">{t("common.loading")}</p> : mine.length === 0
            ? <p className="empty-line">{t("enginepage.noDeployment")}</p>
            : <div className="lp-deps">{mine.map((d) => <DeploymentRow key={d.id} d={d} machines={machines ?? []} cloud={[]} />)}</div>}
        </Section>
      </TabPanel>

      <TabPanel tab="updates" active={tab.active} idPrefix="ed">
        {r.builtin && (
          <Section id="updates" title={t("engineupdates.title")}
            count={upd?.result?.engines[r.name]?.candidates.length || undefined}
            actions={<CheckBar compact data={upd} onChecked={(res) => setChecked({ result: res, can_check: true })} />}>
            <EngineUpdates u={upd?.result?.engines[r.name]} version={r.version}
              action={upd?.can_check ? (c) => <TryButton recipe={r} candidate={c} signed={upd.signatures?.[r.name]} /> : undefined} />
          </Section>
        )}
        {r.based_on && (
          <Section id="copy" title={t("enginetry.copyTitle", { name: r.based_on })}>
            {p.caught_up && (
              <Notice tone="info">{t.rich(p.caught_up.same ? "enginepage.caughtUp.same" : "enginepage.caughtUp.newer", {
                builtin: <Link to={engineHref(p.caught_up.builtin)} className="mono">{p.caught_up.builtin}</Link>, version: p.caught_up.version })}</Notice>
            )}
            <CopySection r={r} pins={p.pins} />
          </Section>
        )}
        {/* 1.5.2 (#95, PR 4): trial runs of this engine: the one running now, and the history with each trial's checks. */}
        <Section id="trials" title={t("enginetrial.title")} note={t("enginetrial.note")}
          actions={p.can_download ? <TrialButton r={r} page={p} onStarted={(text) => { setNote({ tone: "ok", text }); reload(); }} /> : undefined}>
          <TrialsSection r={r} page={p} canRun={Boolean(p.can_download)} onChanged={reload} />
        </Section>
      </TabPanel>

      <TabPanel tab="offline" active={tab.active} idPrefix="ed">
        <Section id="offline" title={t("enginepage.tab.offline")}>
          {r.variants.some((v) => v.runtime === "container" && v.image)
            ? <OfflineImages name={r.name} variants={r.variants} open />
            : <p className="empty-line">{t("enginepage.offlineNone")}</p>}
        </Section>
      </TabPanel>

      <TabPanel tab="details" active={tab.active} idPrefix="ed">
        <Section id="about" title={t("common.detail.details")}><EngineAbout r={r} /></Section>
        <Section id="params" title={t("enginepage.jump.params")} actions={paramList.length ? <FoldButton open={paramsOpen} setOpen={setParamsOpen} what={t("enginepage.paramsWhat")} controls="params-list" /> : undefined}>
          <p className="lp-fold-line">
            <strong>{t.plural("enginepage.params", paramList.length)}</strong>{advanced ? <span className="muted">{t("enginepage.advanced", { count: String(advanced) })}</span> : null}
            {paramList.length ? <span className="muted">{t("enginepage.paramsWhere")}</span> : <span className="muted">{t("enginepage.runsAsIs")}</span>}
          </p>
          {paramsOpen && <div id="params-list" className="lp-fold-body"><EngineParams r={r} /></div>}
        </Section>
      </TabPanel>
      <HelpLinks>
        <HelpLink page="concepts" anchor="models-engines-and-estimates">{t("library.help.concepts")}</HelpLink>
        <HelpLink page="how-to" anchor="offline-machines">{t("library.help.offline")}</HelpLink>
        {r.builtin && <HelpLink page="how-to" anchor="see-whether-an-engine-has-a-newer-version">{t("engineupdates.help")}</HelpLink>}
        {(r.builtin || r.based_on) && <HelpLink page="how-to" anchor="try-a-newer-version-of-an-engine">{t("enginetry.help")}</HelpLink>}
        <HelpLink page="how-to" anchor="try-out-a-new-engine-version-before-switching">{t("enginetrial.help")}</HelpLink>
      </HelpLinks>
    </>
  );
}

const UPDATE_WORD: Record<string, "engineupdates.badge.newer_build" | "engineupdates.badge.up_to_date" | "engineupdates.badge.partly_checked" | "engineupdates.badge.could_not_check"> = {
  newer_build: "engineupdates.badge.newer_build", up_to_date: "engineupdates.badge.up_to_date", partly_checked: "engineupdates.badge.partly_checked",
  could_not_check: "engineupdates.badge.could_not_check",
};

// The Overview tab: the verdict, then its variants, the machines that have its image or program, the models and
// deployments it runs, and the last check for a newer version (a custom engine: its trials).
function EngineOverview({ p, u, newer, mine, hrefOf, label }: {
  p: Page; u: EngineUpdate | undefined; newer: boolean; mine: Deployment[] | null; hrefOf: (tab: string) => string; label: (tab: string) => string;
}) {
  const t = useT();
  const r = p.recipe;
  const runnable = p.machines.filter((x) => x.variant).length;
  const present = p.machines.filter((x) => x.present === true).length;
  const verdict = engineVerdict({ newer, runnable, present });
  const text = verdict === "newer" ? t("enginepage.ov.v.newer", { version: r.version, newer: u?.candidates[0]?.version ?? "" })
    : verdict === "noHardware" ? t("enginepage.ov.v.noHardware")
    : verdict === "notThere" ? t.plural("enginepage.ov.v.notThere", runnable)
    : t("enginepage.ov.v.ready", { present: String(present), total: String(p.machines.length), models: String(p.models.length) });
  const pinnedAll = r.variants.every((v) => pinned(v) !== "tag");
  const varTone: Tone = pinnedAll ? "good" : "neutral";
  const macTone: Tone = runnable === 0 ? "bad" : present > 0 ? "good" : "neutral";
  const depCount = mine?.length ?? p.deployments.length;
  const modTone: Tone = depCount > 0 ? "good" : "neutral";
  const last = p.last_trial ?? null;
  const updTone: Tone = r.builtin ? (newer ? "bad" : u?.status === "up_to_date" ? "good" : "neutral")
    : last?.state === "failed" ? "bad" : last?.state === "passed" ? "good" : "neutral";
  const cards: CardTone[] = [
    { key: "variants", title: t("enginepage.jump.variants"), tone: varTone },
    { key: "machines", title: t("enginepage.jump.machines"), tone: macTone },
    { key: "models", title: t("enginepage.tab.models"), tone: modTone },
    { key: "updates", title: r.builtin ? t("enginepage.tab.updates") : t("enginetrial.title"), tone: updTone },
  ];
  const topModels = p.models.slice(0, 3);
  return (
    <>
      <Verdict tone={ENGINE_VERDICT_TONE[verdict]} label={t(`enginepage.ov.label.${verdict}`)} text={text} cards={cards} />
      <div className="dp-ovgrid">
        <OverviewCard id="variants" title={cards[0].title} tone={varTone} tab="variants" tabLabel={label("variants")} href={hrefOf("variants")}
          visual={<span className="chip-row">{r.variants.map((v) => <span key={v.name} className={`vendor vendor-${v.vendor}`} title={v.name}>{v.vendor === "cpu" ? <IconCpu size={11} aria-hidden="true" /> : null}{v.name}</span>)}</span>}>
          <p>{t.plural("enginepage.ov.var.line", r.variants.length)}</p>
          <p className="muted">{pinnedAll ? t("enginepage.ov.var.pinned") : t("enginepage.ov.var.tag")}</p>
        </OverviewCard>
        <OverviewCard id="machines" title={cards[1].title} tone={macTone} tab="variants" tabLabel={label("variants")} href={`${hrefOf("variants")}#machines`}
          visual={p.machines.length ? (
            <div className="dp-dots" role="img" aria-label={t("enginepage.ov.mac.dots", { names: p.machines.filter((x) => x.present === true).map((x) => x.name).join(", ") || "—" })}>
              {p.machines.map((x) => <span key={x.machine_id} className={`dp-dot${x.present === true ? " dp-dot-ok" : x.variant && x.present === null ? " dp-dot-wait" : ""}`}
                title={`${x.name} · ${!x.variant ? t("enginepage.noneForHardware") : x.present === true ? t("enginepage.here") : x.present === false ? t("enginepage.notHere") : t("enginepage.notKnown")}`} />)}
              <span className="dp-dots-n">{present}/{p.machines.length}</span>
            </div>) : undefined}>
          <p>{!p.machines.length ? t("modelpage.ov.noMachines") : t("enginepage.ov.mac.line", { present: String(present), runnable: String(runnable), total: String(p.machines.length) })}</p>
        </OverviewCard>
        <OverviewCard id="models" title={cards[2].title} tone={modTone} tab="models" tabLabel={label("models")} href={hrefOf("models")}
          visual={<div className="dp-ovcount"><strong>{p.models.length}</strong>
            {topModels.length > 0 && <ul className="dp-ovtop">{topModels.map((x) => <li key={x.id}><Link to={modelHref(x.name)}>{x.title ?? x.name}</Link></li>)}
              {p.models.length > topModels.length && <li className="muted">{t("machine.ov.run.more", { count: p.models.length - topModels.length })}</li>}</ul>}</div>}>
          <p>{t.plural("enginepage.ov.mod.line", p.models.length, { deployments: String(depCount) })}</p>
        </OverviewCard>
        <OverviewCard id="updates" title={cards[3].title} tone={updTone} tab="updates" tabLabel={label("updates")} href={hrefOf("updates")}
          visual={<p className="dp-ovver"><span className="mono">{r.version}</span>{newer && u?.candidates[0] && <span className="muted"> → <span className="mono">{u.candidates[0].version}</span></span>}</p>}>
          <p>{r.builtin
            ? (newer ? t("enginepage.ov.upd.newer", { list: (u?.candidates ?? []).map((c) => c.version).join(", ") })
              : u?.status === "up_to_date" ? t("enginepage.ov.upd.ok") : u ? t(UPDATE_WORD[u.status] ?? "engineupdates.badge.partly_checked") : t("engineupdates.never"))
            : last ? t("enginepage.ov.upd.trial", { state: t.maybe(`enginetrial.state.${last.state}`, last.state), model: last.model })
            : t("enginepage.ov.upd.noTrial")}</p>
        </OverviewCard>
      </div>
    </>
  );
}

function EngineAbout({ r }: { r: Recipe }) {
  const t = useT();
  return (
    <>
      <p className="lp-desc">{engineDescription(r)}</p>
      <dl className="facts lp-facts">
        <div className="fact"><dt>{t("enginepage.fact.engine")}</dt><dd>{baseTitle(r)} <span className="mono small">{r.version}</span></dd></div>
        <div className="fact"><dt>{t("enginepage.fact.serves")}</dt><dd>{r.tasks.map((x) => <span key={x} className="lp-api">{TASK_LABEL[x]} <code>{API_LABEL[r.api[x]] ?? r.api[x]}</code></span>)}</dd></div>
        <div className="fact"><dt>{t("enginepage.fact.formats")}</dt><dd className="mono small">{r.formats.join(", ")}</dd></div>
        {r.media && <div className="fact"><dt>{t("enginepage.fact.takes")}</dt><dd>{r.media.inputs.length ? mediaText(r.media.inputs) : t("enginepage.fact.textOnly")}{r.media.files ? t("enginepage.fact.files") : ""}</dd></div>}
        {r.tts && <div className="fact"><dt>{t("enginepage.fact.speech")}</dt><dd>{t("enginepage.fact.speechValue", { formats: r.tts.formats.join(", "), stream: r.tts.stream_formats.join(", ") || t("enginepage.fact.noStream") })}{r.tts.default_voice ? t("enginepage.fact.voice", { voice: r.tts.default_voice }) : ""}</dd></div>}
        {r.image && <div className="fact"><dt>{t("enginepage.fact.images")}</dt><dd>{t("enginepage.fact.imagesValue", { formats: r.image.output_formats.join(", "), count: String(r.image.max_n) })}</dd></div>}
        <div className="fact"><dt>{t("enginepage.fact.gpu")}</dt><dd>{r.share === "vram" ? t("enginepage.fact.shares") : t("enginepage.fact.exclusive")}{r.devices.includes("cpu") ? t("enginepage.fact.alsoCpu") : ""}</dd></div>
        <div className="fact"><dt>{t("enginepage.fact.estimate")}</dt><dd className="mono small">{r.estimate}</dd></div>
      </dl>
    </>
  );
}

function EngineVariants({ r }: { r: Recipe }) {
  const t = useT();
  return (
    <>
      <div className="table-wrap">
        <table className="table lp-variants">
          <thead><tr><th>{t("enginepage.col.variant")}</th><th>{t("enginepage.col.runs")}</th><th>{t("enginepage.col.image")}</th>
            <th>{t("enginepage.col.pinned")}</th><th>{t("enginepage.col.needs")}</th></tr></thead>
          <tbody>{r.variants.map((v) => {
            const pin = pinned(v);
            return (
              <tr key={v.name}>
                <td data-label={t("enginepage.col.variant")}><span className="lp-variant"><span className={`vendor vendor-${v.vendor}`}>{v.vendor === "cpu" ? <IconCpu size={11} aria-hidden="true" /> : null}{v.vendor.toUpperCase()}</span> <span className="mono small">{v.name}</span></span></td>
                <td data-label={t("enginepage.col.runs")} className="small">{v.runtime === "container" ? t("enginepage.runtime.container") : t("enginepage.runtime.process")}</td>
                <td data-label={t("enginepage.col.image")} className="mono small lp-break" title={v.image ?? v.engine ?? undefined}>{v.runtime === "container" ? imageTag(v.image) : v.engine?.split("/").pop()}</td>
                <td data-label={t("enginepage.col.pinned")} className="small">
                  {pin === "digest" ? <div className="cell-stack"><span className="chip chip-tone-ok">{t("enginepage.byDigest")}</span><span className="mono muted" title={v.image ?? undefined}>{digestOf(v.image)}…</span>{v.image_check ? <span className="muted">{t("enginepage.worksOffline")}</span> : null}</div>
                    : pin === "tag" ? <span className="chip chip-tone-wait">{t("enginepage.tagOnly")}</span> : <span className="muted">{v.engine?.startsWith("http") ? t("enginepage.archive") : t("enginepage.command")}</span>}
                </td>
                <td data-label={t("enginepage.col.needs")} className="small muted">{[v.compute_capability && t("enginepage.compute", { value: v.compute_capability }), v.driver && t("enginepage.driver", { value: v.driver }), v.arch && v.arch.join(" ")].filter(Boolean).join(" · ") || "—"}</td>
              </tr>
            );
          })}</tbody>
        </table>
      </div>
    </>
  );
}

function EngineMachines({ p, machines }: { p: Page; machines: Machine[] | null }) {
  const t = useT();
  if (!p.machines.length) return <p className="empty-line">{t.rich("library.noMachines", { link: (x) => <Link to="/machines">{x}</Link> })}</p>;
  return (
    <div className="table-wrap">
      <table className="table lp-machines">
        <thead><tr><th>{t("enginepage.col.machine")}</th><th>{t("enginepage.col.variantRuns")}</th><th>{t("enginepage.col.there")}</th>
          <th><span className="sr-only">{t("enginepage.col.actions")}</span></th></tr></thead>
        <tbody>{p.machines.map((x) => (
          <tr key={x.machine_id}>
            <td data-label={t("enginepage.col.machine")}><MachineCell id={x.machine_id} name={x.name} status={x.status} machines={machines} /></td>
            <td data-label={t("enginepage.col.variant")} className="small">{x.variant
              ? <span><span className="mono">{x.variant}</span> <span className="muted">· {x.runtime ? t.maybe(`enginepage.runtime.${x.runtime}`, x.runtime) : x.runtime}</span></span>
              : <span className="muted lp-reason" title={x.note ?? undefined}>{x.note ?? t("enginepage.noneForHardware")}</span>}</td>
            <td data-label={t("enginepage.col.thereShort")} className="small">
              {!x.variant ? <span className="muted">—</span> : (
                <div className="cell-stack">
                  <span>{x.present === true ? <span className="chip chip-tone-ok">{t("enginepage.here")}</span> : x.present === false ? <span className="chip">{t("enginepage.notHere")}</span> : <span className="chip chip-tone-wait">{t("enginepage.notKnown")}</span>}
                    {x.download && <> <span className="chip chip-tone-wait">{t("enginepage.dl.under")}</span></>}</span>
                  <span className="muted">{x.present === null && x.note ? x.note : whereText(x.kind, x.present, x.via, x.size)}{x.listed_at ? t("enginepage.listed", { when: when(x.listed_at) }) : ""}</span>
                </div>
              )}
            </td>
            <td className="cell-actions">
              <div className="catalog-actions">
                {x.kind === "image" && x.present === false && x.connected && p.can_manage && (
                  <Link className="btn btn-quiet btn-small" to={`/machines/${x.machine_id}#engine-images`}>{t("enginepage.copyOrUpload")}</Link>
                )}
              </div>
            </td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function range(x: RecipeParam): string {
  if (x.choices) return x.choices.join(" · ");
  if (x.min !== undefined || x.max !== undefined) return `${x.min ?? "…"} – ${x.max ?? "…"}`;
  return "";
}

function EngineParams({ r }: { r: Recipe }) {
  const t = useT();
  const list = Object.entries(r.params);
  return (
    <div className="table-wrap">
      <table className="table lp-params">
        <thead><tr><th>{t("enginepage.col.param")}</th><th>{t("enginepage.col.default")}</th><th>{t("enginepage.col.range")}</th><th>{t("enginepage.col.does")}</th></tr></thead>
        <tbody>{list.map(([k, x]) => (
          <tr key={k}>
            <td data-label={t("enginepage.col.param")}><div className="cell-stack"><span className="strong">{x.label ?? k}</span><span className="mono small muted">{k}{x.advanced ? t("enginepage.advancedTag") : ""}</span></div></td>
            <td data-label={t("enginepage.col.default")} className="mono small">{String(x.default)}</td>
            <td data-label={t("enginepage.col.range")} className="small muted">{range(x) || "—"}</td>
            <td data-label={t("enginepage.col.does")} className="small">{x.help ?? <span className="muted">—</span>}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}
