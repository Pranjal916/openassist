/* a chat's first paint asked `GET /approvals` nineteen times at once, the door served them in turn, and on a busy box the card
 * waited 12 to 25 s behind its own copies. A plain GET of a path already on its way joins it; a revision or a write in between sends a fresh one. */
import { afterEach, describe, expect, it, vi } from "vitest";

import { api, readsMoved } from "../src/kernel/lib/api";

afterEach(() => vi.unstubAllGlobals());

/** A fetch that answers each call with `[{n}]`, n counting the calls, only when `release` is called. */
function heldFetch() {
  const waiting: (() => void)[] = [];
  let n = 0;
  const fetchMock = vi.fn().mockImplementation(() => {
    const mine = ++n;
    return new Promise<Response>((resolve) => waiting.push(() => resolve(new Response(JSON.stringify([{ n: mine }]), { status: 200 }))));
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, release: () => waiting.splice(0).forEach((go) => go()) };
}

const gets = (fetchMock: ReturnType<typeof vi.fn>) => fetchMock.mock.calls.filter(([, init]) => ((init as RequestInit)?.method ?? "GET") === "GET").length;

describe("plain reads of one path", () => {
  it("share one request while it is on its way, and each caller gets its own copy", async () => {
    const { fetchMock, release } = heldFetch();
    const all = Array.from({ length: 19 }, () => api<{ n: number }[]>("/approvals"));
    await Promise.resolve();
    release();
    const answers = await Promise.all(all);
    expect(gets(fetchMock)).toBe(1);
    expect(answers.every((a) => a[0]!.n === 1)).toBe(true);
    answers[0]![0]!.n = 99;
    expect(answers[1]![0]!.n).toBe(1);
    const later = api<{ n: number }[]>("/approvals");
    release();
    await new Promise((settle) => setTimeout(settle, 0));
    release();
    expect((await later)[0]!.n).toBe(2);
  });

  it("go out afresh after a revision frame or a write, so no caller is handed an answer older than the change", async () => {
    const { fetchMock, release } = heldFetch();
    const first = api<{ n: number }[]>("/approvals");
    readsMoved();
    const afterRev = api<{ n: number }[]>("/approvals");
    const write = api("/approvals/7/decide", { method: "POST", body: { decision: "deny" } });
    const afterWrite = api<{ n: number }[]>("/approvals");
    await Promise.resolve();
    release();
    await Promise.all([first, afterRev, write, afterWrite]);
    expect(gets(fetchMock)).toBe(3);
    expect(new Set([(await first)[0]!.n, (await afterRev)[0]!.n, (await afterWrite)[0]!.n]).size).toBe(3);
  });

  it("never joins a read that carries its own options", async () => {
    const { fetchMock, release } = heldFetch();
    const a = api("/approvals", { signal: new AbortController().signal });
    const b = api("/approvals", { signal: new AbortController().signal });
    await Promise.resolve();
    release();
    await Promise.all([a, b]);
    expect(gets(fetchMock)).toBe(2);
  });
});
