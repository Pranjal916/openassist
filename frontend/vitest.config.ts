/* The component loop. Separate from `vite.config.ts` on purpose, and the reason is a
 * hash: `core/surfaces/ui.py:source_hash()` and `frontend/build.mjs` digest exactly four
 * files — package-lock.json, vite.config.ts, tsconfig.json, index.html — plus everything
 * under `src/`. Anything this file or the tests beside it touch is therefore free: a test
 * run cannot invalidate the built bundle, and `npm test` never asks for a rebuild.
 *
 * That is also why the tests live in `frontend/tests/` rather than in `src/` where the
 * plan first put them. Separate walkers are rooted at `frontend/src` — Python tests,
 * `uiaudit._surface_files`,
 * jscpd's clone gate, and the two source-hash twins that must stay byte-identical across
 * Python and JavaScript. A `*.test.tsx` under `src/` would need an exclusion in every one
 * of them, and the one that got forgotten would be a rule quietly measuring test files as
 * if they were product surface. Here the count of required exclusions is zero.
 *
 * IT IS A GATE STEP NOW, and it was not when this was written. The thirteen-step release
 * gate and the path-aware selection it describes (`core/proposals/gatepaths.py`) both went
 * with the estate that graded this tree. What is left is `make check` — ruff, the Python
 * suite, the Go suite, this file's `npm test`, the frontend lint and the bundle build — plus
 * `make journey`, which brings the stack up and asserts the walls.
 */
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    include: ["tests/**/*.test.{ts,tsx}"],
    globals: true,
    // No server, no network, no browser — that is the whole point of this loop. A test
    // that reaches for either belongs in tests/ui/, where the browser suite lives.
    restoreMocks: true,
    // `tests/setup.ts` lifts every findBy/waitFor from testing-library's 1 s to 5 s. Vitest's
    // own 5 s per-test default would then cut a test that waits twice, so it gets four times
    // that: a hung test still ends, but a slow runner is not what ends it.
    setupFiles: ["tests/setup.ts"],
    testTimeout: 20000,
    // A cap on the worker count, from the environment, so the caller that knows the machine sets it. Unset (a laptop, `npm test`) is vitest's own
    // default, one fewer than the CPUs. The PR check sets 4 (`.github/workflows/ci.yml`), the hosted runner's vCPU count, so a worker per
    // vCPU never starves another test's timers into flakes.
    maxWorkers: Number(process.env.VITEST_MAX_WORKERS) || undefined,
  },
});
