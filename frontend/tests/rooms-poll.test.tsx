/* `useRooms` reads `GET /rooms` on a timer while a page that shows a room is open (rooms start and stop as calls come and go, and
 * neither moves a revision the stream carries). The timer must not cost anything nobody is looking at: it pauses while the tab is
 * hidden and reads once when the tab comes back, and a read that fails backs off instead of asking again at the same pace. */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { useRooms } from "../src/kernel/lib/rooms";

const ROW = { plugin: "gmail", room: "r1", up_s: 5, busy: false, runtime: "docker" };
const flush = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const hide = (hidden: boolean) => {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (hidden ? "hidden" : "visible") });
  document.dispatchEvent(new Event("visibilitychange"));
};

beforeEach(() => {
  vi.useFakeTimers();
  mocks.api.mockReset();
  hide(false);
});
afterEach(() => { vi.useRealTimers(); hide(false); });

describe("the rooms read", () => {
  it("is read every 15 s while the tab is showing", async () => {
    mocks.api.mockResolvedValue([ROW]);
    renderHook(() => useRooms());
    await flush(0);
    expect(mocks.api).toHaveBeenCalledTimes(1);
    await flush(15_000);
    expect(mocks.api).toHaveBeenCalledTimes(2);
    await flush(15_000);
    expect(mocks.api).toHaveBeenCalledTimes(3);
  });

  it("is not read while the tab is hidden, and is read once when it comes back", async () => {
    mocks.api.mockResolvedValue([ROW]);
    renderHook(() => useRooms());
    await flush(0);
    hide(true);
    await flush(120_000);
    expect(mocks.api).toHaveBeenCalledTimes(1);

    hide(false);
    await flush(0);
    expect(mocks.api).toHaveBeenCalledTimes(2);
  });

  it("waits longer after a failed read, up to a minute, and goes back to the quarter minute once one lands", async () => {
    mocks.api.mockRejectedValue(new Error("503"));
    const { result } = renderHook(() => useRooms());
    await flush(0);
    expect(result.current.error).toMatch(/503/);
    expect(mocks.api).toHaveBeenCalledTimes(1);

    await flush(15_000);
    expect(mocks.api).toHaveBeenCalledTimes(1);          // the quarter minute is not enough now
    await flush(15_000);
    expect(mocks.api).toHaveBeenCalledTimes(2);
    await flush(59_000);
    expect(mocks.api).toHaveBeenCalledTimes(2);          // and the pause after that is the ceiling, a minute
    await flush(1_000);
    expect(mocks.api).toHaveBeenCalledTimes(3);
    await flush(60_000);
    expect(mocks.api).toHaveBeenCalledTimes(4);          // and stays there

    mocks.api.mockResolvedValue([ROW]);
    await flush(60_000);
    expect(result.current.error).toBeNull();
    const healthy = mocks.api.mock.calls.length;
    await flush(15_000);
    expect(mocks.api.mock.calls.length).toBe(healthy + 1);
  });

  it("leaves no timer behind when the page closes", async () => {
    mocks.api.mockResolvedValue([ROW]);
    const view = renderHook(() => useRooms());
    await flush(0);
    view.unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});
