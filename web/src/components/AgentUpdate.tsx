// 1.4.2 (#121, #122): "Update the agent" on a machine's page, and the hint on its tile. Admins get the complete
// command for that machine (GET /api/machines/{id}/agent-update), built from how its agent said it runs; everyone
// sees whether it is behind the server.
import { IconArrowUpCircle, IconLockOpen, IconShieldX } from "@tabler/icons-react";
import { useEffect, useRef } from "react";
import { Link, useLocation } from "react-router";

import { behindDetail, behindText, methodLine } from "../lib/agentUpdate";
import { onWsl } from "../lib/dockerAgent";
import { tlsChip } from "../lib/replicaTls";
import type { AgentUpdate, Machine, UpdateStep } from "../lib/types";
import { tMaybe } from "../i18n/core";
import { useT } from "../i18n/react";
import { useApi } from "../lib/useApi";
import { HelpLink } from "./HelpLink";
import { CopyBlock, Notice } from "./ui";

// The tile's and the page's hint: a link to the machine's update command.
export function BehindChip({ m }: { m: Machine }) {
  const t = useT();
  const text = behindText(m);
  if (!text) return null;
  return (
    <Link to={`/machines/${m.id}#update`} className="chip chip-update" title={t("fleet.behind.title")}>
      <IconArrowUpCircle size={13} aria-hidden="true" /> {text}
    </Link>
  );
}

// 1.4.5 (#163): on the machine's facts line, how the gateway reaches its replicas when that needs attention: an agent
// too old for TLS (a link to its update command) or a TLS agent without a valid certificate.
export function TlsChip({ m }: { m: Machine }) {
  const t = useT();
  const c = tlsChip(m);
  if (!c) return null;
  if (c.update) {
    return (
      <Link to={`/machines/${m.id}#update`} className="chip chip-update chip-plain" title={t("machine.tls.chipPlainTitle")}>
        <IconLockOpen size={13} aria-hidden="true" /> {c.text}
      </Link>
    );
  }
  return (
    <span className="chip chip-tone-bad chip-tls" title={t("machine.tls.chipBadTitle")}>
      <IconShieldX size={13} aria-hidden="true" /> {c.text}
    </span>
  );
}

// 1.6.9 (#417): a text of the update command in the reader's language, by its code; the server's English without one
// (an older server, or a code this console does not know).
function coded(code: string | null | undefined, sent: string, params?: Record<string, string>): string {
  return code ? tMaybe(`machine.update.code.${code}`, sent, params) : sent;
}

function Steps({ steps }: { steps: UpdateStep[] }) {
  const t = useT();
  return (
    <ol className="update-steps">
      {steps.map((s, i) => (
        <li key={i}>
          <p className="update-step-title">{coded(s.code, s.title, s.params)}</p>
          <CopyBlock value={s.command} label={t("machine.update.commandLabel", { title: coded(s.code, s.title, s.params) })} />
        </li>
      ))}
    </ol>
  );
}

export function AgentUpdateSection({ m, canManage }: { m: Machine; canManage: boolean }) {
  const t = useT();
  const path = canManage && m.status !== "revoked" ? `/machines/${m.id}/agent-update` : null;
  const { data, error, reload } = useApi<AgentUpdate>(path);
  const location = useLocation();
  const ref = useRef<HTMLElement>(null);
  // A new agent version (it was just updated) or a new connection changes the command: ask again.
  const seen = useRef(`${m.agent_version}|${m.connected_at}`);
  useEffect(() => {
    const now = `${m.agent_version}|${m.connected_at}`;
    if (now === seen.current) return;
    seen.current = now;
    if (path) reload();
  }, [m.agent_version, m.connected_at, path, reload]);
  // Opened from a tile's or Setup health's link: bring the section into view once it has its content.
  const scrolled = useRef(false);
  useEffect(() => {
    if (scrolled.current || location.hash !== "#update" || !(data || !canManage) || !ref.current) return;
    scrolled.current = true;
    ref.current.scrollIntoView?.({ block: "start" });
  }, [location.hash, data, canManage]);

  if (m.status === "revoked" || (!canManage && !m.agent_behind)) return null;
  const behind = m.agent_behind;
  return (
    <section className="panel mk-section agent-update" id="update" ref={ref} aria-labelledby="mk-update">
      <div className="panel-head">
        <h2 id="mk-update">{t("machine.update.title")}</h2>
        {behind && <span className="chip chip-update">{behindText(m)}</span>}
      </div>
      {m.replica_tls?.state === "plain" && (
        <Notice tone="warn">{t("machine.update.plain")}</Notice>
      )}
      {behind ? (
        <p className="update-why">{behindDetail(behind)}</p>
      ) : (
        <p className="muted small">
          {t("machine.update.matches", { version: m.agent_version ?? t("machine.behind.ofUnknownVersion"),
            server: m.server_version ? ` (${m.server_version})` : "" })}
          {data?.known && data.steps.length > 0 ? t("machine.update.again") : ""}
        </p>
      )}
      {!canManage && <p className="muted small">{t("machine.update.adminSees")}</p>}
      {canManage && error && <Notice tone="error">{error}</Notice>}
      {canManage && !data && !error && <p className="muted small">{t("common.loading")}</p>}
      {data && !data.known && (
        <Notice>{data.reason ? coded(data.reason_code, data.reason, data.reason_params) : t("machine.methodLine.unknown")}</Notice>
      )}
      {data && data.known && (
        <>
          <p className="small">{methodLine(data)}</p>
          {data.steps.length > 0 && (
            <p className="where-line">{onWsl(m.platform?.kernel) ? t("machine.update.whereWsl", { name: m.name }) : t("machine.update.where", { name: m.name })}</p>
          )}
          {data.steps.length > 0 && <Steps steps={data.steps} />}
          {data.steps.length > 0 && data.nvidia_devices === "host" && (
            <p className="muted small update-nvidia">{t("machine.update.nvidiaHost")}</p>
          )}
          {data.alternative && (
            <details className="update-alt">
              <summary>{coded(data.alternative.code, data.alternative.title, data.alternative.params)}</summary>
              <Steps steps={data.alternative.steps} />
            </details>
          )}
        </>
      )}
      {data && data.notes.length > 0 && (
        <ul className="update-notes">{data.notes.map((n, i) => (
          <li key={i}>{coded(data.note_codes?.[i]?.code, n, data.note_codes?.[i]?.params)}</li>
        ))}</ul>
      )}
      {canManage && <HelpLink page="how-to" anchor="update-an-agent">{t("machine.help.update")}</HelpLink>}
    </section>
  );
}
