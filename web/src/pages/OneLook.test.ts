// #698: the console has one look and its night mode. jsdom applies no stylesheet, so these read styles.css: nothing
// keys on the preview's data-theme any more, and every colour token of the day look has a night value.
import { describe, expect, it } from "vitest";

async function css(): Promise<string> {
  // node's fs, loaded by a name the bundler leaves alone (as FY-WEB-750): the web build has no node types.
  const fs = (await import(/* @vite-ignore */ ["node", "fs"].join(":"))) as { readFileSync: (p: string, enc: "utf8") => string };
  const cwd = (globalThis as unknown as { process: { cwd(): string } }).process.cwd();
  return fs.readFileSync(`${cwd}/src/styles.css`, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
}

// The custom properties set in the blocks whose selector is exactly `selector`.
function tokens(text: string, selector: string): Set<string> {
  const out = new Set<string>();
  const re = /([^{}]+)\{([^{}]*)\}/g;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    if (m[1].trim() !== selector) continue;
    for (const d of m[2].matchAll(/(--[\w-]+)\s*:/g)) out.add(d[1]);
  }
  return out;
}

const LOOK = ["--bg", "--surface", "--surface-2", "--line", "--line-strong", "--row-line", "--ink", "--ink-2", "--muted", "--link",
  "--line-card", "--line-card-hover", "--shadow-soft", "--shadow-card"];

describe("one look", () => {
  it("FY-WEB-1838 no rule keys on data-theme and the theme chip has no styles left", async () => {
    const text = await css();
    expect(text.match(/data-theme/g) ?? []).toEqual([]);
    expect(text.match(/\.theme-switch/g) ?? []).toEqual([]);
  });

  it("FY-WEB-1839 every colour token of the look is set by day and again for night", async () => {
    const text = await css();
    const day = tokens(text, ":root");
    const night = tokens(text, ':root[data-mode="dark"]');
    expect(LOOK.filter((t) => !day.has(t))).toEqual([]);
    expect(LOOK.filter((t) => !night.has(t))).toEqual([]);
  });
});
