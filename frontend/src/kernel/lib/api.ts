/* The one API client. Prefix is fixed: there is no way to call anything but /api/v1
 * through it, which is the point — the UI's entire contract with the backend is that
 * surface plus the SSE stream, and a component that could reach past it would be a
 * second pipeline. */
import { declaredAttribution } from "./attribution";
import { askPresence, PRESENCE_CODES, withPresence } from "./presence";

export const API_BASE = "/api/v1";
export const EVENT_STREAM = "/events/stream";

export class ApiError extends Error {
  status: number;
  /** The server's own `error` code, when the flattened `{error, detail, hint}` shape carried
   *  one — absent for plain text, or a status a caller reads by number alone. `message` is
   *  already the sentence a screen can show; this is for a caller that has to tell TWO
   *  machine-readable outcomes apart under the SAME status code, which the status alone
   *  cannot do — a 409 that means "somebody already decided this" and a 409 that means "ask
   *  again in a moment" are both 409. */
  code?: string;
  /** The owner cancelled the password sheet this refusal asked through (`api()`): `message` is the act it named, and every page says "Not saved: " it. */
  declined?: boolean;
  constructor(status: number, detail: string, code?: string) {
    super(detail || `HTTP ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

// EVERY FETCH IN THIS FILE FAILS LOUDLY INSTEAD OF HANGING FOREVER. A request queued behind
// a saturated connection pool would otherwise sit forever: no error, no retry, no spinner,
// while `/api/health` answers in 2ms to anyone who could reach it. `api()` bounds the WHOLE
// call; `subscribe`/`stream`/`follow` bound only the wait for a `Response` to arrive, because
// once a stream is open it runs for as long as its work does — a chat turn can take
// minutes, the live stream the life of the tab.
//
// WHO DISARMS THE TIMER is the rule, not a second timeout. A timer cleared as soon as HEADERS
// arrive leaves a server that then stalls the body hanging `api()` forever, silently, so
// `_connectedFetch` hands back a `disarm()` closure instead. `api()` disarms only after
// `response.json()`/`.text()` settles: aborting the signal once a `Response` exists still
// errors the body's `ReadableStream`, so the body read rejects with the same `TimeoutError`
// that `_isTimeout` recognises.
const TIMEOUT_MS = 20_000;

function _isTimeout(error: unknown): boolean {
  return error instanceof DOMException && error.name === "TimeoutError";
}

/** A session that has ended sends the browser back to the way in, once.
 *
 *  A cookie expires, and a password change revokes it on purpose, so a perfectly good tab
 *  can start answering 401 while somebody is reading it; without this every view renders
 *  its raw error text with no route back to a sign-in screen.
 *
 *  `location.assign` rather than a router navigation, because the sign-in page is served
 *  by the door and not by this bundle, so the browser has to leave. Once, because several
 *  requests fail together on one expiry and a loop of navigations is worse than the screen
 *  it replaces.
 *
 *  **NOT IN `vite dev`.** The dev server proxies `/api` and `/app/static` and deliberately
 *  does not proxy `/app` — its own fallback serves the app there. So navigating to `/app`
 *  from a dev page returns the same bundle, which boots, calls, gets the same 401, and
 *  navigates again: a reload loop where production gets a sign-in screen. In dev the
 *  refusal is said once, in the console, naming the variable that fixes it.
 *  `import.meta.env.PROD` is replaced at build time, so the branch is not in a shipped
 *  bundle at all. */
let leaving = false;

function _signedOut(): void {
  if (leaving || typeof window === "undefined") return;
  leaving = true;
  if (!import.meta.env.PROD) {
    console.error(
      "signed out: the door refused this request. `vite dev` does not serve the sign-in "
      + "page, so nothing is going to navigate. Set VITE_OPENASSIST_TOKEN and restart.",
    );
    return;
  }
  /* Back to the page that was open once signed in again: the server re-checks `next` and keeps only an address under `/app` (`core/surfaces/ui.safe_next`). */
  window.location.assign(signInAgain(window.location.pathname ?? "", window.location.search ?? ""));
}

/** The sign-in address that returns to `pathname`+`search` afterwards. */
export function signInAgain(pathname: string, search: string): string {
  const here = pathname + search;
  return here.startsWith("/app/") ? `/app?next=${encodeURIComponent(here)}` : "/app";
}

type Connected = { response: Response; disarm: () => void };

/** `fetch`, with a timer that stays armed until the CALLER disarms it — connect-phase-only
 *  for `subscribe`/`stream`/`follow` (they call `disarm()` right after `.ok`), whole-call
 *  for `api()` (it disarms only after the body finishes). Shared by all four — the one
 *  place this logic is wrong, not four. */
async function _connectedFetch(
  url: string, init: RequestInit, patienceMs: number = TIMEOUT_MS,
): Promise<Connected> {
  const timeout = new AbortController();
  const timer = setTimeout(
    () => timeout.abort(new DOMException(`no response within ${patienceMs}ms`, "TimeoutError")),
    patienceMs);
  const disarm = () => clearTimeout(timer);
  const signal = init.signal ? AbortSignal.any([init.signal, timeout.signal]) : timeout.signal;
  try {
    // AFTER THE SPREAD, because `api()` forwards caller options through `...rest` and a
    // caller must not be able to turn the credential off by passing `credentials`.
    const response = await fetch(url, { ...init, signal, credentials: "same-origin" });
    return { response, disarm };
  } catch (error) {
    disarm();
    if (_isTimeout(error)) throw new ApiError(0, `no response within ${patienceMs / 1000}s`);
    throw error;
  }
}

/** The id of the shell's JSON block (`core/surfaces/ui.py: BOOT_ID`). The name and the avatar arrive as DATA, read with `JSON.parse`, and never as a
 *  script: no inline script on the page carries a value from the server, so the CSP needs no nonce. */
export const BOOT_ID = "oa-boot";

function boot(key: "name" | "avatar"): string | undefined {
  if (typeof document === "undefined") return undefined;
  try {
    const value: unknown = JSON.parse(document.getElementById(BOOT_ID)?.textContent ?? "null")?.[key];
    return typeof value === "string" && value ? value : undefined;
  } catch {
    return undefined;
  }
}

/** What the assistant calls itself, stamped into the shell by `core/surfaces/ui.py`.
 *
 *  READ AT BOOT rather than fetched: the composer's placeholder is on the first
 *  screen, and a name that arrives a paint later reads as the product correcting itself.
 *  Changing the setting takes effect on the next load, which is what the settings row
 *  says it does. The fallback is the same word the server defaults to. */
export function assistantName(): string {
  return boot("name") ?? "Assistant";
}

/** Which mark stands for the assistant: `mark`, `initial` or `glyph`. Stamped beside the
 *  name, so a change shows on the next load. */
export function assistantAvatar(): string {
  return boot("avatar") ?? "mark";
}

/** The headers every call carries. **No credential is one of them.**
 *
 *  The browser signs in at `/app` and carries a session cookie the door accepts on
 *  every route the bearer opens. The cookie rides on `credentials: "same-origin"` in
 *  `_connectedFetch` — which is `fetch`'s default, and the option is written out so
 *  the next reader does not have to know the default to see why this works. */
export function authHeaders(extra?: HeadersInit): HeadersInit {
  /* A DRIVEN BROWSER SAYS SO on every call (`core/sessions/automation.py`, HEADER): the owner's memory routes then write nothing for it. */
  const machine: Record<string, string> = declaredAttribution() === "test_poke" ? { "X-OpenAssist-Automation": "test_poke" } : {};
  return { "Content-Type": "application/json", ...machine, ...extra };
}

/** The most of a server's own sentence an error carries: enough for a fix with its steps (`core/inference/ollama_reach.py`), short of a dumped body. */
export const SAID_MAX = 600;

/** The refusal a non-2xx answer is, as one `ApiError` carrying the server's own sentence.
 *  Shared by `api()` and `download()` so a refused call reads the same on both. */
async function _refusal(response: Response): Promise<ApiError> {
  // The server's own hint if it sent one. A dashboard that renders "HTTP 409" has
  // thrown away the sentence someone wrote explaining what to do instead. The server
  // flattens every error to one top-level shape — {error, detail, hint} — and the
  // hint is the sentence written for exactly this moment, so it leads.
  let detail = "";
  let code: string | undefined;
  try {
    const text = await response.text();
    try {
      const parsed = JSON.parse(text);
      detail = parsed.hint || parsed.detail || parsed.error || text;
      // THE CODE, KEPT SEPARATE FROM THE SENTENCE: `detail` falls back to `parsed.error`, so
      // the code and the words can be the same value, and a caller that must tell two
      // outcomes apart under one status cannot match on a sentence that varies with the
      // server's wording.
      if (typeof parsed?.error === "string") code = parsed.error;
    } catch { detail = text; }
  } catch { detail = ""; }
  if (response.status === 401) _signedOut();
  return new ApiError(response.status, String(detail).slice(0, SAID_MAX), code);
}

type Options = Omit<RequestInit, "body"> & { body?: unknown;
  /** `false` for a caller that asks for the password itself (an approval card): a `presence_required` refusal is thrown to it as is. */
  presence?: false;
  /** How long the whole call may take, for the one call that waits on a plugin's room (a tool's Test); `TIMEOUT_MS` otherwise. */
  patienceMs?: number;
  /** The ONE user action this request is part of (`oneAction`): a password typed for one of its requests is sent with the others. */
  action?: OneAction };

/** ONE ACTION, ONE PROMPT (the server keeps no window): the requests one press sends together share the password the first of them asked for. It lives in
 *  this object only, which the caller makes for the press and drops when the press settles; nothing is stored, and a wrong one is forgotten at once. */
export type OneAction = { password?: string | null; turn?: Promise<void> | null; declined?: boolean };

export const oneAction = (): OneAction => ({});

/** Forget an action's password: call when the press settles. */
export const endAction = (action: OneAction): void => { action.password = null; action.turn = null; action.declined = false; };

/** Every call. `body` is serialised here so no caller can forget and send `[object Object]`.
 *
 *  Bounded end to end at `TIMEOUT_MS`: this is a document fetch, meant to be quick, so
 *  unlike the streaming entry points below the timer stays armed through the body read
 *  too. */
export async function api<T = unknown>(path: string, opts: Options = {}): Promise<T> {
  const { presence, action: one, ...once } = opts;
  const plain = Object.keys(once).every((key) => key === "method") && (once.method ?? "GET") === "GET";
  if (!plain) readsMoved();
  try {
    return await (plain ? _joined<T>(path) : _api<T>(path, once).finally(readsMoved));
  } catch (error) {
    /* A ROUTE THAT LOOSENS asks for the owner's password (`lib/presence.ts`): asked here, and the same request is sent once more
       with it, until it lands, the owner cancels, or the server says something else. */
    if (presence === false || !(error instanceof ApiError) || error.code !== "presence_required") throw error;
    /* THE ACT, IN THE SERVER'S WORDS: the refusal names it, and the sheet draws that and nothing the page supplied. */
    const action = error.message;
    const declined = Object.assign(new ApiError(error.status, action, error.code), { declined: true });
    const proving = async (): Promise<T> => {
      let said: string | null = null;
      for (;;) {
        if (one?.declined) throw declined;
        const password = one?.password ?? await askPresence({ action, said });
        if (password === null) {
          if (one) one.declined = true;
          throw declined;
        }
        try {
          const done = await _api<T>(path, withPresence(once, password));
          if (one) one.password = password;
          return done;
        } catch (again) {
          if (one) one.password = null;
          if (!(again instanceof ApiError) || !PRESENCE_CODES.has(again.code ?? "")) throw again;
          said = again.message;
        }
      }
    };
    if (!one) return proving();
    /* THE REQUESTS OF ONE ACTION PROVE IN TURN: the next waits until the one before has landed or given up, then sends the password that
       landed. So a wrong password is sent once (one count toward the lockout) and one sheet is open at a time. */
    const turn = (one.turn ?? Promise.resolve()).then(proving);
    one.turn = turn.then(() => undefined, () => undefined);
    return turn;
  }
}

/* ONE PLAIN READ OF A PATH IN FLIGHT AT A TIME: a chat's first paint asked `GET /approvals` many times at once, the door served them
   in turn, and on a busy box the card waited behind its own copies. A plain GET joins a read of the same path already on its way, unless
   something may have changed since it left: a revision frame (`readsMoved`, from the stream) or a write from this tab. Each caller is handed its own
   copy, so none can change what another reads. */
const reading = new Map<string, { epoch: number; answer: Promise<unknown> }>();
let readEpoch = 0;

/** A revision moved or this tab wrote: a read already on its way may be older than the change, so the next one goes out on its own. */
export function readsMoved(): void { readEpoch += 1; }

function _joined<T>(path: string): Promise<T> {
  let entry = reading.get(path);
  if (!entry || entry.epoch !== readEpoch) {
    const answer = _api<unknown>(path, {});
    const mine = { epoch: readEpoch, answer };
    entry = mine;
    reading.set(path, mine);
    const done = () => { if (reading.get(path) === mine) reading.delete(path); };
    answer.then(done, done);
  }
  return entry.answer.then((value) => (value == null ? value : JSON.parse(JSON.stringify(value))) as T);
}

async function _api<T>(path: string, opts: Options): Promise<T> {
  const { body, headers, patienceMs = TIMEOUT_MS, ...rest } = opts;
  /* THE REPLAY SHIM (dev only). The harness stages a paused turn with no backend behind it,
     so the decide POST an approval tap makes has nothing to land on — the card would read
     the refused connection as a failed tap and offer the buttons back. Double-gated: `DEV`
     is false in production builds, and the `replay=` param is only ever set by the dev
     harness. */
  if (import.meta.env.DEV && typeof window !== "undefined"
      && typeof window.location?.search === "string"
      && window.location.search.includes("replay=")
      && (rest.method ?? "GET") === "POST"
      && /^\/approvals\/\d+\/decide$/.test(path)) {
    const id = Number(path.split("/")[2]);
    /* `&decide=fail`: the door does not answer, so the tap did not land and the card is drawn again with its verbs (the browser proof of that path). */
    if (window.location.search.includes("decide=fail")) throw new ApiError(500, "the door did not answer");
    const decision = (body as { decision?: string } | undefined)?.decision ?? "approve";
    return {
      id, decision: decision === "deny" ? "denied" : "approved", resumed: true,
      trace_id: "replay-trace-01", output: null, note: null, error: null,
    } as T;
  }
  let response: Response;
  let disarm: () => void;
  try {
    ({ response, disarm } = await _connectedFetch(API_BASE + path, {
      ...rest,
      headers: authHeaders(headers),
      body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
    }, patienceMs));
  } catch (error) {
    // `status === 0` is `_connectedFetch`'s own signature for "timed out with no response
    // at all" — the one case worth a document-fetch-specific message over its generic one.
    if (error instanceof ApiError && error.status === 0) {
      throw new ApiError(0, `timed out after ${patienceMs / 1000}s — a saturated connection `
        + `pool is the usual cause. Try closing other tabs and reloading.`);
    }
    throw error;
  }

  try {
    if (!response.ok) throw await _refusal(response);
    return response.status === 204 ? (null as T) : ((await response.json()) as T);
  } catch (error) {
    // The body stalled after headers arrived — the timer is still armed (it was never
    // disarmed above) so it fires here just as it would have on a headerless hang.
    if (_isTimeout(error)) {
      throw new ApiError(0, `timed out after ${patienceMs / 1000}s reading the response — a `
        + `saturated connection pool is the usual cause. Try closing other tabs and reloading.`);
    }
    throw error;
  } finally {
    disarm();
  }
}

/** How long a download may take to START: the server builds the whole archive before it sends the
 *  first byte, so this is the build time, not a connect time. Longer than `TIMEOUT_MS` on purpose. */
const BUILD_TIMEOUT_MS = 5 * 60_000;

/** A POST whose answer is a file the person keeps (`POST /export`), handed back as a `Blob` and
 *  the name the server gave it. In this file for `stream()`'s reason: the prefix and the
 *  credential are decided in one place. A refusal is the same `ApiError` `api()` throws. */
export async function download(path: string): Promise<{ blob: Blob; filename: string }> {
  const { response, disarm } = await _connectedFetch(
    API_BASE + path, { method: "POST", headers: authHeaders() }, BUILD_TIMEOUT_MS);
  try {
    if (!response.ok) throw await _refusal(response);
    const named = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "");
    return { blob: await response.blob(), filename: named?.[1] ?? "openassist-export.zip" };
  } finally {
    disarm();
  }
}

/** Open the live event stream and hand back the raw response.
 *
 *  The reconnect policy is the provider's business, not this file's — but the URL and the
 *  credential are this file's business, so the socket is opened here and the provider
 *  gets a `Response` to read. That is what lets the contract test say "no `fetch` outside
 *  api.ts" with no exceptions carved out: an exception is a hole with a comment next to it. */
export async function subscribe(signal: AbortSignal): Promise<Response> {
  const { response, disarm } = await _connectedFetch(
    API_BASE + EVENT_STREAM, { headers: authHeaders(), signal });
  disarm(); // connect-phase-only: this response body is meant to run for the tab's life
  if (!response.ok) {
    if (response.status === 401) _signedOut();
    throw new ApiError(response.status, `stream ${response.status}`);
  }
  return response;
}

/* HOW MANY TURNS THIS TAB HAS OPEN, and the only reason it is counted at all: when the
 * server is replaced under an open tab the shell has to reload, and reloading through
 * somebody's half-written answer is a worse bug than the one being fixed. `subscribe()` is
 * deliberately NOT counted — the live stream is open on every screen forever, so counting it
 * would mean "busy" was always true and the reload would never happen.
 *
 * A module-level counter with subscribers rather than React state, because the two callers
 * are plain async functions with no component between them and this. */
let openTurns = 0;
const turnWatchers = new Set<() => void>();

export function turnsInFlight(): number {
  return openTurns;
}

export function onTurnsChanged(fn: () => void): () => void {
  turnWatchers.add(fn);
  return () => { turnWatchers.delete(fn); };
}

function markTurn(delta: number): void {
  openTurns = Math.max(0, openTurns + delta);
  for (const fn of [...turnWatchers]) fn();
}

/** A POST whose response is an event stream rather than a document.
 *
 *  `api()` cannot serve this: it awaits `response.json()`, which for a chat turn means
 *  waiting for the whole answer and throwing away the point of streaming it. So this is a
 *  second entry point — but it is an entry point in THIS file, applying the same base and
 *  the same `authHeaders()`, rather than a `fetch` open-coded in a view. The rule the
 *  contract test enforces is not "one function"; it is that the prefix and the credential
 *  are decided in one place. A view that assembles its own URL is one typo from posting a
 *  chat turn, with the credential attached, somewhere nobody audited.
 *
 *  Cancellation is the caller's: pass `signal` from an AbortController the view owns, so
 *  the run can be stopped from the surface that is showing it. */
export async function stream(
  path: string,
  body: unknown,
  onFrame: (event: string, data: unknown) => void,
  signal?: AbortSignal,
): Promise<void> {
  markTurn(+1);
  try {
    const { response, disarm } = await _connectedFetch(API_BASE + path, {
      method: "POST", headers: authHeaders(), body: JSON.stringify(body), signal,
    });
    disarm(); // connect-phase-only: a chat turn can run for minutes once it is open
    if (!response.ok) throw await _refusal(response);
    await readSSE(response, onFrame);
  } finally {
    // Counted from before the fetch, not from the response: a connect that hangs is a turn
    // in flight too, and it is the one a reload would most obviously interrupt.
    markTurn(-1);
  }
}

/** Follow an event stream that already exists — a GET, where `stream()` is a POST.
 *
 *  For the chat reconnect: `GET /runs/{id}/stream` replays the run's frame ring and then
 *  goes live, so a tab that lost its stream can pick the same run back up.
 *
 *  A third entry point rather than a flag on `stream()`, because the two differ in method,
 *  in whether they create anything, and in what a retry means. Retrying a POST would start a
 *  second run; retrying this is the entire point of it. Same base, same `authHeaders()`, so
 *  the contract test's rule still holds: the prefix and the credential are decided here. */
export async function follow(
  path: string,
  onFrame: (event: string, data: unknown) => void,
  signal?: AbortSignal,
): Promise<void> {
  markTurn(+1);
  try {
    const { response, disarm } = await _connectedFetch(API_BASE + path, { headers: authHeaders(), signal });
    disarm(); // connect-phase-only, same reasoning as `stream()`
    if (!response.ok) throw await _refusal(response);
    await readSSE(response, onFrame);
  } finally {
    markTurn(-1);
  }
}

/** How long a stream may say nothing before it is taken for dead. Every server stream pings
 *  every 15 s while it is quiet (`live._PING_EVERY_S`, `runs.STREAM_PING_S`), so this is three
 *  missed in a row: one alone could be a slow tick under load. Without it a connection that
 *  died silently (a laptop that slept, a Wi-Fi roam, a dropped NAT entry) waits
 *  until TCP gives up, minutes later, with the badge green and the spinner turning. */
export const STALL_MS = 45_000;

/** A stream that went quiet for `STALL_MS`. Not an `AbortError`: nobody asked for this, so every
 *  caller's "this stream dropped" path (reconnect, reattach) handles it as the drop it is. */
export class StreamStalled extends Error {
  constructor(ms: number) {
    super(`no word from the server for ${Math.round(ms / 1000)} s — the connection looks dead`);
    this.name = "StreamStalled";
  }
}

/** Read an SSE body frame by frame. Shared by chat streaming and the live stream, so there
 *  is one parser to be wrong. Any bytes at all count as the stream being alive; `idleMs` of
 *  none ends the read with `StreamStalled` and lets the connection go. */
export async function readSSE(
  response: Response,
  onFrame: (event: string, data: unknown) => void,
  idleMs: number = STALL_MS,
): Promise<void> {
  const reader = response.body?.getReader();
  if (!reader) return;
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const stalled = new Promise<never>((_resolve, reject) => {
      timer = setTimeout(() => {
        // REJECT FIRST: cancelling ends the pending read with `done`, which would win the race
        // and read as a clean end.
        reject(new StreamStalled(idleMs));
        reader.cancel().catch(() => {});
      }, idleMs);
    });
    const { done, value } = await Promise.race([reader.read(), stalled])
      .finally(() => clearTimeout(timer));
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let split: number;
    while ((split = buffer.indexOf("\n\n")) >= 0) {
      const frame = buffer.slice(0, split);
      buffer = buffer.slice(split + 2);
      let name = "message";
      for (const line of frame.split("\n")) {
        if (line.startsWith("event: ")) name = line.slice(7).trim();
        else if (line.startsWith("data: ")) {
          const raw = line.slice(6);
          let payload: unknown = raw;
          try { payload = JSON.parse(raw); } catch { /* keep the raw line */ }
          onFrame(name, payload);
        }
      }
    }
  }
}
