// Theme C (preview): an empty list shows what goes there — one or two example rows, clearly marked as an example —
// and the one action that fills it.
import type { ReactNode } from "react";

import { useT } from "../i18n/react";

export type ExampleRow = { name: string; detail: string; status?: string };

export function ExampleEmpty({ title, body, rows, action }: { title: string; body: ReactNode; rows: ExampleRow[]; action?: ReactNode }) {
  const t = useT();
  return (
    <section className="xempty" aria-label={title}>
      <div className="xempty-copy">
        <h2>{title}</h2>
        <p>{body}</p>
        {action && <div className="xempty-action">{action}</div>}
      </div>
      <figure className="xempty-example">
        <figcaption>{t("common.example")}</figcaption>
        <ul>
          {rows.map((r) => (
            <li key={r.name}>
              <span className="xempty-name">{r.name}</span>
              <span className="xempty-detail">{r.detail}</span>
              {r.status && <span className="chip xempty-status">{r.status}</span>}
            </li>
          ))}
        </ul>
      </figure>
    </section>
  );
}
