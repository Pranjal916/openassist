/* A CHILD TASK'S MARK (spec `chat.child`): the "child · T3′" badge, beside it the scope it was
 * narrowed to and the box it ran in, and "read web or plugin text" once it read some. Drawn by the Watch
 * detail and the trace row's detail — both lazy chunks, so none of it is in the first screen.
 * An ended child is dimmed. `scope` is left out where the read has none to give (an older door);
 * `null` is a child that kept its parent's. */
import type { ReactNode } from "react";

import { READ_OUTSIDE } from "../../kernel/lib/outside";
import { Pill } from "../../kernel/ui/kit";
import WhereChip from "../../kernel/ui/WhereChip";
import type { SubagentNode } from "../../contract/wire";

/** What a child was given, in words. A name the policy defines but the checkpoint could not give
 *  (`name` empty) is unreadable, which is not the same as a scope the policy dropped. */
export function scopeWords(scope: SubagentNode["scope"]): string {
  if (!scope) return "the parent's scope, unchanged";
  if (scope.known === false) {
    return scope.name ? `scope ${scope.name}: not in the policy, no tools`
      : "scope unreadable, no tools";
  }
  return `scope ${scope.name}: ${scope.tools.length} of ${scope.of} tools`;
}

export function ChildMark({ scope, box, outside, ended, testId, className = "", children }: {
  scope?: SubagentNode["scope"]; box?: string | null; outside?: boolean; ended?: boolean;
  testId?: string; className?: string; children?: ReactNode;
}) {
  return (
    <div data-spec="chat.child" data-testid={testId} data-ended={ended ? "" : undefined}
      className={`flex flex-wrap items-center gap-x-2 gap-y-1 text-meta text-fg-dim
                  ${ended ? "opacity-75" : ""} ${className}`}>
      <Pill>child · T3′</Pill>
      {children}
      {scope === undefined ? null : <span>{scopeWords(scope)}</span>}
      {box ? <WhereChip box={box} /> : null}
      {outside ? <Pill tone="signal">{READ_OUTSIDE}</Pill> : null}
    </div>
  );
}
