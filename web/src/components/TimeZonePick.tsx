// A time zone picked from a list instead of typed: a select with the usual ones first (this browser's, UTC and the
// current value), then every zone the browser knows grouped by region, each with its offset from UTC today. Where the
// browser cannot list zones, a text field for the IANA name.
import { useT } from "../i18n/react";

function allZones(): string[] {
  try {
    return (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? [];
  } catch {
    return [];
  }
}

export function browserZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

// "UTC+08:00" for a zone's offset now; "" when the browser does not know the zone.
export function utcOffset(zone: string, at: Date = new Date()): string {
  try {
    const part = new Intl.DateTimeFormat("en-US", { timeZone: zone, timeZoneName: "longOffset" })
      .formatToParts(at).find((p) => p.type === "timeZoneName")?.value ?? "";
    return part === "GMT" ? "UTC+00:00" : part.replace("GMT", "UTC");
  } catch {
    return "";
  }
}

const label = (zone: string) => {
  const off = utcOffset(zone);
  return off ? `${zone} (${off})` : zone;
};

export function TimeZonePick({ id, value, onChange }: { id: string; value: string; onChange: (zone: string) => void }) {
  const t = useT();
  const zones = allZones();
  if (!zones.length) {
    return <input id={id} value={value} onChange={(e) => onChange(e.target.value)} autoComplete="off" spellCheck={false} />;
  }
  const common = [...new Set([browserZone(), "UTC", value].filter(Boolean))];
  const regions = new Map<string, string[]>();
  for (const z of zones) {
    if (common.includes(z)) continue;
    const region = z.includes("/") ? z.slice(0, z.indexOf("/")) : t("common.tz.other");
    regions.set(region, [...(regions.get(region) ?? []), z]);
  }
  return (
    <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
      <optgroup label={t("common.tz.common")}>
        {common.map((z) => <option key={z} value={z}>{label(z)}</option>)}
      </optgroup>
      {[...regions.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([region, list]) => (
        <optgroup key={region} label={region}>
          {list.map((z) => <option key={z} value={z}>{label(z)}</option>)}
        </optgroup>
      ))}
    </select>
  );
}
