/* THE OWNER'S PASSWORD FOR A ROUTE THAT LOOSENS. A route the server gates (`core/security/presence.ROUTES`: a tool set to Allow, a task
 * turned on, a folder, a credential, a provider, a channel, a sign-in, a bearer, a setting that loosens) answers `403 presence_required` to a
 * session cookie alone, NAMING THE ACT in its own words; `api()` then asks the owner here, showing those words, and sends the same request once
 * more with the password: in a JSON body's `PRESENCE_FIELD`, which the door takes off before any route reads it, or, for a request with no JSON
 * body, in `PRESENCE_HEADER` as base64url of its UTF-8 bytes (a header takes Latin-1 only). Nothing is kept: the password goes with that one
 * request, and the next such request asks again. The shell registers the asker (`shell/PresenceAsk.tsx`); with none registered nothing is asked
 * and the refusal stands. An approval card that knows it asks draws its field inline instead (`ui/PasswordStep.tsx`). */

/** The JSON body field the password rides in (`core/api/door.PRESENCE_FIELD`). */
export const PRESENCE_FIELD = "presence_password";
/** The header for a request with no JSON body (`core/api/v1/account.PRESENCE_HEADER`). */
export const PRESENCE_HEADER = "X-OpenAssist-Presence";

/** The refusals that mean "the password, please" or "not that one". */
export const PRESENCE_CODES = new Set(["presence_required", "wrong_password", "rate_limited"]);

/** What the sheet is asked to show: `action` is the server's words for the act (from its refusal, never the page's); `said` the server's
 *  sentence for a failed try, null the first time. */
export type PresenceAsk = { action: string; said: string | null };

/** Asks the owner; resolves to the typed password, or null when the owner cancels. */
export type PresenceAsker = (ask: PresenceAsk) => Promise<string | null>;

let asker: PresenceAsker | null = null;

export function setPresenceAsker(next: PresenceAsker | null): void { asker = next; }

export function askPresence(ask: PresenceAsk): Promise<string | null> {
  return asker ? asker(ask) : Promise.resolve(null);
}

/** The header value for a password: base64url of its UTF-8 bytes, no padding. */
export function presenceHeader(password: string): string {
  let binary = "";
  for (const byte of new TextEncoder().encode(password)) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** The same request, carrying the password: in the body when it is a JSON object, else in the header. */
export function withPresence<O extends { body?: unknown; headers?: HeadersInit }>(opts: O, password: string): O {
  const body = opts.body;
  if (body !== null && typeof body === "object" && !Array.isArray(body)) return { ...opts, body: { ...(body as object), [PRESENCE_FIELD]: password } };
  return { ...opts, headers: { ...(opts.headers as Record<string, string> | undefined), [PRESENCE_HEADER]: presenceHeader(password) } };
}
