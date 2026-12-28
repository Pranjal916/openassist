/* A route that loosens answers `presence_required` to a session alone; `api()` asks the owner for the password and sends the same
 * request once more with it, asks again on a wrong one, and gives the refusal back when the owner cancels. A card that asks for itself
 * (`presence: false`) is handed the refusal untouched. */
import { afterEach, describe, expect, it, vi } from "vitest";

import { api, ApiError, endAction, oneAction } from "../src/kernel/lib/api";
import { PRESENCE_FIELD, PRESENCE_HEADER, presenceHeader, setPresenceAsker } from "../src/kernel/lib/presence";

const typed = ["owner", "typed", "this"].join("-");

const answer = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const refused = (error: string, detail = "the sentence") => answer(error === "rate_limited" ? 429 : 403, { error, detail });

afterEach(() => { vi.unstubAllGlobals(); setPresenceAsker(null); });

describe("a route that asks for the password", () => {
  it("asks with the server's words for the act, then sends the same request with the password in its body, and nothing is kept", async () => {
    const fetched = vi.fn()
      .mockResolvedValueOnce(refused("presence_required", "Set create_issue of widgets to Allow"))
      .mockResolvedValueOnce(answer(200, { posture: "allow" }))
      .mockResolvedValueOnce(refused("presence_required"));
    vi.stubGlobal("fetch", fetched);
    const asked = vi.fn().mockResolvedValue(typed);
    setPresenceAsker(asked);

    expect(await api("/plugins/w/tools/t", { method: "PUT", body: { posture: "allow", confirm: true } })).toEqual({ posture: "allow" });
    expect(asked).toHaveBeenCalledWith({ action: "Set create_issue of widgets to Allow", said: null });
    const [, retry] = fetched.mock.calls[1]!;
    expect(JSON.parse(retry.body)).toEqual({ posture: "allow", confirm: true, [PRESENCE_FIELD]: typed });
    expect(retry.headers[PRESENCE_HEADER]).toBeUndefined();
    expect(JSON.parse(fetched.mock.calls[0]![1].body)[PRESENCE_FIELD]).toBeUndefined();

    setPresenceAsker(vi.fn().mockResolvedValue(null));
    await expect(api("/plugins/w/tools/t", { method: "PUT", body: {} })).rejects.toMatchObject({ code: "presence_required" });
  });

  it("asks again with the server's sentence after a wrong password", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(refused("presence_required"))
      .mockResolvedValueOnce(refused("wrong_password", "That is not your password."))
      .mockResolvedValueOnce(answer(200, { ok: true })));
    const asked = vi.fn().mockResolvedValue(typed);
    setPresenceAsker(asked);
    expect(await api("/schedule/jobs/x/enabled", { method: "PUT", body: { enabled: true } })).toEqual({ ok: true });
    expect(asked.mock.calls.map((c) => c[0].said)).toEqual([null, "That is not your password."]);
  });

  it("a request with no body carries the password in the header as base64url UTF-8, so any character works", async () => {
    const accented = ["pässwörd", "密码", "🔑"].join("-");
    const fetched = vi.fn().mockResolvedValueOnce(refused("presence_required", "Connect an account: google")).mockResolvedValueOnce(answer(200, { url: "u" }));
    vi.stubGlobal("fetch", fetched);
    setPresenceAsker(vi.fn().mockResolvedValue(accented));
    await api("/connect/google/start", { method: "POST" });
    const sent = fetched.mock.calls[1]![1].headers[PRESENCE_HEADER] as string;
    expect(sent).toBe(presenceHeader(accented));
    expect(sent).toMatch(/^[A-Za-z0-9_-]+$/);
    const bytes = Uint8Array.from(atob(sent.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
    expect(new TextDecoder().decode(bytes)).toBe(accented);
  });

  it("hands the refusal to a caller that asks for itself", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(refused("presence_required")));
    const asked = vi.fn();
    setPresenceAsker(asked);
    const thrown = await api("/approvals/1/decide", { method: "POST", presence: false, body: {} }).catch((e: unknown) => e);
    expect(thrown).toBeInstanceOf(ApiError);
    expect(asked).not.toHaveBeenCalled();
  });

  it("the requests of one action share one prompt, sent together or one after another, and the password goes with the action", async () => {
    const fetched = vi.fn((_url: string, init: RequestInit) => {
      const body = init.body ? JSON.parse(String(init.body)) : {};
      return Promise.resolve(body[PRESENCE_FIELD] === typed ? answer(200, { ok: true }) : refused("presence_required", "Install Filesystem"));
    });
    vi.stubGlobal("fetch", fetched);
    const asked = vi.fn().mockResolvedValue(typed);
    setPresenceAsker(asked);
    const one = oneAction();
    await api("/approvals/1/decide", { method: "POST", action: one, body: { decision: "approve" } });
    await Promise.all([api("/plugins/f/secrets", { method: "POST", action: one, body: { name: "t" } }),
      api("/plugins/f/settings", { method: "PUT", action: one, body: { files: [] } })]);
    expect(asked).toHaveBeenCalledTimes(1);
    endAction(one);
    expect(one.password).toBeNull();
    /* A NEW ACTION ASKS AGAIN: nothing outlives the press. */
    await api("/plugins/f/settings", { method: "PUT", action: oneAction(), body: { files: [] } });
    expect(asked).toHaveBeenCalledTimes(2);
  });

  it("a wrong password is forgotten by the action at once, and the next request of it asks again", async () => {
    const wrong = ["not", "it"].join("-");
    vi.stubGlobal("fetch", vi.fn((_url: string, init: RequestInit) => {
      const sent = JSON.parse(String(init.body))[PRESENCE_FIELD];
      return Promise.resolve(sent === undefined ? refused("presence_required") : sent === typed ? answer(200, { ok: true }) : refused("wrong_password", "That is not your password."));
    }));
    const asked = vi.fn().mockResolvedValueOnce(wrong).mockResolvedValue(typed);
    setPresenceAsker(asked);
    const one = oneAction();
    expect(await api("/x", { method: "PUT", action: one, body: {} })).toEqual({ ok: true });
    expect(asked.mock.calls.map((c) => c[0].said)).toEqual([null, "That is not your password."]);
    expect(one.password).toBe(typed);
  });

  it("two parallel requests of one action send a wrong password once (one count toward the lockout) and open one sheet at a time", async () => {
    const wrong = ["not", "it"].join("-");
    const sent: (string | undefined)[] = [];
    vi.stubGlobal("fetch", vi.fn((_url: string, init: RequestInit) => {
      const given = JSON.parse(String(init.body))[PRESENCE_FIELD] as string | undefined;
      sent.push(given);
      return Promise.resolve(given === undefined ? refused("presence_required") : given === typed ? answer(200, { ok: true }) : refused("wrong_password", "That is not your password."));
    }));
    let open = 0;
    let most = 0;
    const asked = vi.fn(async ({ said }: { said: string | null }) => {
      open += 1;
      most = Math.max(most, open);
      await Promise.resolve();
      open -= 1;
      return said ? typed : wrong;
    });
    setPresenceAsker(asked);
    const one = oneAction();
    await Promise.all([api("/plugins/f/secrets", { method: "POST", action: one, body: {} }), api("/plugins/f/settings", { method: "PUT", action: one, body: {} })]);
    expect(sent.filter((p) => p === wrong)).toHaveLength(1);
    expect(asked).toHaveBeenCalledTimes(2);
    expect(most).toBe(1);
  });

  it("an action whose sheet was cancelled asks nothing more for its other requests", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(refused("presence_required"))));
    const asked = vi.fn().mockResolvedValue(null);
    setPresenceAsker(asked);
    const one = oneAction();
    const both = await Promise.allSettled([api("/a", { method: "PUT", action: one, body: {} }), api("/b", { method: "PUT", action: one, body: {} })]);
    expect(both.map((r) => r.status)).toEqual(["rejected", "rejected"]);
    expect(asked).toHaveBeenCalledTimes(1);
  });
});
