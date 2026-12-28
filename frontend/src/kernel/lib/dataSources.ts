/* Which surfaces run on live data. A surface not named here reads "mock", and the rail draws
 * no door for it: a page that LOOKS finished while its data is dumb is a trap.
 */
export type DataSource = "live" | "partial" | "mock";

export const DATA_SOURCE: Record<string, DataSource> = {
  overview: "live", // GET /overview/live: spans, runs, rooms, hosts and the day's figures, all read from the store
  today: "live",
  chat: "live",
  approvals: "live", // the held-call queue and its decisions
  spaces: "live", // GET /spaces, /spaces/{name} and /spaces/{name}/blocks
  memory: "live", // notes, search, curate, and changes all hit live routes
  tasks: "partial", // cron CRUD live; model/tools/budget/retry/approval levers are mock-shaped
  plugins: "live", // GET /plugins, GET /plugins/checked and the install job
  vault: "live", // GET /vault relays hostd's metadata: names, kinds, scopes, never values
  usage: "live",
  activity: "live",
  models: "live", // GET /providers, /models/roles and /ledger; levers written through PUT /settings
  advanced: "live", // cards that link to pages built on live reads
  settings: "partial", // registry-driven settings live; proactive/voice/web toggles are contract-only
};

export function sourceOf(surfaceId: string): DataSource {
  return DATA_SOURCE[surfaceId] ?? "mock";
}
