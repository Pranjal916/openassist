/* What happens to a tab that was signed in a moment ago and is not any more.
 *
 * BEFORE 6.2 THIS COULD NOT HAPPEN. The credential was inlined into the page, so if it was
 * wrong the page was wrong from its first paint and there was nothing to recover from. A
 * cookie expires, and a password change revokes every outstanding one on purpose — so a
 * perfectly good tab can start answering 401 while somebody is reading it, and every view
 * would render its raw error text with no route back to a sign-in screen.
 *
 * Here and not in the Python suite for the reason the suite cannot: the sign-in page is
 * served by the door and this behaviour lives in the bundle, so the only thing that can see
 * it is a test that runs the bundle's own module.
 *
 * **EVERY TEST RE-IMPORTS THE MODULE.** `leaving` is module state and `_signedOut` returns
 * early forever once it flips — vitest isolates per FILE, not per test — so without
 * `resetModules` the first 401 case disarms every case after it, and the negative control
 * could not have gone red for the mutation it exists to catch. `PROD` is stubbed because
 * the navigation is deliberately not in `vite dev`: `/app` is not proxied there, so
 * navigating would fetch the same bundle and loop. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const assign = vi.fn();

Object.defineProperty(window, "location", {
  configurable: true,
  value: { assign, href: "http://localhost/app" },
});

beforeEach(() => {
  vi.resetModules();
  vi.stubEnv("PROD", true);
  assign.mockClear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

function answers(status: number, body = "{}") {
  return vi.fn().mockResolvedValue({
    ok: status < 400,
    status,
    text: async () => body,
    json: async () => ({}),
    body: null,
  });
}

/** The module, freshly imported so its `leaving` latch is down. */
async function client() {
  return import("../src/kernel/lib/api");
}

describe("a session that has ended", () => {
  it("sends the browser back to the way in", async () => {
    vi.stubGlobal("fetch", answers(401));
    const { api } = await client();
    await expect(api("/brains")).rejects.toThrow();
    expect(assign).toHaveBeenCalledWith("/app");
  });

  it("does not leave on any other refusal, because those are not about being signed out",
     async () => {
       vi.stubGlobal("fetch", answers(404));
       const { api } = await client();
       await expect(api("/brains")).rejects.toThrow();
       expect(assign).not.toHaveBeenCalled();
     });

  /* THE THREE AN IDLE TAB HITS FIRST. `api()` is the one a person's click makes; a tab
   * left open is holding a stream, and the expiry lands there. Deleting the check from
   * these three left the whole suite and the journey green. */
  it.each(["subscribe", "stream", "follow"] as const)(
    "leaves from %s too, which is where an idle tab meets the expiry", async (name) => {
      vi.stubGlobal("fetch", answers(401, "no"));
      const mod = await client();
      const call = name === "subscribe"
        ? (mod.subscribe as (s?: AbortSignal) => Promise<unknown>)()
        : name === "stream"
          ? (mod.stream as (p: string, b: unknown, o: () => void) => Promise<unknown>)(
            "/x", {}, () => {})
          : (mod.follow as (p: string, o: () => void) => Promise<unknown>)("/x", () => {});
      await expect(call).rejects.toThrow();
      expect(assign).toHaveBeenCalledWith("/app");
    });

  it("does not navigate under `vite dev`, where that would be a reload loop", async () => {
    vi.stubEnv("PROD", false);
    vi.stubGlobal("fetch", answers(401));
    const { api } = await client();
    await expect(api("/brains")).rejects.toThrow();
    expect(assign).not.toHaveBeenCalled();
  });
});

describe("what every call carries", () => {
  it("is a content type and no credential", async () => {
    const { authHeaders } = await client();
    const headers = authHeaders() as Record<string, string>;
    expect(headers["Content-Type"]).toBe("application/json");
    // THE WHOLE OF 6.2 IN ONE ASSERTION: the page has no token to put here any more.
    expect(Object.keys(headers).map((k) => k.toLowerCase())).not.toContain("authorization");
  });

  it("says automation when a harness drives the browser, so the owner's memory keeps nothing from it", async () => {
    const { authHeaders } = await client();
    expect((authHeaders() as Record<string, string>)["X-OpenAssist-Automation"]).toBeUndefined();
    Object.defineProperty(navigator, "webdriver", { value: true, configurable: true });
    try {
      expect((authHeaders() as Record<string, string>)["X-OpenAssist-Automation"]).toBe("test_poke");
    } finally {
      Object.defineProperty(navigator, "webdriver", { value: false, configurable: true });
    }
  });

  it("sends the cookie, and a caller cannot turn it off", async () => {
    const fetched = answers(200);
    vi.stubGlobal("fetch", fetched);
    const { api } = await client();
    // THE COMMENT AT THE CALL SITE SAYS THIS AND NOTHING MEASURED IT: `credentials` goes
    // in AFTER the caller's options are spread, so passing `omit` cannot drop the cookie.
    await api("/brains", { credentials: "omit" } as never);
    expect(fetched.mock.calls[0][1]).toMatchObject({ credentials: "same-origin" });
  });
});
