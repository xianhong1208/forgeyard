import { IconMoon, IconSun } from "@tabler/icons-react";
import { flushSync } from "react-dom";

import { useT } from "../i18n/react";
import { setMode, switchMode, useMode } from "../lib/mode";

// The day/night button in the top bar. Pressed = night. The new look spreads out from the button (lib/mode.ts).
export function ModeToggle({ className = "" }: { className?: string }) {
  const t = useT();
  const mode = useMode();
  const dark = mode === "dark";
  return (
    <button
      type="button"
      className={`mode-toggle ${className}`.trim()}
      aria-pressed={dark}
      aria-label={dark ? t("shell.mode.toLight") : t("shell.mode.toDark")}
      title={dark ? t("shell.mode.toLight") : t("shell.mode.toDark")}
      onClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        switchMode(dark ? "light" : "dark", { x: r.left + r.width / 2, y: r.top + r.height / 2 }, (m) => flushSync(() => setMode(m)));
      }}
    >
      {dark ? <IconSun size={18} stroke={1.8} aria-hidden="true" /> : <IconMoon size={18} stroke={1.8} aria-hidden="true" />}
    </button>
  );
}
