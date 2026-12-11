// Extension slots (1.6.1, #190). The community console fills none of them. A separately distributed package (the
// enterprise edition) builds this console with its own copy of this file (a Vite alias on this path), whose lists
// hold its pages; the community pages render whatever the lists hold. Each entry names the feature it needs: it is
// shown only while GET /api/info lists that feature (server side: forgeyard/extensions.py), so a page whose server
// part is missing or switched off says so instead of failing.
//
// Internal and versioned to the exact release, like the server's extension interface: not a public plugin API.
import type { ReactNode } from "react";

import type { Lang } from "../i18n/lang";
import type { Translator } from "../i18n/react";
import type { Team } from "../lib/types";

/** A page of its own, under the signed-in frame. */
export type ExtRoute = { path: string; feature: string; admin?: boolean; element: ReactNode };
/** A link in the main menu, after the community's. */
export type ExtNavItem = { to: string; feature: string; admin?: boolean; label: (t: Translator) => string };
/** A tab on the Usage page, after Overview, Cost and GPU hours and before Request log and Batches (#407), selected by `/usage?tab=<id>`. */
export type ExtUsageTab = { id: string; feature: string; admin?: boolean; label: (t: Translator) => string; render: () => ReactNode };
/** A section at the end of a team's page (1.6.1: added with the Teams page), given the team as the page shows it. */
export type ExtTeamPageTab = { id: string; feature: string; admin?: boolean; label: (t: Translator) => string; render: (team: Team) => ReactNode };
/** A tab on the Notifications page (admins), after Channels, Events and Sent (1.6.4, #191), selected by `?tab=<id>`. */
export type ExtNotifyTab = { id: string; feature: string; admin?: boolean; label: (t: Translator) => string; render: () => ReactNode };
/** A link in the account menu (1.6.8), after Notifications: for a page set up once, such as the licence. Also in the
 * narrow screens' menu. `icon`: a 16 px icon, as the community's entries have. */
export type ExtUserMenuItem = { to: string; feature: string; admin?: boolean; label: (t: Translator) => string; icon: ReactNode };
/** A card at the end of Setup health (admins). */
export type ExtSetupHealthCard = { id: string; feature: string; render: () => ReactNode };
/** The words of an extension's own Setup health findings, in the console's language (1.6.4, #191), made from the
 * finding's `facts`. Used in Setup health and for the alerts the Notifications page lists. null (or no entry for an
 * id): the server's English, as before. No feature gate: a finding only exists when the server sent it.
 * `fix` (optional): the words of the finding's fix button in Setup health; without it, null, or when it throws, the
 * button keeps the server's `fix_label`. */
export type ExtFindingText = {
  id: string;
  title: (lang: Lang, facts: Record<string, unknown>) => string | null;
  detail: (lang: Lang, facts: Record<string, unknown>) => string | null;
  fix?: (lang: Lang, facts: Record<string, unknown>) => string | null;
};

export const routes: ExtRoute[] = [];
export const navItems: ExtNavItem[] = [];
export const userMenuItems: ExtUserMenuItem[] = [];
export const usageTabs: ExtUsageTab[] = [];
export const teamPageTabs: ExtTeamPageTab[] = [];
export const setupHealthCards: ExtSetupHealthCard[] = [];
export const findingTexts: ExtFindingText[] = [];
export const notifyTabs: ExtNotifyTab[] = [];
