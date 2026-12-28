/* WHAT A CONVERSATION STARTED, as one read: the forks made from it, the background tasks its turns started and the nights of the standing tasks it made
 * (`GET /sessions/{id}/children`, `core/sessions/rail.children`). The head's Watch count, the answers' fork blocks and the Watch page all
 * read it through here, so a task that starts or ends moves every one of them together. Asked again when the `runs`, `sessions` or
 * `approvals` revision moves, which is when any of it can have changed.
 */
import { api } from "../../kernel/lib/api";
import { useRevision } from "../../kernel/lib/stream";
import { useResource, type Resource } from "../../kernel/lib/useResource";

import type { Task, TaskRun } from "../../kernel/lib/turntypes";

import type { Fork } from "./Forks";

export type { Task, TaskRun };

export type Children = { forks: Fork[]; tasks: Task[]; task_runs: TaskRun[] };

const NONE: Children = { forks: [], tasks: [], task_runs: [] };

/** Both lists, empty for a conversation not made yet. A read that fails is `error`, never an empty list. */
export function useChildren(session: string | undefined): Resource<Children> {
  const runs = useRevision("runs");
  const sessions = useRevision("sessions");
  const cards = useRevision("approvals");
  return useResource<Children>(
    () => (session
      ? api<Partial<Children>>(`/sessions/${encodeURIComponent(session)}/children`)
        .then((found) => ({ forks: Array.isArray(found.forks) ? found.forks : [], tasks: Array.isArray(found.tasks) ? found.tasks : [],
                            task_runs: Array.isArray(found.task_runs) ? found.task_runs : [] }))
      : Promise.resolve(NONE)),
    [session, runs, sessions, cards]);
}
