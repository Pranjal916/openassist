/* Consent opens in another tab, so this one hears nothing when it finishes. `openConsent` reads the
 * connector's status ONCE when this tab is looked at again, and every place that starts a consent
 * goes through it. */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { openConsent } from "../src/kernel/lib/consent";
import { ConnectRow } from "../src/surfaces/settings/Security";

const URL = "https://accounts.google.com/consent";
const item = {
  slug: "gmail", name: "Gmail", vendor: "Google", siblings: [],
  live: { known: true, connected: false, account: null, client_configured: true },
};
const visibility = (state: "visible" | "hidden") => {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  fireEvent(document, new Event("visibilitychange"));
};

beforeEach(() => {
  mocks.api.mockReset();
  vi.spyOn(window, "open").mockReturnValue(null);
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
});
afterEach(() => { vi.restoreAllMocks(); });

describe("openConsent", () => {
  it("opens the consent in a tab of its own and reads nothing yet", () => {
    const back = vi.fn();
    openConsent(URL, back);
    expect(window.open).toHaveBeenCalledWith(URL, "_blank", "noopener");
    expect(back).not.toHaveBeenCalled();
  });

  it("reads once when the window is focused again, and not on the focus after", () => {
    const back = vi.fn();
    openConsent(URL, back);
    fireEvent.focus(window);
    fireEvent.focus(window);
    visibility("visible");
    expect(back).toHaveBeenCalledTimes(1);
  });

  it("keeps one pending wait when Connect is pressed twice: the return reads once, for the last press", () => {
    const first = vi.fn();
    const second = vi.fn();
    openConsent(URL, first);
    openConsent(URL, second);
    fireEvent.focus(window);
    visibility("visible");
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
  });

  it("waits through the tab being hidden, and reads when it is shown", () => {
    const back = vi.fn();
    openConsent(URL, back);
    visibility("hidden");
    expect(back).not.toHaveBeenCalled();
    visibility("visible");
    fireEvent.focus(window);
    expect(back).toHaveBeenCalledTimes(1);
  });
});

describe("a start of a consent reads the status when the owner comes back", () => {
  it("the Settings row", async () => {
    mocks.api.mockResolvedValue({ url: URL });
    const onChanged = vi.fn();
    render(<ConnectRow item={item as never} reachable={true} onChanged={onChanged} />);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Connect" })); });
    expect(onChanged).not.toHaveBeenCalled();
    fireEvent.focus(window);
    expect(onChanged).toHaveBeenCalledTimes(1);
  });
});
