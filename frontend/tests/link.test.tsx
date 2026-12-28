/* The three content states that are states of the CONNECTION — and the one of them that
 * did not exist until this file did.
 *
 * WHY THESE ARE WORTH A COMPONENT TEST AND NOT ONLY A DRIVEN ONE. `tests/ui/` already drives
 * the real stream against a real server and pins two of these transitions
 * (`test_fetch_timeout.py` hangs the stream to reach `degraded`, and watches the rail's
 * badge through a MutationObserver because the state is real but sub-second). What a browser
 * suite cannot reach cheaply is the shape of a FAILING machine: three consecutive refused
 * reconnects with a 1s/2s/4s backoff between them, then a recovery, then a stream that ends
 * cleanly rather than erroring — each of which is a different sentence on screen, and each
 * of which takes real seconds to reproduce for real. Fake timers make the whole ladder
 * deterministic and take about a second, which is the only reason `down` gets tested at
 * every rung instead of at whichever one somebody had patience for.
 *
 * The mutation bar this loop holds itself to: every assertion below was watched going red
 * against a deliberately broken copy — `DOWN_AFTER_FAILURES` raised out of reach, the grace
 * removed, the reason dropped on the floor the way it used to be, and `changedAt` moved on
 * every re-publish (which is the bug that would make the connecting banner never draw).
 */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* Hoisted, because `vi.mock`'s factory runs when the module under test first imports its
   dependency — which happens before any `const` in this file has been evaluated. */
const mocks = vi.hoisted(() => ({
  subscribe: vi.fn(),
  readSSE: vi.fn(),
  report: vi.fn(),
  readSnapshot: vi.fn(() => null as unknown),
}));

vi.mock("../src/kernel/lib/api", async (real) => ({
  /* The real module, with only the stream's own two functions faked: `ApiError` stays the
     real class so a test can throw the exact refusal `subscribe` raises on a 429. */
  ...(await real<Record<string, unknown>>()),
  subscribe: mocks.subscribe,
  readSSE: mocks.readSSE,
  onTurnsChanged: () => () => {},
  turnsInFlight: () => 0,
}));

/* The leader election is `tests/ui/test_stream_leader.py`'s subject, not this file's: here
   every tab is the leader, there is no channel, and there is no snapshot to seed from. That
   keeps each test about one thing — what the connection SAYS — rather than about which tab
   is holding it. */
vi.mock("../src/kernel/lib/leader", () => ({
  becomeLeaderThenRun: (run: () => void) => { void run(); },
  openChannel: () => null,
  readSnapshot: mocks.readSnapshot,
  writeSnapshot: () => {},
}));

vi.mock("../src/kernel/lib/clientError", () => ({ report: mocks.report }));

import { ApiError, StreamStalled } from "../src/kernel/lib/api";
import { LinkBanner, LINK_GLYPH, LINK_WORD, linkWord } from "../src/kernel/shell/LinkBanner";
import { QUIET_MS, StreamProvider, useLink } from "../src/kernel/lib/stream";

/** The state and its reason, in the DOM, so a test can assert on what the PROVIDER decided
 *  rather than on what the banner chose to render — the two are different claims and the
 *  reason for having both is that the banner is allowed to stay silent. */
function Probe() {
  const { state, reason } = useLink();
  // ATTRIBUTES, NOT TEXT, and not an `<output>` — which carries an implicit `role="status"`
  // and so made this probe indistinguishable from the live region it is here to watch.
  return <i data-testid="probe" data-state={state} data-reason={reason ?? ""} />;
}

const mount = () => render(<StreamProvider><Probe /><LinkBanner /></StreamProvider>);
const state = () => screen.getByTestId("probe").getAttribute("data-state");
const reason = () => screen.getByTestId("probe").getAttribute("data-reason");
const banner = () => screen.queryByTestId("link-banner");

/** Advance the clock AND drain the promise chain the reconnect loop is suspended on.
 *  `advanceTimersByTimeAsync` flushes microtasks between timers, which is what makes a
 *  `try/await/catch/sleep` loop steppable at all. */
const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

/** A stream that connects and then stays open forever, handing back the emitter so a test
 *  can deliver a frame, and a `close()` that ends it the way a server restart does. */
function openStream() {
  let emit: (event: string, data: unknown) => void = () => {};
  let close: () => void = () => {};
  mocks.subscribe.mockResolvedValue({} as Response);
  mocks.readSSE.mockImplementation((_response: Response, onFrame: typeof emit) => {
    emit = onFrame;
    return new Promise<void>((resolve) => { close = resolve; });
  });
  return { frame: (e: string, d: unknown) => emit(e, d), close: () => close() };
}

beforeEach(() => {
  vi.useFakeTimers();
  mocks.subscribe.mockReset();
  mocks.readSSE.mockReset();
  mocks.report.mockReset();
  mocks.readSnapshot.mockReset();
  mocks.readSnapshot.mockReturnValue(null);
});

afterEach(() => {
  vi.useRealTimers();
});

describe("the connection's three states", () => {
  it("draws nothing for the first 2 s, then says it is connecting, over the page and in the UI font (m4)", async () => {
    // A connect that never resolves: the tab is genuinely in `connecting`, so anything the
    // banner does or does not draw is the grace's decision and not a race.
    mocks.subscribe.mockReturnValue(new Promise<Response>(() => {}));
    mount();

    expect(state()).toBe("connecting");
    expect(banner()).toBeNull();
    await tick(1_999);
    expect(banner()).toBeNull();     // 1999ms in, still nothing — this is the whole rule

    await tick(2);
    expect(banner()).not.toBeNull();
    expect(screen.getByText("Connecting to OpenAssist")).toBeTruthy();
    expect(banner()!.parentElement!.className, "an overlay that holds no room").toContain("h-0");
    expect(banner()!.querySelector("p")!.className).not.toContain("font-mono");
  });

  it("never draws at all for a connect that lands inside the grace", async () => {
    // The other half, and the reason the grace exists: on this machine the stream connects
    // in far less than the grace, so the common case must be that the reader never sees this
    // banner. Without it, every page load flashes a status line that is already untrue.
    const stream = openStream();
    mount();
    await tick(10);
    act(() => stream.frame("hello", {}));      // live is the first frame (`hello`), not the headers
    await tick(5_000);
    expect(state()).toBe("live");
    expect(banner()).toBeNull();
  });

  it("goes down after the third failed reconnect, and says how it knows", async () => {
    mocks.subscribe.mockRejectedValue(new Error("Failed to fetch"));
    mount();

    // Failure 1 — a dropped socket is not a dead machine.
    await tick(0);
    expect(state()).toBe("degraded");
    expect(reason()).toBe("Failed to fetch");

    await tick(1_000);               // backoff 1s -> failure 2
    expect(state()).toBe("degraded");

    await tick(2_000);               // backoff 2s -> failure 3, the threshold
    expect(state()).toBe("down");
    expect(reason()).toBe("Failed to fetch · 3 reconnects have failed");
  });

  it("carries the reason onto the screen and not only into the beacon", async () => {
    // The defect: the sentence existed, was posted to `client_errors`, and never reached the
    // person looking at the screen. Both destinations, one sentence.
    mocks.subscribe.mockRejectedValueOnce(new Error("timed out after 20s reading the response")).mockReturnValue(new Promise<Response>(() => {}));
    mount();
    await tick(QUIET_MS + 1);

    expect(screen.getByText(/timed out after 20s/)).toBeTruthy();
    expect(mocks.report).toHaveBeenCalledWith(expect.objectContaining({
      kind: "stream", message: "timed out after 20s reading the response",
    }));
  });

  it("announces degraded politely and down as an alert", async () => {
    /* One failure, then a reconnect that hangs: degraded, and still so when the quiet ends. */
    mocks.subscribe.mockRejectedValueOnce(new Error("Failed to fetch")).mockReturnValue(new Promise<Response>(() => {}));
    const first = mount();

    await tick(QUIET_MS + 1);
    // `status` waits its turn: a tab reconnecting does not deserve to cut across whatever a
    // screen reader was in the middle of reading.
    expect(screen.getByRole("status")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    first.unmount();

    mocks.subscribe.mockReset();
    mocks.subscribe.mockRejectedValue(new Error("Failed to fetch"));
    mount();
    await tick(QUIET_MS + 1);
    expect(screen.getByRole("alert")).toBeTruthy();
    expect(screen.getByText("OpenAssist is not answering")).toBeTruthy();
  });

  it("says the live feed is failing, and not that OpenAssist is not answering, when the server answers every reconnect and its feed is what has stopped", async () => {
    mocks.subscribe.mockResolvedValue({} as Response);
    mocks.readSSE.mockImplementation((_response: Response, onFrame: (event: string, data: unknown) => void) => {
      onFrame("hello", { feed_error: "OSError: disk hiccup" });
      return new Promise<void>((_resolve, reject) => { setTimeout(() => reject(new StreamStalled(45_000)), 45_000); });
    });
    mount();

    await tick(150_000);                 // three stalls over a feed that never recovers
    expect(state()).toBe("down");
    expect(screen.getByText("The live feed is failing")).toBeTruthy();
    expect(screen.queryByText("OpenAssist is not answering")).toBeNull();
    expect(linkWord("down", reason())).toBe("feed failing");
    expect(linkWord("down", "Failed to fetch · 3 reconnects have failed")).toBe(LINK_WORD.down);
  });

  it("comes back to live when the stream does, and the banner goes away", async () => {
    // RECOVERABLE, which is the property that makes `down` a state rather than a verdict. A
    // banner that cannot un-say itself would be worse than the silence it replaced.
    mocks.subscribe.mockRejectedValue(new Error("Failed to fetch"));
    mount();
    await tick(3_000);
    expect(state()).toBe("down");

    const stream = openStream();
    await tick(4_000);               // the backoff standing at the moment it went down
    act(() => stream.frame("hello", {}));
    expect(state()).toBe("live");
    expect(banner()).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says when it last heard something, and keeps that number true as time passes", async () => {
    const stream = openStream();
    mount();
    await tick(0);
    act(() => stream.frame("counts", { needs_you: 1 }));
    expect(state()).toBe("live");

    // A server closing its own stream is not an error — it is what a restart looks like from
    // here — and it used to leave the loop with no error, no report and no reason at all.
    mocks.subscribe.mockRejectedValue(new Error("Failed to fetch"));
    act(() => stream.close());
    await tick(0);
    expect(state()).toBe("degraded");
    expect(reason()).toBe("the server closed the live stream");

    await tick(QUIET_MS);
    expect(state()).toBe("down");
    const first = screen.getByText(/^last heard /).textContent ?? "";
    expect(first).toMatch(/^last heard \d+s ago · Failed to fetch · \d reconnects have failed$/);

    /* THE CLOCK MUST NOT FREEZE. At this point the next reconnect is 8s away, so nothing in
       the leader loop will re-render this component for another 8 seconds — and before the
       watchdog re-published while not live, "last heard 3s ago" would have sat on screen
       being wrong by an ever-widening margin. Five seconds is one watchdog tick. */
    await tick(5_000);
    expect(screen.getByText(/^last heard /).textContent).not.toBe(first);
    expect(screen.getByText(/^last heard /).textContent).toMatch(/^last heard \d+s ago · /);
  });
});

describe("the refused stream", () => {
  it("retries a dropped connection quietly: one that comes back inside two seconds draws no banner", async () => {
    /* "This tab stopped updating · network error" must not show for a socket the
       reconnect ladder has back a second later. */
    const stream = openStream();
    mocks.subscribe.mockRejectedValueOnce(new Error("network error"));
    mount();
    await tick(0);
    expect(state()).toBe("degraded");
    expect(banner()).toBeNull();
    await tick(1_000);
    act(() => stream.frame("hello", {}));
    await tick(5_000);
    expect(state()).toBe("live");
    expect(banner()).toBeNull();
  });

  it("says nothing of a page being left, and a new page never takes another page's trouble as its own", async () => {
    /* The page before this one wrote its last moment, a stream the browser cut as it left, into the snapshot every tab seeds from. */
    mocks.readSnapshot.mockReturnValue({ identity: null, counts: {}, revisions: {}, staleBuild: false,
      link: { state: "degraded", reason: "network error", heardAt: 1, changedAt: 1, troubleSince: 1, calm: "live" } });
    let cut: (error: Error) => void = () => {};
    mocks.subscribe.mockReturnValue(new Promise<Response>(() => {}));
    mount();
    expect(state()).toBe("connecting");
    await tick(QUIET_MS + 1);
    expect(screen.queryByText("This tab stopped updating")).toBeNull();
    cleanup();

    mocks.readSnapshot.mockReturnValue(null);
    mocks.subscribe.mockReset();
    mocks.subscribe.mockResolvedValue({} as Response);
    mocks.readSSE.mockImplementation((_response: Response, onFrame: (event: string, data: unknown) => void) => {
      onFrame("hello", {});
      return new Promise<void>((_resolve, reject) => { cut = reject; });
    });
    mount();
    await tick(0);
    expect(state()).toBe("live");
    act(() => { window.dispatchEvent(new Event("pagehide")); });
    await act(async () => { cut(new TypeError("network error")); });
    await tick(QUIET_MS + 1);
    expect(state()).toBe("live");
    expect(mocks.report).not.toHaveBeenCalled();
  });

  it("names the tab limit instead of crying outage when the server refuses with 429", async () => {
    /* THE DEFECT: a refused stream fell into the generic reconnect ladder, so past its
       `down` threshold the banner read "OpenAssist is not answering · stream 429 · N
       reconnects have failed" — while every other call on the page succeeded. A refusal is
       the server answering with "no", not an outage: it must stay `degraded` with the
       sentence the reader can act on, and the retry must wait out the ceiling instead of
       hammering a cap that only a closed tab releases. */
    mocks.subscribe.mockRejectedValue(new ApiError(429, "stream 429"));
    mount();

    await tick(0);
    expect(state()).toBe("degraded");
    expect(reason()).toBe("too many open tabs; close one");
    await tick(QUIET_MS + 1);
    expect(screen.getByText("This tab stopped updating")).toBeTruthy();
    expect(screen.queryByText("OpenAssist is not answering")).toBeNull();

    // Long past the point where the generic ladder goes `down`.
    await tick(120_000);
    expect(state()).toBe("degraded");
    expect(reason()).toBe("too many open tabs; close one");
    expect(screen.queryByText("OpenAssist is not answering")).toBeNull();
    expect(mocks.report).toHaveBeenCalledWith(expect.objectContaining({
      kind: "stream", message: "too many open tabs; close one",
    }));
  });
});

describe("the rail's light", () => {
  it("tells the four states apart by shape and by word, never by hue alone", () => {
    // The defect this pins: `connecting` and `degraded` rendered the same character in
    // different colours, which is unreadable to anyone whose screen or eyes do not separate
    // those two hues — and `degraded` and `down` now deliberately SHARE a hue, so the word
    // is the only thing keeping them apart and it has to be there.
    const glyphs = Object.values(LINK_GLYPH);
    const words = Object.values(LINK_WORD);
    expect(glyphs).toHaveLength(4);
    expect(new Set(glyphs).size).toBe(4);
    expect(new Set(words).size).toBe(4);
    expect(words.every((w) => w.trim().length > 0)).toBe(true);
  });
});

describe("the banner's placement", () => {
  it("is in normal flow, never a fixed overlay", async () => {
    // The defect: a `position: fixed` banner sat over the chat composer on phones
    // (blocking typing) and over page headers on desktop — both screenshot-proven.
    // The banner now lives in normal flow at the top of the content column.
    mocks.subscribe.mockRejectedValue(new Error("Failed to fetch"));
    mount();
    await tick(QUIET_MS + 1);
    const el = banner();
    expect(el).not.toBeNull();
    const tokens = (el!.getAttribute("class") ?? "").split(/\s+/);
    expect(tokens).not.toContain("fixed");
  });

  it("dismisses per state, and a new state arrives visible", async () => {
    // Dismissing `degraded` must not dismiss a later `down`: the dismissal records
    // WHICH state was dismissed.
    /* Degraded past the quiet (a refused stream stays degraded), then the server stops answering: down. */
    mocks.subscribe.mockRejectedValue(new ApiError(429, "stream 429"));
    mount();
    await tick(QUIET_MS + 1);
    expect(state()).toBe("degraded");
    expect(banner()).not.toBeNull();

    await act(async () => {
      screen.getByRole("button", { name: "dismiss connection notice" }).click();
    });
    expect(banner()).toBeNull();

    mocks.subscribe.mockRejectedValue(new Error("Failed to fetch"));
    await tick(60_000);              // the refusal's 30 s waits, then the third failed reconnect -> down
    expect(state()).toBe("down");
    expect(banner()).not.toBeNull();
    expect(screen.getByText("OpenAssist is not answering")).toBeTruthy();
  });
});
