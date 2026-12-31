import { IconArrowLeft, IconMoon, IconPlayerPlay, IconPlayerStop, IconSend } from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";

import { useAuth } from "../auth";

import { AdvisorBanner } from "../components/Advisor";
import { EngineImage } from "../components/EngineImage";
import {
  type CardTone, type Figure, HeaderCard, Meter, OverviewCard, Setting, SettingsGroup, ShowAllButton, Sparkline, StatusPill, TabBar, type TabDef, TabPanel,
  useShowAll, useTabs, Verdict,
} from "../components/DetailPage";
import type { RowMenuItem } from "../components/Menu";
import { Notice } from "../components/ui";
import { api, errorText } from "../lib/api";
import { deploymentRuns } from "../lib/engines";
import { MODEL_KIND, modelKind } from "../lib/fleet";
import { exact, imageTag, when } from "../lib/format";
import { ms, num, readinessOf } from "../lib/gateway";
import { requestsLink } from "../lib/requests";
import { FALLBACK_ANCHOR, OLD_FALLBACK_ANCHOR, ROUTE_KIND_LABEL, routeHome, targetName, tiers } from "../lib/routing";
import { bytes } from "../lib/machines";
import { API_LABEL, downloadFraction, downloadText, gib } from "../lib/models";
import { engineHref, modelHref } from "../lib/pages";
import type { CatalogResponse, Deployment, DeploymentResponse, LiveCard, RouteInfo, RouteOptions, RoutesResponse, TryResponse, UnusedReason } from "../lib/types";
import { useApi } from "../lib/useApi";
import { STATE_TONE, STATUS_TONE, gpuLabel, stateLabel, statusLabel } from "../lib/workloads";
import { RoutingEditor } from "./RouteDetail";
import { gibHours, gpuHours, percent } from "./UsageGpu";
import { NotPickedUpNotice, Output } from "../components/ReplicaOutput";
import { GpuChoiceNotice, gpuChoiceText } from "../components/GpuChoice";
import { AutoscaleLine } from "../components/Replicas";
import { usePoll, WORKLOADS_POLL_MS } from "../lib/poll";
import {
  DEP_VERDICT_TONE, deploymentVerdict, LATENCY_GOOD_MS, LATENCY_SLOW_MS, latencyTone, measuredMax, memoryUseTone, replicasTone, stoppedBy, trafficTone,
} from "../lib/overview";
import { elapsed, seconds, sleepState, wakeSeconds } from "../lib/sleep";
import { useT } from "../i18n/react";
import { eventKindLabel } from "../i18n/server";

export function DeploymentDetailPage() {
  const t = useT();
  const { id } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();
  const { data, error, reload } = useApi<DeploymentResponse>(`/deployments/${id}`);
  usePoll(reload, WORKLOADS_POLL_MS);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const d = data?.deployment;
  // 1.6.1 (#190): stop, start and change: admins, operators and the managers of its team (the API says per deployment);
  // delete and the replicas' output stay with admins and operators.
  const operator = data?.can_manage ?? false;
  const canManage = d?.can_manage ?? operator;

  const act = async (what: "stop" | "start" | "delete") => {
    if (!d) return;
    const text = {
      stop: t("deployment.stopQuestion", { name: d.name }),
      start: d.workload.desired_state === "asleep" ? t("deployment.wakeQuestion", { name: d.name }) : t("deployment.startQuestion", { name: d.name }),
      delete: t("deployment.deleteQuestion", { name: d.name }),
    }[what];
    if (!window.confirm(text)) return;
    setBusy(true);
    setMessage(null);
    try {
      if (what === "delete") {
        await api(`/deployments/${d.id}`, { method: "DELETE" });
        navigate("/serving", { replace: true });
        return;
      }
      await api(`/deployments/${d.id}/${what}`, { method: "POST" });
      const waking = d.workload.desired_state === "asleep";
      setMessage({ tone: "ok", text: what === "stop" ? t("deployment.stopping", { name: d.name }) : waking ? t("deployment.wakingName", { name: d.name })
        : t("deployment.starting", { name: d.name }) });
      reload();
    } catch (e) {
      setMessage({ tone: "error", text: errorText(e) });
    } finally {
      setBusy(false);
    }
  };

  const w = d?.workload;
  // 1.5.2 (#189): the image beside the engine's name: what the replicas run, or (none placed) the engine's own.
  const placed = (w?.replica_list ?? []).map((r) => r.runs?.image).filter((x): x is string => Boolean(x));
  const cat = useApi<CatalogResponse>(d && placed.length === 0 ? "/models" : null);
  const runs = d ? deploymentRuns(placed, cat.data?.recipes.find((r) => r.name === d.recipe), d.estimate.device) : [];
  const events = useShowAll(data?.events ?? [], 5);
  const asleep = w?.desired_state === "asleep";
  const menu: RowMenuItem[] = d && w ? [
    ...(canManage ? [{ key: "edit", label: t("deployment.edit"), to: `/serving/${d.id}/edit` }] : []),
    ...(canManage && asleep ? [{ key: "stop", label: t("deployment.stop"), onSelect: () => void act("stop") }] : []),
    // 1.6.3 (#40): its rows in the request log (admins: everyone's; others: their own).
    { key: "requests", label: t("requests.recent"), to: requestsLink({ deployment: d.id }, { admin: user?.role === "admin" }) },
    ...(operator ? [{ key: "delete", label: t("deployment.delete"), danger: true, onSelect: () => void act("delete") }] : []),
  ] : [];
  const primary = d && w && canManage ? (
    asleep ? <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void act("start")}><IconPlayerPlay size={16} aria-hidden="true" /> {t("deployment.wakeNow")}</button>
      : w.desired_state === "running" ? <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void act("stop")}><IconPlayerStop size={16} aria-hidden="true" /> {t("deployment.stop")}</button>
        : <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void act("start")}><IconPlayerPlay size={16} aria-hidden="true" /> {t("deployment.start")}</button>
  ) : null;
  const sleeping = d ? sleepState(d) : null;
  const pill = d && w ? (
    sleeping === "asleep" ? <StatusPill tone="off"><IconMoon size={15} aria-hidden="true" /> {t("fleet.sleep.asleep")}</StatusPill>
      : sleeping === "waking" ? <StatusPill tone="wait">{t("fleet.sleep.waking", { elapsed: elapsed(d.sleep?.waking?.since) })}</StatusPill>
        : <StatusPill tone={STATUS_TONE[w.status]}>{statusLabel(w.status)}</StatusPill>
  ) : undefined;
  const tabs: TabDef[] = [
    { key: "overview", label: t("common.detail.overview") },
    { key: "replicas", label: t("deployment.replicas"), anchors: ["try"] },
    { key: "memory", label: t("deployment.jump.memory") },
    { key: "routing", label: t("deployment.tab.routing"), anchors: ["gateway", FALLBACK_ANCHOR, OLD_FALLBACK_ANCHOR, "set-routing"] },
    ...(operator ? [{ key: "output", label: t("deployment.out.title") }] : []),
    { key: "events", label: t("deployment.events") },
    ...(d?.sleep ? [{ key: "settings", label: t("common.detail.settings"), anchors: ["set-sleep"] }] : []),
  ];
  const tab = useTabs(tabs);
  const label = (key: string) => tabs.find((x) => x.key === key)?.label ?? key;
  return (
    <>
      <p className="crumb"><Link to="/serving"><IconArrowLeft size={14} aria-hidden="true" /> {t("shell.nav.serving")}</Link></p>
      <HeaderCard eyebrow={`02 · ${d ? MODEL_KIND[modelKind(d)].label : t("deployment.eyebrow")}`} title={d?.name ?? t("deployment.title")}
        status={pill} primary={primary} menu={menu} menuLabel={t("common.detail.more")}
        lead={d ? t.rich("deployment.lead", { model: <Link to={modelHref(d.model.name)}>{d.model.name}</Link>, recipe: <span className="engine-with-image"><Link to={engineHref(d.recipe)}>{d.recipe}</Link><EngineImage runs={runs} /></span>,
          served: d.served_name, by: d.created_by ?? "?", when: when(d.created_at) }) : undefined}
        big={d ? depBig(t, d) : null} figures={d ? depFigures(t, d) : []} figuresLabel={t("common.detail.summary")}
        chips={d?.engine?.based_on ? (
          <span className="small muted dep-copy-line">{t.rich("deployment.runsCopy", {
            engine: <Link to={engineHref(d.engine.name)}>{d.engine.title.endsWith(` ${d.engine.version}`) ? d.engine.title : `${d.engine.title} ${d.engine.version}`}</Link>,
            builtin: <Link to={engineHref(d.engine.based_on)} className="mono">{d.engine.based_on}</Link> })}</span>
        ) : undefined} />
      {error && <Notice tone="error">{error}</Notice>}
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      {w && <NotPickedUpNotice w={w} />}
      {d?.pinned && d.gpu_choice && <GpuChoiceNotice machine={d.pinned.name ?? t("deployment.machineN", { id: d.pinned.id })} cards={d.gpu_choice} />}
      {d?.sleep?.asleep && (
        <Notice tone="info">
          {t("deployment.asleepNotice", { since: d.sleep.asleep_since ? t("deployment.since", { when: when(d.sleep.asleep_since) }) : "",
            minutes: d.sleep.idle_minutes, orWake: canManage ? t("deployment.orWakeNow") : "",
            last: d.last_start ? t("deployment.lastStartTook", { took: seconds(d.last_start.seconds) }) : t("deployment.period") })}
        </Notice>
      )}
      {d && sleepState(d) === "waking" && (
        <Notice tone="info">
          {t("deployment.wakingNotice", { by: d.sleep?.waking?.by ?? "", elapsed: elapsed(d.sleep?.waking?.since), about: seconds(wakeSeconds(d) ?? 30),
            wait: String(d.sleep?.wake_wait ?? 300), waiting: d.sleep?.waking?.waiting ? t("deployment.waitingNow", { count: d.sleep.waking.waiting }) : "" })}
        </Notice>
      )}
      {d && w && (
        <>
          <TabBar tabs={tabs} active={tab.active} onSelect={tab.select} label={t("common.detail.tabs")} idPrefix="dep" />
          <TabPanel tab="overview" active={tab.active} idPrefix="dep">
            <DeploymentOverview d={d} events={data?.events ?? []} hrefOf={tab.hrefOf} label={label} />
            {/* The advisor's findings about this deployment come after the summary, so the summary fits one screen. */}
            <AdvisorBanner pages={[`deployment:${id}`]} />
          </TabPanel>
          <TabPanel tab="replicas" active={tab.active} idPrefix="dep">
            <div className="wl-status">
              <ReadyCount d={d} />
              {d.rollout && <span className="chip chip-tone-wait" title={t("deployment.rolloutTitle")}>
                {t("deployment.rollout", { updated: d.rollout.updated, total: d.rollout.total })}</span>}
              <span className="small">{d.pinned ? t.rich("deployment.pinnedTo", { name: <span>{d.pinned.name ?? t("deployment.machineN", { id: d.pinned.id })}</span> })
                : <span className="muted">{t("deployment.machineAuto")}</span>}
                {d.pinned && d.gpu_choice && d.gpu_choice.length > 0 && <> · {t.rich("deployment.gpuChoice.cards", { cards: <span className="mono">{gpuChoiceText(d.gpu_choice)}</span> })}</>}</span>
              {d.estimate.device === "gpu" && <span className="small">{d.params.share === "vram" ? t("deployment.sharesVram") : <span className="muted">{t("deployment.exclusiveGpu")}</span>}</span>}
              {d.route && <span className="muted small mono">{API_LABEL[d.route.api] ?? d.route.api}</span>}
              {d.team && <Link to={`/teams/${d.team.name}`} className="chip chip-tone-run" title={t("teams.chipTitle", { name: d.team.title })}>{t("teams.chip", { name: d.team.title })}</Link>}
            </div>
            <section className="panel" id="replicas" aria-labelledby="replicas-title">
              <h2 id="replicas-title">{t("deployment.replicas")}</h2>
              <AutoscaleLine d={d} />
              <div className="table-wrap">
                <table className="table reps-table">
                  <thead><tr><th>#</th><th>{t("deployment.col.state")}</th><th>{t("deployment.col.machine")}</th><th>{t("deployment.col.device")}</th>
                    <th>{t("deployment.col.runs")}</th><th>{t("deployment.col.reserved")}</th><th>{t("deployment.col.since")}</th></tr></thead>
                  <tbody>
                    {w.replica_list.map((r) => {
                      const frac = downloadFraction(r);
                      return (
                        <tr key={r.ordinal}>
                          <td data-label={t("deployment.col.replica")} className="mono">#{r.ordinal}</td>
                          <td data-label={t("deployment.col.state")}>
                            <span className={`chip chip-tone-${STATE_TONE[r.state]}`}>{stateLabel(r)}</span>
                            {d.autoscale?.draining?.replica === r.ordinal && <span className="chip chip-tone-wait chip-draining" title={t("deployment.drainingTitle")}>{t("deployment.draining")}</span>}
                            {frac !== null ? (
                              <div className="dl" aria-label={t("deployment.downloadProgress")}>
                                <span className="bar bar-dl"><span style={{ width: `${Math.round(frac * 100)}%` }} /></span>
                                <span className="small">{downloadText(r)} ({Math.round(frac * 100)}%)</span>
                              </div>
                            ) : r.not_picked_up ? <div className="cell-stuck">{r.not_picked_up}</div> : r.reason && <div className="cell-reason">{r.reason}</div>}
                          </td>
                          <td data-label={t("deployment.col.machine")}><div>{r.machine ? <span>{r.machine.name}</span> : <span className="muted">{t("deployment.notPlaced")}</span>}
                            {r.placement_note && <div className="cell-note">{r.placement_note}</div>}</div></td>
                          <td data-label={t("deployment.col.device")} className="mono">{r.gpus.length ? `GPU ${gpuLabel(r)}` : r.machine ? "CPU" : "—"}</td>
                          <td data-label={t("deployment.col.runs")} className="mono small" title={r.runs?.image ?? undefined}>{r.runs ? (r.runs.image ? imageTag(r.runs.image) : (Array.isArray(r.runs.command) ? r.runs.command.join(" ") : r.runs.command)) : "—"}
                            {r.pid ? <div className="muted">pid {r.pid}</div> : r.container ? <div className="muted">{r.container}</div> : null}</td>
                          <td data-label={t("deployment.col.reserved")} className="small">{r.vram ? gib(r.vram) : "—"}</td>
                          <td data-label={t("deployment.col.since")} className="small" title={exact(r.started_at)}>{r.started_at ? when(r.started_at) : "—"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
            <TryIt d={d} />
          </TabPanel>
          <TabPanel tab="memory" active={tab.active} idPrefix="dep">
            <Memory d={d} />
          </TabPanel>
          <TabPanel tab="routing" active={tab.active} idPrefix="dep">
            <Gateway d={d} />
            {d.routing && (
              <Setting id="set-routing" title={t("cloud.route.fallback")} anchors={[FALLBACK_ANCHOR, OLD_FALLBACK_ANCHOR]} summary={routingSummary(t, d.routing)}>
                <Fallback key={d.routing.id} routing={d.routing} reload={reload} />
              </Setting>
            )}
          </TabPanel>
          {operator && (
            <TabPanel tab="output" active={tab.active} idPrefix="dep">
              <Output w={w} />
            </TabPanel>
          )}
          <TabPanel tab="events" active={tab.active} idPrefix="dep">
            <section className="panel" id="events" aria-labelledby="events-title">
              <div className="panel-head">
                <h2 id="events-title">{t("deployment.events")}</h2>
                {events.more && <ShowAllButton all={events.all} setAll={events.setAll} total={events.total} controls="events-list" />}
              </div>
              {/* 1.7.1 (#465): it runs on a machine this person does not see: its events are not shown. */}
              {data.events_hidden && <p className="muted small">{t("deployment.eventsHidden")}</p>}
              <ol className="events" id="events-list">
                {events.shown.map((e, i) => (
                  <li key={i} className={`event event-${e.kind}`}><time title={exact(e.at)}>{when(e.at)}</time>
                    {/* zh-TW: the kind in Chinese before the server's own words; English shows the server's message alone, as before. */}
                    <span>{t.lang !== "en" && <b className="event-kind">{eventKindLabel(e.kind, t.lang)}</b>}{e.message}</span></li>
                ))}
              </ol>
            </section>
          </TabPanel>
          {d.sleep && (
            <TabPanel tab="settings" active={tab.active} idPrefix="dep">
              <SettingsGroup>
                <Setting id="set-sleep" title={t("deployment.sleep.title")}
                  summary={d.sleep.on ? t("deployment.set.sleepOn", { minutes: d.sleep.idle_minutes }) : t("deployment.set.sleepOff")}>
                  <WhenNotInUse d={d} canManage={canManage} />
                </Setting>
              </SettingsGroup>
            </TabPanel>
          )}
        </>
      )}
    </>
  );
}

type T = ReturnType<typeof useT>;

// "0.4%": the share of requests that failed, to a tenth of a percent (a whole percent hides 1 in 250).
const errorShare = (t: T, x: number) => t.num(x, { style: "percent", maximumFractionDigits: 1 });

// The header card's big number: the replicas the gateway uses, of all.
function depBig(t: T, d: Deployment): Figure {
  const r = readinessOf(d);
  return { key: "ready", label: t("deployment.tile.ready"), value: t("deployment.tile.readyOf", { ready: r.ready, total: d.workload.replicas }),
    sub: r.unused.length ? t("deployment.tile.healthy", { count: r.healthy }) : undefined };
}

// The key figures a reader asks first: requests and errors, latency, GPU (or RAM) hours this month, the model name.
function depFigures(t: T, d: Deployment): Figure[] {
  const u = d.usage?.total;
  const g = d.usage?.gpu;
  const days = d.usage?.days ?? 7;
  const ramOnly = !!g && g.ram_mib_ms > 0 && !g.gpu_ms;
  const path = d.route ? (API_LABEL[d.route.api] ?? "/v1") : null;
  return [
    { key: "requests", label: t("deployment.gw.requestsDays", { days }), value: u ? num(u.requests) : "—" },
    { key: "errors", label: t("deployment.gw.errors"), value: u ? num(u.errors) : "—",
      sub: u && u.requests ? errorShare(t, u.errors / u.requests) : undefined },
    { key: "latency", label: "p50 / p95", value: u ? `${ms(u.latency_p50_ms)} / ${ms(u.latency_p95_ms)}` : "—" },
    ramOnly
      ? { key: "hours", label: t("deployment.gw.ramMonth", { month: g.month }), title: t("deployment.gw.gpuTitle"), value: t("usage.gpu.gibHours", { n: gibHours(g.ram_mib_ms) }) }
      : { key: "hours", label: g ? t("deployment.gw.gpuMonth", { month: g.month }) : t("deployment.tile.gpuHours"), title: t("deployment.gw.gpuTitle"),
        value: g ? gpuHours(g.gpu_ms) : "—", sub: g ? t("deployment.tile.busy", { share: percent(g.busy_share) }) : undefined },
    { key: "model", label: t("deployment.fig.endpoint"), value: <code className="gw-model">{d.served_name}</code>, title: d.served_name, sub: path ? <span className="mono">{path}</span> : undefined },
  ];
}

// The Overview tab: the verdict and four cards (traffic, latency, replicas, memory).
function DeploymentOverview({ d, events, hrefOf, label }: {
  d: Deployment; events: { at: string; kind: string; message: string }[]; hrefOf: (tab: string) => string; label: (tab: string) => string;
}) {
  const t = useT();
  const w = d.workload;
  const { ready, healthy } = readinessOf(d);
  const total = w.replicas;
  const v = deploymentVerdict(d, sleepState(d), ready, healthy);
  const u = d.usage?.total;
  const days = d.usage?.days ?? 7;
  const bad = w.replica_list.find((r) => r.state === "failed" || r.state === "unhealthy" || r.state === "backoff") ?? w.replica_list[0];
  const stop = v === "stopped" ? stoppedBy(events) : null;
  const text = v === "serving" ? (u && u.requests > 0 && u.latency_p95_ms !== null
    ? t("deployment.ov.v.serving", { ready, total, p95: ms(u.latency_p95_ms) }) : t("deployment.ov.v.servingIdle", { ready, total, days }))
    : v === "partly" ? t("deployment.ov.v.partly", { ready, total })
    : v === "unreachable" ? <ReadyCount d={d} plain />
    : v === "starting" ? t("deployment.ov.v.starting", { ready, total })
    : v === "failing" ? (bad?.reason ? t("deployment.ov.v.failingWhy", { n: bad.ordinal, state: stateLabel(bad), reason: bad.reason })
      : t("deployment.ov.v.failing", { n: bad?.ordinal ?? 0, state: bad ? stateLabel(bad) : statusLabel(w.status) }))
    : v === "stopped" ? (stop?.by ? t("deployment.ov.v.stoppedBy", { by: stop.by, ago: when(stop.at) }) : stop ? t("deployment.ov.v.stoppedAgo", { ago: when(stop.at) }) : t("deployment.ov.v.stopped"))
    : v === "asleep" ? t("deployment.ov.v.asleep", { when: when(d.sleep?.asleep_since ?? w.updated_at) })
    : t("deployment.ov.v.waking", { elapsed: elapsed(d.sleep?.waking?.since) });

  const trTone = trafficTone(u);
  const latTone = u && u.requests > 0 ? latencyTone(u.latency_p95_ms) : "neutral";
  const repTone = replicasTone(v);
  const mm = measuredMax(d);
  const memTone = memoryUseTone(mm);
  const cardTones: CardTone[] = [
    { key: "traffic", title: t("deployment.ov.traffic"), tone: trTone },
    { key: "latency", title: t("deployment.ov.latency"), tone: latTone },
    { key: "replicas", title: t("deployment.ov.replicas"), tone: repTone },
    { key: "memory", title: t("deployment.ov.memory"), tone: memTone },
  ];
  const series = [...(d.usage?.by_day ?? [])].sort((a, b) => a.id.localeCompare(b.id)).map((r) => r.requests);
  const machines = [...new Set(w.replica_list.filter((r) => r.state === "healthy" && r.machine).map((r) => r.machine!.name))];
  const est = d.estimate;
  const placed = w.replica_list.some((r) => r.machine) || (d.cards ?? []).length > 0;
  return (
    <>
      <Verdict tone={DEP_VERDICT_TONE[v]} label={t(`deployment.ov.label.${v}`)} text={text} cards={cardTones} />
      <div className="dp-ovgrid">
        <OverviewCard id="traffic" title={t("deployment.ov.traffic")} tone={trTone} tab="routing" tabLabel={label("routing")} href={hrefOf("routing")}
          visual={series.length > 1 ? <><Sparkline values={series} label={t("deployment.ov.traffic.spark", { days })} />
            <span className="dp-ovcaption">{t("deployment.ov.traffic.spark", { days })}</span></>
            : u ? <div className="dp-ovcount"><strong>{num(u.requests)}</strong></div> : undefined}>
          <p>{!u ? t("deployment.ov.traffic.noData") : u.requests === 0 ? t("deployment.ov.traffic.none", { days })
            : t("deployment.ov.traffic.line", { requests: num(u.requests), days, errors: num(u.errors), share: errorShare(t, u.errors / u.requests) })}</p>
          {trTone === "bad" && <p className="muted">{t("deployment.ov.traffic.bad")}</p>}
        </OverviewCard>

        <OverviewCard id="latency" title={t("deployment.ov.latency")} tone={latTone} tab="routing" tabLabel={label("routing")} href={hrefOf("routing")}
          visual={u && u.requests > 0 && u.latency_p95_ms !== null ? <LatencyScale p50={u.latency_p50_ms} p95={u.latency_p95_ms} /> : undefined}>
          {u && u.requests > 0 && u.latency_p95_ms !== null ? (
            <>
              <p>{t("deployment.ov.latency.line", { p50: ms(u.latency_p50_ms), p95: ms(u.latency_p95_ms) })}</p>
              {latTone !== "good" && <p className="muted">{latTone === "bad" ? t("deployment.ov.latency.slow", { limit: ms(LATENCY_SLOW_MS) })
                : t("deployment.ov.latency.fair", { limit: ms(LATENCY_GOOD_MS) })}</p>}
            </>
          ) : <p>{t("deployment.ov.latency.none")}</p>}
        </OverviewCard>

        <OverviewCard id="replicas" title={t("deployment.ov.replicas")} tone={repTone} tab="replicas" tabLabel={label("replicas")} href={hrefOf("replicas")}
          visual={w.replica_list.length > 0 ? (
            <div className="dp-dots" role="img" aria-label={t("deployment.ov.rep.dots")}>
              {w.replica_list.map((r) => <span key={r.ordinal} className={`dp-dot dp-dot-${STATE_TONE[r.state]}`} title={`#${r.ordinal} · ${stateLabel(r)}`} />)}
              <span className="dp-dots-n">{t("deployment.tile.readyOf", { ready, total })}</span>
            </div>
          ) : undefined}>
          <p>{v === "stopped" ? t("deployment.ov.rep.stopped") : v === "asleep" ? t("deployment.ov.rep.asleep")
            : machines.length ? t("deployment.ov.rep.ready", { ready, total, machines: machines.join(t("common.detail.listSep")) })
            : t("deployment.ov.rep.readyNowhere", { ready, total })}</p>
          {v === "failing" && <p className="muted">{text}</p>}
        </OverviewCard>

        <OverviewCard id="memory" title={t("deployment.ov.memory")} tone={memTone} tab="memory" tabLabel={label("memory")} href={hrefOf("memory")}
          visual={mm ? (
            <div className="dp-pair">
              <span className="dp-pair-k">{t("deployment.ov.mem.estimate")}</span>
              <Meter label={`${t("deployment.ov.mem.estimate")} ${gib(mm.estimate)}`} parts={[{ share: mm.estimate / Math.max(mm.estimate, mm.used), kind: "other" }]} />
              <span className="dp-pair-v">{gib(mm.estimate)}</span>
              <span className="dp-pair-k">{t("deployment.ov.mem.measured")}</span>
              <Meter label={`${t("deployment.ov.mem.measured")} ${gib(mm.used)}`} parts={[{ share: mm.used / Math.max(mm.estimate, mm.used), kind: memTone === "bad" ? "warn" : "fy" }]} />
              <span className="dp-pair-v">{gib(mm.used)}</span>
            </div>
          ) : undefined}>
          <p>{mm ? t("deployment.ov.mem.used", { used: gib(mm.used), estimate: gib(mm.estimate) })
            : est.device === "gpu" ? t("deployment.ov.mem.estGpu", { amount: gib(est.amount) }) : t("deployment.ov.mem.estRam", { amount: gib(est.amount) })}</p>
          <p className="muted">{memTone === "bad" ? t("deployment.ov.mem.over") : mm ? "" : placed ? t("deployment.ov.mem.not") : t("deployment.ov.mem.notPlaced")}</p>
        </OverviewCard>
      </div>
    </>
  );
}

// p50 and p95 on a log scale from 10 ms to 100 s, with marks at 100 ms, 1 s and 10 s.
function LatencyScale({ p50, p95 }: { p50: number | null; p95: number | null }) {
  const t = useT();
  const at = (v: number) => `${Math.max(0, Math.min(100, ((Math.log10(Math.max(v, 10)) - 1) / 4) * 100)).toFixed(1)}%`;
  return (
    <div className="dp-lat" role="img" aria-label={t("deployment.ov.latency.scale")}>
      <span className="dp-lat-track">
        {p50 !== null && p95 !== null && <span className="dp-lat-range" style={{ left: at(p50), width: `calc(${at(p95)} - ${at(p50)})` }} />}
        {p50 !== null && <span className="dp-lat-mark dp-lat-p50" style={{ left: at(p50) }}><span>p50</span></span>}
        {p95 !== null && <span className="dp-lat-mark dp-lat-p95" style={{ left: at(p95) }}><span>p95</span></span>}
      </span>
      <span className="dp-lat-ticks" aria-hidden="true">
        {[100, 1000, 10000].map((x) => <span key={x} style={{ left: at(x) }}>{ms(x)}</span>)}
      </span>
    </div>
  );
}

// "local, 1 tier" / "local only, 2 tiers": the routing setting's folded line.
function routingSummary(t: T, r: RouteInfo): string {
  const n = tiers(r).length;
  return t("deployment.set.routing", { kind: r.local_only ? t("cloud.route.localOnlyChip") : ROUTE_KIND_LABEL[r.kind], tiers: t.plural("deployment.set.tiers", Math.max(1, n)) });
}

// 1.5.0 (#37): sleep when idle, where it stands, and the start a wake waits for.
function WhenNotInUse({ d, canManage }: { d: Deployment; canManage: boolean }) {
  const t = useT();
  const s = d.sleep;
  if (!s) return null;
  const state = sleepState(d);
  return (
    <section className="panel sleep-panel" aria-labelledby="sleep-title">
      <div className="panel-head">
        <h2 id="sleep-title"><IconMoon size={16} aria-hidden="true" /> {t("deployment.sleep.title")}</h2>
        {canManage && <Link to={`/serving/${d.id}/edit`} className="small">{t("deployment.change")}</Link>}
      </div>
      <dl className="facts">
        <dt>{t("deployment.sleep.label")}</dt>
        <dd>{s.on ? t("deployment.sleep.on", { minutes: s.idle_minutes, wait: String(s.wake_wait ?? 300) })
          : <span className="muted">{t("deployment.sleep.off")}</span>}</dd>
        <dt>{t("deployment.sleep.now")}</dt>
        <dd>{state === "asleep" ? t.rich("deployment.sleep.asleep", { since: s.asleep_since
            ? t.rich("deployment.since", { when: <span title={exact(s.asleep_since)}>{when(s.asleep_since)}</span> }) : "" })
          : state === "waking" ? t("deployment.sleep.waking", { elapsed: elapsed(s.waking?.since), by: s.waking?.by ?? "" })
            : d.workload.desired_state !== "running" ? <span className="muted">{t("deployment.sleep.stopped")}</span>
              : s.on && s.held_by ? t("deployment.sleep.heldBy", { reason: s.held_by })
                : s.on && s.sleeps_at ? t.rich("deployment.sleep.sleepsAt", { when: <span title={exact(s.sleeps_at)}>{when(s.sleeps_at)}</span> })
                  : t("deployment.sleep.awake")}</dd>
        <dt>{t("deployment.sleep.lastRequest")}</dt>
        <dd>{s.last_request_at ? <span title={exact(s.last_request_at)}>{when(s.last_request_at)}</span>
          : <span className="muted">{t("deployment.sleep.noRequest")}</span>}</dd>
        <dt>{t("deployment.sleep.lastStart")}</dt>
        <dd>{d.last_start ? <>{seconds(d.last_start.seconds)} <span className="muted small">{t("deployment.sleep.lastStartAt", { when: when(d.last_start.at) })}</span></>
          : <span className="muted">{t("deployment.sleep.notMeasured")}</span>}</dd>
        {(s.on || (s.wakes ?? 0) > 0) && <><dt>{t("deployment.sleep.woken")}</dt><dd>{s.wakes ?? 0}</dd></>}
      </dl>
    </section>
  );
}

function Gateway({ d }: { d: Deployment }) {
  const t = useT();
  const base = `${window.location.origin}/v1`;
  const path = d.route ? (API_LABEL[d.route.api] ?? "/v1").replace(/^\/v1/, "") : "";
  const u = d.usage?.total;
  const g = d.usage?.gpu;
  return (
    <section className="panel gw-panel" id="gateway" aria-labelledby="gw-title">
      <h2 id="gw-title">{t("deployment.gw.title")}</h2>
      <dl className="facts">
        <dt>{t("deployment.gw.modelName")}</dt><dd><code className="gw-model">{d.served_name}</code></dd>
        <dt>{t("deployment.gw.endpoint")}</dt><dd className="mono small">{base}{path}</dd>
        {d.routing && (
          <>
            <dt>{t("deployment.gw.fallback")}</dt>
            <dd>
              {tiers(d.routing).length > 1 ? (
                <span className="small">{tiers(d.routing).slice(1).map((tier, i) => (
                  <span key={i}>{i === 0 ? t("deployment.gw.then") : t("deployment.gw.thenNext")}<span className="mono">{tier.map(targetName).join(" + ")}</span></span>
                ))}</span>
              ) : <span className="muted small">{t("deployment.gw.none")}</span>}{" "}
              <a className="small" href={`#${FALLBACK_ANCHOR}`}>{tiers(d.routing).length > 1 ? t("deployment.change") : t("deployment.gw.addOne")}</a>
            </dd>
          </>
        )}
        {/* 1.7.2 (#471): its LoRA adapters, each a model name of its own on the same replicas. */}
        {d.adapters && d.adapters.length > 0 && (
          <>
            <dt>{t("deployment.gw.adapters")}</dt>
            <dd><ul className="gw-adapters">{d.adapters.map((a) => (
              <li key={a.served_name}><code className="gw-model">{a.served_name}</code>{" "}
                <span className="muted small">{t("deployment.gw.adapterOf", { name: a.model.name, rank: String(a.rank ?? "?") })}</span></li>
            ))}</ul></dd>
          </>
        )}
        {d.also_in && d.also_in.length > 0 && (
          <>
            <dt>{t("deployment.gw.alsoAs")}</dt>
            <dd><AlsoIn names={d.also_in} /></dd>
          </>
        )}
      </dl>
      <p className="muted small gw-how">
        {t.rich("deployment.gw.how", { key: (text) => <Link to="/keys">{text}</Link>, play: (text) => <Link to="/playground">{text}</Link>,
          baseUrl: <code>base_url</code>, base: <code>{base}</code> })}
      </p>
      {/* The requests, latency and GPU hours are the page's summary tiles; the rest of the usage stays here. */}
      {u && (
        <dl className="fleet gw-usage" aria-label={t("deployment.gw.lastDays", { days: d.usage?.days ?? 7 })}>
          <div><dt>{t("deployment.gw.errors")}</dt><dd>{num(u.errors)}</dd></div>
          <div><dt>{t("deployment.gw.tokens")}</dt><dd>{num(u.tokens)}</dd></div>
          {g && !(g.ram_mib_ms > 0 && !g.gpu_ms) && <div><dt>{t("deployment.gw.busy")}</dt><dd>{percent(g.busy_share)}</dd></div>}
        </dl>
      )}
      {d.endpoints.length > 0 && (
        <>
          <h3 className="sub">{t("deployment.gw.behind")}</h3>
          <ul className="gw-replicas">
            {d.endpoints.map((e) => (
              <li key={e.replica}>
                <span className={`chip chip-tone-${e.ready ? "ok" : "wait"}`}>{e.ready ? t("deployment.gw.ready") : statusLabel(e.state)}</span>
                {e.unreachable && (
                  <span className="chip chip-tone-bad" title={t("deployment.gw.unreachableTitle", { error: e.unreachable.error, since: exact(e.unreachable.since) })}>
                    {t("deployment.gw.unreachable")}</span>
                )}
                <span className="small"><span className="mono">#{e.replica}</span>{e.machine ? t("deployment.gw.on", { machine: e.machine }) : ""}</span>
                <span className="small">{t("deployment.gw.served", { count: num(e.served ?? 0) })}{e.in_flight ? t("deployment.gw.inFlight", { count: e.in_flight }) : ""}</span>
                <span className={`chip ${e.protected ? "chip-tone-ok" : "chip-tone-wait"}`} title={e.guarded
                  ? t("deployment.gw.guardedTitle") : e.protected ? t("deployment.gw.protectedTitle") : t("deployment.gw.openTitle")}>
                  {e.guarded ? t("deployment.gw.guarded") : e.protected ? t("deployment.gw.protected") : t("deployment.gw.open")}</span>
                {e.tunnel
                  ? <span className="muted small gw-addr" title={t("deployment.gw.tunnelTitle")}>{t("deployment.gw.tunnel")}</span>
                  : <span className="muted small mono gw-addr">{e.url}</span>}
              </li>
            ))}
          </ul>
          <p className="muted small">{t("deployment.gw.note")}</p>
        </>
      )}
    </section>
  );
}

// The deployment's own route, as its routing and fallback (1.4, #81: it was on the Serving tab of Models). Admins
// change it here; everyone else sees it.
function Fallback({ routing, reload }: { routing: RouteInfo; reload: () => void }) {
  const { user } = useAuth();
  const admin = user?.role === "admin";
  const opts = useApi<RouteOptions>(admin ? "/route-options" : null);
  const { hash } = useLocation();
  // A link to #routing (the Deployments list's mark, the advisor; #cloud-fallback before 1.5.4) opens the
  // page at it, once the section is there.
  const scrolled = useRef(false);
  useEffect(() => {
    if ((hash !== `#${FALLBACK_ANCHOR}` && hash !== `#${OLD_FALLBACK_ANCHOR}`) || scrolled.current) return;
    scrolled.current = true;
    document.getElementById(FALLBACK_ANCHOR)?.scrollIntoView?.({ block: "start" });
  }, [hash]);
  return <RoutingEditor r={routing} admin={admin} opts={admin ? opts.data : null} reload={reload} embedded />;
}

// Other names an admin made that this deployment answers under: links to them where they live.
function AlsoIn({ names }: { names: string[] }) {
  const { data } = useApi<RoutesResponse>("/routes");
  return (
    <span className="also-in">
      {names.map((n) => {
        const r = data?.routes.find((x) => x.served_name === n);
        return r ? <Link key={n} className="mono small" to={routeHome(r)}>{n}</Link> : <code key={n}>{n}</code>;
      })}
    </span>
  );
}

function Memory({ d }: { d: Deployment }) {
  const t = useT();
  const cards = d.cards ?? [];
  const e = d.estimate;
  return (
    <section className="panel" id="memory" aria-labelledby="mem-title">
      <h2 id="mem-title">{t("deployment.mem.title")}</h2>
      <p className="small">{t.rich("deployment.mem.estimated", { amount: <strong>{gib(e.amount)}</strong>,
        per: e.device === "gpu" ? t("deployment.mem.perGpu") : t("deployment.mem.ofRam"), method: e.method })}</p>
      <ul className="parts">
        {e.parts.map((p, i) => <li key={p.label}><span className={`swatch seg-${i}`} aria-hidden="true" /><span>{p.label}</span><span className="mono small">{gib(p.bytes)}</span></li>)}
      </ul>
      <h3 className="sub">{t("deployment.mem.now")}</h3>
      {cards.length === 0 ? <p className="muted small">{t("deployment.mem.notPlaced")}</p> : (
        <ul className="live-cards">
          {cards.map((c: LiveCard) => {
            const used = c.total && c.free !== null ? c.total - c.free : null;
            return (
              <li key={`${c.replica}-${c.key}`}>
                <span className="small">{c.machine} <span className="mono">{c.index === null ? "RAM" : `GPU #${c.index}`}</span></span>
                <span className="bar"><span style={{ width: `${used && c.total ? Math.round((used / c.total) * 100) : 0}%` }} /></span>
                <span className="small">{t("deployment.mem.card", { used: bytes(used), total: bytes(c.total), free: bytes(c.free), reserved: gib(c.reserved) })}</span>
                <span className="muted small">{t("deployment.mem.reported", { when: when(c.updated_at) })}</span>
              </li>
            );
          })}
        </ul>
      )}
      <Measured d={d} />
    </section>
  );
}

// 1.7.2 (#283): what each replica's own processes hold on its GPUs (the agent reads it per process), against the
// estimate. Never the card's used memory instead, and never 0: what cannot be measured says why.
const NOT_MEASURED = {
  not_reported: "deployment.mem.not.not_reported", no_reading: "deployment.mem.not.no_reading",
  not_nvidia: "deployment.mem.not.not_nvidia", nvml: "deployment.mem.not.nvml",
  pid_namespace: "deployment.mem.not.pid_namespace", pids: "deployment.mem.not.pids",
  nvidia_smi: "deployment.mem.not.nvidia_smi",
  no_process_memory: "deployment.mem.not.no_process_memory", not_found: "deployment.mem.not.not_found",
} as const;
const WITH_DETAIL = new Set(["nvml", "pids", "nvidia_smi"]);

function Measured({ d }: { d: Deployment }) {
  const t = useT();
  const rows = d.workload.replica_list.filter((r) => r.gpu_memory);
  if (rows.length === 0) return null;
  return (
    <>
      <h3 className="sub">{t("deployment.mem.measuredTitle")}</h3>
      <ul className="live-cards" data-testid="replica-gpu-memory">
        {rows.map((r) => {
          const m = r.gpu_memory!;
          const estimate = (r.vram ?? d.estimate.amount) * Math.max(1, r.gpus.length);
          if (!m.measured) {
            const key = NOT_MEASURED[m.code as keyof typeof NOT_MEASURED] as (typeof NOT_MEASURED)[keyof typeof NOT_MEASURED] | undefined;
            const known = key !== undefined;
            const why = key ? t(key) : (m.reason ?? m.code);
            return (
              <li key={r.ordinal}>
                <span className="small"><span className="mono">#{r.ordinal}</span>{" "}
                  {t("deployment.mem.notMeasured", { why: known && WITH_DETAIL.has(m.code) && m.reason ? `${why}: ${m.reason}` : why })}</span>
              </li>
            );
          }
          return (
            <li key={r.ordinal}>
              <span className="small"><span className="mono">#{r.ordinal}</span>{" "}
                {m.peak !== null
                  ? t("deployment.mem.measured", { used: gib(m.used), peak: gib(m.peak), estimate: gib(estimate) })
                  : t("deployment.mem.measuredNoPeak", { used: gib(m.used), estimate: gib(estimate) })}</span>
              {m.gpus.length > 1 && <span className="mono small">{m.gpus.map((g) => `GPU #${g.index ?? "?"} ${gib(g.used)}`).join(" · ")}</span>}
              <span className="muted small">{t("deployment.mem.measuredAt", { when: when(m.at) })}</span>
            </li>
          );
        })}
      </ul>
    </>
  );
}

// 1.7.0 (#442): the header's count: ready = what the gateway uses (as routing and Try it count); a healthy replica it
// does not use says why.
function ReadyCount({ d, plain = false }: { d: Deployment; plain?: boolean }) {
  const t = useT();
  const r = readinessOf(d);
  const total = d.workload.replicas;
  return <span data-testid={plain ? undefined : "dep-ready"}>{r.unused.length
    ? t.rich("deployment.readyUnused", { healthy: r.healthy, total, ready: r.ready, why: <UnusedWhy reason={r.unused[0].reason} /> })
    : t("deployment.ready", { ready: r.ready, total })}</span>;
}

// 1.7.0 (#442): why the gateway does not use a replica healthy on its machine (the header and Try it say the same).
function UnusedWhy({ reason }: { reason: UnusedReason }) {
  const t = useT();
  const link = (text: string) => <Link to="/start#setup-health">{text}</Link>;
  return reason === "address_refused" ? t.rich("deployment.unused.address_refused", { link })
    : reason === "unreachable" ? t.rich("deployment.unused.unreachable", { link })
    : <>{t("deployment.unused.no_address")}</>;
}

function TryIt({ d }: { d: Deployment }) {
  const t = useT();
  const [input, setInput] = useState("");
  const [labels, setLabels] = useState("");
  const [out, setOut] = useState<TryResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const ready = readinessOf(d).ready > 0;
  const unused = readinessOf(d).unused[0];
  const api_ = d.route?.api;
  // 1.5.4: a zero-shot text classifier is told the labels; an embedding model that takes images gets the test image.
  const zeroShot = api_ === "classify" && !!d.model.classify?.zero_shot;
  const embedsImages = api_ === "openai-embeddings" && !!d.model.embed?.modalities.includes("image");
  const imageOnly = embedsImages && !d.model.embed?.modalities.includes("text");
  const go = async () => {
    setBusy(true); setError(null); setOut(null);
    const body: { input?: string; labels?: string[] } = input.trim() ? { input: input.trim() } : {};
    const named = labels.split(",").map((l) => l.trim()).filter(Boolean);
    if (zeroShot && named.length) body.labels = named;
    try {
      setOut(await api<TryResponse>(`/deployments/${d.id}/try`, { method: "POST", body }));
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const placeholder = api_ === "openai-chat" ? t("deployment.try.phChat") : api_ === "openai-embeddings"
    ? t("deployment.try.phEmbed") : api_ === "rerank" ? t("deployment.try.phRerank")
    : api_ === "classify" ? t("deployment.try.phClassify") : "";
  return (
    <section className="panel" id="try" aria-labelledby="try-title">
      <h2 id="try-title">{t("deployment.try.title")}</h2>
      <p className="muted small">{t("deployment.try.lead", { what: api_ === "openai-audio" ? t("deployment.try.audio")
        : api_ === "openai-speech" ? t("deployment.try.speech")
        : api_ === "openai-images" ? t("deployment.try.images")
        : api_ === "openai-videos" ? t("deployment.try.videos")
        : api_?.startsWith("vision-") ? t("deployment.try.vision", { box: api_ === "vision-segment" ? t("deployment.try.visionBox") : "" })
        : imageOnly ? t("deployment.try.embedImage") : embedsImages ? t("deployment.try.embedBoth")
        : zeroShot ? t("deployment.try.zeroShot") : "" })}</p>
      {api_ !== "openai-audio" && api_ !== "openai-videos" && !api_?.startsWith("vision-") && !imageOnly && (
        <div className="field"><label htmlFor="try-input">{api_ === "rerank" ? t("deployment.try.query") : t("deployment.try.input")}</label>
          <input id="try-input" value={input} onChange={(e) => setInput(e.target.value)} placeholder={placeholder} maxLength={500} /></div>
      )}
      {zeroShot && (
        <div className="field"><label htmlFor="try-labels">{t("deployment.try.labels")}</label>
          <input id="try-labels" value={labels} onChange={(e) => setLabels(e.target.value)} placeholder={t("deployment.try.phLabels")} maxLength={500} /></div>
      )}
      <div className="row-gap" style={{ marginTop: 10 }}>
        <button type="button" className="btn" disabled={!ready || busy} onClick={() => void go()}><IconSend size={15} aria-hidden="true" /> {busy ? t("deployment.try.waiting") : t("deployment.try.send")}</button>
        {!ready && <span className="muted small" data-testid="try-not-ready">{unused
          ? t.rich("deployment.try.notUsed", { why: <UnusedWhy reason={unused.reason} /> }) : t("deployment.try.notReady")}</span>}
      </div>
      {error && <div style={{ marginTop: 12 }}><Notice tone="error">{error}</Notice></div>}
      {out && (
        <div className="try-out">
          <p className="small muted">{t("deployment.try.took", { status: out.ok ? "200" : String(out.status), ms: String(out.ms) })} · <span className="mono">{out.endpoint}</span></p>
          <pre className="logs try-answer" aria-label={t("deployment.try.answer")}>{out.summary}</pre>
        </div>
      )}
    </section>
  );
}
