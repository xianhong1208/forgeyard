// `npm run test:jitter`: every test's fake fetch (vi.stubGlobal("fetch", …)) answers after a random 0–150 ms,
// each call on its own, instead of at once and in the order asked. A test that reads the page before the
// answer it needs has arrived (a getBy… right after mount or a click, a value read once) then fails here
// every few runs, as it does now and then on a busy CI machine. The call itself is still recorded at once.
import { afterEach, vi } from "vitest";

const MAX_MS = 150;
// Answers still on their way when a test ends. Each test waits for them (below), so none lands after its file's
// page is gone: React then fails with "window is not defined", seen as an unhandled error that fails the run.
const late = new Set<Promise<unknown>>();
const realSetTimeout = globalThis.setTimeout; // taken before a test can switch to fake timers
const stubGlobal = vi.stubGlobal.bind(vi);

vi.stubGlobal = ((name: string | number | symbol, value: unknown) => {
  if (name !== "fetch" || typeof value !== "function") return stubGlobal(name, value);
  const slow = new Proxy(value as (...args: unknown[]) => Promise<unknown>, {
    apply(target, self, args) {
      return Promise.resolve(Reflect.apply(target, self, args)).then((got) => {
        // Only the delay is waited for at the end of a test: a fake that never answers stays pending, as before.
        const delayed = new Promise<unknown>((resolve) => realSetTimeout(() => resolve(got), Math.random() * MAX_MS));
        late.add(delayed);
        void delayed.then(() => late.delete(delayed));
        return delayed;
      });
    },
  });
  return stubGlobal(name, slow);
}) as typeof vi.stubGlobal;

afterEach(async () => {
  while (late.size) {
    await Promise.all([...late]);
    await new Promise((resolve) => realSetTimeout(resolve, 0)); // what the page does with them, and fetches it starts
  }
});
