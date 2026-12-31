// A pop-up menu's shared behaviour (1.6, #407): a click outside or Escape closes it. The account menu in
// Layout uses the hook; a table row's "⋯" menu (the model catalog) uses RowMenu, which also moves focus
// with the arrow keys and gives focus back to its button.
import { IconDots } from "@tabler/icons-react";
import { type KeyboardEvent as ReactKeyboardEvent, type RefObject, useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router";

export function useDismiss(open: boolean, ref: RefObject<HTMLElement | null>, close: (byKey: boolean) => void) {
  useEffect(() => {
    if (!open) return;
    const click = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) close(false);
    };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") close(true); };
    document.addEventListener("mousedown", click);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", click);
      document.removeEventListener("keydown", esc);
    };
  }, [open, ref, close]);
}

export type RowMenuItem = {
  key: string;
  label: string;
  // A menu item either acts (onSelect) or goes somewhere (to: a link, so it opens in a new tab too).
  onSelect?: () => void;
  to?: string;
  // Greyed out, with the reason shown under the label and read with it (aria-describedby).
  disabledReason?: string;
  title?: string;
  // Destructive (Remove, Delete): shown in the danger colour; the action keeps its own confirmation.
  danger?: boolean;
};

// The panel is position: fixed at the button, so a table that scrolls sideways never clips it; it opens
// upwards when there is no room below, and closes when the page scrolls or resizes.
export function RowMenu({ label, items, buttonClass = "btn btn-quiet btn-small" }: { label: string; items: RowMenuItem[]; buttonClass?: string }) {
  const [open, setOpen] = useState(false);
  const [place, setPlace] = useState<{ top?: number; bottom?: number; left?: number; right?: number }>({ right: 8 });
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  const close = (focusButton: boolean) => {
    setOpen(false);
    if (focusButton) button.current?.focus();
  };
  useDismiss(open, wrap, close);
  const entries = () => [...(panel.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? [])];

  const toggle = () => {
    if (open || !button.current) { setOpen(false); return; }
    const r = button.current.getBoundingClientRect();
    const below = window.innerHeight - r.bottom;
    // Below the button (above it near the bottom of the window), towards the side with room: on a narrow
    // screen the button is at the left of the card.
    const side = r.left + r.width / 2 < window.innerWidth / 2 ? { left: Math.max(8, r.left) } : { right: Math.max(8, window.innerWidth - r.right) };
    setPlace(below < 160 && r.top > below ? { bottom: window.innerHeight - r.top + 4, ...side } : { top: r.bottom + 4, ...side });
    setOpen(true);
  };

  useEffect(() => {
    if (!open) return;
    entries()[0]?.focus();
    const shut = () => setOpen(false);
    window.addEventListener("scroll", shut, true);
    window.addEventListener("resize", shut);
    return () => {
      window.removeEventListener("scroll", shut, true);
      window.removeEventListener("resize", shut);
    };
  }, [open]);

  const onKey = (e: ReactKeyboardEvent) => {
    const list = entries();
    const at = list.indexOf(document.activeElement as HTMLElement);
    const go = (i: number) => { e.preventDefault(); list[(i + list.length) % list.length]?.focus(); };
    if (e.key === "ArrowDown") go(at + 1);
    else if (e.key === "ArrowUp") go(at - 1);
    else if (e.key === "Home") go(0);
    else if (e.key === "End") go(list.length - 1);
    else if (e.key === "Tab") setOpen(false);
  };

  if (items.length === 0) return null;
  return (
    <div className="rowmenu" ref={wrap}>
      <button ref={button} type="button" className={`${buttonClass} rowmenu-button`} aria-label={label} title={label}
        aria-haspopup="menu" aria-expanded={open} aria-controls={open ? `${id}-menu` : undefined} onClick={toggle}>
        <IconDots size={16} aria-hidden="true" />
      </button>
      {open && (
        <div ref={panel} id={`${id}-menu`} className="usermenu-panel rowmenu-panel" role="menu" aria-label={label} onKeyDown={onKey}
          style={place}>
          {items.map((it) => it.to && !it.disabledReason ? (
            <Link key={it.key} to={it.to} role="menuitem" className={it.danger ? "rowmenu-danger" : undefined} title={it.title}
              onClick={() => setOpen(false)}>
              <span className="rowmenu-item"><span>{it.label}</span></span>
            </Link>
          ) : (
            <button key={it.key} type="button" role="menuitem" className={it.danger ? "rowmenu-danger" : undefined} title={it.disabledReason ?? it.title}
              aria-disabled={it.disabledReason ? true : undefined}
              aria-describedby={it.disabledReason ? `${id}-${it.key}-why` : undefined}
              onClick={() => { if (it.disabledReason) return; setOpen(false); it.onSelect?.(); }}>
              <span className="rowmenu-item">
                <span>{it.label}</span>
                {it.disabledReason && <span id={`${id}-${it.key}-why`} className="rowmenu-why">{it.disabledReason}</span>}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
