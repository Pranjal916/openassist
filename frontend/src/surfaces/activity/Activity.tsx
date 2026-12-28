/* History: the one page for every log, at `/activity`. The head, status line and tabs are `Frame`; each tab is its own address and reloads to itself.
 *
 *   /activity (and /asked, /refused, /plugin/<name>)  Tool calls: one row per call from the gateway's record
 *   /activity/runs, /errors, /task/<name>             Chats and runs: every turn and task run, where a job that failed with no tool call shows
 *   /activity/audit                                   Full record: every call as a sentence, with the record's check
 *   /activity/keys                                    Keys: every time a key was lent, replaced or forgotten (the Vault's own log)
 *   /activity/permissions, /usage, /analyst           what you allowed, what it cost, the nightly check
 *
 * The addresses the old Activity answered (`/spends`, `/tasks`, `/decisions`) land on the tab that now holds what they showed, never on the
 * plain Tool calls. */
import { lazy, Suspense, type ReactElement } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import AnalystTab from "./AnalystTab";
import Audit from "./Audit";
import { Frame } from "./Frame";
import Log from "./Log";
import Permissions from "./Permissions";
import Stream from "./Stream";
import Usage from "./Usage";
import { WAS } from "./words";

const VaultKeys = lazy(() => import("../vault/Vault"));

const inFrame = (body: ReactElement) => <Frame>{body}</Frame>;

export default function Activity() {
  return (
    <Routes>
      <Route index element={inFrame(<Log show="all" />)} />
      <Route path="asked" element={inFrame(<Log show="asked" />)} />
      <Route path="refused" element={inFrame(<Log show="refused" />)} />
      <Route path="plugin/:plugin" element={inFrame(<Log show="all" />)} />
      <Route path="plugin/:plugin/asked" element={inFrame(<Log show="asked" />)} />
      <Route path="plugin/:plugin/refused" element={inFrame(<Log show="refused" />)} />
      <Route path="permissions" element={inFrame(<Permissions />)} />
      <Route path="usage" element={inFrame(<Usage />)} />
      <Route path="analyst" element={inFrame(<AnalystTab />)} />
      <Route path="audit" element={inFrame(<Audit />)} />
      <Route path="keys" element={inFrame(<Suspense fallback={null}><VaultKeys embedded /></Suspense>)} />
      <Route path="agents" element={<Navigate to="/security" replace />} />
      <Route path="runs" element={inFrame(<Stream />)} />
      <Route path="errors" element={inFrame(<Stream />)} />
      <Route path="task/:name" element={inFrame(<Stream />)} />
      {Object.entries(WAS).map(([from, to]) => <Route key={from} path={from} element={<Navigate to={to} replace />} />)}
      <Route path="*" element={<Navigate to="/activity" replace />} />
    </Routes>
  );
}
