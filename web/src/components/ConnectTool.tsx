import { IconDownload } from "@tabler/icons-react";
import { useState } from "react";

import { HelpLink } from "./HelpLink";
import { CopyBlock, CopyBox, Notice } from "./ui";
import { useT } from "../i18n/react";
import { CA_PATH, KEY_PLACEHOLDER, routeContext, toolById, tooSmall, TOOLS, type ToolId } from "../lib/connect";
import { num } from "../lib/gateway";
import type { RouteInfo } from "../lib/types";

// "Connect a tool" (1.6.7, #378 D5), on the API keys page: pick a tool and a chat model, copy the settings. The
// key in them is a placeholder, except right after a key is created (`newKey`), when that key is shown anyway.
export function ConnectTool({ gatewayUrl, trustUrl, models, routes, newKey }: {
  gatewayUrl: string;
  trustUrl?: string | null;
  models: { name: string; api: string }[];
  routes?: RouteInfo[];
  newKey?: string | null;
}) {
  const t = useT();
  const chat = models.filter((m) => m.api === "openai-chat");
  const [toolId, setToolId] = useState<ToolId | "">("");
  const [picked, setPicked] = useState<string>("");
  const model = chat.find((m) => m.name === picked)?.name ?? chat[0]?.name ?? "my-model";
  const tool = toolId ? toolById(toolId) : null;
  const context = routeContext(routes?.find((r) => r.served_name === model));
  const code = (s: string) => <code>{s}</code>;

  return (
    <section className="panel connect-tool" aria-labelledby="connect-title">
      <h2 id="connect-title">{t("keys.connect.title")}</h2>
      <p className="muted small">{t("keys.connect.lead")}</p>
      <div className="grid-2">
        <div className="field">
          <label htmlFor="connect-tool">{t("keys.connect.tool")}</label>
          <select id="connect-tool" value={toolId} onChange={(e) => setToolId(e.target.value as ToolId | "")}>
            <option value="">{t("keys.connect.pick")}</option>
            {TOOLS.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>
        </div>
        <div className="field">
          <label htmlFor="connect-model">{t("keys.connect.model")}</label>
          <select id="connect-model" value={model} disabled={!chat.length} onChange={(e) => setPicked(e.target.value)}>
            {chat.length ? chat.map((m) => <option key={m.name} value={m.name}>{m.name}</option>)
              : <option value={model}>{t("keys.connect.noModel")}</option>}
          </select>
        </div>
      </div>

      {tool && (
        <>
          <p className="small connect-facts">
            {t.rich("keys.connect.endpoint", { endpoint: code(`POST ${tool.endpoint}`) })}{" "}
            {t("keys.connect.needs", { n: num(tool.minContext) })}{" "}
            {context !== null ? t("keys.connect.has", { model, n: num(context) }) : t("keys.connect.unknown", { model })}
          </p>
          {tooSmall(tool, context) && (
            <Notice tone="warn">{t("keys.connect.tooSmall", { model, n: num(context ?? 0), tool: tool.name, min: num(tool.minContext) })}</Notice>
          )}
          <p className="muted small">{t(`keys.connect.note.${tool.id}` as const)}</p>
          <p className="muted small">
            {newKey ? t("keys.connect.keyNew") : t.rich("keys.connect.keyPlaceholder", { placeholder: code(KEY_PLACEHOLDER) })}
          </p>
          {trustUrl && (
            <p className="muted small connect-ca">
              {t.rich("keys.connect.ca", { path: code(CA_PATH), where: code(tool.caVar) })}{" "}
              <a href="/api/tls/ca.pem" download="forgeyard-ca.pem"><IconDownload size={14} aria-hidden="true" /> forgeyard-ca.pem</a>
            </p>
          )}

          {tool.build({ gatewayUrl, model, key: newKey, context, ca: !!trustUrl }).map((b) => (
            <div key={b.title} className="connect-block">
              <h3 className="sub">{t(b.title)}</h3>
              {b.kind === "code" ? <CopyBlock value={b.text} label={t(b.title)} />
                : b.fields.map((f) => (
                  <div key={f.label} className="connect-field">
                    <span className="small muted">{f.label}</span>
                    <CopyBox value={f.value} label={f.label} />
                  </div>
                ))}
            </div>
          ))}
          <HelpLink page="connect-a-tool" anchor={tool.anchor}>{t("keys.connect.help", { tool: tool.name })}</HelpLink>
        </>
      )}
    </section>
  );
}
