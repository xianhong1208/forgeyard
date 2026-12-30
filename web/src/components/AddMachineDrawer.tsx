import { IconBrandDocker, IconBrandWindows, IconCheck, IconCode, IconTerminal2, IconX } from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";

import { useT } from "../i18n/react";
import { api, errorText } from "../lib/api";
import {
  causes, checkCommand, clock, dockerKind, hardwareFor, hardwareNeed, HELP_AFTER_MS, secondsLeft, serviceAvailable, WHERES,
  type Hardware, type Where,
} from "../lib/addMachine";
import { cardLine, MACHINE_KIND, machineKind, type MachineKind } from "../lib/fleet";
import type { JoinTokenStatus, Machine, NewJoinToken, TlsInfo } from "../lib/types";
import { DockerWay, InstallWay, ManualWay, ProxyNotice, useDockerForm } from "./AddMachine";
import { KindMark, StatusDot } from "./Fleet";
import { HelpLink } from "./HelpLink";
import { CopyBlock, Notice } from "./ui";

// Add a machine as a side drawer in four steps (#685): 1 where the agent runs and on what hardware, 2 an optional
// check, 3 the join command for exactly that choice (the token is made only here, so its 15 minutes start when the
// reader is ready), 4 the live wait that turns into the new machine.

export const STATUS_POLL_MS = 5000;

type Step = 1 | 2 | 3 | 4;

const WHERE_ICON = { service: IconTerminal2, docker: IconBrandDocker, wsl: IconBrandWindows, source: IconCode } as const;
const HW_MARK: Record<Hardware, MachineKind> = { nvidia: "nvidia", amd: "amd-gpu", cpu: "cpu" };

function isLoopback(url: string): boolean {
  try {
    const host = new URL(url).hostname;
    return host === "localhost" || host === "[::1]" || host.startsWith("127.");
  } catch {
    return false;
  }
}

export function AddMachineDrawer({ tls, machines, onClose, onIssued }: {
  tls?: TlsInfo | null;
  machines: Machine[] | null;
  onClose: () => void;
  onIssued?: (id: string | null) => void;
}) {
  const t = useT();
  const box = useRef<HTMLDivElement>(null);
  const serviceOk = serviceAvailable(tls?.server_url);
  const [step, setStep] = useState<Step>(1);
  const [where, setWhere] = useState<Where>(serviceOk ? "service" : "docker");
  const [hardware, setHardware] = useState<Hardware>("nvidia");
  const [issued, setIssued] = useState<NewJoinToken | null>(null);
  const [receivedAt, setReceivedAt] = useState(0);
  const [status, setStatus] = useState<JoinTokenStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [skipped, setSkipped] = useState(false);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    box.current?.querySelector<HTMLElement>("[aria-checked='true'], button")?.focus();
  }, []);
  useEffect(() => {
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [onClose]);

  const left = issued ? secondsLeft(issued.created_at, issued.expires_at, receivedAt, now) : 0;
  const state = status?.state ?? (issued ? "unused" : null);
  const expired = state === "expired" || state === "cancelled" || (state === "unused" && issued !== null && left === 0);
  const used = state === "used";

  const createToken = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      const tok = await api<NewJoinToken>("/machines/join-tokens", { method: "POST" });
      setIssued(tok);
      setReceivedAt(Date.now());
      setNow(Date.now());
      setStatus(null);
      onIssued?.(tok.id);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }, [onIssued]);

  // The token is made when step 3 is reached, and again only when the last one can no longer be used.
  const toRun = (skip: boolean) => {
    setSkipped(skip);
    setStep(3);
    if (!issued || expired || used) void createToken();
  };

  // While a token waits: the clock each second, the token's state every few seconds.
  const waiting = issued !== null && !used && !expired;
  useEffect(() => {
    if (!waiting) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [waiting]);
  useEffect(() => {
    if (!waiting || !issued) return;
    let live = true;
    const poll = () => {
      if (document.visibilityState === "hidden") return;
      api<JoinTokenStatus>(`/machines/join-tokens/${issued.id}`).then(
        (s) => {
          if (!live) return;
          setStatus(s);
          if (s.state === "used") setStep(4);
        },
        () => undefined,   // the next poll tries again; the command keeps working meanwhile
      );
    };
    const id = window.setInterval(poll, STATUS_POLL_MS);
    return () => { live = false; window.clearInterval(id); };
  }, [waiting, issued]);

  const anotherMachine = () => {
    setIssued(null);
    setStatus(null);
    onIssued?.(null);
    setStep(3);
    void createToken();
  };

  const kind = dockerKind(where, hardware);
  const whereName = t(`addmachine.where.${where}`);
  const hwName = t(`addmachine.hw.${hardware}`);
  const choice = where === "source" || where === "service" || where === "docker" ? `${whereName} · ${hwName}` : whereName;

  return (
    <div className="drawer-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="drawer" role="dialog" aria-modal="true" aria-labelledby="addm-title" ref={box}>
        <div className="drawer-head">
          <h2 id="addm-title">{t("machines.add")}</h2>
          <button type="button" className="btn btn-quiet btn-small" aria-label={t("common.close")} onClick={onClose}>
            <IconX size={16} aria-hidden="true" />
          </button>
        </div>
        <ol className="addm-steps">
          <StepItem n={1} step={step} title={t("addmachine.step1")} summary={choice}
            onChange={step > 1 && !used ? () => setStep(1) : undefined}>
            <p className="addm-label" id="addm-where-label">{t("addmachine.whereLabel")}</p>
            <WherePicker where={where} serviceOk={serviceOk} onPick={(w) => {
              setWhere(w);
              if (!hardwareFor(w).includes(hardware)) setHardware(hardwareFor(w)[0]);
            }} />
            <p className="addm-label" id="addm-hw-label">{t("addmachine.hwLabel")}</p>
            <HardwarePicker where={where} hardware={hardware} onPick={setHardware} />
            <Needs where={where} hardware={hardware} />
            <div className="row-gap">
              <button type="button" className="btn btn-primary" onClick={() => setStep(2)}>{t("addmachine.next")}</button>
            </div>
          </StepItem>

          <StepItem n={2} step={step} title={t("addmachine.step2")} summary={t(skipped ? "addmachine.checkSkipped" : "addmachine.checkShown")}
            onChange={step > 2 && !used ? () => setStep(2) : undefined}>
            <p className="small">{where === "wsl" ? t("machines.where.wsl") : t("addmachine.checkLead")}</p>
            <CopyBlock value={checkCommand(where, hardware, tls?.server_url ?? window.location.origin)} label={t("addmachine.checkCommand")} />
            <p className="small muted">{t(`addmachine.checkReads.${where === "wsl" ? "docker" : where}`)}</p>
            <div className="row-gap">
              <button type="button" className="btn btn-primary" onClick={() => toRun(false)}>{t("addmachine.toCommand")}</button>
              <button type="button" className="btn btn-quiet" onClick={() => toRun(true)}>{t("addmachine.skip")}</button>
            </div>
          </StepItem>

          <StepItem n={3} step={step} title={t("addmachine.step3")}
            summary={used ? t("addmachine.used") : issued && !expired ? t("addmachine.left", { time: clock(left) }) : undefined}
            onChange={step === 4 && !used ? () => setStep(3) : undefined}>
            {error && (
              <Notice tone="error">{error}{" "}
                <button type="button" className="btn btn-quiet btn-small" onClick={() => void createToken()}>{t("addmachine.retry")}</button>
              </Notice>
            )}
            {busy && <p className="small muted" role="status">{t("machines.creating")}</p>}
            {issued && !busy && (
              <>
                <TokenClock left={left} expired={expired} onRenew={() => void createToken()} />
                {!expired && (
                  <>
                    <ProxyNotice issued={issued} />
                    {isLoopback(issued.server_url) && (
                      <Notice>
                        {t.rich("addmachine.loopback", { url: <strong>{issued.server_url}</strong>, host: <code>HOST=0.0.0.0</code>, public: <code>PUBLIC_URL</code> })}
                      </Notice>
                    )}
                    {where === "service" && <InstallWay issued={issued} />}
                    {kind && <DockerCommand issued={issued} tls={tls} kind={kind} />}
                    {where === "source" && <ManualWay issued={issued} />}
                    <div className="row-gap">
                      <button type="button" className="btn btn-primary" onClick={() => setStep(4)}>{t("addmachine.ranIt")}</button>
                    </div>
                  </>
                )}
              </>
            )}
          </StepItem>

          <StepItem n={4} step={step} title={t("addmachine.step4")}>
            {used && status ? (
              <Joined status={status} machines={machines} onAnother={anotherMachine} onDone={onClose} />
            ) : expired ? (
              <TokenClock left={0} expired onRenew={() => { setStep(3); void createToken(); }} />
            ) : (
              <Waiting where={where} hardware={hardware} serverUrl={issued?.server_url ?? ""}
                waitedMs={issued ? now - receivedAt : 0} left={left} />
            )}
          </StepItem>
        </ol>
      </div>
    </div>
  );
}

function StepItem({ n, step, title, summary, onChange, children }: {
  n: Step; step: Step; title: string; summary?: string; onChange?: () => void; children: ReactNode;
}) {
  const t = useT();
  const state = n < step ? "done" : n === step ? "current" : "todo";
  return (
    <li className={`addm-step addm-step-${state}`} aria-current={state === "current" ? "step" : undefined}>
      <div className="addm-step-head">
        <span className="addm-num" aria-hidden="true">{state === "done" ? <IconCheck size={14} stroke={2.4} /> : n}</span>
        <h3>{title}</h3>
        {state === "done" && summary && <span className="addm-summary">{summary}</span>}
        {state === "done" && onChange && (
          <button type="button" className="btn btn-quiet btn-small addm-change" onClick={onChange}
            aria-label={t("addmachine.changeStep", { step: title })}>{t("addmachine.change")}</button>
        )}
      </div>
      {state === "current" && <div className="addm-step-body">{children}</div>}
    </li>
  );
}

function WherePicker({ where, serviceOk, onPick }: { where: Where; serviceOk: boolean; onPick: (w: Where) => void }) {
  const t = useT();
  return (
    <div className="addm-cards" role="radiogroup" aria-labelledby="addm-where-label">
      {WHERES.map((w) => {
        const Icon = WHERE_ICON[w];
        const off = w === "service" && !serviceOk;
        return (
          <button key={w} type="button" role="radio" aria-checked={where === w} disabled={off}
            className="addm-card" onClick={() => onPick(w)}>
            <Icon size={20} stroke={1.7} aria-hidden="true" />
            <span className="addm-card-name">{t(`addmachine.where.${w}`)}</span>
            <span className="addm-card-detail">{off ? t("addmachine.serviceHttps") : t(`addmachine.whereDetail.${w}`)}</span>
          </button>
        );
      })}
    </div>
  );
}

function HardwarePicker({ where, hardware, onPick }: { where: Where; hardware: Hardware; onPick: (h: Hardware) => void }) {
  const t = useT();
  const allowed = hardwareFor(where);
  return (
    <div className="addm-cards addm-cards-hw" role="radiogroup" aria-labelledby="addm-hw-label">
      {(["nvidia", "amd", "cpu"] as Hardware[]).map((h) => (
        <button key={h} type="button" role="radio" aria-checked={hardware === h} disabled={!allowed.includes(h)}
          className="addm-card" onClick={() => onPick(h)}>
          <KindMark kind={HW_MARK[h]} size={28} />
          <span className="addm-card-name">{t(`addmachine.hw.${h}`)}</span>
          {!allowed.includes(h) && <span className="addm-card-detail">{t("addmachine.wslNvidiaOnly")}</span>}
        </button>
      ))}
    </div>
  );
}

// What the chosen platform and hardware need on the machine.
function Needs({ where, hardware }: { where: Where; hardware: Hardware }) {
  const t = useT();
  return (
    <div className="addm-needs">
      <p className="addm-needs-title">{t("addmachine.needsTitle")}</p>
      <ul>
        <li>{t(`addmachine.needs.${where}`)}</li>
        {where !== "wsl" && <li>{t(`addmachine.needs.${hardwareNeed(where, hardware)}`)}</li>}
      </ul>
      {where === "wsl" && <HelpLink page="how-to" anchor="add-a-windows-machine-wsl2">{t("machines.wsl.help")}</HelpLink>}
      {where !== "wsl" && hardware === "amd" && <HelpLink page="how-to" anchor="add-an-amd-machine">{t("addmachine.amdHelp")}</HelpLink>}
    </div>
  );
}

function DockerCommand({ issued, tls, kind }: { issued: NewJoinToken; tls?: TlsInfo | null; kind: NonNullable<ReturnType<typeof dockerKind>> }) {
  const [form, change] = useDockerForm(issued.server_url);
  return <DockerWay issued={issued} tls={tls} kind={kind} form={form} onChange={change} />;
}

function TokenClock({ left, expired, onRenew }: { left: number; expired: boolean; onRenew: () => void }) {
  const t = useT();
  if (expired) {
    return (
      <Notice tone="warn">
        {t("addmachine.expired")}
        <span className="addm-renew"><button type="button" className="btn btn-primary btn-small" onClick={onRenew}>{t("addmachine.renew")}</button></span>
      </Notice>
    );
  }
  return (
    <p className={`addm-clock${left < 120 ? " addm-clock-low" : ""}`}>
      <strong>{t("addmachine.left", { time: clock(left) })}</strong> · {t("addmachine.once")}
    </p>
  );
}

function Waiting({ where, hardware, serverUrl, waitedMs, left }: {
  where: Where; hardware: Hardware; serverUrl: string; waitedMs: number; left: number;
}) {
  const t = useT();
  const late = waitedMs >= HELP_AFTER_MS;
  return (
    <>
      <p className="waiting addm-waiting" role="status">
        <span className="pulse" aria-hidden="true" /> {t("addmachine.waiting")}
      </p>
      <p className="small muted">{t("addmachine.waitingDetail", { time: clock(left) })}</p>
      {late && (
        <section className="addm-help" aria-labelledby="addm-help-title">
          <h4 id="addm-help-title">{t("addmachine.lateTitle")}</h4>
          <ul>
            {causes(where, hardware, isLoopback(serverUrl)).map((c) => (
              <li key={c}>{t.rich(`addmachine.cause.${c}`, {
                code: (text) => <code>{text}</code>,
                url: <code>{serverUrl}</code>,
              })}</li>
            ))}
          </ul>
          <HelpLink page="troubleshooting" anchor="an-agent-shows-offline">{t("machines.help.offline")}</HelpLink>
        </section>
      )}
    </>
  );
}

function Joined({ status, machines, onAnother, onDone }: {
  status: JoinTokenStatus; machines: Machine[] | null; onAnother: () => void; onDone: () => void;
}) {
  const t = useT();
  const m = status.machine ? (machines ?? []).find((x) => x.id === status.machine!.id) : undefined;
  const name = m?.name ?? status.machine?.name ?? "";
  const kind = m ? machineKind(m) : null;
  return (
    <>
      <Notice tone="ok">{t("addmachine.connected", { name })}</Notice>
      <article className="addm-machine" aria-label={t("machines.tile", { name })}>
        {kind && <KindMark kind={kind} size={40} />}
        <div className="addm-machine-main">
          <strong>{m && <StatusDot status={m.status} />}{status.machine ? <Link to={`/machines/${status.machine.id}`}>{name}</Link> : name}</strong>
          <span className="small muted">{m && kind ? `${MACHINE_KIND[kind].label} · ${cardLine(m)}` : t("addmachine.reading")}</span>
        </div>
      </article>
      {status.machine && (
        <p className="small">{t.rich("addmachine.nextSteps", {
          link: (text) => <Link to={`/machines/${status.machine!.id}`}>{text}</Link>,
        })}</p>
      )}
      <div className="row-gap">
        <button type="button" className="btn btn-primary" onClick={onAnother}>{t("addmachine.another")}</button>
        <button type="button" className="btn btn-quiet" onClick={onDone}>{t("common.done")}</button>
      </div>
    </>
  );
}

