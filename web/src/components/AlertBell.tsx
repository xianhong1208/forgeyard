import { IconAlertTriangle, IconBellRinging, IconCheck } from "@tabler/icons-react";
import { useRef, useState } from "react";
import { Link } from "react-router";

import { useAuth } from "../auth";
import { useT } from "../i18n/react";
import { errorText } from "../lib/api";
import { exact, when } from "../lib/format";
import { useLiveAlerts } from "../lib/liveAlerts";
import { alertSubject, kindName, type Alert } from "../pages/Notifications";
import { useDismiss } from "./Menu";

// 1.8.2 (#479): the alerts now, in the top bar of every page, for admins and operators. The count is of firing alerts
// nobody acknowledged; the panel lists the open ones, live, with who acknowledged each (admins acknowledge here) and
// the switch for browser notifications.
export function AlertBell({ onOpen }: { onOpen?: () => void }) {
  const live = useLiveAlerts();
  const { user } = useAuth();
  const t = useT();
  const [open, setOpen] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  useDismiss(open, ref, () => setOpen(false));
  if (!live) return null;
  const list = (live.alerts ?? []).filter((a) => a.state !== "resolved");
  const waiting = list.filter((a) => a.state === "firing" && !a.acked_at);
  const tone = waiting.some((a) => a.severity === "error") ? "error" : waiting.length ? "warning" : "quiet";
  const admin = user?.role === "admin";
  const ack = async (a: Alert) => {
    setProblem(null);
    try {
      await live.ack(a);
    } catch (e) {
      setProblem(errorText(e));
    }
  };
  return (
    <div className="alert-bell" ref={ref}>
      <button type="button" className={`alert-bell-button alert-bell-${tone}`} aria-haspopup="dialog" aria-expanded={open}
        aria-label={t("notify.live.bell", { count: String(waiting.length) })} title={t("notify.live.bell", { count: String(waiting.length) })}
        onClick={() => { setOpen((v) => !v); onOpen?.(); }}>
        <IconBellRinging size={18} stroke={1.8} aria-hidden="true" />
        {waiting.length > 0 && <span className="alert-bell-count">{waiting.length}</span>}
      </button>
      {open && (
        <div className="alert-panel" role="dialog" aria-label={t("notify.live.title")}>
          <div className="alert-panel-head">
            <strong>{t("notify.live.title")}</strong>
            <span className={`alert-live${live.live ? " on" : ""}`}>{live.live ? t("notify.live.live") : t("notify.live.polling")}</span>
          </div>
          {live.error && <p className="alert-panel-note error">{live.error}</p>}
          {problem && <p className="alert-panel-note error">{problem}</p>}
          {live.alerts !== null && list.length === 0 && <p className="alert-panel-note muted">{t("notify.live.none")}</p>}
          {list.length > 0 && (
            <ul className="alert-list">
              {list.map((a) => (
                <li key={a.id} className={`alert-item alert-item-${a.state === "firing" ? a.severity : "pending"}`}>
                  <IconAlertTriangle size={16} stroke={1.9} aria-hidden="true" className="alert-item-icon" />
                  <div className="alert-item-main">
                    <div className="strong">{typeof a.facts.path === "string" && a.facts.path.startsWith("/")
                      ? <Link to={a.facts.path} onClick={() => setOpen(false)}>{alertSubject(t, a)}</Link> : alertSubject(t, a)}</div>
                    <div className="muted small">{kindName(t, a.kind)} · {t(`notify.alertState.${a.state}`)} · <span title={exact(a.since_at)}>{when(a.since_at)}</span></div>
                    {a.acked_at && (
                      <div className="small alert-acked" title={exact(a.acked_at)}>
                        <IconCheck size={13} aria-hidden="true" />
                        {a.acked_by ? t("notify.live.ackedBy", { who: a.acked_by, when: when(a.acked_at) }) : t("notify.live.acked", { when: when(a.acked_at) })}
                      </div>
                    )}
                  </div>
                  {admin && a.state === "firing" && !a.acked_at && (
                    <button type="button" className="btn btn-small" onClick={() => void ack(a)}
                      aria-label={t("notify.live.ackAria", { what: alertSubject(t, a) })}>{t("notify.live.ack")}</button>
                  )}
                </li>
              ))}
            </ul>
          )}
          <div className="alert-panel-foot">
            {live.notify === "unsupported" ? (
              <span className="muted small">{t("notify.live.notify.unsupported")}</span>
            ) : live.notify === "denied" ? (
              <span className="muted small">{t("notify.live.notify.denied")}</span>
            ) : live.notify === "granted" ? (
              <button type="button" className="btn btn-quiet btn-small" onClick={() => void live.setNotify(false)}>{t("notify.live.notify.off")}</button>
            ) : (
              <button type="button" className="btn btn-quiet btn-small" onClick={() => void live.setNotify(true)}>{t("notify.live.notify.on")}</button>
            )}
            {admin && <Link to="/notifications?tab=events" className="small" onClick={() => setOpen(false)}>{t("notify.live.all")}</Link>}
          </div>
        </div>
      )}
    </div>
  );
}
