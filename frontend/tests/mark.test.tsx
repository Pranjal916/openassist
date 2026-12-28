/* The mark is decoration unless it is given a name. */
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Mark } from "../src/kernel/ui/Mark";

describe("Mark", () => {
  it("hides itself from assistive tech by default", () => {
    const svg = render(<Mark />).container.querySelector("svg")!;
    expect(svg.getAttribute("aria-hidden")).toBe("true");
    expect(svg.getAttribute("role")).toBeNull();
    expect(svg.getAttribute("aria-label")).toBeNull();
  });
  it("is an image with that label when given a title", () => {
    const svg = render(<Mark title="OpenAssist" />).container.querySelector("svg")!;
    expect(svg.getAttribute("role")).toBe("img");
    expect(svg.getAttribute("aria-label")).toBe("OpenAssist");
    expect(svg.getAttribute("aria-hidden")).toBeNull();
  });
});

describe("states", () => {
  describe("the mark draws one window in four states", () => {
    const STATES = ["idle", "thinking", "waiting", "stopped"] as const;

    it("keeps the same frame and pane in every state, and a stop form beside them for the red one", () => {
      const drawn = STATES.map((state) => {
        const { container, unmount } = render(<Mark size={22} state={state} />);
        const frame = container.querySelector(".oa-frame")!;
        const pane = container.querySelector(".oa-pane")!;
        const found = [frame.getAttribute("x"), frame.getAttribute("width"), pane.getAttribute("x"), pane.getAttribute("width"), container.querySelector(".oa-stop .oa-bar") !== null].join();
        unmount();
        return found;
      });
      expect(new Set(drawn).size).toBe(1);
    });

    it("says its state on the element, so the stylesheet can draw the difference", () => {
      for (const state of STATES) {
        const { container, unmount } = render(<Mark size={22} state={state} />);
        const svg = container.querySelector("svg")!;
        expect(svg.getAttribute("data-state")).toBe(state);
        expect(svg.classList.contains(`st-${state}`)).toBe(true);
        unmount();
      }
    });

    it("thickens the stroke as the mark shrinks", () => {
      const stroke = (size: number) => {
        const { container, unmount } = render(<Mark size={size} />);
        const w = container.querySelector(".oa-frame")!.getAttribute("stroke-width");
        unmount();
        return Number(w);
      };
      expect(stroke(16)).toBeGreaterThan(stroke(24));
      expect(stroke(24)).toBeGreaterThan(stroke(96));
    });
  });
});
