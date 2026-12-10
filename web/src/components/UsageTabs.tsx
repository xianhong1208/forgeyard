// The Usage page's tabs (#407): Overview, Cost, GPU hours and an extension's tabs (`/usage?tab=<id>`), then the
// request log (`/requests`) and batches (`/batches`), which keep their own addresses. Every tab is a link to its
// address, so a tab can be opened in a new browser tab, linked to, and reached with the back button; the menu has
// one Usage entry for all of them.
import { useEffect, useRef } from "react";
import { Link } from "react-router";

import { useAuth } from "../auth";
import { usageTabs as extTabs, type ExtUsageTab } from "../ext";
import { useT } from "../i18n/react";
import { shown, useInfo } from "../lib/info";

/** An extension's Usage tabs this person sees, once /api/info lists their features (1.6.1, #190). */
export function useExtUsageTabs(): ExtUsageTab[] {
  const { user } = useAuth();
  const info = useInfo(extTabs.length > 0);
  return extTabs.filter((x) => shown(info, x, user?.role === "admin"));
}

/** Whether this person has a GPU hours tab: admins and operators (every deployment), and a team's managers
 * (`teams`: the teams whose usage they may see, as /api/usage, /api/requests and /api/batches list them). */
export function useGpuTab(teams: number): boolean {
  const { user } = useAuth();
  return user?.role === "admin" || user?.role === "operator" || teams > 0;
}

/** The tab row. `current`: the selected tab's id ("overview", "cost", "gpu", an extension's id, "requests" or
 * "batches"). `teams`: as for useGpuTab. */
export function UsageTabs({ current, teams }: { current: string; teams: number }) {
  const t = useT();
  const more = useExtUsageTabs();
  const gpu = useGpuTab(teams);
  // On a narrow screen the row scrolls sideways: the selected tab (Batches, last) is scrolled into sight.
  const row = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const box = row.current;
    const on = box?.querySelector<HTMLElement>('[aria-selected="true"]');
    if (!box || !on) return;
    const over = on.getBoundingClientRect().right - box.getBoundingClientRect().right;
    if (over > 0) box.scrollLeft += over;
  }, [current]);
  const tabs: { id: string; to: string; label: string }[] = [
    { id: "overview", to: "/usage", label: t("usage.tab.overview") },
    { id: "cost", to: "/usage?tab=cost", label: t("usage.tab.cost") },
    ...(gpu ? [{ id: "gpu", to: "/usage?tab=gpu", label: t("usage.tab.gpu") }] : []),
    ...more.map((x) => ({ id: x.id, to: `/usage?tab=${encodeURIComponent(x.id)}`, label: x.label(t) })),
    { id: "requests", to: "/requests", label: t("usage.tab.log") },
    { id: "batches", to: "/batches", label: t("usage.tab.batches") },
  ];
  return (
    <div className="tabs" role="tablist" ref={row} aria-label={t("usage.tabs")}>
      {tabs.map((x) => (
        <Link key={x.id} to={x.to} role="tab" id={`usage-tab-${x.id}`}
          aria-selected={x.id === current} className={x.id === current ? "on" : ""}>
          {x.label}
        </Link>
      ))}
    </div>
  );
}
