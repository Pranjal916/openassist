/* The `hello` frame's `contract` field — the reload `build_hash` cannot trigger on its own:
 * a hotfix that bumps a wire version with no bundle rebuild leaves `build_hash` matching
 * while this tab's parser no longer agrees with the server about a shape on the wire. */
import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  subscribe: vi.fn(),
  readSSE: vi.fn(),
  report: vi.fn(),
  reload: vi.fn(),
}));

vi.mock("../src/kernel/lib/api", () => ({
  subscribe: mocks.subscribe,
  readSSE: mocks.readSSE,
  onTurnsChanged: () => () => {},
  turnsInFlight: () => 0,
}));

vi.mock("../src/kernel/lib/leader", () => ({
  becomeLeaderThenRun: (run: () => void) => { void run(); },
  openChannel: () => null,
  readSnapshot: () => null,
  writeSnapshot: () => {},
}));

vi.mock("../src/kernel/lib/clientError", () => ({ report: mocks.report }));

import { StreamProvider } from "../src/kernel/lib/stream";
import { CONTRACT } from "../src/contract/wire";

Object.defineProperty(window, "location", {
  configurable: true,
  value: { reload: mocks.reload, href: "http://localhost/app" },
});

const mount = () => render(<StreamProvider><i /></StreamProvider>);

/** A stream that connects and stays open, handing back the emitter a test drives frames
 *  through — the same helper `link.test.tsx` uses for the identical mock. */
function openStream() {
  let emit: (event: string, data: unknown) => void = () => {};
  mocks.subscribe.mockResolvedValue({} as Response);
  mocks.readSSE.mockImplementation((_response: Response, onFrame: typeof emit) => {
    emit = onFrame;
    return new Promise<void>(() => {});
  });
  return { frame: (e: string, d: unknown) => emit(e, d) };
}

beforeEach(() => {
  vi.useFakeTimers();
  mocks.subscribe.mockReset();
  mocks.readSSE.mockReset();
  mocks.report.mockReset();
  mocks.reload.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

describe("the hello frame's contract field", () => {
  it("reloads an idle tab whose bundle speaks a different wire version", async () => {
    const stream = openStream();
    mount();
    await tick(0);
    act(() => stream.frame("hello", { contract: { ...CONTRACT, turn: CONTRACT.turn + 1 } }));
    expect(mocks.reload).toHaveBeenCalledTimes(1);
  });

  it("does nothing when the server's contract matches this build's", async () => {
    const stream = openStream();
    mount();
    await tick(0);
    act(() => stream.frame("hello", { contract: { ...CONTRACT } }));
    expect(mocks.reload).not.toHaveBeenCalled();
  });

  it("does nothing when the frame carries no contract at all (a server that predates it)",
     async () => {
       const stream = openStream();
       mount();
       await tick(0);
       act(() => stream.frame("hello", { build_hash: "same-build" }));
       expect(mocks.reload).not.toHaveBeenCalled();
     });
});
