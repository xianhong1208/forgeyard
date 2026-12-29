// Phone-width layout rules of the console's stylesheet (#673, #675). jsdom lays nothing out, so these read the rules
// that decide it from styles.css; the screenshots at 390 px in the PR show the result.
import { describe, expect, it } from "vitest";

type Rule = { media: string; selector: string; body: string };

async function rules(): Promise<Rule[]> {
  // node's fs, loaded by a name the bundler leaves alone (as FY-WEB-750): the web build has no node types.
  const fs = (await import(/* @vite-ignore */ ["node", "fs"].join(":"))) as { readFileSync: (p: string, enc: "utf8") => string };
  const cwd = (globalThis as unknown as { process: { cwd(): string } }).process.cwd();
  const css = fs.readFileSync(`${cwd}/src/styles.css`, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const out: Rule[] = [];
  const walk = (text: string, media: string) => {
    let i = 0;
    while (i < text.length) {
      const open = text.indexOf("{", i);
      if (open < 0) break;
      const head = text.slice(i, open).trim();
      let depth = 1;
      let j = open + 1;
      for (; j < text.length && depth > 0; j++) {
        if (text[j] === "{") depth++;
        else if (text[j] === "}") depth--;
      }
      const body = text.slice(open + 1, j - 1);
      if (head.startsWith("@media")) walk(body, head);
      else for (const selector of head.split(",")) out.push({ media, selector: selector.trim(), body });
      i = j;
    }
  };
  walk(css, "");
  return out;
}

const decl = (body: string, prop: string) => [...body.matchAll(new RegExp(`(?:^|;)\\s*${prop}\\s*:\\s*([^;]+)`, "g"))].map((m) => m[1].trim());

describe("phone-width layout", () => {
  it("FY-WEB-1464 the open menu on a narrow screen scrolls within the screen below the bar, so its last items can be reached", async () => {
    // #673: at 390x844 the open menu was about 900 px tall, did not scroll, and hid Sign out and the language switch.
    const all = await rules();
    const bar = all.find((r) => r.media === "" && r.selector === ".topbar-inner")!;
    expect(decl(bar.body, "height")).toEqual(["56px"]);
    const menu = all.filter((r) => r.media === "@media (max-width: 1170px)" && r.selector === ".mainnav");
    expect(menu).toHaveLength(1);
    expect(decl(menu[0].body, "top")).toEqual(["56px"]);
    expect(decl(menu[0].body, "max-height").at(-1)).toBe("calc(100dvh - 56px)");   // the last one wins where dvh is known
    expect(decl(menu[0].body, "overflow-y")).toEqual(["auto"]);
  });

  it("FY-WEB-1465 the guide's language buttons keep their names on one line at every width", async () => {
    // #675: at 390 px 繁體中文 was 32 px wide and 80 px tall, one character per line.
    const links = (await rules()).filter((r) => r.selector === ".guide-langs a");
    expect(links.length).toBeGreaterThan(0);
    expect(links.flatMap((r) => decl(r.body, "white-space"))).toEqual(["nowrap"]);   // set once, never undone at a smaller width
  });
});
