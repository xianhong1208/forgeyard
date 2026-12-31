import { IconCheck, IconLanguage } from "@tabler/icons-react";

import { LANG_NAME, LANGS, setLang } from "../i18n/lang";
import { useT } from "../i18n/react";

// English / 繁體中文, each named in itself: in the account menu, and in the narrow screens' menu. The choice is
// kept in this browser and is the guide's too. The sign-in screens show it too (AuthFrame).
export function LangSwitch({ className, onPick, inMenu }: { className: string; onPick?: () => void; inMenu?: boolean }) {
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
