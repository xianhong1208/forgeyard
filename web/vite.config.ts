import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

import { buildIdOf } from "./src/lib/buildId";

// 1.6.4 PR 3 (#191): the build's id in the built index.html, <meta name="forgeyard-build" content="<12 hex>">, made
// from the built assets' names (they carry content hashes, so any change to the console's code or styles changes it).
// The console reads it from the page it loaded; the server reads it from forgeyard/static/index.html and answers it
// as `build` in GET /api/info (forgeyard/webbuild.py). Builds only: `npm run dev` has none, and shows no banner.
function forgeyardBuildId(): Plugin {
  return {
    name: "forgeyard-build-id",
    apply: "build",
    transformIndexHtml: {
      order: "post",
      async handler(_html, ctx) {
        const id = await buildIdOf(Object.keys(ctx.bundle ?? {}));
        return [{ tag: "meta", attrs: { name: "forgeyard-build", content: id }, injectTo: "head" }];
      },
    },
  };
}

// The server serves the built UI from forgeyard/static. `npm run dev` proxies the API to a
// server on :7860 (the default port), which speaks HTTPS with its own CA: the dev proxy does not
// check that certificate (it only ever talks to this machine's own server).
export default defineConfig({
  plugins: [react(), forgeyardBuildId()],
  build: { outDir: "../forgeyard/static", emptyOutDir: true },
  server: { proxy: { "/api": { target: "https://127.0.0.1:7860", secure: false } } },
  test: { environment: "jsdom", include: ["src/**/*.test.{ts,tsx}"], setupFiles: ["./src/test/setup.ts"], testTimeout: 15000 },
});
