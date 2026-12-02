// The request log's page (1.6.3, #40): the filter lives in the address, so a link from a key, a deployment, a
// machine or a team opens the page with that filter, and the back button goes back to the last one.

// Address parameters that are passed to the API as they are.
export const FILTER_PARAMS = ["everyone", "team", "key", "user", "model", "deployment", "machine", "status", "errors", "error_code", "batch"] as const;
// The period: a preset or custom (`since` / `until` in the address, as local date and time).
export const PERIODS = ["", "1h", "24h", "7d", "custom"] as const;
export type Period = (typeof PERIODS)[number];
const PERIOD_MS: Record<string, number> = { "1h": 3600_000, "24h": 86400_000, "7d": 7 * 86400_000 };
// The statuses offered in the filter (any other is still a valid ?status= in the address).
export const STATUSES = [200, 400, 401, 402, 403, 404, 408, 413, 422, 429, 499, 500, 502, 503, 504];

// The API query for the page's address; `now` fixes "the last hour" when the filter was applied.
export function apiQuery(search: URLSearchParams, now: number): URLSearchParams {
  const q = new URLSearchParams();
  for (const p of FILTER_PARAMS) {
    const v = search.get(p);
    if (v) q.set(p, v);
  }
  const period = search.get("period") ?? "";
  if (PERIOD_MS[period]) q.set("since", new Date(now - PERIOD_MS[period]).toISOString());
  if (period === "custom") {
    for (const p of ["since", "until"] as const) {
      const v = search.get(p);
      const d = v ? new Date(v) : null;
      if (d && !Number.isNaN(d.getTime())) q.set(p, d.toISOString());
    }
  }
  return q;
}

// A link to the page with a filter: admins see everyone's rows, a team key's managers the team's, others their own.
export function requestsLink(filter: Record<string, string | number>, scope: { admin?: boolean; team?: string | null } = {}): string {
  const q = new URLSearchParams();
  if (scope.admin) q.set("everyone", "true");
  else if (scope.team) q.set("team", scope.team);
  for (const [k, v] of Object.entries(filter)) q.set(k, String(v));
  return `/requests?${q}`;
}

// What a row was served by: a local deployment and machine, or a provider's model (`pm:<id>`).
export function isProvider(target: string): boolean {
  return target.startsWith("pm:");
}
