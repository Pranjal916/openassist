/* The names that have a live claim: `GET /memory/areas` answers `{areas}` and `/memory/people`
 * answers `{people}`, so the route's word is also the key of its answer. The rows are read again on
 * a memory change, since a claim moved or a confirmation made elsewhere moves a count and an
 * area's banner; the reread is one GROUP BY. */
import type { RosterEntry } from "../../../contract/wire";
import { api } from "../../lib/api";
import { useRevision } from "../../lib/stream";
import { useResource, type Resource } from "../../lib/useResource";

export type Kind = "area" | "person";
export const WHERE: Record<Kind, "areas" | "people"> = { area: "areas", person: "people" };

/** One kind per instance: the caller keys it by `kind`, so the rows kept below are never another
 *  kind's. */
export function useRoster(kind: Kind): Resource<RosterEntry[]> {
  const revision = useRevision("memory");
  const roster = useResource<RosterEntry[]>(
    () => api<Record<string, RosterEntry[]>>(`/memory/${WHERE[kind]}`).then((r) => r[WHERE[kind]] ?? []),
    [kind, revision]);
  // A reread that fails keeps the rows it has. They are the context of the claim list under them,
  // which says for itself when it cannot read; an error here would replace that list, and any
  // edit open in it, with a failure box. The first read still fails loudly.
  return roster.data && roster.error ? { ...roster, error: null, notFound: false } : roster;
}
