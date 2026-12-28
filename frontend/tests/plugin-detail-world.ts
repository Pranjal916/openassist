/* The world a plugin's page reads and writes, in the API's own shapes (`docs/specs/plugins.md`; `tests/api/test_plugins_pages.py` pins the
 * Python side of every key here): `GET /plugins/{name}` and the two PUTs the page makes. Synthetic names throughout. Each test
 * file mocks `api` itself (a `vi.mock` is hoisted per file) and hands the mock here to be wired to one of these worlds. */
import type { Mock } from "vitest";

type Init = { method?: string; body?: unknown };
type Posture = "allow" | "ask" | "off";
type Legs = { private: boolean; untrusted: boolean; exfil: boolean };

export function tool(name: string, direction: "read" | "write" | "send", posture: Posture, over: Record<string, unknown> = {}) {
  const legs: Legs = { private: true, untrusted: false, exfil: false };
  return { name, description: `${name.replaceAll("_", " ")}.`, direction, annotations: {}, posture,
    default_posture: direction === "read" ? "allow" : "ask", legs, ...over };
}

const READS = ["read_text_file", "read_media_file", "read_multiple_files", "list_directory", "list_directory_with_sizes",
  "directory_tree", "search_files", "get_file_info", "list_allowed_directories"];
const WRITES = ["write_file", "edit_file", "create_directory", "move_file"];

const server = (over: Record<string, unknown> = {}) => ({ name: "files", hosts: [], tools_total: 13, tools_allow: 9, tools_ask: 4,
  tools_off: 0, image: { kind: "oci", ref: "mcp/filesystem", digest: "sha256:" + "ab".repeat(32) }, ...over });

/** A low-tier plugin with no host and one folder: nine reads at Allow, four writes at Ask. */
export const FILESYSTEM = {
  name: "filesystem", title: "Filesystem", kind: "mcp_server", version: "1.0.2", source: "checked:filesystem", publisher: "checked",
  checked: true, tier_reason: "checked list", state: "installed", servers: [server()], skills: [], calls_today: 0, last_call_ms: null,
  waiting: 0,
  tools: [...READS.map((n) => tool(n, "read", "allow")), ...WRITES.map((n) => tool(n, "write", "ask"))],
  hosts: [], services: [], secrets: [], capabilities: { memory: "none", files: [{ path: "/data", mode: "rw" }] },
  files: [{ path: "/data", mode: "ro", ceiling: "rw", host_dir: "/Users/example/documents" }],
  tier: { computed: "low", override: null, in_force: "low", reason: "checked list" }, runtime: { wanted: "runc", effective: "runc", listed: ["runc"] }, changes: [],
  pins: { image: "ab".repeat(32), source: "cd".repeat(32), tools: "ef".repeat(32) },
  card: { can: ["read and write /Users/example/documents", "run in its own room"], cant: ["reach any host", "see anything outside that folder"],
    inferred: [], spec_digest: "12".repeat(32) },
};

const hosted = { private: true, untrusted: false, exfil: true };

/** A medium-tier plugin that reaches a host: a read, a send, a destructive write and one tool already Off. */
export const GOOGLE = {
  ...FILESYSTEM, name: "google-workspace", title: "Google Workspace", version: "sha256:0123456789ab", source: "checked:google-workspace",
  servers: [server({ name: "google", hosts: ["gmail.googleapis.com", "www.googleapis.com"], tools_total: 4, tools_allow: 1, tools_ask: 2,
    tools_off: 1 })],
  tools: [
    tool("search_gmail_messages", "read", "allow", { annotations: { readOnlyHint: true }, legs: { private: true, untrusted: true, exfil: true } }),
    tool("send_gmail_message", "send", "ask", { annotations: {}, legs: hosted }),
    tool("delete_calendar_event", "write", "ask", { annotations: { destructiveHint: true }, legs: hosted }),
    tool("create_draft", "write", "off", { legs: hosted }),
  ],
  hosts: ["gmail.googleapis.com", "www.googleapis.com"],
  services: [{ provider: "google", scopes: ["gmail.send"] }],
  secrets: [{ name: "google-token", kind: "oauth", held: true }],
  capabilities: { memory: "none", files: [] }, files: [],
  tier: { computed: "medium", override: null, in_force: "medium", reason: "checked list" },
  card: { can: ["read and write Google as you", "reach gmail.googleapis.com"], cant: ["reach any other host"], inferred: [], spec_digest: "34".repeat(32) },
};

/** What the server answers an Allow on a tool that is not a read, until the owner confirms. */
export const WARNING = { posture: "ask", warning: { reason: "medium: a send tool, from a checked publisher" } };

/** A high tier: every tool at Ask, and a folder the store holds read-only. */
export const HIGH = {
  ...FILESYSTEM, name: "scraper", title: "Scraper", tier: { computed: "high", override: null, in_force: "high", reason: "checked list" },
  tools: [tool("fetch_page", "read", "ask", { default_posture: "ask" })], hosts: ["example.org"],
  files: [{ path: "/data", mode: "ro", ceiling: "rw", host_dir: "/Users/example/documents" }],
};

type Folder = { path: string; host_dir: string; mode?: string };
type Detail = typeof FILESYSTEM;

/** One line of what a removal does, as `GET /plugins/{name}/removal` writes it. */
export type Line = { kind: string; name?: string; says: string };

/** What removing the filesystem plugin does (`core/plugins/app/removal.py` writes each line from fields): a running room, its files, its
 *  image, and the owner's folder and the audit record left alone. */
export const REMOVAL = {
  name: "filesystem", blocked: null as null | { code: string; says: string },
  goes: [
    { kind: "room", name: "0000000000000001", says: "Its running room stops." },
    { kind: "files", name: "filesystem", says: "Its tool settings, and what you allowed it." },
    { kind: "image", name: "abababababab", says: "Its image, unless another install of OpenAssist on this computer may use it." },
  ] as Line[],
  stays: [
    { kind: "audit", says: "Its calls stay in Activity." },
    { kind: "folder", name: "/Users/example/documents", says: "Your files in /Users/example/documents, untouched." },
  ] as Line[],
};

/** The gateway's own audit read for one plugin (`GET /audit?plugin=`): no row, and not truncated. */
export const NO_CALLS = { lines: [] as Record<string, unknown>[], files: [], total: 0, limit: 20, truncated: false,
  counts: { allow: 0, deny: 0, need_approval: 0, hosts: 0 } };

export type World = {
  /** The page as it stands: a PUT that lands changes it, so the page's re-read shows what was written. */
  now: Detail;
  detail: () => Promise<unknown>;
  tool: (name: string, body: { posture: string; confirm?: boolean }) => Promise<unknown>;
  /** `PUT /plugins/{name}/tools {direction, posture}`: the whole direction Off, or what is Off back where it starts. */
  direction: (body: { direction: string; posture: string }) => Promise<unknown>;
  settings: (body: { files: Folder[] }) => Promise<unknown>;
  /** `GET /audit?plugin=…&limit=…`, handed the path it was asked for. */
  audit: (path: string) => Promise<unknown>;
  /** `GET /plugins/{name}/removal`. */
  removal: () => Promise<unknown>;
  /** `DELETE /plugins/{name}`. */
  remove: () => Promise<unknown>;
  /** `GET /spaces`: the installed spaces, none by default. */
  spaces: () => Promise<unknown>;
  /** `GET /rooms`: the rooms that run, none by default. */
  rooms: () => Promise<unknown>;
  /** `PUT /plugins/{name}/switch {on}`: Off writes every tool Off and keeps where each stood, On puts them back. */
  switch: (body: { on?: unknown }) => Promise<unknown>;
  /** `POST /plugins/{name}/restart`: nothing was running, by default. */
  restart: () => Promise<unknown>;
  /** `POST /plugins/{name}/try-now`: a rest was lifted, by default. */
  tryNow: () => Promise<unknown>;
};

/** The server's rule for the switch (`core/plugins/app/postures.switch_off`, `switch_on`): Off keeps each tool's posture and writes them all Off; On puts the kept ones back (a plugin
 *  that was never switched Off has none, and its Off tools come back at Ask). The answer is the tools that moved and, for an Off, nothing about rooms in a world with none. */
function switched(now: Detail, kept: Map<string, Posture>, body: { on?: unknown }) {
  if (typeof body.on !== "boolean") return Promise.reject(Object.assign(new Error("on is true or false"), { status: 400 }));
  const moved: Record<string, Posture> = {};
  if (!body.on) {
    for (const t of now.tools) {
      kept.set(t.name, t.posture);
      if (t.posture !== "off") moved[t.name] = "off";
    }
  } else {
    for (const t of now.tools) {
      const back = kept.get(t.name) ?? (t.posture === "off" ? "ask" : t.posture);
      if (back !== t.posture) moved[t.name] = back;
    }
    kept.clear();
  }
  for (const t of now.tools) if (t.name in moved) t.posture = moved[t.name]!;
  return Promise.resolve({ on: body.on, tools: moved, says: "" });
}

/** The server's rule for an Allow: a tool that is not a read answers the warning until `confirm: true`. */
function flip(now: Detail, name: string, body: { posture: string; confirm?: boolean }) {
  const found = now.tools.find((t) => t.name === name);
  if (!found) return Promise.reject(Object.assign(new Error("no tool by that name"), { status: 404 }));
  if (body.posture === "allow" && found.direction !== "read" && body.confirm !== true) return Promise.resolve({ ...WARNING, posture: found.posture });
  found.posture = body.posture as Posture;
  return Promise.resolve({ posture: body.posture });
}

/** The server's rule for a whole direction (`core/plugins/app/postures.set_group`): `off` turns every tool of it that is not Off to Off, `default`
 *  puts only those that are Off back on at Ask (never at the Allow a read starts at), and the answer names the tools that moved. Allow is not a word it knows. */
function sweep(now: Detail, body: { direction: string; posture: string }) {
  if (body.posture !== "off" && body.posture !== "default") return Promise.reject(Object.assign(new Error("posture is off or default"), { status: 400 }));
  const moved: Record<string, Posture> = {};
  for (const t of now.tools.filter((x) => x.direction === body.direction)) {
    if (body.posture === "off" && t.posture !== "off") moved[t.name] = "off";
    if (body.posture === "default" && t.posture === "off") moved[t.name] = "ask";
  }
  for (const t of now.tools) if (t.name in moved) t.posture = moved[t.name]!;
  return Promise.resolve({ direction: body.direction, tools: moved });
}

/** Wires the mocked `api` to a world that behaves as the API does. `over` replaces one of its answers, to refuse or to hang. */
export function serve(api: Mock, base: Detail = FILESYSTEM, over: Partial<Omit<World, "now">> = {}): World {
  const now = structuredClone(base);
  const kept = new Map<string, Posture>();
  const world: World = {
    now,
    /* The page carries `on`, as the server's read does: false while every tool of it is Off. */
    detail: () => Promise.resolve(structuredClone({ ...now, on: now.tools.some((t) => t.posture !== "off") })),
    tool: (name, body) => flip(now, name, body),
    direction: (body) => sweep(now, body),
    settings: (body) => {
      const kept = body.files.map((f) => {
        const ceiling = now.files.find((x) => x.path === f.path)?.ceiling ?? "rw";
        return { path: f.path, host_dir: f.host_dir, mode: f.mode ?? ceiling, ceiling };
      });
      now.files = kept as never;
      return Promise.resolve({ files: kept });
    },
    audit: () => Promise.resolve(structuredClone(NO_CALLS)),
    removal: () => Promise.resolve(structuredClone({ ...REMOVAL, name: now.name })),
    remove: () => Promise.resolve({ removed: true, name: now.name, goes: REMOVAL.goes, stays: REMOVAL.stays, left: [] }),
    spaces: () => Promise.resolve([]),
    rooms: () => Promise.resolve([]),
    switch: (body) => switched(now, kept, body),
    restart: () => Promise.resolve({ stopped: 0, busy: 0, says: "" }),
    tryNow: () => Promise.resolve({ lifted: true }),
    ...over,
  };
  api.mockImplementation((path: string, init?: Init) => {
    if (init?.method === "PUT" && path.endsWith("/switch")) return world.switch(init.body as never);
    if (init?.method === "POST" && path.endsWith("/restart")) return world.restart();
    if (init?.method === "POST" && path.endsWith("/try-now")) return world.tryNow();
    if (init?.method === "PUT" && path.endsWith("/settings")) return world.settings(init.body as never);
    if (init?.method === "PUT" && path.endsWith("/tools")) return world.direction(init.body as never);
    if (init?.method === "PUT") return world.tool(decodeURIComponent(path.split("/tools/")[1] ?? ""), init.body as never);
    if (init?.method === "DELETE") return world.remove();
    if (path.startsWith("/audit")) return world.audit(path);
    if (path.endsWith("/removal")) return world.removal();
    if (path === "/plugins") return Promise.resolve([]);
    if (path === "/spaces") return world.spaces();
    if (path === "/rooms") return world.rooms();
    if (/^\/plugins\/[^/]+$/.test(path)) return world.detail();
    return Promise.resolve({});
  });
  return world;
}

export const puts = (api: Mock) => api.mock.calls.filter(([, init]) => (init as Init | undefined)?.method === "PUT");
export const posts = (api: Mock) => api.mock.calls.filter(([, init]) => (init as Init | undefined)?.method === "POST");
export const deletes = (api: Mock) => api.mock.calls.filter(([, init]) => (init as Init | undefined)?.method === "DELETE");
