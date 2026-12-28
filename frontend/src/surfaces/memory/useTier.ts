/* One tier of the Stored page: a page of claims of one view, read again when memory moves, with the pages the owner asked for kept.
 * A reread asks for as many rows as are on screen (up to a page's cap), so a pin or a forget does not fold a list the owner opened. */
import { useRef, useState } from "react";

import type { ClaimPage } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";

const FIRST = 12;
const CAP = 100;

const url = (view: string, q: string, space: string, limit: number, cursor?: string | null) =>
  "/memory/claims?" + new URLSearchParams({ view, limit: String(limit), ...(q ? { q } : {}),
    ...(space ? { space } : {}), ...(cursor ? { cursor } : {}) });

export function useTier(view: string, q: string, space: string, version: number) {
  const revision = useRevision("memory");
  const shown = useRef(FIRST);
  const page = useResource<ClaimPage>(
    () => api<ClaimPage>(url(view, q, space, Math.min(CAP, Math.max(FIRST, shown.current)))),
    [view, q, space, version, revision]);
  const [more, setMore] = useState<{ base: ClaimPage | null; rows: ClaimPage["claims"]; next: string | null }>(
    { base: null, rows: [], next: null });
  const [paging, setPaging] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);

  const mine = page.data !== null && more.base === page.data;
  const rows = [...(page.data?.claims ?? []), ...(mine ? more.rows : [])];
  const next = mine ? more.next : page.data?.next ?? null;
  shown.current = rows.length;

  async function showMore() {
    if (!page.data || !next) return;
    setPaging(true); setFailed(null);
    try {
      const got = await api<ClaimPage>(url(view, q, space, FIRST, next));
      const have = new Set(rows.map((c) => c.id));
      setMore({ base: page.data, rows: [...(mine ? more.rows : []), ...got.claims.filter((c) => !have.has(c.id))], next: got.next });
    } catch (e) { setFailed(e instanceof Error ? e.message : String(e)); }
    finally { setPaging(false); }
  }
  return { rows, next, loading: page.loading && page.first, error: page.error, reload: page.reload, showMore, paging, failed };
}
