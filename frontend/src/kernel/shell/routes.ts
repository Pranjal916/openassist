/* Where the shell reaches a surface — the half of the registry that needs React.
 *
 * `ViewMeta` (in `contract/manifest.ts`) is what a surface DECLARES: plain data, no
 * imports, serialisable. `ViewDef` is that plus the component, and it lives here because
 * `ComponentType` is React and `contract/` may not import React. The split is the reason
 * `contract/` can be a published surface at all — see its header.
 *
 * Named sub-routes are `tabs` on the views that own them, so the palette and the tab bar
 * read one list rather than a second table kept in sync with `<Routes>`.
 */
import type { ComponentType } from "react";

import type { ViewMeta } from "../../contract/manifest";

export type { PaneDef, PaneKind, TabDef, ViewMeta } from "../../contract/manifest";

/** A surface, as the shell needs it: what it declares, plus what renders it. */
export type ViewDef = ViewMeta & { Component: ComponentType };

/** Routes that no longer exist. A bookmark, a link in a note or a briefing must land
 *  somewhere real — no dead-end views. Each retired screen lands on the door that now
 *  answers its question.
 *
 *  `/` is a redirect rather than `chat.path = "/"`: `App.tsx` mounts a view at `/` EXACTLY
 *  and everything else as `path/*`, so moving chat to `/` would stop `/chat/:sessionId`
 *  resolving. */
export const REDIRECTS: Record<string, string> = {
  "/home": "/chat",
  "/control": "/chat",
  "/reports": "/chat",
  "/automation": "/tasks",
  "/schedule": "/tasks",
  "/proposals": "/tasks",
  "/traces": "/activity",
  "/ledger": "/activity",
  "/logs": "/activity",
  "/audit": "/activity/audit",
  "/docs": "/settings",
  "/settings/providers": "/models",
  "/settings/policy": "/settings",
  "/settings/usage": "/activity/spends",
  /* The prototype's own address for Add a plugin: the Marketplace here, the Plugins door's second tab and its one add page; Discover was its old name. */
  "/add": "/plugins/marketplace",
  "/discover": "/plugins/marketplace",
  /* History is the one page for every log: the Vault's own audit is its Keys tab. */
  "/vault/audit": "/activity/keys",
};

/** Whole SUBTREES that moved, tail and all. A subtree whose screen is gone lands on the
 *  door that replaced it with its tail dropped — `MovedTo` keeps the tail, so those are
 *  written here only where the tail still means something at the new address. Longest
 *  match wins, and the router decides that rather than this array's order. */
export const MOVED: { from: string; to: string }[] = [
  /* The Agents door's roster is a section of How it works, and an agent's page keeps its name under `/advanced/agents`. */
  { from: "/agents", to: "/advanced/agents" },
];

/** Retired subtrees whose tail means nothing any more: every address under them lands on
 *  the door itself. No row may name a live view path — `tests/retired-routes.test.ts`
 *  enforces that. */
export const RETIRED: { from: string; to: string }[] = [
  { from: "/runs", to: "/activity/runs" },
  { from: "/brains", to: "/memory" },
  { from: "/data", to: "/memory" },
  { from: "/reports", to: "/chat" },
  { from: "/docs", to: "/settings" },
  /* Retired paths land where the question is answered now. The three that never had a room (`/documents`, `/library`, `/dashboard`) land on History. */
  { from: "/documents", to: "/activity" },
  { from: "/library", to: "/activity" },
  { from: "/dashboard", to: "/activity" },
  { from: "/usage", to: "/activity/spends" },
  { from: "/extensions", to: "/plugins" },
  /* The sync's connector is a row of Settings; the longer row wins for everything under it. */
  { from: "/extensions/connector", to: "/settings/security" },
  { from: "/connectors", to: "/plugins" },
  { from: "/skills", to: "/plugins" },
  { from: "/marketplace", to: "/plugins/marketplace" },
];
