import { IconArchive, IconBell, IconBook2, IconCheck, IconChecklist, IconChevronDown, IconLanguage, IconLock, IconLogout, IconMenu2, IconRefresh, IconUserCircle, IconX } from "@tabler/icons-react";
import { useRef, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router";

import { useAuth } from "../auth";
import { navItems as extNav, userMenuItems as extMenu } from "../ext";
import { LANG_NAME, LANGS, setLang } from "../i18n/lang";
import { useT } from "../i18n/react";
import { shown, useInfo } from "../lib/info";
import { useUpdated } from "../lib/update";
import type { TeamsResponse } from "../lib/types";
import { useApi } from "../lib/useApi";
import { LiveAlertsProvider } from "../lib/liveAlerts";
import { AdvisorProvider, HealthBadge } from "./Advisor";
import { AlertBell } from "./AlertBell";
import { Mark } from "./Mark";
import { useDismiss } from "./Menu";
import { EnrolmentRequiredPage, MfaBanner, setupOverdue } from "./MfaRequired";
import { Notice } from "./ui";

export function Layout() {
  const { user, state, signOut } = useAuth();
  const t = useT();
  // TLS=off and this page came over plain HTTP (not through a TLS proxy): admins must know.
  const plainHttp = user?.role === "admin" && state?.tls?.mode === "off" && !state.tls.https;
  const [menu, setMenu] = useState(false);
  const [nav, setNav] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useDismiss(menu, menuRef, () => setMenu(false));

  // 1.4 (#81, #92): Machines, Serving (what runs now), Models (the library), Cloud (cloud providers and
  // cloud models, admins only, as Providers was), the everyday pages, then the admin pages. Apps left
  // the console in 1.4 (#88).
  // 1.6.0 (#39): two-factor sign-in is required of this account and its grace period is over. Only the setup is
  // shown (the server refuses everything else with 403 mfa_enrolment_required), with the guide, language and sign-out.
  const overdue = setupOverdue(user);
  const admin = user?.role === "admin" && !overdue;
  const info = useInfo(extNav.length + extMenu.length > 0 && !overdue);
  // 1.6.8: an extension's account-menu links (the enterprise licence page), once /api/info lists their features.
  const menuExt = overdue ? [] : extMenu.filter((n) => shown(info, n, admin));
  // 1.6.4 PR 3 (#191): the server now runs another build than this page: say so, never reload by itself.
  const updated = useUpdated(!!user);
  // 1.6.1 (#190): Teams is in the menu for admins, and for everyone else once there is a team they can see.
  const teams = useApi<TeamsResponse>(user && !admin && !overdue ? "/teams" : null);
  const showTeams = admin || (teams.data?.teams.length ?? 0) > 0;
  const { pathname } = useLocation();
  const links: { to: string; label: string; also?: string[] }[] = overdue ? [] : [
    { to: "/machines", label: t("shell.nav.machines") },
    { to: "/serving", label: t("shell.nav.serving") },
    { to: "/models", label: t("shell.nav.models") },
    ...(admin ? [{ to: "/cloud", label: t("shell.nav.cloud") }] : []),
    { to: "/playground", label: t("shell.nav.playground") },
    { to: "/keys", label: t("shell.nav.keys") },
    // #407: one entry for Usage and its tabs Request log (/requests, 1.6.3 #40) and Batches (/batches, 1.6.6 #192),
    // which keep their addresses; for everyone (each person sees what Usage shows them).
    { to: "/usage", label: t("shell.nav.usage"), also: ["/requests", "/batches"] },
    // 1.8.1 (#581): fine-tuning, next to Usage's Batches, for those who train (admins and operators).
    ...(admin || user?.is_operator ? [{ to: "/fine-tuning", label: t("shell.nav.fineTuning") }] : []),
    ...(showTeams ? [{ to: "/teams", label: t("shell.nav.teams") }] : []),
    ...(admin
      ? [
          { to: "/users", label: t("shell.nav.users") },
          { to: "/audit", label: t("shell.nav.audit") },
        ]
      : []),
    // 1.6.1 (#190): an extension's pages, once /api/info lists their features (none in the community edition).
    ...extNav.filter((n) => shown(info, n, admin)).map((n) => ({ to: n.to, label: n.label(t) })),
  ];

  // 1.8.2 (#479): the alerts live, for admins and operators (each sees what the server shows them).
  const seesAlerts = !overdue && (admin || !!user?.is_operator);
  return (
    <AdvisorProvider enabled={admin}>
    <LiveAlertsProvider enabled={seesAlerts}>
    <div className="shell">
      <header className="topbar">
        <div className="topbar-inner">
          <NavLink to="/" className="brand" onClick={() => setNav(false)}>
            <Mark size={26} />
            <span>Forgeyard</span>
          </NavLink>
          <button
            type="button"
            className="nav-toggle"
            aria-label={nav ? t("shell.menu.close") : t("shell.menu.open")}
            aria-expanded={nav}
            onClick={() => setNav((v) => !v)}
          >
            {nav ? <IconX size={20} /> : <IconMenu2 size={20} />}
          </button>
          <nav className={`mainnav${nav ? " open" : ""}`} aria-label={t("shell.nav.main")}>
            {links.map((l) => (
              <NavLink key={l.to} to={l.to} onClick={() => setNav(false)}
                className={({ isActive }) => (isActive || l.also?.some((p) => under(pathname, p)) ? "active" : "")}>
                {l.label}
              </NavLink>
            ))}
            {!overdue && (
              <NavLink to="/start" onClick={() => setNav(false)} className={({ isActive }) => `only-narrow${isActive ? " active" : ""}`}>
                {t("shell.nav.start")}
              </NavLink>
            )}
            {admin && (
              <NavLink to="/notifications" onClick={() => setNav(false)} className={({ isActive }) => `only-narrow${isActive ? " active" : ""}`}>
                {t("shell.nav.notifications")}
              </NavLink>
            )}
            {admin && (
              <NavLink to="/backups" onClick={() => setNav(false)} className={({ isActive }) => `only-narrow${isActive ? " active" : ""}`}>
                {t("shell.nav.backups")}
              </NavLink>
            )}
            {menuExt.map((n) => (
              <NavLink key={n.to} to={n.to} onClick={() => setNav(false)} className={({ isActive }) => `only-narrow${isActive ? " active" : ""}`}>
                {n.label(t)}
              </NavLink>
            ))}
            <NavLink to="/guide" onClick={() => setNav(false)} className="only-narrow">
              {t("shell.nav.guide")}
            </NavLink>
            {!overdue && (
              <NavLink to="/account" onClick={() => setNav(false)} className={({ isActive }) => `only-narrow${isActive ? " active" : ""}`}>
                {t("shell.nav.account")}
              </NavLink>
            )}
            <button type="button" className="only-narrow navbutton" onClick={() => void signOut()}>
              {t("shell.menu.signOut")}
            </button>
            <LangSwitch className="only-narrow nav-langs" onPick={() => setNav(false)} />
          </nav>
          {seesAlerts && <AlertBell onOpen={() => setNav(false)} />}
          {!overdue && <HealthBadge onClick={() => setNav(false)} />}
          <div className="usermenu" ref={menuRef}>
            <button type="button" className="usermenu-button" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu((v) => !v)}>
              <IconUserCircle size={20} stroke={1.6} aria-hidden="true" />
              <span className="usermenu-name">{user?.username}</span>
              <span className="usermenu-role">{user ? t.maybe(`common.role.${user.role}`, user.role) : null}</span>
              <IconChevronDown size={14} aria-hidden="true" />
            </button>
            {menu && (
              <div className="usermenu-panel" role="menu">
                {!overdue && (
                  <NavLink to="/start" role="menuitem" onClick={() => setMenu(false)}>
                    <IconChecklist size={16} aria-hidden="true" /> {t("shell.menu.start")}
                  </NavLink>
                )}
                {/* 1.6.4 (#191): where alerts go, for admins; a page set up once, so in this menu and not the bar. */}
                {admin && (
                  <NavLink to="/notifications" role="menuitem" onClick={() => setMenu(false)}>
                    <IconBell size={16} aria-hidden="true" /> {t("shell.nav.notifications")}
                  </NavLink>
                )}
                {/* 1.7.0 (#195): the backup passphrase, schedule and archives, for admins. */}
                {admin && (
                  <NavLink to="/backups" role="menuitem" onClick={() => setMenu(false)}>
                    <IconArchive size={16} aria-hidden="true" /> {t("shell.nav.backups")}
                  </NavLink>
                )}
                {menuExt.map((n) => (
                  <NavLink key={n.to} to={n.to} role="menuitem" onClick={() => setMenu(false)}>
                    {n.icon} {n.label(t)}
                  </NavLink>
                ))}
                <NavLink to="/guide" role="menuitem" onClick={() => setMenu(false)}>
                  <IconBook2 size={16} aria-hidden="true" /> {t("shell.menu.guide")}
                </NavLink>
                {!overdue && (
                  <NavLink to="/account" role="menuitem" onClick={() => setMenu(false)}>
                    <IconUserCircle size={16} aria-hidden="true" /> {t("shell.menu.account")}
                  </NavLink>
                )}
                <NavLink to="/trust" role="menuitem" onClick={() => setMenu(false)}>
                  <IconLock size={16} aria-hidden="true" /> {t("shell.menu.trust")}
                </NavLink>
                <button type="button" role="menuitem" onClick={() => void signOut()}>
                  <IconLogout size={16} aria-hidden="true" /> {t("shell.menu.signOut")}
                </button>
                <LangSwitch className="usermenu-langs" inMenu />
              </div>
            )}
          </div>
        </div>
      </header>
      <main className="content">
        {updated && (
          <div className="update-banner">
            <Notice tone="info">
              <span className="update-banner-line">
                {t("shell.updated")}
                <button type="button" className="btn btn-small" onClick={() => window.location.reload()}>
                  <IconRefresh size={14} aria-hidden="true" /> {t("shell.updated.reload")}
                </button>
              </span>
            </Notice>
          </div>
        )}
        {plainHttp && (
          <div className="plain-http">
            <Notice tone="error">
              {t.rich("shell.plainHttp", {
                off: <code>TLS=off</code>,
                strong: (text) => <strong>{text}</strong>,
                link: (text) => <NavLink to="/trust">{text}</NavLink>,
              })}
            </Notice>
          </div>
        )}
        {overdue ? <EnrolmentRequiredPage /> : <><MfaBanner /><Outlet /></>}
      </main>
    </div>
    </LiveAlertsProvider>
    </AdvisorProvider>
  );
}

// The page at `path` or under it, as NavLink matches (`/batches` and `/batches/batch_1`, not `/batchesx`).
function under(pathname: string, path: string): boolean {
  return pathname === path || pathname.startsWith(`${path}/`);
}

// English / 繁體中文, each named in itself: in the account menu, and in the narrow screens' menu. The choice is
// kept in this browser and is the guide's too.
function LangSwitch({ className, onPick, inMenu }: { className: string; onPick?: () => void; inMenu?: boolean }) {
  const t = useT();
  return (
    <div className={`langswitch ${className}`} role="group" aria-label={t("shell.menu.language")}>
      <span className="langswitch-label"><IconLanguage size={16} aria-hidden="true" /> {t("shell.menu.language")}</span>
      <span className="langswitch-options">
        {LANGS.map((l) => (
          <button key={l} type="button" lang={l} className={t.lang === l ? "on" : ""}
            {...(inMenu ? { role: "menuitemradio", "aria-checked": t.lang === l } : { "aria-pressed": t.lang === l })}
            onClick={() => { setLang(l); onPick?.(); }}>
            {t.lang === l && <IconCheck size={13} aria-hidden="true" />}{LANG_NAME[l]}
          </button>
        ))}
      </span>
    </div>
  );
}
