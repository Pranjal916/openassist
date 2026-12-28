/* THE INSPECTOR'S SUBAGENT TREE: one turn's background tasks as an n8n-style indent
 * spanning tree. The same `GET /runs/{id}/subagents` data `WatchTree` draws as a layered
 * graph, laid out as nested rows so it fits a narrow panel — the prototype's "Subagents"
 * tab. Nesting follows `parent_trace_id`; a node whose parent is absent from the payload
 * (a retry's `escalated_from` sibling, a task that started before the fetch) roots at the
 * turn rather than vanishing. A node is a real `<button>`; picking one opens its I/O below
 * through `WatchDetail` — asked, thinking, calls — the same detail the watch view shows,
 * so the two cannot disagree about a task. No invented activity: a turn that started no
 * task says so.
 */
import { useMemo, useState } from "react";

import type { SubagentNode, SubagentTree as Tree } from "../../contract/wire";

type HeavyGroup = NonNullable<Tree["groups"]>[number];
import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import type { Tone } from "../../kernel/ui/kit";
import { Loaded } from "../../kernel/ui/State";
import { compact } from "../../kernel/ui/metrics";
import { WatchDetail } from "./WatchDetail";
import { statusTone, statusWords } from "./subagentwords";
import { seconds } from "./Timeline";

type Branch = { node: SubagentNode; children: Branch[]; deeper: number };

/** The dot's hue, from the same four-hue rule as the watch tree: amber only for the one
 *  state that needs the owner, red for a task that ended without its answer. */
function dotClass(tone: Tone): string {
  switch (tone) {
    case "signal": return "text-signal";
    case "stop": return "text-stop";
    case "here": return "text-here";
    case "sent": return "text-sent";
    default: return "text-fg-dim";
  }
}

function duration(node: SubagentNode): string {
  if (node.started == null) return "";
  const end = node.ended ?? Date.now();
  return seconds(end - node.started);
}

function NodeRow({ node, name, picked, onPick }: {
  node: SubagentNode; name: string; picked: boolean; onPick: () => void;
}) {
  const words = statusWords(node.status);
  const when = duration(node);
  return (
    <button type="button" onClick={onPick} aria-expanded={picked}
      aria-label={`${name}, ${words}${when ? `, ${when}` : ""}`}
      data-testid="subagent-node"
      className={`flex w-full items-baseline gap-2 rounded-lg border bg-transparent px-3 py-2
                  text-left cursor-pointer
                  ${picked ? "border-line-hi bg-surface-2" : "border-transparent hover:bg-surface-2"}`}>
      <span aria-hidden="true"
        className={`inline-block size-1.5 shrink-0 translate-y-[-1px] rounded-full
                    bg-current ${dotClass(statusTone(node.status))}`} />
      <span className="min-w-0 flex-1 truncate text-fg text-sm">{name}</span>
      <span className="shrink-0 font-mono text-meta tnum text-fg-dimmer">
        {words}{when ? ` · ${when}` : ""}
      </span>
    </button>
  );
}

/** A HEAVY GROUP: one node over the helpers its one call started, with what the group has spent of its cap. Its helpers are the
 *  ordinary nodes below it, each named by its angle; nothing about them is hidden. One model for all is said, since then the helpers
 *  differ only by angle. */
function GroupNode({ group, members, depth, pickedId, onPick }: {
  group: HeavyGroup; members: Branch[]; depth: number; pickedId: string | null; onPick: (node: SubagentNode) => void;
}) {
  const models = new Set(members.map((m) => m.node.model).filter(Boolean));
  const one = models.size === 1 ? [...models][0] : null;
  return (
    <div data-testid="heavy-group">
      <p className="m-0 px-3 py-1 font-mono text-meta text-fg-dim">
        Heavy · {members.length} helpers · {compact(group.units)} of {compact(group.cap)} units
        {one ? ` · ${members.length} passes on ${one}` : ""}
      </p>
      <div className="space-y-0.5 border-l border-line pl-3 ml-[5px]">
        {members.map((child) => (
          <TreeBranch key={child.node.trace_id} branch={child} depth={depth} pickedId={pickedId} onPick={onPick}
            name={`${group.helpers[child.node.trace_id] || "helper"} · ${child.node.model || "model not yet known"}`} />
        ))}
      </div>
    </div>
  );
}

function TreeBranch({ branch, depth, pickedId, onPick, groups = [], name: named }: {
  branch: Branch; depth: number; pickedId: string | null;
  onPick: (node: SubagentNode) => void; groups?: HeavyGroup[]; name?: string;
}) {
  const name = named ?? (depth === 0 ? "agent · main" : branch.node.title || "a background task");
  const grouped = new Map(groups.map((g) => [g, branch.children.filter((c) => c.node.trace_id in g.helpers)]));
  const single = branch.children.filter((c) => !groups.some((g) => c.node.trace_id in g.helpers));
  return (
    <div>
      <NodeRow node={branch.node} name={name}
        picked={pickedId === branch.node.trace_id} onPick={() => onPick(branch.node)} />
      {branch.children.length || branch.deeper ? (
        <div className="mt-0.5 space-y-0.5 border-l border-line pl-3 ml-[5px]">
          {[...grouped].filter(([, members]) => members.length).map(([group, members]) => (
            <GroupNode key={group.id} group={group} members={members} depth={depth + 1} pickedId={pickedId} onPick={onPick} />
          ))}
          {single.map((child) => (
            <TreeBranch key={child.node.trace_id} branch={child} depth={depth + 1}
              pickedId={pickedId} onPick={onPick} />
          ))}
          {branch.deeper ? (
            <p className="m-0 font-mono text-meta text-fg-dimmer">+{branch.deeper} deeper</p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

export default function SubagentTree({ traceId }: { traceId: string }) {
  const tree = useResource(
    () => api<Tree>(`/runs/${encodeURIComponent(traceId)}/subagents`), [traceId]);
  const [pickedId, setPickedId] = useState<string | null>(null);

  const nested = useMemo((): { root: Branch; tree: Tree } | null => {
    const data = tree.data;
    if (!data) return null;
    const byId = new Map<string, SubagentNode>([[data.root.trace_id, data.root]]);
    for (const node of data.subagents) byId.set(node.trace_id, node);
    const kids = new Map<string, SubagentNode[]>();
    for (const node of data.subagents) {
      const parent = node.parent_trace_id && byId.has(node.parent_trace_id)
        ? node.parent_trace_id : data.root.trace_id;
      const list = kids.get(parent) || [];
      list.push(node);
      kids.set(parent, list);
    }
    const below = (node: SubagentNode): number =>
      (kids.get(node.trace_id) || []).reduce((n, child) => n + 1 + below(child), 0);
    const cut = (depth: number): boolean => depth >= data.depth_max;
    const build = (node: SubagentNode, depth: number): Branch => ({
      node,
      // A chain deeper than the server's bound is a runaway, not a tree; the cut is drawn as
      // `deeper`, and the one `cut` decides both so the marker and the cut cannot disagree.
      children: cut(depth) ? [] : (kids.get(node.trace_id) || [])
        .map((child) => build(child, depth + 1)),
      deeper: cut(depth) ? below(node) : 0,
    });
    return { root: build(data.root, 0), tree: data };
  }, [tree.data]);

  const picked: SubagentNode | null = useMemo(() => {
    if (!nested || !pickedId) return null;
    const walk = (branch: Branch): SubagentNode | null => {
      if (branch.node.trace_id === pickedId) return branch.node;
      for (const child of branch.children) {
        const found = walk(child);
        if (found) return found;
      }
      return null;
    };
    return walk(nested.root);
  }, [nested, pickedId]);

  return (
    <Loaded resource={tree}
      isEmpty={(data) => data.subagents.length === 0}
      empty={{
        title: "No background tasks",
        hint: "This turn worked alone — nothing was handed to a second assistant.",
      }}>
      {(data) => nested ? (
        <div data-testid="subagent-tree">
          <TreeBranch branch={nested.root} depth={0} pickedId={pickedId} groups={data.groups ?? []}
            onPick={(node) => setPickedId((id) => id === node.trace_id ? null : node.trace_id)} />
          {picked ? (
            <div className="mt-3">
              <p className="m-0 mb-1 font-mono text-meta uppercase tracking-widest
                            text-fg-dimmer">Node I/O</p>
              <WatchDetail node={picked}
                isRoot={picked.trace_id === data.root.trace_id}
                name={picked.trace_id === data.root.trace_id
                  ? "agent · main" : picked.title || "a background task"} />
            </div>
          ) : null}
        </div>
      ) : null}
    </Loaded>
  );
}
