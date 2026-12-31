// A machine's own page (1.4): its kind, a memory map of each card split by what holds it, what runs
// there, its GPU access, and the agent's details. Admins revoke or remove it here. Preview 2026-12-30: a header card
// with the key figures above tabs (Overview, Memory, Running, Model cache, Settings, Details).
import { IconArrowLeft, IconLock, IconPlus } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { useAuth } from "../auth";
import { AdvisorBanner } from "../components/Advisor";
import { AgentUpdateSection, BehindChip, TlsChip } from "../components/AgentUpdate";
import { HolderChips, HolderIcon, KindMark, MemBar, MemLegend, usePlacement } from "../components/Fleet";
import {
  type CardTone, type Figure, HeaderCard, Meter, MiniBars, OverviewCard, type PillTone, Setting, SettingsGroup, StatusPill, TabBar, type TabDef, TabPanel,
  useTabs, Verdict,
} from "../components/DetailPage";
import { HelpLink, HelpLinks } from "../components/HelpLink";
import type { RowMenuItem } from "../components/Menu";
import { EngineImagesSection } from "../components/ImageUpload";
import { FetchViaField, ModelCacheSection } from "../components/ModelCache";
import { Notice } from "../components/ui";
import { t as tNow } from "../i18n/core";
import { useT } from "../i18n/react";
import { api, errorText } from "../lib/api";
import {
  MACHINE_KIND, workloadTitle, cardLine, cardMemory, cards, cpuOf, machineKind, machineMemory, memoryRows, uniqueHolders, whereOnMachine, type Placement,
} from "../lib/fleet";
import { behindDetail, behindText } from "../lib/agentUpdate";
import { diskShares } from "../lib/cache";
import { formatTime } from "../i18n/format";
import { agentTone, cacheTone, machineVerdict, memoryTone, runningTone, VERDICT_TONE } from "../lib/overview";
import { FETCH_VIA_LABEL } from "../lib/downloads";
import { exact } from "../lib/format";
import { requestsLink } from "../lib/requests";
import { censusLines, changeText, recentChanges } from "../lib/gpuChanges";
import { memoryProblems, recentXids } from "../lib/gpuHealth";
import { ageSeconds, ago, archLabel, bytes, limitsView, replicaAddressNote } from "../lib/machines";
import { tlsChip, tlsLine } from "../lib/replicaTls";
import { useDocumentTitle } from "../lib/title";
import type { Accelerator, Machine, MachineCache, MachinesResponse, ReachVia, TeamsResponse } from "../lib/types";
import { useApi } from "../lib/useApi";
import { AsleepHereLine } from "../components/Sleep";
import { allowedCards, allowlistSummary, canRunWorkloads, gpuCards, runtimeLine } from "../lib/workloads";
import { POLL_MS } from "./Machines";

// The facts line's heartbeat, after the status word: "heartbeat 41 s ago", "last heartbeat 5 min ago" (offline) or
// "revoked 2 d ago". The tile's text (Machines' heartbeatText) starts with the status, which the page shows already.
export function heartbeatDetail(m: Machine, serverTime: string): string {
  if (m.status === "revoked") return tNow("machines.revokedAgo", { ago: ago(ageSeconds(serverTime, m.revoked_at)) });
  const age = ago(ageSeconds(serverTime, m.last_heartbeat_at));
  return m.status === "offline" ? tNow("machine.lastHeartbeat", { ago: age }) : tNow("machines.heartbeatAgo", { ago: age });
}

export function MachineDetailPage() {
  const t = useT();
  const { id } = useParams();
  const navigate = useNavigate();
  const { data, error, reload } = useApi<MachinesResponse>("/machines");
  const p = usePlacement(POLL_MS);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "hidden") reload();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [reload]);
  const m = data?.machines.find((x) => String(x.id) === id);
  useDocumentTitle(m?.name ?? t("machine.title"));
  const canManage = data?.can_manage ?? false;

  const run = async (fn: () => Promise<unknown>, ok: string, after?: () => void) => {
    setMessage(null);
    try {
      await fn();
      setMessage({ tone: "ok", text: ok });
      if (after) after(); else reload();
    } catch (e) {
      setMessage({ tone: "error", text: errorText(e) });
    }
  };
  const revoke = (x: Machine) => {
    if (!window.confirm(t("machine.revokeQuestion", { name: x.name }))) return;
    void run(() => api(`/machines/${x.id}/revoke`, { method: "POST" }), t("machine.revoked", { name: x.name }));
  };
  // 1.7.3 (#533): removing a machine unpins the deployments pinned to it; the question names them first.
  const remove = async (x: Machine) => {
    setMessage(null);
    let pinned: string[];
    try {
      const list = await api<{ deployments: { name: string; pinned: { id: number | null } | null }[] }>("/deployments");
      pinned = list.deployments.filter((d) => d.pinned?.id === x.id).map((d) => d.name);
    } catch (e) {
      setMessage({ tone: "error", text: errorText(e) });
      return;
    }
    const extra = (x.status === "revoked" ? "" : t("machine.removeExtra"))
      + (pinned.length ? t("machine.removePinned", { names: pinned.join(", ") }) : "");
    if (!window.confirm(t("machine.removeQuestion", { name: x.name, extra }))) return;
    void run(() => api(`/machines/${x.id}`, { method: "DELETE" }), t("machine.removed", { name: x.name }), () => navigate("/machines", { replace: true }));
  };

  return (
    <>
      <p className="crumb"><Link to="/machines"><IconArrowLeft size={14} aria-hidden="true" /> {t("shell.nav.machines")}</Link></p>
      {error && <Notice tone="error">{error}</Notice>}
      {data && !m && <Notice tone="error">{t("machine.notFound")}</Notice>}
      {!data && !error && <p className="muted">{t("common.loading")}</p>}
      {m && data && (
        <MachineView m={m} machines={data.machines} serverTime={data.server_time} p={p} canManage={canManage} message={message}
          onRevoke={revoke} onRemove={(x) => void remove(x)}
          onChanged={(text) => { setMessage({ tone: "ok", text }); reload(); }}
          onError={(text) => setMessage({ tone: "error", text })} />
      )}
    </>
  );
}

function MachineView({ m, machines, serverTime, p, canManage, message, onRevoke, onRemove, onChanged, onError }: {
  m: Machine; machines: Machine[]; serverTime: string; p: Placement & { loaded: boolean; canRun: boolean }; canManage: boolean;
  message: { tone: "ok" | "error"; text: string } | null;
  onRevoke: (m: Machine) => void; onRemove: (m: Machine) => void; onChanged: (text: string) => void; onError: (text: string) => void;
}) {
  const t = useT();
  const isAdmin = useAuth().user?.role === "admin";
  const kind = machineKind(m);
  const mem = machineMemory(m, p);
  // 1.6.9 (#417): a GPU machine's RAM, which CPU models use; shown apart from its GPUs' memory.
  const cpu = cpuOf(m);
  const ram = cpu ? cardMemory(cpu, p.onRow(m.id, cpu)) : null;
  const here = p.onMachine(m.id);
  const models = here.filter((h) => h.kind !== "workload");
  const platform = [m.platform.distro || m.platform.os, m.platform.arch].filter(Boolean).join(" · ");
  const limits = limitsView(m);
  const drivers = [...new Set(cards(m).map((a) => a.driver).filter(Boolean))];
  const failed = Object.entries(m.collectors).filter(([, s]) => !s.ok && s.reason);
  const canPlace = p.canRun && m.status === "online";
  const running = p.loaded ? uniqueHolders(here).length : null;
  const behind = behindText(m);
  const workloads = (m.features ?? []).includes("workloads");
  const showUpdate = m.status !== "revoked" && (canManage || !!m.agent_behind);
  const [cacheReported, setCacheReported] = useState(false);
  const [imageCount, setImageCount] = useState<number | null>(null);
  const [cache, setCache] = useState<MachineCache | null>(null);
  const teams = (m.teams ?? []).map((x) => x.title);
  const menu: RowMenuItem[] = [
    // 1.6.3 (#40): the requests this machine answered (admins: everyone's; others: their own).
    { key: "requests", label: t("requests.recent"), to: requestsLink({ machine: m.id }, { admin: isAdmin }) },
    ...(canManage && m.status !== "revoked" ? [{ key: "revoke", label: t("machine.revoke"), onSelect: () => onRevoke(m) }] : []),
    ...(canManage ? [{ key: "remove", label: t("machine.remove"), danger: true, onSelect: () => onRemove(m) }] : []),
  ];
  const primary = canPlace ? (
    <Link to={`/serving/deploy?machine=${m.id}${kind === "cpu" ? "&device=cpu" : ""}`} className="btn btn-primary"><IconPlus size={16} aria-hidden="true" /> {t("machine.deployHere")}</Link>
  ) : canManage && m.agent_behind && m.status !== "revoked" ? (
    <Link to={`/machines/${m.id}#update`} className="btn btn-primary">{t("machine.update.title")}</Link>
  ) : null;
  const gpu = cards(m).length > 0;
  const threads = Number(cpu?.detail.threads) || 0;
  const revoked = m.status === "revoked";
  const hbAge = ageSeconds(serverTime, m.last_heartbeat_at);
  const big: Figure = {
    key: "free", label: gpu ? t("machine.tile.freeGpu") : t("machine.tile.free"), value: bytes(mem.free),
    sub: <>{t("machine.map.of", { total: bytes(mem.total) })}{kind === "amd-apu" ? t("machine.facts.shared") : ""}</>,
  };
  const cacheCount = cache && cache.reported && cache.ok !== false ? cache.models.length : null;
  const figures: Figure[] = [
    gpu
      ? (() => {
          // The value stays short (the card numbers, or the whole-machine summary); the count and the card model go on
          // the small line, so the figure never wraps (Tony 2026-12-30: the header row broke on "#1, #4, #6 (of 8)").
          const all = gpuCards(m), ok = allowedCards(m);
          const some = m.gpu_allowlist !== null && m.gpu_allowlist !== undefined && ok.length > 0 && ok.length < all.length;
          return { key: "gpus", label: t("machine.tile.gpus"),
                   value: some ? ok.map((a) => `#${a.index}`).join(", ") : allowlistSummary(m),
                   sub: some ? <>{t("machine.fig.ofCards", { count: all.length })} · {cardLine(m)}</> : cardLine(m) };
        })()
      : { key: "cpu", label: t("machine.tile.cpu"), value: threads ? t.num(threads) : "—", sub: cardLine(m) },
    ...(gpu && ram ? [{ key: "ram", label: t("machine.fig.freeRam"), value: bytes(ram.free), sub: t("machine.fig.ofTotal", { total: bytes(ram.total) }) }] : []),
    { key: "running", label: t("machine.runningHere"), value: running === null ? "…" : String(running),
      sub: p.loaded ? t.plural("machine.tile.models", uniqueHolders(models).length) : undefined },
    ...(!revoked ? [{ key: "cached", label: t("machine.cache.title"), value: cacheCount === null ? "—" : String(cacheCount),
      sub: cache && cache.reported && cache.ok !== false ? bytes(cache.used_bytes) : undefined }] : []),
    { key: "agent", label: t("machine.fig.agent"), value: m.agent_version ?? t("machine.agent.unknown"),
      sub: behind ? <span className="dp-tile-warn">{behind}</span> : m.protocol ? t("machine.agent.protocol", { protocol: m.protocol }).replace(/^\s*·\s*/, "") : undefined },
    revoked
      ? { key: "heartbeat", label: t("machine.fig.revoked"), value: t.ago(ageSeconds(serverTime, m.revoked_at)), sub: exact(m.revoked_at) }
      : { key: "heartbeat", label: t("machine.fig.heartbeat"), value: t.ago(hbAge), sub: <span title={exact(m.last_heartbeat_at)}>{m.last_heartbeat_at ? formatTime(m.last_heartbeat_at, t.lang) : ""}</span> },
    // The platform is on the Details tab: as a header figure its long name wrapped over three lines.
  ];
  const chips = [
    <BehindChip key="behind" m={m} />,
    <TlsChip key="tls" m={m} />,
    limits && (
      <span key="limits" className="chip chip-limits" title={t("machine.limits.hint")}>
        {limits.hardwareOnly ? t("machine.limits.hardwareOnly") : t("machine.limits.chip")}
      </span>
    ),
    m.simulated && <span key="sim" className="chip chip-simulated" title={t("machine.simulatedTitle")}>{t("machine.simulated")}</span>,
    ...Object.entries(m.labels).map(([k, v]) => <span key={`l-${k}`} className="chip mono">{k}={v}</span>),
  ];
  const hasChips = !!(behind || tlsChip(m) || limits || m.simulated || Object.keys(m.labels).length);
  const tabs: TabDef[] = [
    { key: "overview", label: t("common.detail.overview") },
    { key: "memory", label: t("machine.tab.memory") },
    { key: "running", label: t("machine.tab.running"), anchors: ["models"] },
    ...(!revoked ? [{ key: "cache", label: t("machine.tab.cache") }] : []),
    { key: "settings", label: t("common.detail.settings"),
      anchors: ["set-fetch", "set-images", "engine-images", "set-teams", "set-gpu", "gpu-access", "set-update", "update"] },
    { key: "details", label: t("common.detail.details"), anchors: ["agent", "set-agent", "set-reach"] },
  ];
  const tab = useTabs(tabs);
  const label = (key: string) => tabs.find((x) => x.key === key)?.label ?? key;
  return (
    <>
      <HeaderCard eyebrow={`01 · ${MACHINE_KIND[kind].label}`} mark={<KindMark kind={kind} size={52} />} title={m.name}
        status={<StatusPill tone={MACHINE_TONE[m.status]}>{t.maybe(`common.status.${m.status}`, m.status)}</StatusPill>}
        primary={primary} menu={menu} menuLabel={t("common.detail.more")}
        big={big} figures={figures} figuresLabel={t("common.detail.summary")} chips={hasChips ? chips : undefined} />
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <TabBar tabs={tabs} active={tab.active} onSelect={tab.select} label={t("common.detail.tabs")} idPrefix="mk" />

      <TabPanel tab="overview" active={tab.active} idPrefix="mk">
        <MachineOverview m={m} p={p} serverTime={serverTime} cache={cache} canPlace={canPlace} hrefOf={tab.hrefOf} label={label} />
        {/* The advisor's findings about this machine come after the summary, so the summary fits one screen. */}
        <AdvisorBanner pages={[`machine:${m.id}`]} />
      </TabPanel>

      <TabPanel tab="memory" active={tab.active} idPrefix="mk">
        <section className="panel mk-section" id="memory" aria-labelledby="mk-map">
          <div className="panel-head"><h2 id="mk-map">{t("machine.memoryMap")}</h2><MemLegend /></div>
          {memoryRows(m).length === 0 ? <p className="muted small">{t("machine.noMemory")}</p> : (
            <div className="memmap">
              {memoryRows(m).map((a) => <MapRow key={a.key} m={m} a={a} p={p} restricted={m.gpu_allowlist !== null && m.gpu_allowlist !== undefined} />)}
            </div>
          )}
        </section>
      </TabPanel>

      <TabPanel tab="running" active={tab.active} idPrefix="mk">
        <section className="panel mk-section" id="models" aria-labelledby="mk-models">
          <div className="panel-head">
            <h2 id="mk-models">{t("shell.nav.models")}</h2>
          </div>
          {p.loaded ? <HolderChips list={models} empty={t("machine.noModel")} /> : <p className="muted small">{t("common.loading")}</p>}
          {p.loaded && <AsleepHereLine list={p.asleep(m.id)} />}
        </section>
        <section className="panel mk-section" id="running" aria-labelledby="mk-running">
          <div className="panel-head">
            <h2 id="mk-running">{t("machine.runningHere")} <span className="muted small">· {uniqueHolders(here).length}</span></h2>
          </div>
          {!p.loaded ? <p className="muted small">{t("common.loading")}</p> : here.length === 0 ? <p className="empty-line">{t("machine.nothingHere")}</p> : (
            <ul className="runlist">
              {uniqueHolders(here).map((h) => {
                const all = here.filter((x) => x.key === h.key);
                return (
                  <li key={h.key}>
                    <span className="runlist-k"><HolderIcon h={h} size={16} /></span>
                    <span className="runlist-name">
                      {h.href ? <Link to={h.href}>{h.name}</Link> : <span className="strong" title={workloadTitle(h.name)}>{h.name}</span>}
                      <small>{h.trial ? h.trial.model : h.kind === "workload" ? t("machine.workloadLine", { kind: String(h.workload.kind), runtime: String(h.workload.runtime) }) : h.deployment?.model.name}</small>
                    </span>
                    <span className="runlist-where">{all.map((x) => whereOnMachine(x.replica)).join(" ")}</span>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      </TabPanel>

      {!revoked && (
        <TabPanel tab="cache" active={tab.active} idPrefix="mk">
          <ModelCacheSection m={m} poll={POLL_MS} onChanged={onChanged} onError={onError} onReported={setCacheReported} onCache={setCache} />
        </TabPanel>
      )}

      <TabPanel tab="settings" active={tab.active} idPrefix="mk">
        <SettingsGroup>
          {canManage && cacheReported && !revoked && (
            <Setting id="set-fetch" title={t("machine.fetchVia.label")} summary={FETCH_VIA_LABEL[m.fetch_via ?? "auto"]}>
              <FetchViaField m={m} onChanged={onChanged} onError={onError} />
            </Setting>
          )}
          {!revoked && (
            <Setting id="set-images" title={t("machine.img.title")} anchors={["engine-images"]}
              summary={imageCount !== null ? t.plural("machine.tile.images", imageCount) : m.status === "online" ? t("machine.set.imagesCopy") : t("machine.set.imagesOffline")}>
              <EngineImagesSection m={m} machines={machines} canManage={canManage} onChanged={onChanged} onError={onError} onCount={setImageCount} />
            </Setting>
          )}
          {/* 1.7.1 (#465): the teams it belongs to; admins change them. */}
          <Setting id="set-teams" title={t("machine.teams.title")} summary={teams.length ? teams.join(", ") : t("machine.set.sharedPool")}>
            <MachineTeams m={m} canManage={canManage} onChanged={onChanged} onError={onError} />
          </Setting>
          {!revoked && (
            <Setting id="set-gpu" title={t("machine.gpu.title")} anchors={["gpu-access"]}
              summary={gpu ? t("machine.gpu.may", { what: allowlistSummary(m) }) : workloads ? t("machine.set.cpuOnly") : t("machine.gpu.noApps")}>
              <GpuAccess m={m} ramFree={ram?.free ?? null} canManage={canManage} onChanged={onChanged} onError={onError} />
            </Setting>
          )}
          {showUpdate && (
            <Setting id="set-update" title={t("machine.update.title")} anchors={["update"]}
              summary={behind ?? t("machine.set.upToDate")}>
              <AgentUpdateSection m={m} canManage={canManage} />
            </Setting>
          )}
        </SettingsGroup>
      </TabPanel>

      <TabPanel tab="details" active={tab.active} idPrefix="mk">
        <AgentDetails m={m} platform={platform} limits={limits} drivers={drivers} failed={failed} kind={kind} canManage={canManage}
          heartbeat={heartbeatDetail(m, serverTime)} />
        {canManage && !revoked && workloads && (
          <section className="panel mk-section" id="set-reach" aria-labelledby="mk-reach">
            <h2 id="mk-reach">{t("machine.reachVia.label")}</h2>
            <ReachViaField m={m} onChanged={onChanged} onError={onError} />
          </section>
        )}
      </TabPanel>
      <HelpLinks>
        <HelpLink page="how-to" anchor="restrict-gpus-on-a-shared-machine">{t("machine.help.restrict")}</HelpLink>
        <HelpLink page="how-to" anchor="limit-what-a-machine-runs">{t("machine.help.limits")}</HelpLink>
        <HelpLink page="how-to" anchor="free-disk-space-on-a-machine">{t("machine.help.disk")}</HelpLink>
        <HelpLink page="how-to" anchor="upload-an-engine-image-to-a-machine">{t("machine.help.upload")}</HelpLink>
        <HelpLink page="troubleshooting" anchor="an-agent-shows-offline">{t("machines.help.offline")}</HelpLink>
      </HelpLinks>
    </>
  );
}

const MACHINE_TONE: Record<Machine["status"], PillTone> = { online: "ok", offline: "warn", revoked: "bad" };

// The Overview tab: the verdict and four cards (GPU or RAM use, what runs here, the model cache, the agent).
function MachineOverview({ m, p, serverTime, cache, canPlace, hrefOf, label }: {
  m: Machine; p: Placement & { loaded: boolean }; serverTime: string; cache: MachineCache | null; canPlace: boolean;
  hrefOf: (tab: string) => string; label: (tab: string) => string;
}) {
  const t = useT();
  const online = m.status === "online";
  const gpus = cards(m);
  const usable = allowedCards(m);
  const restricted = m.gpu_allowlist !== null && m.gpu_allowlist !== undefined;
  const sum = (list: Accelerator[]) => list.map((a) => cardMemory(a, p.onRow(m.id, a)))
    .reduce((s, x) => ({ total: s.total + x.total, forgeyard: s.forgeyard + x.forgeyard, other: s.other + x.other, free: s.free + x.free }),
      { total: 0, forgeyard: 0, other: 0, free: 0 });
  const cpu = cpuOf(m);
  const ram = cpu ? sum([cpu]) : null;
  const useMem = gpus.length ? sum(usable) : (ram ?? { total: 0, forgeyard: 0, other: 0, free: 0 });
  const broken = gpus.filter((a) => memoryProblems(a).length > 0);
  const brokenNames = broken.map((a) => `GPU #${a.index}`).join(", ");
  const here = p.onMachine(m.id);
  const holders = uniqueHolders(here);
  const placedReplicas = here.filter((h) => h.kind !== "workload").length;
  const behind = !!m.agent_behind;

  const verdict = machineVerdict({ status: m.status, behind, memoryErrors: broken.length, gpus: gpus.length, usable: usable.length });
  const age = ageSeconds(serverTime, m.last_heartbeat_at);
  const verdictText = verdict === "revoked" ? t("machine.ov.v.revoked", { ago: t.ago(ageSeconds(serverTime, m.revoked_at)) })
    : verdict === "offline" ? t("machine.ov.v.offline", { age: age === null ? "?" : t.duration(age),
      time: !m.last_heartbeat_at ? "?" : (age ?? 0) < 20 * 3600 ? formatTime(m.last_heartbeat_at, t.lang) : exact(m.last_heartbeat_at) })
    : verdict === "behind" ? t("machine.ov.v.behind", { agent: m.agent_behind?.agent ?? "?", server: m.agent_behind?.server ?? "?" })
    : verdict === "memory" ? t("machine.ov.v.memory", { cards: brokenNames })
    : verdict === "noGpu" ? t("machine.ov.v.noGpu")
    : gpus.length ? t.plural("machine.ov.v.healthyGpu", usable.length, { free: bytes(useMem.free) })
    : t("machine.ov.v.healthyCpu", { free: bytes(useMem.free) });
  const verdictLabel = verdict === "revoked" ? t("machine.ov.label.revoked") : verdict === "healthy" ? t("machine.ov.label.healthy") : t("machine.ov.label.attention");

  const memTone = memoryTone({ online, memoryErrors: broken.length, gpus: gpus.length, usable: usable.length, free: useMem.free, total: useMem.total });
  const runTone = runningTone({ online, running: online ? holders.length : placedReplicas });
  const cTone = cacheTone(cache);
  const aTone = agentTone({ behind, version: m.agent_version });
  const cardTones: CardTone[] = [
    { key: "gpu", title: gpus.length ? t("machine.ov.gpu") : t("machine.ov.ram"), tone: memTone },
    { key: "running", title: t("machine.tab.running"), tone: runTone },
    ...(m.status !== "revoked" ? [{ key: "cache", title: t("machine.tab.cache"), tone: cTone }] : []),
    { key: "agent", title: t("machine.agent.title"), tone: aTone },
  ];
  const shares = cache && cache.reported && cache.ok !== false && cache.sizes ? diskShares(cache) : null;
  const top = holders.slice(0, 3);
  return (
    <>
      <Verdict tone={VERDICT_TONE[verdict]} label={verdictLabel} text={verdictText} cards={cardTones} />
      <div className="dp-ovgrid">
        <OverviewCard id="gpu" title={cardTones[0].title} tone={memTone} tab="memory" tabLabel={label("memory")} href={hrefOf("memory")}
          visual={gpus.length
            ? <MiniBars label={t("machine.ov.gpu.bars")} bars={gpus.map((a) => {
              const c = cardMemory(a, p.onRow(m.id, a));
              return { key: a.key, name: `#${a.index}`, used: c.total ? (c.total - c.free) / c.total : 0, off: restricted && a.allowed === false };
            })} />
            : <Meter label={t("machine.ov.ram.bar")} parts={[{ share: useMem.total ? useMem.forgeyard / useMem.total : 0, kind: "fy" },
              { share: useMem.total ? useMem.other / useMem.total : 0, kind: "other" }]} />}>
          <p>{gpus.length
            ? t("machine.ov.gpu.line", { usable: String(usable.length), total: String(gpus.length), free: bytes(useMem.free), cap: bytes(useMem.total) })
            : t("machine.ov.ram.line", { free: bytes(useMem.free), total: bytes(useMem.total) })}</p>
          <p className="muted">{broken.length ? t("machine.ov.gpu.memory", { cards: brokenNames })
            : gpus.length && !usable.length ? t("machine.ov.gpu.none")
            : !online ? t("machine.ov.gpu.offline")
            : memTone === "neutral" ? t("machine.ov.gpu.full") : t("machine.ov.gpu.room")}</p>
        </OverviewCard>

        <OverviewCard id="running" title={t("machine.tab.running")} tone={runTone} tab="running" tabLabel={label("running")} href={hrefOf("running")}
          visual={<div className="dp-ovcount"><strong>{p.loaded ? holders.length : "…"}</strong>
            {top.length > 0 && <ul className="dp-ovtop">{top.map((h) => <li key={h.key}><HolderIcon h={h} size={14} />{h.href ? <Link to={h.href}>{h.name}</Link> : <span>{h.name}</span>}</li>)}
              {holders.length > top.length && <li className="muted">{t("machine.ov.run.more", { count: holders.length - top.length })}</li>}</ul>}</div>}>
          <p>{!online ? (placedReplicas ? t.plural("machine.ov.run.stranded", placedReplicas) : t("machine.ov.run.offline"))
            : holders.length ? t("machine.ov.run.reserved", { fy: bytes(gpus.length ? sum(gpus).forgeyard : useMem.forgeyard) })
            : canPlace ? t("machine.ov.run.none", { deploy: t("machine.deployHere") }) : t("machine.ov.run.noneIdle")}</p>
        </OverviewCard>

        {m.status !== "revoked" && (
          <OverviewCard id="cache" title={t("machine.tab.cache")} tone={cTone} tab="cache" tabLabel={label("cache")} href={hrefOf("cache")}
            visual={shares ? <Meter label={t("machine.ov.cache.bar")} parts={[{ share: shares.cache, kind: "fy" }, { share: shares.other, kind: "other" }]} /> : undefined}>
            {!cache || !cache.reported ? <p>{t("machine.ov.cache.none")}</p>
              : cache.ok === false ? <p>{t("machine.ov.cache.unusable", { reason: cache.reason ?? "" })}</p>
              : (
                <>
                  <p>{cache.total_bytes && cache.free_bytes !== null && cache.free_bytes !== undefined
                    ? t("machine.ov.cache.line", { models: t.plural("machine.tile.models", cache.models.length), used: bytes(cache.used_bytes),
                      free: bytes(cache.free_bytes), total: bytes(cache.total_bytes) })
                    : t("machine.ov.cache.lineNoDisk", { models: t.plural("machine.tile.models", cache.models.length), used: bytes(cache.used_bytes) })}</p>
                  {cTone !== "good" && <p className="muted">{cTone === "bad" ? t("machine.ov.cache.low") : t("machine.ov.cache.tight")}</p>}
                </>
              )}
          </OverviewCard>
        )}

        <OverviewCard id="agent" title={t("machine.agent.title")} tone={aTone} tab={behind ? "settings" : "details"}
          tabLabel={label(behind ? "settings" : "details")} href={behind ? `/machines/${m.id}#update` : hrefOf("details")}
          visual={<p className="dp-ovver"><span className="mono">{m.agent_version ?? "?"}</span>
            {(m.agent_behind?.server ?? m.server_version) && <span className="muted"> · {t("machine.ov.agent.server", { version: m.agent_behind?.server ?? m.server_version ?? "" })}</span>}</p>}>
          <p>{behind && m.agent_behind ? behindDetail(m.agent_behind) : m.agent_version ? t("machine.ov.agent.ok", { agent: m.agent_version }) : t("machine.ov.agent.unknown")}</p>
          {behind && <p className="muted">{t("machine.ov.agent.update")}</p>}
        </OverviewCard>
      </div>
    </>
  );
}

// The agent's facts (heartbeat, version, platform, addresses, what it may run): the Details tab.
function AgentDetails({ m, platform, limits, drivers, failed, kind, canManage, heartbeat }: {
  m: Machine; platform: string; limits: ReturnType<typeof limitsView>; drivers: unknown[]; failed: [string, { reason?: string | null }][];
  kind: ReturnType<typeof machineKind>; canManage: boolean; heartbeat: string;
}) {
  const t = useT();
  return (
    <section className="panel mk-section" id="agent" aria-labelledby="mk-agent">
      <h2 id="mk-agent">{t("machine.agent.title")}</h2>
      <dl className="facts">
        <div className="fact"><dt>{t("machine.fig.heartbeat")}</dt>
          <dd><span title={exact(m.status === "revoked" ? m.revoked_at : m.last_heartbeat_at)}>{heartbeat}</span>
            {m.on_other_server && <> · <span title={t("machine.onOtherServerTitle")}>{t("machine.onOtherServer")}</span></>}</dd></div>
        <div className="fact"><dt>{t("machine.agent.version")}</dt><dd>{m.agent_version ?? t("machine.agent.unknown")}{m.protocol ? <span className="muted">{t("machine.agent.protocol", { protocol: m.protocol })}</span> : null}</dd></div>
        {platform && <div className="fact"><dt>{t("machine.agent.platform")}</dt><dd>{platform}</dd></div>}
        {m.hostname && <div className="fact"><dt>{t("machine.agent.hostname")}</dt><dd className="mono">{m.hostname}</dd></div>}
        {m.ip && <div className="fact"><dt>{t("machine.agent.address")}</dt><dd className="mono">{m.ip}</dd></div>}
        {m.runtime_info?.address && (
          <div className="fact">
            <dt>{t("machine.agent.replicasAt")}</dt>
            <dd><span className="mono">{m.runtime_info.address}</span>{replicaAddressNote(m) && <span className="muted"> · {replicaAddressNote(m)}</span>}</dd>
          </div>
        )}
        {m.status !== "revoked" && tlsLine(m.replica_tls) && (
          <div className="fact"><dt>{t("machine.agent.replicaTraffic")}</dt><dd className={`tls-${m.replica_tls?.state}`}>{tlsLine(m.replica_tls)}</dd></div>
        )}
        {limits && (
          <div className="fact">
            <dt>{t("machine.limits.label")}</dt>
            <dd className="limits-dd">
              {limits.hardwareOnly ? t("machine.limits.hardwareOnly") : (
                <>
                  <span>{limits.images.length ? t("machine.limits.runsOnly") : t("machine.limits.nothing")}</span>
                  {limits.images.length > 0 && (
                    <ul className="limits-list">{limits.images.map((e) => <li key={e} className="mono">{e}</li>)}</ul>
                  )}
                  <span className="muted">{limits.processes ? t("machine.limits.processes") : t("machine.limits.noProcesses")}</span>
                </>
              )}
              <span className="muted small limits-hint">{t("machine.limits.hint")}</span>
            </dd>
          </div>
        )}
        {m.status !== "revoked" && (m.features ?? []).includes("workloads") && !canManage && (
          <div className="fact"><dt>{t("machine.reachVia.label")}</dt><dd>{t(`machine.reachVia.${m.reach_via ?? "auto"}`)}</dd></div>
        )}
        {drivers.length > 0 && <div className="fact"><dt>{kind === "nvidia" ? t("machine.agent.driver") : "ROCm"}</dt><dd>{drivers.map((d) => (kind === "nvidia" ? t("machine.agent.driverVersion", { version: String(d) }) : `ROCm ${d}`)).join(", ")}</dd></div>}
        <div className="fact"><dt>{t("machine.agent.joined")}</dt><dd title={exact(m.joined_at)}>{exact(m.joined_at)}</dd></div>
      </dl>
      {failed.length > 0 && (
        <details className="detection">
          <summary>{t("machine.agent.detection")}</summary>
          <ul>{failed.map(([name, s]) => <li key={name}><span className="mono">{name}</span>: {s.reason}</li>)}</ul>
        </details>
      )}
    </section>
  );
}

// One card (or the RAM): its name and architecture, a bar split by what holds it, the holders with
// their reservation, and what is free; load and temperature on the right.
function MapRow({ m, a, p, restricted }: { m: Machine; a: Accelerator; p: Placement; restricted: boolean }) {
  const t = useT();
  const held = p.onRow(m.id, a);
  const c = cardMemory(a, held);
  const cpu = a.vendor === "cpu";
  const arch = archLabel(a);
  const label = cpu ? "RAM" : `GPU #${a.index}`;
  const memory = cpu ? [] : memoryProblems(a);
  const xids = cpu ? null : recentXids(a);
  const sub = cpu
    ? [a.detail.cores ? t("machine.map.cores", { n: String(a.detail.cores) }) : null,
      a.detail.threads ? t("machine.map.threads", { n: String(a.detail.threads) }) : null].filter(Boolean).join(" · ") || a.model
    : `${a.model.replace(/^(NVIDIA|AMD) /, "")} · ${arch.main}${arch.sub ? ` ${arch.sub}` : ""}`;
  return (
    <div className={`maprow${!cpu && restricted && a.allowed === false ? " maprow-off" : ""}`} role="group" aria-label={label}>
      <span className="maprow-id">
        <strong>{label}</strong>
        <span title={cpu ? a.model : a.model}>{sub}</span>
        <span className="maprow-tags">
          {a.unified_memory && <span className="chip chip-unified" title={t("machine.map.unifiedTitle")}>{t("machine.map.unified")}</span>}
          {!cpu && a.assigned_to && held.length === 0 && <span className="chip chip-tone-run">{t("machine.inUse", { name: a.assigned_to })}</span>}
          {memory.length > 0 && <span className="chip chip-tone-bad" title={memory.join("\n")}>{t("machine.health.memory")}</span>}
          {xids && <span className="chip chip-tone-wait" title={t("machine.health.xidTitle", { when: xids.newest })}>
            {t("machine.health.xid", { xids: xids.xids.slice(0, 3).join(", ") + (xids.xids.length > 3 ? " …" : "") })}</span>}
          {!cpu && restricted && a.allowed === false && <span className="chip chip-off" title={t("machine.map.offTitle")}><IconLock size={11} aria-hidden="true" /> {t("machine.map.off")}</span>}
        </span>
      </span>
      <span className="maprow-bar">
        <MemBar mem={c} held={held} size="lg" />
        {held.length > 0 && (
          <span className="maprow-holders">
            {held.map((h, i) => {
              const inner = <><HolderIcon h={h} /><span>{h.name}</span>{h.reserved ? <em>{bytes(h.reserved)}</em> : null}</>;
              return h.href
                ? <Link key={`${h.key}-${h.replica.ordinal}-${i}`} to={h.href} className="holder-chip">{inner}</Link>
                : <span key={`${h.key}-${h.replica.ordinal}-${i}`} className="holder-chip" title={workloadTitle(h.name)}>{inner}</span>;
            })}
          </span>
        )}
      </span>
      <span className="maprow-free">
        <span>{t.rich("machine.map.free", { free: <strong>{bytes(c.free)}</strong> })}</span>
        <span className="muted">{t("machine.map.of", { total: bytes(c.total) })}</span>
        <span className="mono muted" title={t("machine.map.loadTitle")}>
          {a.utilization === null ? "" : `${a.utilization}%`}{a.temperature === null ? "" : ` · ${a.temperature}°C`}
        </span>
      </span>
    </div>
  );
}

// 1.6.9 (#417): CPU models run on any machine's CPU and RAM, a GPU machine's too (placement counts its threads and
// memory); the GPU allowlist does not limit them. Without a working runtime, nothing runs here.
function CpuModelsLine({ m, ramFree }: { m: Machine; ramFree: number | null }) {
  const t = useT();
  const cpu = cpuOf(m);
  if (!cpu) return null;
  const rt = m.runtime_info ?? {};
  if (rt.process?.ok === false && rt.container?.ok === false) {
    return <p className="small gpu-access-cpu">{t("machine.gpu.cpuModelsNone")}</p>;
  }
  const threads = Number(cpu.detail.threads) || 0;
  return (
    <p className="small gpu-access-cpu">
      {t.rich("machine.gpu.cpuModels", { threads: threads ? t("machine.gpu.threads", { count: threads }) : t("machine.gpu.itsCpu"),
        total: bytes(cpu.vram_total ?? 0), free: <strong>{bytes(ramFree ?? cpu.vram_free ?? 0)}</strong> })}
    </p>
  );
}

// Which GPUs Forgeyard may hand to workloads on this machine, and (for admins) the editor.
function MachineTeams({ m, canManage, onChanged, onError }: {
  m: Machine; canManage: boolean; onChanged: (text: string) => void; onError: (text: string) => void;
}) {
  const t = useT();
  const { data } = useApi<TeamsResponse>(canManage ? "/teams" : null);
  const mine = (m.teams ?? []).map((x) => x.name);
  const set = async (names: string[]) => {
    try {
      await api(`/machines/${m.id}/teams`, { method: "PUT", body: { teams: names } });
      onChanged(names.length ? t("machine.teams.now", { name: m.name, teams: names.join(", ") }) : t("machine.teams.pool", { name: m.name }));
    } catch (err) {
      onError(errorText(err));
    }
  };
  return (
    <section className="panel mk-section" aria-labelledby="mk-teams">
      <h2 id="mk-teams">{t("machine.teams.title")}</h2>
      {canManage ? (
        (data?.teams ?? []).length === 0 ? <p className="muted small">{t("machine.teams.noTeams")}</p> : (
          <div className="row-gap" role="group" aria-label={t("machine.teams.title")}>
            {(data?.teams ?? []).map((x) => (
              <label key={x.id} className="check">
                <input type="checkbox" checked={mine.includes(x.name)}
                  onChange={(e) => void set(e.target.checked ? [...mine, x.name] : mine.filter((n) => n !== x.name))} />
                {" "}{x.title}
              </label>
            ))}
          </div>
        )
      ) : (
        <p>{mine.length ? (m.teams ?? []).map((x) => x.title).join(", ") : t("machine.teams.shared")}</p>
      )}
      <p className="muted small">{t("machine.teams.lead")}</p>
      <HelpLink page="how-to" anchor="share-models-with-a-team">{t("machine.help.teams")}</HelpLink>
    </section>
  );
}

function GpuAccess({ m, ramFree, canManage, onChanged, onError }: {
  m: Machine; ramFree: number | null; canManage: boolean; onChanged: (text: string) => void; onError: (text: string) => void;
}) {
  const t = useT();
  const cards = gpuCards(m);
  const [editing, setEditing] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const runtimes = m.runtime_info ?? {};
  const workloads = canRunWorkloads(m);
  const changes = recentChanges(m);
  const census = censusLines(m.runtime_info?.gpu_census);

  const open = () => {
    setPicked(m.gpu_allowlist ?? cards.map((a) => a.key));
    setEditing(true);
  };
  const save = async () => {
    const all = picked.length === cards.length;
    const names = cards.filter((a) => picked.includes(a.key)).map((a) => `#${a.index}`).join(", ");
    const text = all
      ? t("machine.gpu.askAll", { name: m.name })
      : picked.length
        ? t("machine.gpu.askSome", { names, name: m.name })
        : t("machine.gpu.askNone", { name: m.name });
    if (!window.confirm(text)) return;
    setBusy(true);
    try {
      await api(`/machines/${m.id}/gpu-allowlist`, { method: "PUT", body: { keys: all ? null : picked } });
      setEditing(false);
      onChanged(all ? t("machine.gpu.savedAll", { name: m.name })
        : picked.length ? t("machine.gpu.savedSome", { names, name: m.name }) : t("machine.gpu.savedNone", { name: m.name }));
    } catch (e) {
      onError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel mk-section gpu-access" id="gpu-access" aria-labelledby="mk-access">
      <h2 id="mk-access">{t("machine.gpu.title")}</h2>
      <p className="gpu-access-line">
        {cards.length > 0 && (
          <span className={m.gpu_allowlist ? "gpu-access-limited" : undefined}>
            {m.gpu_allowlist && <IconLock size={14} aria-hidden="true" />} {t.rich("machine.gpu.may", { what: <strong>{allowlistSummary(m)}</strong> })}
          </span>
        )}
        <span className="muted">
          {workloads
            ? t("machine.gpu.runs", { process: runtimeLine(runtimes.process, "process"), container: runtimeLine(runtimes.container, "container") })
            : t("machine.gpu.noApps")}
        </span>
        {canManage && cards.length > 0 && !editing && (
          <button type="button" className="btn btn-quiet btn-small" onClick={open}>{t("machine.gpu.change")}</button>
        )}
      </p>
      {workloads && <CpuModelsLine m={m} ramFree={ramFree} />}
      {census.map((c, i) => c.tone === "warn"
        ? <Notice key={i} tone="warn">{c.text}</Notice>
        : <p key={i} className="muted small gpu-census">{c.text}</p>)}
      {changes.length > 0 && (
        <div className="gpu-changes">
          <h3 className="small">{t("machine.gpuChanges.title")}</h3>
          <ul>
            {changes.map((c, i) => (
              <li key={`${c.at}-${i}`}><span className="muted">{exact(c.at)}</span> · {changeText(c)}</li>
            ))}
          </ul>
        </div>
      )}
      {editing && (
        <fieldset className="allowlist">
          <legend>{t("machine.gpu.legend", { name: m.name })}</legend>
          <div className="allowlist-cards">
            {cards.map((a) => (
              <label key={a.key} className="card-pick">
                <input type="checkbox" checked={picked.includes(a.key)}
                  onChange={() => setPicked((p) => (p.includes(a.key) ? p.filter((k) => k !== a.key) : [...p, a.key]))} />
                <span className="mono">#{a.index}</span>
                <span className="small">{a.model}</span>
                {a.assigned_to && <span className="chip chip-tone-run">{t("machine.inUse", { name: a.assigned_to })}</span>}
              </label>
            ))}
          </div>
          <div className="row-gap">
            <button type="button" className="btn btn-quiet btn-small" onClick={() => setPicked(cards.map((a) => a.key))}>{t("machine.gpu.all")}</button>
            <button type="button" className="btn btn-quiet btn-small" onClick={() => setPicked([])}>{t("machine.gpu.none")}</button>
            <span className="grow" />
            <button type="button" className="btn btn-quiet btn-small" onClick={() => setEditing(false)}>{t("common.cancel")}</button>
            <button type="button" className="btn btn-primary btn-small" disabled={busy} onClick={() => void save()}>{t("machine.save")}</button>
          </div>
          <p className="field-hint">{t("machine.gpu.hint")}</p>
        </fieldset>
      )}
    </section>
  );
}

const REACH_VIA: ReachVia[] = ["auto", "tunnel", "direct"];

// Admins only (1.7.0, #194): how the gateway reaches this machine's replicas.
function ReachViaField({ m, onChanged, onError }: { m: Machine; onChanged: (text: string) => void; onError: (text: string) => void }) {
  const t = useT();
  const [saving, setSaving] = useState(false);
  const value: ReachVia = m.reach_via ?? "auto";
  const save = async (next: ReachVia) => {
    setSaving(true);
    try {
      await api(`/machines/${m.id}/reach-via`, { method: "PUT", body: { reach_via: next } });
      onChanged(t("machine.reachVia.saved", { name: m.name, value: t(`machine.reachVia.${next}`) }));
    } catch (e) {
      onError(errorText(e));
    } finally {
      setSaving(false);
    }
  };
  return (
    <div className="field mk-reachvia">
      <label htmlFor={`reach-via-${m.id}`}>{t("machine.reachVia.label")}</label>
      <select id={`reach-via-${m.id}`} value={value} disabled={saving} onChange={(e) => void save(e.target.value as ReachVia)}>
        {REACH_VIA.map((k) => <option key={k} value={k}>{t(`machine.reachVia.${k}`)}</option>)}
      </select>
      <p className="field-hint">
        {t(`machine.reachVia.hint.${value}`)}
        {value !== "direct" && !m.tunnel && t("machine.reachVia.noTunnel")}
      </p>
    </div>
  );
}
