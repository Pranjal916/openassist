/* WHAT THE NIGHT PARKED, as a page that draws morning cards reads it: the sentinel's own list (`GET /parked`) and the queue (`GET /approvals`),
 * which supplies the fingerprint a tap goes back with. Each is asked again when its own revision moves, never on a timer: a tap, a deny, a lapse
 * and a task's end move the approvals revision, and a task's end moves the runs one. */
import type { ParkedRead } from "../../contract/wire";
import { api } from "./api";
import type { Approval } from "./approvaltypes";
import { useRevision } from "./stream";
import { useResource, type Resource } from "./useResource";

export const PARKED_READ = "/parked";

export function useParked(): { parked: Resource<ParkedRead>; approvals: Resource<Approval[]> } {
  const approvalsRev = useRevision("approvals");
  const runsRev = useRevision("runs");
  return {
    parked: useResource<ParkedRead>(() => api<ParkedRead>(PARKED_READ), [approvalsRev, runsRev]),
    approvals: useResource<Approval[]>(() => api<Approval[]>("/approvals"), [approvalsRev]),
  };
}
