// The "Forgeyard was updated" rule and the build id (1.6.4 PR 3, #191).
import { describe, expect, it } from "vitest";

import { buildIdOf } from "./buildId";
import { loadedBuild, updated } from "./update";

describe("the update banner's rule", () => {
  it("FY-WEB-1150 another build or another version than the page loaded with; nothing when either side lacks it", () => {
    const loaded = { build: "0123456789ab", version: "1.6.4" };
    expect(updated(loaded, { build: "0123456789ab", version: "1.6.4" })).toBe(false);
    expect(updated(loaded, { build: "ba9876543210", version: "1.6.4" })).toBe(true);     // a console-only rebuild
    expect(updated(loaded, { build: "0123456789ab", version: "1.6.5" })).toBe(true);
    expect(updated(loaded, { build: null, version: "1.6.4" })).toBe(false);              // a server older than 1.6.4
    expect(updated({ build: null, version: "1.6.4" }, { build: "ba9876543210", version: "1.6.4" })).toBe(false);  // npm run dev
    expect(updated({ build: null, version: null }, { build: "ba9876543210", version: "1.6.5" })).toBe(false);
    expect(updated({ build: null, version: "1.6.3" }, { build: null, version: "1.6.4" })).toBe(true);
  });

  it("FY-WEB-1151 the loaded page's id comes from its meta, and only 12 hex characters count", () => {
    const doc = (content: string | null) => {
      const d = document.implementation.createHTMLDocument("x");
      if (content !== null) {
        const m = d.createElement("meta");
        m.setAttribute("name", "forgeyard-build");
        m.setAttribute("content", content);
        d.head.appendChild(m);
      }
      return d;
    };
    expect(loadedBuild(doc("0123456789ab"))).toBe("0123456789ab");
    expect(loadedBuild(doc(null))).toBeNull();
    expect(loadedBuild(doc("0123"))).toBeNull();
    expect(loadedBuild(doc("0123456789AB"))).toBeNull();
    expect(loadedBuild(doc("<script>alert"))).toBeNull();
  });

  it("FY-WEB-1152 the build id: 12 hex characters over the built files' names, whatever their order, index.html left out", async () => {
    const a = await buildIdOf(["assets/index-Ab12.js", "assets/index-Cd34.css", "index.html"]);
    expect(a).toMatch(/^[0-9a-f]{12}$/);
    expect(await buildIdOf(["index.html", "assets/index-Cd34.css", "assets/index-Ab12.js"])).toBe(a);
    expect(await buildIdOf(["assets/index-Ab12.js", "assets/index-Cd34.css"])).toBe(a);
    expect(await buildIdOf(["assets/index-Ef56.js", "assets/index-Cd34.css"])).not.toBe(a);   // other code
    // SHA-256("") starts e3b0c442 98fc: the hash is over the names joined by newlines.
    expect(await buildIdOf([])).toBe("e3b0c44298fc");
  });
});
