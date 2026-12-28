/* Memory — what the assistant knows, as claims, and what it was handed. Six tabs, each an address: Facts (every tier on one page), Suggestions,
 * History, Persona, Notes (the folder's files, `Notes.tsx`) and Import. The head holds "Tidy memory now" (`TidyNow.tsx`) on every tab. The old addresses (`/memory/pinned`, `/people`, `/recent` and the rest) land on Stored; an address
 * that was never a tab says so. The shell holds the totals the head and the tab counts are drawn from, and the one toast, whose Undo reverts
 * the trace of whatever a tab just did. */
import { Suspense, lazy, useCallback, useState } from "react";
import { Navigate, Outlet, Route, Routes, useLocation } from "react-router-dom";

import type { MemoryTotals } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { Button, Page } from "../../kernel/ui/kit";
import { SubNav, type SubNavItem } from "../../kernel/ui/SubNav";
import { Toast } from "../../kernel/ui/Toast";

import { fromOutside, type HeldRead, type Said } from "./context";
import { Refused, Quiet } from "../../kernel/ui/claims/parts";
import { Stored } from "./Stored";
import { TidyNow } from "../../kernel/ui/TidyNow";
import { HEAD, NOT_FOUND, PATH, SAID } from "./words";

const Held = lazy(() => import("./Held"));
const Changes = lazy(() => import("./Changes"));
const Read = lazy(() => import("./Read"));
const Persona = lazy(() => import("./Persona"));
const Import = lazy(() => import("./Import"));
const Notes = lazy(() => import("./Notes"));

/** The six tabs: Facts, Suggestions (the ones to check; its count is amber because it is the one thing here waiting on you), History, Persona, Notes and Import. A tab is an address, so each is a link. `/memory/read` (what a turn read) is the trace's, so it is a page and no tab. */
function tabs(totals: MemoryTotals | null, held: number | undefined): SubNavItem[] {
  return [
    { id: "stored", label: "Facts", to: PATH.stored, badge: totals?.claims, match: (p) => p.replace(/\/+$/, "") === PATH.stored },
    { id: "held", label: "Suggestions", to: PATH.held, badge: held, tone: "signal" },
    { id: "changes", label: "History", to: PATH.changes },
    { id: "persona", label: "Persona", to: PATH.persona },
    { id: "notes", label: "Notes", to: PATH.notes },
    { id: "import", label: "Import", to: PATH.import },
  ];
}

const later = (node: React.ReactNode) => <Suspense fallback={null}>{node}</Suspense>;

/** Every address Memory used to have, and the tab that answers it now. */
const MOVED = ["pinned", "about", "people", "areas", "recent"] as const;

function Shell() {
  const revision = useRevision("memory");
  const [version, setVersion] = useState(0);
  const changed = useCallback(() => setVersion((n) => n + 1), []);
  const totals = useResource<MemoryTotals>(() => api<MemoryTotals>("/memory/totals"), [revision, version]);
  /* SUGGESTIONS COUNTS THE ONES TO CHECK: a line from outside has no Keep, so it is not counted; the server's total stands in when the lines cannot be read. */
  const pending = useResource<HeldRead>(() => api<HeldRead>("/memory/pending"), [revision, version]);
  const lines = pending.data?.held;
  const held = Array.isArray(lines) ? lines.filter((h) => !fromOutside(h)).length : pending.data || pending.error ? totals.data?.held : undefined;
  const [said, setSaid] = useState<Said | null>(null);

  async function undo(trace: string) {
    try {
      await api(`/memory/changes/${encodeURIComponent(trace)}/revert`, { method: "POST" });
      changed();
      setSaid({ text: SAID.undone });
    } catch (e) {
      setSaid({ text: `That could not be undone. ${e instanceof Error ? e.message : String(e)}`, bad: true });
    }
  }
  return (
    <Page title="Memory" tabs={false} subtitle={HEAD.sub} actions={<TidyNow changed={changed} />}>
      <SubNav items={tabs(totals.data, held)} label="memory" />
      <Outlet context={{ totals, version, changed, say: setSaid }} />
      {said && !said.bad ? (
        <Toast key={said.text + (said.trace ?? "")} message={said.text} onGone={() => setSaid(null)} lasts={said.trace || said.undo ? 8000 : undefined}
          action={said.trace || said.undo ? { label: "Undo", run: () => {
            const { trace, undo: own } = said;
            setSaid(null);
            if (own) void Promise.resolve(own()).then(() => setSaid({ text: SAID.undone }));
            else void undo(trace!);
          } } : undefined} />
      ) : null}
      {said?.bad ? <div className="fixed inset-x-4 bottom-6 z-50 mx-auto max-w-xl max-nav:bottom-24"><Refused>{said.text}</Refused></div> : null}
    </Page>
  );
}

function NotFound() {
  const { pathname } = useLocation();
  return (
    <Quiet title={NOT_FOUND(pathname)} hint="Memory has six tabs; they are along the top.">
      <Button to={PATH.stored}>Back to Facts</Button>
    </Quiet>
  );
}

export default function Memory() {
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route index element={<Stored />} />
        <Route path="held" element={later(<Held />)} />
        <Route path="changes" element={later(<Changes />)} />
        <Route path="read" element={later(<Read />)} />
        <Route path="persona" element={later(<Persona />)} />
        <Route path="import" element={later(<Import />)} />
        <Route path="notes" element={later(<Notes />)} />
        {MOVED.map((old) => <Route key={old} path={old} element={<Navigate to={PATH.stored} replace />} />)}
        <Route path="pending" element={<Navigate to={PATH.held} replace />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}
