/* The toast leaves 3.6 s after it first appears, however often its parent re-renders. */
import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Toast } from "../src/kernel/ui/Toast";

/* TOASTS STACK: every toast is drawn into one column, so two up at once never sit on each other, and a long line wraps instead of leaving the window. */

afterEach(() => vi.useRealTimers());

describe("Toast", () => {
  it("keeps its timer when the parent passes a new onGone", () => {
    vi.useFakeTimers();
    const first = vi.fn();
    const second = vi.fn();
    const { rerender } = render(<Toast message="saved" onGone={first} />);
    act(() => { vi.advanceTimersByTime(3000); });
    rerender(<Toast message="saved" onGone={second} />);
    act(() => { vi.advanceTimersByTime(599); });
    expect(second).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(1); });
    expect(second).toHaveBeenCalledTimes(1);
    expect(first).not.toHaveBeenCalled();
  });

  it("draws two toasts in one column, the newest on top, each its own status, none fixed on its own", () => {
    render(<><Toast message="Task saved." onGone={() => {}} testId="first" /><Toast message="Undo available." onGone={() => {}} testId="second" /></>);
    const stack = document.querySelector("[data-toast-stack]")!;
    expect(stack.children).toHaveLength(2);
    expect(stack.className).toContain("flex-col-reverse");
    const [first, second] = [screen.getByTestId("first"), screen.getByTestId("second")];
    expect([...stack.children]).toEqual([first, second]);
    for (const one of [first, second]) {
      expect(one.getAttribute("role")).toBe("status");
      expect(one.className).not.toMatch(/\bfixed\b/);
    }
  });

  it("wraps a long line inside the column instead of running out of the window", () => {
    render(<Toast message="Say good morning in one short sentence is saved, and off. One card is waiting for you in Approvals." onGone={() => {}} />);
    const words = screen.getByTestId("toast").firstElementChild as HTMLElement;
    expect(words.className).not.toContain("shrink-0");
    expect(words.className).toContain("min-w-0");
    expect(document.querySelector("[data-toast-stack]")!.className).toContain("max-w-[min(35rem,90vw)]");
  });
});
