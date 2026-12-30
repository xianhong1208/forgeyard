// Preview only (temporary, not for a release): a chip at the bottom right that switches between the shipped look
// and the variants A, B and C (lib/theme.ts). Remove with lib/theme.ts once a variant is chosen.
import { setTheme, THEMES, useTheme, type Theme } from "../lib/theme";

const NAME: Record<Theme, string> = { current: "current", a: "A", b: "B", c: "C" };

export function ThemeSwitch() {
  const theme = useTheme();
  return (
    <div className="theme-switch" role="group" aria-label="Theme">
      <span className="theme-switch-label">Theme:</span>
      {THEMES.map((x) => (
        <button key={x} type="button" className={x === theme ? "on" : ""} aria-pressed={x === theme} onClick={() => setTheme(x)}>
          {NAME[x]}
        </button>
      ))}
    </div>
  );
}
