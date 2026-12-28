/* The command seam's loop alarm is a RATE: a source that re-registers a few times a minute for an hour (the owner opening chat after chat) is an honest session, and a source
 * whose `deps` are not stable re-registers thousands of times in seconds. The alarm counted over the life of the page and went off at the 501st honest registration.
 * The clock is held, so the windows are exactly as long as the test says. */
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ report: vi.fn() }));
vi.mock("../src/kernel/lib/clientError", async (real) => ({ ...(await real<Record<string, unknown>>()), report: mocks.report }));

import { CommandProvider, resetChurn, useCommandSource } from "../src/kernel/shell/commands";

function Source({ n }: { n: number }) {
  useCommandSource(() => [{ id: `c${n}`, title: `Command ${n}`, run: () => {} } as never], [n]);
  return null;
}

let error: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 10, 7, 9, 0).getTime() });
  error = vi.spyOn(console, "error").mockImplementation(() => {});
  mocks.report.mockReset();
  resetChurn();
});
afterEach(() => { cleanup(); vi.useRealTimers(); error.mockRestore(); });

describe("the command source loop alarm", () => {
  it("stays quiet for a thousand registrations spread over an hour: that is a session, not a loop", () => {
    const view = render(<CommandProvider><Source n={0} /></CommandProvider>);
    for (let n = 1; n <= 1000; n++) {
      act(() => { vi.setSystemTime(Date.now() + 3_600); });
      act(() => { view.rerender(<CommandProvider><Source n={n} /></CommandProvider>); });
    }
    expect(error).not.toHaveBeenCalled();
    expect(mocks.report).not.toHaveBeenCalled();
  });

  it("says so once when a source re-registers hundreds of times inside one window, which is a loop", () => {
    const view = render(<CommandProvider><Source n={0} /></CommandProvider>);
    for (let n = 1; n <= 700; n++) act(() => { view.rerender(<CommandProvider><Source n={n} /></CommandProvider>); });
    expect(error).toHaveBeenCalledTimes(1);
    expect(String(error.mock.calls[0]?.[0])).toContain("re-registering itself in a loop");
    expect(mocks.report).toHaveBeenCalledTimes(1);
  });
});
