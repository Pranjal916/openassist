/* A card whose exact call sat under its verbs opened scrolled, its What line cut on a desk (the lift ran past the box's empty
 * padding), and e48009f21 then stopped the lift at the What line, which left Allow greyed until the owner scrolled. The card lifts its call's last line into view, not its box's
 * foot: when What and the call both fit, both stay in sight; when they cannot, the call wins and Allow is live without a scroll. Once seen, the body gives back only as far as keeps
 * the call in it. jsdom draws no layout, so each part's place is set by hand: the body 100 px tall, the What line 10 px into it, the call's box below. */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Approval } from "../src/kernel/lib/approvaltypes";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";
import served from "./fixtures/wire/chat-offer-card.json";

const row = { ...served, id: 8, trace_id: "t-8", span_id: "s-8", session_id: "chat-8", requested_at: 0, expires_at: null,
  content_sha256: "a".repeat(64) } as unknown as Approval;

let PLACES: Record<string, [number, number]> = {};
let PADDING = "0px";
const scrolled = new WeakMap<Element, number>();

beforeEach(() => {
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const [top, bottom] = PLACES[(this as HTMLElement).dataset?.testid ?? ""] ?? [0, 768];
    const lift = this.closest("[data-testid='approval-body']") && (this as HTMLElement).dataset?.testid !== "approval-body"
      ? scrolled.get(this.closest("[data-testid='approval-body']")!) ?? 0 : 0;
    return { top: top - lift, bottom: bottom - lift, left: 0, right: 600, width: 600, height: bottom - top, x: 0, y: top - lift, toJSON: () => ({}) } as DOMRect;
  });
  Object.defineProperty(HTMLElement.prototype, "scrollTop", { configurable: true,
    get(this: HTMLElement) { return scrolled.get(this) ?? 0; }, set(this: HTMLElement, v: number) { scrolled.set(this, v); } });
  const computed = window.getComputedStyle.bind(window);
  vi.spyOn(window, "getComputedStyle").mockImplementation((el: Element, pseudo?: string | null) => {
    const style = computed(el, pseudo);
    if ((el as HTMLElement).dataset?.testid !== "approval-action") return style;
    return new Proxy(style, { get: (s, k) => (k === "paddingTop" || k === "paddingBottom" ? PADDING : Reflect.get(s, k)) });
  });
});

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("a card whose exact call opens under its verbs", () => {
  it("lifts the call into view even past its What line, and Allow is live without a scroll", () => {
    PLACES = { "approval-body": [100, 200], "approval-lines": [110, 130], "approval-action": [160, 240], "approval-verbs": [200, 260] };
    PADDING = "0px";
    render(<MemoryRouter><ApprovalCard row={row} /></MemoryRouter>);
    const body = screen.getByTestId("approval-body");
    act(() => { fireEvent.scroll(body); });  // the scroll the lift makes in a browser, which jsdom does not fire
    expect(body.scrollTop).toBeGreaterThan(0);
    expect(screen.getByTestId("approval-action").getBoundingClientRect().bottom).toBeLessThanOrEqual(body.getBoundingClientRect().bottom);
    expect(screen.getByRole("button", { name: /^Allow once/ })).toHaveProperty("disabled", false);
  });

  it("reads the call's text, not its box's empty foot: padding under the verbs moves nothing and holds nothing", () => {
    PLACES = { "approval-body": [100, 200], "approval-lines": [110, 130], "approval-action": [160, 210], "approval-verbs": [200, 260] };
    PADDING = "12px";
    render(<MemoryRouter><ApprovalCard row={row} /></MemoryRouter>);
    const body = screen.getByTestId("approval-body");
    expect(body.scrollTop).toBe(0);
    expect(screen.getByTestId("approval-lines").getBoundingClientRect().top).toBeGreaterThanOrEqual(body.getBoundingClientRect().top);
    expect(screen.getByRole("button", { name: /^Allow once/ })).toHaveProperty("disabled", false);
  });
});

describe("a card whose call is longer than its box, on a phone", () => {
  const long = { ...row, input_digest: "cat > notes/summary.md <<'EOF'", preview: { ...row.preview,
    action: "cat > notes/summary.md <<'EOF'\n" + "a line of the summary\n".repeat(40) + "EOF\n\nworking directory: /workspace" } } as Approval;

  it("lifts its notice, Details and the box's first lines out from under the verbs, so Allow's wait is said in sight", () => {
    // The face's three lines fill the 100 px body; the notice, Details and the box sit below it, under the verbs.
    PLACES = { "approval-body": [100, 200], "approval-lines": [110, 160], "approval-continues": [190, 210], "approval-details": [212, 236],
      "approval-action": [260, 460], "approval-verbs": [200, 360] };
    Object.defineProperty(HTMLElement.prototype, "scrollHeight", { configurable: true,
      get(this: HTMLElement) { return this.dataset?.testid === "approval-action" ? 900 : 0; } });
    Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true,
      get(this: HTMLElement) { return this.dataset?.testid === "approval-action" ? 200 : 0; } });
    try {
      render(<MemoryRouter><ApprovalCard row={long} /></MemoryRouter>);
      const body = screen.getByTestId("approval-body");
      const at = body.getBoundingClientRect();
      expect(body.scrollTop).toBeGreaterThan(0);
      expect(screen.getByTestId("approval-continues").getBoundingClientRect().top, "the notice is not lifted past the body's top").toBeGreaterThanOrEqual(at.top);
      expect(screen.getByTestId("approval-details").getBoundingClientRect().bottom, "Details is in sight").toBeLessThanOrEqual(at.bottom);
      expect(screen.getByTestId("approval-action").getBoundingClientRect().top, "the box's first lines are in sight").toBeLessThan(at.bottom);
      expect(screen.getByRole("button", { name: /^Allow once/ }), "a long call still waits to be read").toHaveProperty("disabled", true);
    } finally {
      delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollHeight;
      delete (HTMLElement.prototype as unknown as Record<string, unknown>).clientHeight;
    }
  });
});
