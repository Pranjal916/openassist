/* The resize handle: the WAI-ARIA window splitter, keyboard and pointer, and the widths kept in this browser. */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { PANE_DEFAULTS, PANES_KEY, clampPane, paneWidths, rereadPaneWidths, setPaneWidth } from "../src/kernel/lib/panePrefs";
import { STEP, STEP_BIG, Splitter } from "../src/kernel/ui/Splitter";

function Harness({ start = 300, onChange = () => {} }: { start?: number; onChange?: (w: number, done: boolean) => void }) {
  const [width, setWidth] = useState(start);
  return <Splitter label="Resize Chats" controls="pane" value={width} min={220} max={460} reset={292}
    onChange={(w, done) => { setWidth(w); onChange(w, done); }} />;
}
const handle = () => screen.getByRole("separator", { name: "Resize Chats" });

describe("the splitter", () => {
  it("is a vertical separator with its value, limits and the pane it controls", () => {
    render(<Harness />);
    const h = handle();
    expect(h.getAttribute("aria-orientation")).toBe("vertical");
    expect([h.getAttribute("aria-valuenow"), h.getAttribute("aria-valuemin"), h.getAttribute("aria-valuemax")]).toEqual(["300", "220", "460"]);
    expect(h.getAttribute("aria-controls")).toBe("pane");
    expect(h.tabIndex).toBe(0);
  });

  it("moves by the arrow keys, further with Shift, to the limits on Home and End, and back to the default on Enter", () => {
    const seen = vi.fn();
    render(<Harness onChange={seen} />);
    fireEvent.keyDown(handle(), { key: "ArrowRight" });
    expect(handle().getAttribute("aria-valuenow")).toBe(String(300 + STEP));
    fireEvent.keyDown(handle(), { key: "ArrowLeft", shiftKey: true });
    expect(handle().getAttribute("aria-valuenow")).toBe(String(300 + STEP - STEP_BIG));
    fireEvent.keyDown(handle(), { key: "End" });
    expect(handle().getAttribute("aria-valuenow")).toBe("460");
    fireEvent.keyDown(handle(), { key: "ArrowRight" });
    expect(handle().getAttribute("aria-valuenow"), "never past the ceiling").toBe("460");
    fireEvent.keyDown(handle(), { key: "Home" });
    expect(handle().getAttribute("aria-valuenow")).toBe("220");
    fireEvent.keyDown(handle(), { key: "Enter" });
    expect(handle().getAttribute("aria-valuenow")).toBe("292");
    expect(seen.mock.calls.every(([, done]) => done === true), "a key press is kept at once").toBe(true);
  });

  it("puts the default back on a double-click", () => {
    render(<Harness start={400} />);
    fireEvent.doubleClick(handle());
    expect(handle().getAttribute("aria-valuenow")).toBe("292");
  });

  it("follows a drag each move and keeps the width once, on release; a centred column counts the drag twice", () => {
    const seen = vi.fn();
    render(<Harness onChange={seen} />);
    fireEvent.pointerDown(handle(), { button: 0, clientX: 100, pointerId: 1 });
    fireEvent.pointerMove(handle(), { clientX: 140, pointerId: 1 });
    fireEvent.pointerMove(handle(), { clientX: 150, pointerId: 1 });
    expect(handle().getAttribute("aria-valuenow")).toBe("350");
    fireEvent.pointerUp(handle(), { clientX: 150, pointerId: 1 });
    expect(seen.mock.calls).toEqual([[340, false], [350, false], [350, true]]);
    cleanup();
    const twice = vi.fn();
    render(<Splitter label="Resize the conversation" value={760} min={640} max={1280} reset={760} scale={2} onChange={twice} />);
    const h = screen.getByRole("separator");
    fireEvent.pointerDown(h, { button: 0, clientX: 0, pointerId: 2 });
    fireEvent.pointerMove(h, { clientX: 30, pointerId: 2 });
    fireEvent.pointerUp(h, { pointerId: 2 });
    expect(twice).toHaveBeenLastCalledWith(820, true);
  });

  it("is hidden under the phone line", () => {
    render(<Harness />);
    expect(handle().parentElement!.className).toContain("max-nav:hidden");
  });
});

describe("the widths, kept in this browser", () => {
  beforeEach(() => { localStorage.clear(); rereadPaneWidths(); });

  it("starts at the defaults the shell drew before handles existed, and clamps a stored or set width", () => {
    expect(paneWidths()).toEqual(PANE_DEFAULTS);
    expect(PANE_DEFAULTS).toEqual({ rail: 236, list: 292, thread: 760 });
    expect([clampPane("thread", 5000), clampPane("thread", 10), clampPane("rail", "wide")]).toEqual([1280, 640, 236]);
  });

  it("saves only a kept width, and reads it back on the next load", () => {
    setPaneWidth("list", 400, false);
    expect(localStorage.getItem(PANES_KEY)).toBeNull();
    setPaneWidth("list", 400, true);
    expect(JSON.parse(localStorage.getItem(PANES_KEY)!)).toMatchObject({ list: 400 });
    rereadPaneWidths();
    expect(paneWidths().list).toBe(400);
  });

  it("keeps the defaults without an error where storage cannot be read or written (a private window)", () => {
    const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    try {
      rereadPaneWidths();
      expect(paneWidths()).toEqual(PANE_DEFAULTS);
      expect(() => setPaneWidth("thread", 900)).not.toThrow();
      expect(paneWidths().thread, "the width holds for this page").toBe(900);
    } finally {
      get.mockRestore();
      set.mockRestore();
    }
  });
});
