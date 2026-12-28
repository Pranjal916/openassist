/** Who is knocking, as far as this browser can honestly tell: the `attribution` of
 *  `POST /sessions`.
 *
 *  THE RULE THIS FILE OBEYS, and it is the reason a client-supplied flag is safe here:
 *  **a declaration may only ever move a session OUT of `owner`, never into it.** The
 *  server enforces it (`core/types.py::declared` maps `"owner"` to "learned
 *  nothing"), so nothing below can promote anybody — the worst a broken branch here can do
 *  is under-claim the owner's own use, which is the direction this program has chosen
 *  every time it had to choose.
 */

/** The buckets this client sends. `owner` is sendable and deliberately powerless. */
export type Attribution = "owner" | "test_poke" | "unverified";

/** True when this page is being driven by an automation harness.
 *
 *  `navigator.webdriver` is set by Playwright, Selenium and Puppeteer, and is false in an
 *  ordinary browser. Under `playwright.chromium.launch()` it is `true`, typeof
 *  "boolean".
 *  It is a caller-supplied flag and it is trusted for exactly one direction: saying yes.
 */
function driven(): boolean {
  try {
    return navigator.webdriver === true;
  } catch {
    // A hardened or non-standard browser that throws on the property has told us nothing,
    // and "nothing" is not "no". It falls through to the instance rule below.
    return false;
  }
}

/** Which instance this page belongs to, stamped on `<html>` by `core/surfaces/ui.py` before
 *  first paint and re-stamped by the stream's hello frame. Absent means we do not know. */
function instance(): string {
  try {
    return document.documentElement.dataset.env || "";
  } catch {
    return "";
  }
}

/** What this page is willing to say about who started a conversation.
 *
 *  - **`test_poke`** — `navigator.webdriver` is true. A machine is driving; it says so.
 *    This wins on every instance, because a driven browser on any instance is still a
 *    machine.
 *  - **`unverified`** — an ordinary browser on a **dev** instance. A dev instance is a build
 *    instance, so a real browser on it is as likely a build session typing by hand as it
 *    is the owner, and neither the request nor the browser can tell those two apart. The
 *    door refuses to guess and files the doubt where it can be counted.
 *  - **`owner`** — an ordinary browser anywhere else. It says "no
 *    machine signal", not "this is the owner", and the server treats it as the absence of a
 *    claim.
 *
 *  `owner` IS WORTH NOTHING AT THE ONE DOOR THIS FILE FEEDS. `POST /sessions` discards it:
 *  a caller that says it and a caller that says nothing are filed alike, under the
 *  server's default (`DEFAULT_ATTRIBUTION`, `unverified`). A session becomes the owner's
 *  only by being claimed afterwards. No reader here should assume `owner` survives the trip.
 */
export function declaredAttribution(): Attribution {
  if (driven()) return "test_poke";
  return instance() === "dev" ? "unverified" : "owner";
}

/** The body every `POST /sessions` in this bundle sends, kept in one home so the paths
 *  cannot drift apart. */
export function newSessionBody(): { attribution: Attribution } {
  return { attribution: declaredAttribution() };
}
