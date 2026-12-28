/* THE BAR UNDER AN ANSWER: Details, Copy and Regenerate beside the receipt. The walls: Copy puts the answer's source on the
 * clipboard and says whether it did; Regenerate asks the question above again and replaces it; a running turn offers neither
 * (there is no whole answer yet); an answer with no recorded trace still has them but no Details; and nothing is drawn that has
 * nothing behind it (no Fork until a fork exists to open).
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { Thread } from "../src/surfaces/chat/Thread";

import type { Message, Turn } from "../src/kernel/lib/turntypes";

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

const write = vi.fn();

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  write.mockReset().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { value: { writeText: write }, configurable: true });
  mocks.api.mockImplementation((path: string) => {
    if (path === "/providers") return Promise.resolve({ providers: [] });
    if (path === "/runs/t-1/trace") {
      return Promise.resolve({ contract: "trace/2", trace_id: "t-1", steps: [{
        seq: 1, kind: "model_call", ts: 1_050, span_id: "m1", parent_id: null, provider: "custom", model: "stub-large", tier: "fast",
        tokens_in: 10, tokens_out: 5, cache_read: 0, cost: 0.004, allowed: 1, latency_ms: 100, status: "ok" }] });
    }
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
});
afterEach(() => vi.unstubAllGlobals());

const ASKED: Message = { id: 1, seq: 1, role: "user", content: "what is the bike called", created_ms: 1_000 };
const TRACED: Message = {
  id: 2, seq: 2, role: "assistant", content: "The bike is **Nimbus**.", status: "ok", trace_id: "t-1", created_ms: 1_100,
  work: [{ kind: "model_call", span_id: "m1", provider: "custom", model: "stub-large", tokens_in: 10, tokens_out: 5, cost: 0.004,
           ts: 1_050 }] as never,
};
const BARE: Message = { ...TRACED, id: 4, seq: 4, trace_id: undefined, work: undefined, content: "Fine." };

function thread(messages: Message[], turns: Turn[] = [], onSend: ((t: string, o?: { replaces?: number }) => void) | null = () => {},
                extra: { tree?: Message[]; onSwitch?: (id: number) => void } = {}) {
  return render(
    <MemoryRouter>
      <Thread messages={messages} turns={turns} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={onSend ?? undefined}
        tree={extra.tree} onSwitch={extra.onSwitch} />
    </MemoryRouter>);
}

describe("the answer bar", () => {
  it("draws Details, Copy and Regenerate with the receipt on the same row, and no Fork", () => {
    thread([ASKED, TRACED]);
    const bar = screen.getByTestId("answer-bar");
    expect(within(bar).getByRole("button", { name: "Details" }).getAttribute("aria-expanded")).toBe("false");
    expect(within(bar).getByRole("button", { name: "Copy answer" })).toBeTruthy();
    expect(within(bar).getByRole("button", { name: "Regenerate" })).toBeTruthy();
    expect(within(bar).getByTestId("receipt").textContent).toContain("stub-large");
    expect(screen.queryByRole("button", { name: /fork/i })).toBeNull();
    // The old text verb is gone.
    expect(screen.queryByRole("button", { name: "answer this question again" })).toBeNull();
  });

  it("Details opens the trace under the bar and Details again closes it", async () => {
    thread([ASKED, TRACED]);
    const details = screen.getByRole("button", { name: "Details" });
    fireEvent.click(details);
    expect(details.getAttribute("aria-expanded")).toBe("true");
    await waitFor(() => expect(screen.getByTestId("trace-count")).toBeTruthy());
    fireEvent.click(details);
    expect(details.getAttribute("aria-expanded")).toBe("false");
  });

  it("Copy writes the answer's source and says Copied.", async () => {
    thread([ASKED, TRACED]);
    fireEvent.click(screen.getByRole("button", { name: "Copy answer" }));
    await waitFor(() => expect(write).toHaveBeenCalledWith("The bike is **Nimbus**."));
    expect((await screen.findByTestId("answer-toast")).textContent).toBe("Copied.");
  });

  it("Copy says so when the clipboard refuses, rather than reading as a success", async () => {
    write.mockRejectedValue(new Error("denied"));
    thread([ASKED, TRACED]);
    fireEvent.click(screen.getByRole("button", { name: "Copy answer" }));
    expect((await screen.findByTestId("answer-toast")).textContent).toMatch(/^Could not copy/);
  });

  it("Regenerate sends the question above again, replacing it, and says both versions are kept", async () => {
    const send = vi.fn();
    thread([ASKED, TRACED], [], send);
    fireEvent.click(screen.getByRole("button", { name: "Regenerate" }));
    expect(send).toHaveBeenCalledWith("what is the bike called", { replaces: 1 });
    expect((await screen.findByTestId("answer-toast")).textContent).toBe("Regenerating. Both versions are kept.");
  });

  it("an answer with no recorded trace has Copy and Regenerate but no Details and no receipt", () => {
    thread([ASKED, BARE]);
    expect(screen.queryByRole("button", { name: "Details" })).toBeNull();
    expect(screen.queryByTestId("receipt")).toBeNull();
    expect(screen.getByRole("button", { name: "Copy answer" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Regenerate" })).toBeTruthy();
  });

  it("offers no Regenerate where the thread cannot send", () => {
    thread([ASKED, TRACED], [], null);
    expect(screen.queryByRole("button", { name: "Regenerate" })).toBeNull();
    expect(screen.getByRole("button", { name: "Copy answer" })).toBeTruthy();
  });
});

describe("the versions of an answer", () => {
  /* The question was asked twice with the same words (a regeneration): two sibling questions, each with its answer. The branch on
     screen is the second. */
  const Q1: Message = { id: 1, seq: 1, role: "user", content: "what is the bike called", parent_id: null, created_ms: 1_000 };
  const A1: Message = { ...TRACED, id: 2, seq: 2, parent_id: 1, content: "Nimbus." };
  const Q2: Message = { ...Q1, id: 3, seq: 3, parent_id: null, replaces_id: 1, created_ms: 2_000 };
  const A2: Message = { ...TRACED, id: 4, seq: 4, parent_id: 3, content: "Cirrus.", trace_id: "t-2" };
  const TREE = [Q1, A1, Q2, A2];

  it("draws 1 / 2 in the bar where an answer was asked again, and pages to the other branch's tip", () => {
    const go = vi.fn();
    thread([Q2, A2], [], () => {}, { tree: TREE, onSwitch: go });
    const versions = screen.getByRole("group", { name: "Answer version" });
    expect(versions.textContent).toBe("2 / 2");
    expect((screen.getByRole("button", { name: "Next version" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Previous version" }));
    expect(go).toHaveBeenCalledWith(2);
  });

  it("is not drawn on an answer that was never asked again, and the question carries no pager for a re-ask", () => {
    thread([ASKED, TRACED], [], () => {}, { tree: [ASKED, TRACED], onSwitch: () => {} });
    expect(screen.queryByRole("group", { name: "Answer version" })).toBeNull();
    cleanup();
    thread([Q2, A2], [], () => {}, { tree: TREE, onSwitch: () => {} });
    expect(screen.queryByRole("group", { name: "Message version" }), "a re-ask is the answer's version, not the question's").toBeNull();
  });

  it("an edit is a version of the question, not of the answer", () => {
    const edited: Message = { ...Q1, id: 5, seq: 5, content: "what is the bike's name", replaces_id: 1 };
    const answer: Message = { ...TRACED, id: 6, seq: 6, parent_id: 5, trace_id: "t-3" };
    thread([edited, answer], [], () => {}, { tree: [Q1, A1, edited, answer], onSwitch: () => {} });
    expect(screen.queryByRole("group", { name: "Answer version" })).toBeNull();
    /* The question's pager is the prototype's: a group named Message version with Previous version and Next version around "2 / 2", and the pencil after it. */
    const versions = screen.getByRole("group", { name: "Message version" });
    expect(versions.textContent).toBe("2 / 2");
    expect((within(versions).getByRole("button", { name: "Next version" }) as HTMLButtonElement).disabled).toBe(true);
    expect((within(versions).getByRole("button", { name: "Previous version" }) as HTMLButtonElement).disabled).toBe(false);
    const bar = screen.getByTestId("question-bar");
    expect(within(bar).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["Previous version", "Next version", "change this question and try again"]);
  });

  it("pages to the other version of an edited question by its tip", () => {
    const go = vi.fn();
    const edited: Message = { ...Q1, id: 5, seq: 5, content: "what is the bike's name", replaces_id: 1 };
    const answer: Message = { ...TRACED, id: 6, seq: 6, parent_id: 5, trace_id: "t-3" };
    thread([edited, answer], [], () => {}, { tree: [Q1, A1, edited, answer], onSwitch: go });
    fireEvent.click(screen.getByRole("button", { name: "Previous version" }));
    expect(go).toHaveBeenCalledWith(A1.id);
  });

  it("a question that was never edited has the pencil and no pager, and the pencil is under the plate, not inside it", () => {
    thread([ASKED, TRACED], [], () => {}, { tree: [ASKED, TRACED], onSwitch: () => {} });
    expect(screen.queryByRole("group", { name: "Message version" })).toBeNull();
    const bar = screen.getByTestId("question-bar");
    expect(within(bar).getAllByRole("button")).toHaveLength(1);
    expect(screen.getByTestId("asked").closest("div.turn")!.contains(bar)).toBe(true);
    expect(screen.getByTestId("asked").parentElement!.contains(bar), "under the plate, so `.turn:hover` reaches it").toBe(false);
    expect(bar.querySelector(".row-actions")).not.toBeNull();
  });
});
