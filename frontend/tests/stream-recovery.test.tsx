/* THE LIVE STREAM'S RECOVERY, three things `link.test.tsx` cannot see because it never delivers a
 * frame and has no other tab:
 *
 *  1. A server that ACCEPTS the connection and then fails before saying anything is not "live" and
 *     is not retried every second for ever: the backoff and the failure count reset on the first
 *     FRAME, not on the headers, so it climbs to "down" like a refused connection does.
 *  2. A tab that fell back to its own stream because the elected leader went silent gives that
 *     stream up when a leader is heard again, so tabs do not drift back to one stream each until
 *     the server's cap refuses them.
 *  3. Winning the lock while already streaming keeps the lock for as long as the stream runs;
 *     handing it straight back would let the next tab in as a second leader.
 */
import { render, screen, act } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  subscribe: vi.fn(),
  readSSE: vi.fn(),
  report: vi.fn(),
  grants: [] as (() => Promise<void> | void)[],
  heard: null as null | ((event: { data: unknown }) => void),
}));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  subscribe: mocks.subscribe,
  readSSE: mocks.readSSE,
  onTurnsChanged: () => () => {},
  turnsInFlight: () => 0,
}));

/* A lock that is held by another tab: the bid is queued and never granted unless the test grants it. */
vi.mock("../src/kernel/lib/leader", () => ({
  becomeLeaderThenRun: (run: () => Promise<void> | void) => { mocks.grants.push(run); },
  openChannel: () => ({
    addEventListener: (_type: string, fn: (event: { data: unknown }) => void) => { mocks.heard = fn; },
    removeEventListener: () => { mocks.heard = null; },
    postMessage: () => {},
    close: () => {},
  }),
  readSnapshot: () => null,
  writeSnapshot: () => {},
}));

vi.mock("../src/kernel/lib/clientError", () => ({ report: mocks.report }));

import { StreamStalled } from "../src/kernel/lib/api";
import { StreamProvider, useLink } from "../src/kernel/lib/stream";

/** Every state this tab RENDERED, in order: a state read only between test steps would miss the one that flashes. */
const rendered: string[] = [];

function Probe() {
  const { state, reason } = useLink();
  rendered.push(state);
  return <i data-testid="probe" data-state={state} data-reason={reason ?? ""} />;
}

const mount = () => render(<StreamProvider><Probe /></StreamProvider>);
const state = () => screen.getByTestId("probe").getAttribute("data-state");
const reason = () => screen.getByTestId("probe").getAttribute("data-reason");
const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

beforeEach(() => {
  vi.useFakeTimers();
  mocks.subscribe.mockReset();
  mocks.readSSE.mockReset();
  mocks.report.mockReset();
  mocks.grants.length = 0;
  mocks.heard = null;
  rendered.length = 0;
});
afterEach(() => { vi.useRealTimers(); });

/** A stream that stays open until it is aborted, handing back the emitter. */
function openStream() {
  let emit: (event: string, data: unknown) => void = () => {};
  mocks.subscribe.mockImplementation(async (signal: AbortSignal) => ({ signal }) as unknown as Response);
  mocks.readSSE.mockImplementation((response: { signal: AbortSignal }, onFrame: typeof emit) => {
    emit = onFrame;
    return new Promise<void>((_resolve, reject) => {
      response.signal.addEventListener("abort",
        () => reject(new DOMException("aborted", "AbortError")));
    });
  });
  return { frame: (e: string, d: unknown) => emit(e, d) };
}

describe("a server that accepts and then fails before saying anything", () => {
  it("is never called live, and climbs to down on the backoff instead of retrying every second", async () => {
    mocks.subscribe.mockResolvedValue({} as Response);
    mocks.readSSE.mockRejectedValue(new Error("the stream broke"));
    const seen: string[] = [];
    mount();
    void mocks.grants[0]();

    for (const ms of [0, 1_000, 2_000]) {
      await tick(ms);
      seen.push(state()!);
    }
    expect(seen).not.toContain("live");
    expect(state()).toBe("down");
    // The delay is still doubling: 1s, 2s, now 4s. A fourth attempt inside it would mean the headers reset the ladder.
    const attempts = mocks.subscribe.mock.calls.length;
    await tick(3_000);
    expect(mocks.subscribe.mock.calls.length).toBe(attempts);
  });

  it("goes live on the first frame, not on the headers", async () => {
    const source = openStream();
    mount();
    void mocks.grants[0]();
    await tick(0);
    expect(state()).not.toBe("live");
    act(() => source.frame("hello", {}));
    expect(state()).toBe("live");
  });

  it("counts a stream that delivered and then dropped as one failure, however often it happens", async () => {
    mocks.subscribe.mockResolvedValue({} as Response);
    mocks.readSSE.mockImplementation(async (_response: Response, onFrame: (e: string, d: unknown) => void) => {
      onFrame("hello", {});
      throw new Error("dropped");
    });
    mount();
    void mocks.grants[0]();
    for (let drop = 0; drop < 6; drop += 1) {
      await tick(1_000);
      expect(state()).not.toBe("down");
    }
  });
});

describe("a tab that took over because the leader went quiet", () => {
  const leaderSays = () => act(() => {
    mocks.heard?.({ data: { kind: "frame", event: "counts", data: {}, leader: true } });
  });

  async function fallenBack() {
    const source = openStream();
    mount();
    await tick(50_000);                      // nothing from any leader: the watchdog opens its own stream
    act(() => source.frame("hello", {}));
    return source;
  }

  it("lets its own stream go when a leader is heard again, and can take over again later", async () => {
    await fallenBack();
    expect(mocks.subscribe).toHaveBeenCalledTimes(1);
    const mine = mocks.subscribe.mock.calls[0][0] as AbortSignal;
    expect(mine.aborted).toBe(false);

    await leaderSays();
    await tick(0);
    expect(mine.aborted).toBe(true);

    await tick(50_000);                      // the leader goes quiet again
    expect(mocks.subscribe).toHaveBeenCalledTimes(2);
  });

  it("keeps its stream when what it hears is another tab's fallback, not a leader", async () => {
    await fallenBack();
    const mine = mocks.subscribe.mock.calls[0][0] as AbortSignal;
    act(() => {
      mocks.heard?.({ data: { kind: "frame", event: "counts", data: {}, leader: false } });
    });
    await tick(0);
    expect(mine.aborted).toBe(false);
  });

  it("holds the lock for as long as it streams when the lock is finally granted to it", async () => {
    await fallenBack();
    let released = false;
    void Promise.resolve(mocks.grants[0]()).then(() => { released = true; });
    await tick(100);
    expect(released).toBe(false);
    expect(mocks.subscribe).toHaveBeenCalledTimes(1);
  });
});


describe("a server whose live feed is failing", () => {
  const FAILING = { feed_error: "OSError: disk hiccup" };

  it("is degraded on hello, stays degraded through the cached frames it sends, and goes live on the first ping", async () => {
    const source = openStream();
    mount();
    void mocks.grants[0]();
    await tick(0);

    act(() => source.frame("hello", FAILING));
    expect(state()).toBe("degraded");
    expect(reason()).toBe("the server's live feed is failing; changes may not show");
    act(() => source.frame("counts", { needs_you: 1 }));
    act(() => source.frame("rev", { v: { runs: "1:1:1" } }));
    expect(state()).toBe("degraded");
    expect(rendered).not.toContain("live");

    act(() => source.frame("ping", { ts: 1 }));          // only a good poll sends one
    expect(state()).toBe("live");
    expect(reason()).toBe("");
  });

  it("never reads live across reconnects, and climbs to down on the same ladder a refused server does", async () => {
    mocks.subscribe.mockResolvedValue({} as Response);
    mocks.readSSE.mockImplementation((_response: Response, onFrame: (e: string, d: unknown) => void) => {
      onFrame("hello", FAILING);
      onFrame("counts", { needs_you: 1 });
      // The server says nothing more, so the browser's idle timeout is what ends it.
      return new Promise<void>((_resolve, reject) => { setTimeout(() => reject(new StreamStalled(45_000)), 45_000); });
    });
    mount();
    void mocks.grants[0]();

    await tick(150_000);                 // 45 s, 1 s, 45 s, 2 s, 45 s: three stalls
    expect(rendered).not.toContain("live");
    expect(state()).toBe("down");
    expect(reason()).toMatch(/^the server's live feed is failing; changes may not show · 3 reconnects have failed$/);
  });
});
