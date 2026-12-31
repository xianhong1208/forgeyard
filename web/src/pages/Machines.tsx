import { IconPlus } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";

import { BehindChip } from "../components/AgentUpdate";
import { AdvisorBanner } from "../components/Advisor";
import { AddMachineDrawer } from "../components/AddMachineDrawer";
import { HelpLink, HelpLinks } from "../components/HelpLink";
import { HolderChips, KindMark, MemLegend, StatusDot, usePlacement } from "../components/Fleet";
import { CopyBox, Notice, PageHeader } from "../components/ui";
import { t as tNow } from "../i18n/core";
import { useT } from "../i18n/react";
import { api, errorText } from "../lib/api";
import { exact } from "../lib/format";
import {
  MACHINE_KIND, MACHINE_KIND_ORDER, byKind, machineCount, cardLine, cardMemory, cards, machineKind, machineMemory, memoryLabel, memoryRows,
  share, uniqueHolders, type Placement,
} from "../lib/fleet";
import { ageSeconds, ago, bytes } from "../lib/machines";
import type { JoinToken, Machine, MachinesResponse, TlsInfo } from "../lib/types";
import { useApi } from "../lib/useApi";
import { AsleepHereLine } from "../components/Sleep";
import { ExampleEmpty } from "../components/ExampleEmpty";

// Machines change state on their own (heartbeats, a dropped network): poll so the page follows.
export const POLL_MS = 5000;

export function MachinesPage() {
  const t = useT();
  const { data, error: loadError, reload } = useApi<MachinesResponse>("/machines");
  const canManage = data?.can_manage ?? false;
  // For admins: the one-time command for agents that joined before the server used HTTPS.
  const { data: tlsInfo } = useApi<TlsInfo>("/tls");
  const [tokens, setTokens] = useState<JoinToken[]>([]);
  const reloadTokens = useCallback(() => {
    if (!canManage) return;
    api<{ tokens: JoinToken[] }>("/machines/join-tokens").then(
      (r) => setTokens(r.tokens),
      () => undefined, // the list of unused tokens is a convenience; the page works without it
    );
  }, [canManage]);
  const [adding, setAdding] = useState(false);
  // #685: Add a machine is a step-by-step drawer.
  const [drawerToken, setDrawerToken] = useState<string | null>(null);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);

  useEffect(() => {
    reloadTokens();
    const id = window.setInterval(() => {
      if (document.visibilityState === "hidden") return;
      reload();
      reloadTokens();
    }, POLL_MS);
    return () => window.clearInterval(id);
  }, [reload, reloadTokens]);

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setMessage(null);
    try {
      await fn();
      setMessage({ tone: "ok", text: ok });
      reload();
      reloadTokens();
    } catch (e) {
      setMessage({ tone: "error", text: errorText(e) });
    }
  };

  const closeAdd = useCallback(() => {
    setAdding(false);
    setDrawerToken(null);
  }, []);

  const machines = data?.machines ?? null;
  const p = usePlacement(POLL_MS);
  const waiting = canManage ? tokens.filter((t) => t.id !== drawerToken) : [];

  return (
    <>
      <PageHeader
        index={t("machines.index")}
        title={t("machines.title")}
        lead={t("machines.lead")}
        actions={
          canManage && (
            <button type="button" className="btn btn-primary" onClick={() => (adding ? closeAdd() : setAdding(true))} aria-expanded={adding}>
              <IconPlus size={16} aria-hidden="true" /> {t("machines.add")}
            </button>
          )
        }
      />
      <AdvisorBanner pages={["machines"]} />
      <HelpLinks>
        <HelpLink page="quick-start" anchor="3-add-a-machine">{t("machines.help.add")}</HelpLink>
        <HelpLink page="how-to" anchor="restrict-gpus-on-a-shared-machine">{t("machines.help.restrict")}</HelpLink>
        <HelpLink page="troubleshooting" anchor="an-agent-shows-offline">{t("machines.help.offline")}</HelpLink>
      </HelpLinks>
      {loadError && <Notice tone="error">{loadError}</Notice>}
      {message && <Notice tone={message.tone}>{message.text}</Notice>}

      {adding && (
        <AddMachineDrawer tls={tlsInfo} machines={machines} onClose={closeAdd} onIssued={setDrawerToken} />
      )}

      {canManage && waiting.length > 0 && (
        <div className="tokens-line small">
          {t.plural("machines.unused", waiting.length)}
          {waiting.map((tok) => (
            <span key={tok.id} className="token-chip">
              {t("machines.tokenExpires", { time: t.time(tok.expires_at) })}
              <button type="button" className="btn btn-quiet btn-small"
                onClick={() => void run(() => api(`/machines/join-tokens/${tok.id}`, { method: "DELETE" }), t("machines.tokenCancelled"))}>
                {t("common.cancel")}
              </button>
            </span>
          ))}
        </div>
      )}

      {canManage && tlsInfo?.admin?.trust_command && (machines ?? []).some((m) => m.status === "offline") && (
        <details className="trust-upgrade trust-offline">
          <summary className="small">{t("machines.offlineSinceHttps")}</summary>
          <p className="small">{t.rich("machines.offlineSinceHttpsDetail", { http: <code>http://</code> })}</p>
          <CopyBox value={tlsInfo.admin.trust_command} label={t("machines.trustCommand")} />
        </details>
      )}

      {machines && machines.length === 0 && <EmptyMachines canManage={canManage} adding={adding} onAdd={() => setAdding(true)} />}
      {machines && machines.length > 0 && data && (
        <>
          <KindSummary machines={machines} />
          <div className="tiles">
            {byKind(machines).map((m) => <Tile key={m.id} m={m} serverTime={data.server_time} p={p} />)}
          </div>
          <p className="small muted tiles-legend"><MemLegend /> · {t("machines.legend")}</p>
        </>
      )}
    </>
  );
}

function EmptyMachines({ canManage, adding, onAdd }: { canManage: boolean; adding: boolean; onAdd: () => void }) {
  const t = useT();
  return (
    <ExampleEmpty title={t("machines.empty.title")}
      body={canManage ? t("machines.example.bodyAdmin") : t("machines.example.bodyUser")}
      rows={[
        { name: "gpu-01", detail: t("machines.example.gpu"), status: t("machines.example.online") },
        { name: "cpu-box", detail: t("machines.example.cpu"), status: t("machines.example.online") },
      ]}
      action={canManage && !adding
        ? <button type="button" className="btn btn-primary" onClick={onAdd}><IconPlus size={16} aria-hidden="true" /> {t("machines.add")}</button>
        : undefined} />
  );
}


// How many machines of each kind, above the tiles.
function KindSummary({ machines }: { machines: Machine[] }) {
  const t = useT();
  const offline = machines.filter((m) => m.status === "offline").length;
  const revoked = machines.filter((m) => m.status === "revoked").length;
  const kinds = machines.map(machineKind);
  return (
    <ul className="kind-summary" aria-label={t("machines.kinds")}>
      {MACHINE_KIND_ORDER.map((k) => {
        const n = kinds.filter((x) => x === k).length;
        return n ? <li key={k}><KindMark kind={k} size={26} /> <span><strong>{t.num(n)}</strong> {machineCount(k, n, kinds)}</span></li> : null;
      })}
      {offline > 0 && <li className="kind-summary-off"><StatusDot status="offline" /> <span><strong>{t.num(offline)}</strong> {t("machines.offlineCount")}</span></li>}
      {revoked > 0 && <li className="kind-summary-off"><StatusDot status="revoked" /> <span><strong>{t.num(revoked)}</strong> {t("machines.revokedCount")}</span></li>}
    </ul>
  );
}

// One machine: its kind, its cards as slots filled from the bottom, free memory and what runs there.
function Tile({ m, serverTime, p }: { m: Machine; serverTime: string; p: Placement & { loaded: boolean } }) {
  const t = useT();
  const kind = machineKind(m);
  const here = p.onMachine(m.id);
  const rows = memoryRows(m);
  const mem = machineMemory(m, p);
  const gpuCount = cards(m).length;
  return (
    <article className={`tile tile-${m.status}`} aria-label={t("machines.tile", { name: m.name })}>
      <div className="tile-head">
        <KindMark kind={kind} size={44} />
        <div className="tile-name">
          <h2><StatusDot status={m.status} /><Link to={`/machines/${m.id}`} className="tile-link">{m.name}</Link>
            {m.status !== "online" && <span className={`chip chip-machine-${m.status}`}>{t.maybe(`fleet.machineStatus.${m.status}`, m.status)}</span>}</h2>
          <span title={`${MACHINE_KIND[kind].label} · ${cardLine(m)}`}>{MACHINE_KIND[kind].label} · {cardLine(m)}</span>
        </div>
      </div>
      {rows.length > 0 && (
        <div className="slots" role="list" aria-label={t("machines.memoryPerCard")}>
          {rows.map((a) => {
            const c = cardMemory(a, p.onRow(m.id, a));
            const label = a.vendor === "cpu" ? t("machines.ram") : `#${a.index}`;
            return (
              <span key={a.key} role="listitem" className={`cslot${a.vendor === "cpu" && gpuCount ? " cslot-ram" : ""}${a.vendor !== "cpu" && a.allowed === false ? " cslot-off" : ""}`}
                title={t(a.vendor === "cpu" && gpuCount ? "machines.slotTitleRam" : "machines.slotTitle", { label, free: bytes(c.free), total: bytes(c.total) })}>
                <span className="slot-col" role="img" aria-label={t("machines.slotLabel", { label, memory: memoryLabel(c) })}>
                  <span className="s-fy" style={{ height: share(c.forgeyard, c.total) }} />
                  <span className="s-other" style={{ height: share(c.other, c.total) }} />
                </span>
                <span className="slot-n">{label}</span>
              </span>
            );
          })}
        </div>
      )}
      <div className="tile-mem">
        <span>{t.rich(kind === "cpu" ? "machines.freeRam" : kind === "amd-apu" ? "machines.freeShared" : "machines.free",
          { free: bytes(mem.free), total: bytes(mem.total), strong: (text) => <strong>{text}</strong> })}</span>
        {p.loaded && <span>{t("machines.running", { count: uniqueHolders(here).length })}</span>}
      </div>
      {p.loaded && <HolderChips list={here} max={5} />}
      {p.loaded && <AsleepHereLine list={p.asleep(m.id)} compact />}
      <div className="tile-foot">
        <span title={exact(m.last_heartbeat_at)}>{heartbeatText(m, serverTime)}</span>
        {m.agent_behind ? <BehindChip m={m} /> : m.agent_version && <span>{t("machines.agent", { version: m.agent_version })}</span>}
      </div>
    </article>
  );
}

export function heartbeatText(m: Machine, serverTime: string): string {
  if (m.status === "revoked") return tNow("machines.revokedAgo", { ago: ago(ageSeconds(serverTime, m.revoked_at)) });
  const age = ago(ageSeconds(serverTime, m.last_heartbeat_at));
  return m.status === "offline" ? tNow("machines.offlineAgo", { ago: age }) : tNow("machines.heartbeatAgo", { ago: age });
}
