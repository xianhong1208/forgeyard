// What a key's cloud setting does, drawn: requests (dots) leave the key for your machines (two replica slots);
// when both are busy the next one waits (Local only) or crosses the company network to a cloud provider (Local first,
// cloud when busy; Local first, plus cloud models); with the last some go straight to a model that exists only at the
// provider, which is lit and marked "direct" so the difference from the middle level shows. A 4 s loop in CSS
// (styles.css, .cloud-flow); with reduced motion the same picture stands still, dots at rest.
import { useId, useSyncExternalStore } from "react";

import { useT } from "../i18n/react";
import type { CloudLevel } from "../lib/types";

const REDUCE = "(prefers-reduced-motion: reduce)";

function query(): MediaQueryList | null {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" ? window.matchMedia(REDUCE) : null;
}

function subscribe(changed: () => void): () => void {
  const q = query();
  if (!q) return () => undefined;
  q.addEventListener("change", changed);
  return () => q.removeEventListener("change", changed);
}

export function useReducedMotion(): boolean {
  return useSyncExternalStore(subscribe, () => query()?.matches ?? false, () => false);
}

const X = "M -3.5 -3.5 L 3.5 3.5 M 3.5 -3.5 L -3.5 3.5";

export function CloudFlow({ level, className = "" }: { level: CloudLevel; className?: string }) {
  const t = useT();
  const still = useReducedMotion();
  const caption = useId();
  const spill = level !== "off";
  return (
    // keyed by the level: a new choice starts the loop from its first frame.
    <figure key={level} className={`cloud-flow ${className}${still ? "" : " cloud-flow-anim"}`} data-level={level}>
      <svg viewBox="0 0 260 150" role="img" aria-labelledby={caption} focusable="false">
        {/* the company network: the key and your machines inside it, the provider outside */}
        <rect className="cf-net" x="3" y="14" width="164" height="132" rx="10" />
        <text className="cf-net-label" x="9" y="10">{t("keys.flow.network")}</text>

        {/* paths */}
        <path className="cf-path cf-path-local" d="M 62 74 L 92 56" />
        <path className={`cf-path cf-path-cloud${spill ? " cf-open" : " cf-shut"}`} d="M 62 84 L 184 102" />
        {!spill && <path className="cf-x" d={X} transform="translate(150 96)" />}
        <path className={`cf-path cf-path-only${level === "on" ? " cf-open" : " cf-shut"}`} d="M 50 92 Q 70 136 185 124" />

        {/* boxes */}
        <rect className="cf-box" x="10" y="60" width="52" height="34" rx="6" />
        <text className="cf-label" x="36" y="80">{t("keys.flow.key")}</text>
        <rect className="cf-box" x="92" y="24" width="68" height="56" rx="6" />
        <text className="cf-label" x="126" y="38">{t("keys.flow.local")}</text>
        <rect className="cf-slot cf-slot-1" x="99" y="47" width="25" height="24" rx="4" />
        <rect className="cf-slot cf-slot-2" x="128" y="47" width="25" height="24" rx="4" />
        <rect className={`cf-box cf-box-cloud${spill ? " cf-on" : ""}`} x="180" y="66" width="76" height="76" rx="6" />
        <text className="cf-label" x="218" y="82">{t("keys.flow.cloud")}</text>
        {/* the cloud-only model: struck through when this key cannot use it; no cross here, so the provider itself never
            looks blocked when the key may spill to it (Tony 2026-12-30) */}
        <g className={`cf-chip${level === "on" ? " cf-chip-on" : " cf-chip-off"}`} data-cloud-only={level === "on" ? "direct" : "blocked"}>
          <rect x="185" y="114" width="66" height="20" rx="10" />
          <text x="218" y="127.5">{t("keys.flow.cloudOnly")}</text>
        </g>
        {level === "on" && (
          <g className="cf-mark">
            <rect x="211" y="100" width="42" height="11" rx="5.5" />
            <path d="M 215.5 105.6 L 217.6 107.6 L 221 103.6" />
            <text x="236.5" y="108.4">{t("keys.flow.direct")}</text>
          </g>
        )}

        {/* requests: two fill the slots, the third waits or spills, the fourth (plus cloud models) goes to the cloud-only model */}
        <circle className="cf-dot cf-dot-a" cx="111.5" cy="59" r="4.5" />
        <circle className="cf-dot cf-dot-b" cx="140.5" cy="59" r="4.5" />
        {level === "off" && (
          <g className="cf-wait">
            <circle className="cf-dot cf-dot-c-wait" cx="76" cy="66" r="4.5" />
            <text className="cf-queue" x="76" y="56">{t("keys.flow.queue")}</text>
          </g>
        )}
        {spill && <circle className="cf-dot cf-dot-c-cloud" cx="200" cy="100" r="4.5" />}
        {level === "on" && <circle className="cf-dot cf-dot-d" cx="185" cy="124" r="4.5" />}
      </svg>
      <figcaption id={caption} className="sr-only">{t(`keys.flow.${level}`)}</figcaption>
    </figure>
  );
}
