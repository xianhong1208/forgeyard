// The build id written into the built index.html (1.6.4 PR 3, #191; the Vite plugin in vite.config.ts): the first 12
// hex characters of a SHA-256 over the names of the built files other than index.html, sorted. The names carry
// content hashes, so another build of other code gets another id, and the same code the same id. Web Crypto only (no
// Node module), so this file also runs in the browser's tests.
export async function buildIdOf(files: string[]): Promise<string> {
  const names = files.filter((n) => n !== "index.html").sort().join("\n");
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(names));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 12);
}
