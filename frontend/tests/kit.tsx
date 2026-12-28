/* The shared test kit: the fake `api`, a route table that answers it, and the router renders most page tests repeat.
 * Mock the api module with one line, and keep this file free of `src/` imports (the mock factory imports it):
 *   vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
 */
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { vi } from "vitest";

export const mocks = { api: vi.fn() };

export type Answer = unknown | ((path: string, init?: { method?: string; body?: unknown }) => unknown);

/** Answers `mocks.api` from the first prefix the path starts with, in order: a function is called, an Error rejects, a missing route rejects. */
export function serve(routes: Record<string, Answer>, api = mocks.api) {
  const table = Object.entries(routes);
  api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
    const hit = table.find(([prefix]) => path.startsWith(prefix));
    if (!hit) return Promise.reject(new Error(`unexpected call: ${path}`));
    const value = typeof hit[1] === "function" ? (hit[1] as (p: string, i?: unknown) => unknown)(path, init) : hit[1];
    return value instanceof Error ? Promise.reject(value) : Promise.resolve(value);
  });
  return api;
}

/** The calls made to `api` with a method other than GET, as [path, body]. */
export const writes = (api = mocks.api) =>
  api.mock.calls.filter(([, init]) => (init as { method?: string } | undefined)?.method && (init as { method: string }).method !== "GET")
    .map(([path, init]) => [path, (init as { body?: unknown }).body] as [string, unknown]);

/** Where the router is: the path and query, in `data-testid="where"`. */
export function Where() {
  const at = useLocation();
  return <output data-testid="where">{at.pathname + at.search}</output>;
}

/** Renders `ui` in a router at `at`; with `path`, under a route of that pattern. `Where` is drawn beside it. */
export function renderAt(at: string, ui: ReactElement, path?: string) {
  return render(
    <MemoryRouter initialEntries={[at]}>
      {path ? <Routes><Route path={path} element={<>{ui}<Where /></>} /></Routes> : <>{ui}<Where /></>}
    </MemoryRouter>);
}
