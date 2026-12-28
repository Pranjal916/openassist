/* The plugins' names (`GET /plugins`) as one read for every surface that only needs a title for a slug. A surface that opens after another has read them draws the
 * titles it left on its first paint and reads again behind them, so the slug never flashes into the title; two open together share the one request. The full rows a
 * plugins page draws are its own read. */
import { api } from "./api";
import type { Named } from "./pluginName";
import { useResource } from "./useResource";

let last: Named[] | null = null;
let reading: Promise<Named[]> | null = null;

function read(): Promise<Named[]> {
  reading ??= api<Named[]>("/plugins")
    .then((rows) => { if (Array.isArray(rows)) last = rows; return rows; })
    .finally(() => { reading = null; });
  return reading;
}

/** The names the last read left, for a test that starts from nothing. */
export function forgetPluginNames(): void {
  last = null;
  reading = null;
}

/** Every plugin by slug and title: the last read until this one answers, and none when nothing was ever read (the slugs then stand). */
export function usePluginNames(): Named[] {
  const now = useResource<Named[]>(read, []);
  return Array.isArray(now.data) ? now.data : last ?? [];
}
