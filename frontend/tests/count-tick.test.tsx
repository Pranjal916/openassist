/* Motion budget entry 13, `.count-tick`: a rail count scales up and back once when it RISES from a number already read. The first read, a
 * fall and a count that stays do not tick; the animation is `transform` only, one-shot, and ends where it started. And the single-key
 * switch's start: on, unless this browser was told off. */

import { act, render, renderHook, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Badge } from "../src/kernel/shell/Rail";

const badge = () => screen.queryByRole("img", { name: /need you/ });

describe("the rail count", () => {
  it("ticks when the count rises, as a new element that plays once, and not on the first read, a fall or a repeat", () => {
    const { rerender } = render(<Badge n={undefined} />);
    expect(badge()).toBeNull();
    rerender(<Badge n={3} />);
    const first = badge()!;
    expect(first.textContent).toBe("3");
    expect(first.className).not.toContain("count-tick");

    rerender(<Badge n={4} />);
    const risen = badge()!;
    expect(risen).not.toBe(first);
    expect(risen.className).toContain("count-tick");

    rerender(<Badge n={4} />);
    expect(badge()).toBe(risen);
    rerender(<Badge n={2} />);
    expect(badge()).toBe(risen);
    expect(badge()!.textContent).toBe("2");
  });

  it("ticks again when a count that went to zero comes back, and draws nothing at zero", () => {
    const { rerender } = render(<Badge n={0} />);
    expect(badge()).toBeNull();
    rerender(<Badge n={1} />);
    expect(badge()!.className).toContain("count-tick");
    rerender(<Badge n={0} />);
    expect(badge()).toBeNull();
    rerender(<Badge n={2} />);
    expect(badge()!.className).toContain("count-tick");
  });

});

describe("the single-key switch's start", () => {
  it("is on, and off only once this browser was told off", async () => {
    for (const [stored, expected] of [[null, true], ["on", true], ["off", false]] as const) {
      vi.resetModules();
      if (stored === null) window.localStorage.removeItem("oa.single-keys"); else window.localStorage.setItem("oa.single-keys", stored);
      const { useSingleKeys } = await import("../src/kernel/lib/singlekeys");
      expect(renderHook(() => useSingleKeys()).result.current).toBe(expected);
    }
    window.localStorage.removeItem("oa.single-keys");
  });

  it("follows another tab of this browser: a storage event from it turns the keys off and on here", async () => {
    vi.resetModules();
    window.localStorage.removeItem("oa.single-keys");
    const { useSingleKeys } = await import("../src/kernel/lib/singlekeys");
    const { result } = renderHook(() => useSingleKeys());
    expect(result.current).toBe(true);
    window.localStorage.setItem("oa.single-keys", "off");
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: "oa.single-keys", newValue: "off" })); });
    expect(result.current).toBe(false);
    window.localStorage.removeItem("oa.single-keys");
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: null })); });
    expect(result.current).toBe(true);
    window.localStorage.setItem("oa.single-keys", "off");
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: "some.other.key" })); });
    expect(result.current).toBe(true);
    window.localStorage.removeItem("oa.single-keys");
  });
});
