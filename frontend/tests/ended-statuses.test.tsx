/* `abandoned` and `cancelled`: two endings the run-recovery reaper writes where a silent room used to read `error`
 * (`core/loop/reap.py`). A turn's `done` frame and the thread's stored row both carry them. Each must read as an
 * ended turn in plain words: never a spinner, never a raw status word, never the "still arriving" look a row with
 * an unfamiliar status used to get.
 *
 * `abandoned` is a turn that lost its answer (a restart took the room), so it is a failed turn with its Retry.
 * `cancelled` is a stop, which is not a failure: it is drawn as the stopped turn the owner's own Stop draws.
 */
import { act, render, renderHook, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ stream: vi.fn(), api: vi.fn() }));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  stream: mocks.stream,
  api: mocks.api,
}));

import { applyFrame } from "../src/kernel/lib/chatframes";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { useChatTurn } from "../src/kernel/lib/useChatTurn";
import { Thread } from "../src/surfaces/chat/Thread";

import type { FrameSink } from "../src/kernel/lib/chatframes";
import type { Message } from "../src/kernel/lib/turntypes";

type FrameHandler = (name: string, payload: unknown) => void;

/** A sink that keeps what `patch` set, which is all a `done` frame's reading of its status needs. */
function sinkOf() {
  const patched: Record<string, unknown> = {};
  const sink: FrameSink = {
    patch: (fields) => { Object.assign(patched, fields); },
    trace: () => {}, addThinking: () => {}, addCost: () => {}, rememberTrace: () => {},
    addStream: () => {}, addUse: () => {}, addStep: () => {},
  };
  return { sink, patched };
}

describe("a done frame that ends abandoned or cancelled", () => {
  it("draws abandoned as a failed turn in the server's own sentence", () => {
    const { sink, patched } = sinkOf();
    applyFrame("done", { status: "abandoned", output: "The room stopped answering during a restart." }, sink);
    expect(patched.state).toBe("failed");
    expect(patched.output).toBe("The room stopped answering during a restart.");
  });

  it("says abandoned in plain words when the frame brought none, never the bare status", () => {
    const { sink, patched } = sinkOf();
    applyFrame("done", { status: "abandoned" }, sink);
    expect(patched.state).toBe("failed");
    expect(String(patched.output)).not.toMatch(/\(abandoned\)|^abandoned$/);
    expect(String(patched.output)).toMatch(/lost in a restart/);
  });

  it("draws cancelled as a stopped turn, not a failed one", () => {
    const { sink, patched } = sinkOf();
    applyFrame("done", { status: "cancelled", output: "Stopped while the room was restarting." }, sink);
    expect(patched.state).toBe("stopped");
    expect(patched.output).toBe("Stopped while the room was restarting.");
  });

  it("says cancelled in plain words when the frame brought none", () => {
    const { sink, patched } = sinkOf();
    applyFrame("done", { status: "cancelled" }, sink);
    expect(patched.state).toBe("stopped");
    expect(String(patched.output)).not.toMatch(/\(cancelled\)|^cancelled$/);
    expect(String(patched.output)).toMatch(/stopped/i);
  });
});

describe("a done frame that ends over the budget", () => {
  it.each(["budget_exceeded"])("draws %s as a failed turn in the server's own sentence", (status) => {
    const { sink, patched } = sinkOf();
    applyFrame("done", { status, output: "It ended here, and this says why." }, sink);
    expect(patched.state).toBe("failed");
    expect(patched.output).toBe("It ended here, and this says why.");
  });
});

describe("a turn whose stream ends abandoned or cancelled", () => {
  function wrapper({ children }: { children: React.ReactNode }) {
    return <TurnProvider>{children}</TurnProvider>;
  }

  it.each([["abandoned", "failed"], ["cancelled", "stopped"]])(
    "%s ends the turn as %s and frees the composer, with nothing left running", async (status, state) => {
      mocks.stream.mockImplementation(async (_path: string, _body: unknown, onFrame: FrameHandler) => {
        onFrame("accepted", { trace_id: `t-${status}`, session: "s1", message_id: 1 });
        onFrame("done", { status, trace_id: `t-${status}` });
      });
      const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });
      await act(async () => { await result.current.send("what is the bike called?", "s1", async () => "s1"); });

      const turn = result.current.turns.find((t) => t.session === "s1")!;
      expect(turn.state).toBe(state);
      expect(["running", "reconnecting", "queued"]).not.toContain(turn.state);
      expect(result.current.busy).toBe(false);
    });
});

describe("a stored row that says abandoned or cancelled", () => {
  class Watcher { observe() {} disconnect() {} unobserve() {} }
  const Q = (id: number, seq: number): Message => ({ id, seq, role: "user", content: "what is the bike called", created_ms: seq });
  const A = (id: number, seq: number, over: Partial<Message>): Message => ({
    id, seq, role: "assistant", content: "", status: "ok", trace_id: `t${id}`, created_ms: seq, work: [] as never, ...over });

  function thread(messages: Message[]) {
    const onSend = vi.fn();
    const view = render(
      <MemoryRouter initialEntries={["/chat/s1"]}>
        <Thread messages={messages} turns={[]} busy={false} onRetry={vi.fn()} onPinnedChange={() => {}} pinned onSend={onSend} session="s1" />
      </MemoryRouter>);
    return { onSend, view };
  }

  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => {
      if (path === "/sessions/s1/children") return Promise.resolve({ forks: [], tasks: [] });
      if (path === "/providers") return Promise.resolve({ providers: [] });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  });

  it("draws abandoned as a failed turn with its Retry, not as one still arriving", () => {
    const SAID = "This turn was lost in a restart before it finished.";
    const { onSend } = thread([Q(1, 1), A(2, 2, { status: "abandoned", content: SAID })]);
    const failed = screen.getByTestId("failed-turn");
    expect(failed.textContent).toContain("lost in a restart");
    expect(failed.closest(".turn")!.className).toContain("border-l-stop");
    expect(failed.closest(".turn")!.className).not.toContain("border-l-line-hi");
    screen.getByRole("button", { name: /^Retry/ }).click();
    expect(onSend).toHaveBeenCalledWith("what is the bike called", { replaces: 1 });
  });

  it.each(["budget_exceeded"])(
    "draws %s as a failed turn with its Retry, as the live turn is, and not as one still arriving", (status) => {
    const { onSend } = thread([Q(1, 1), A(2, 2, { status, content: "It ended here, and this says why." })]);
    const failed = screen.getByTestId("failed-turn");
    expect(failed.textContent).toContain("this says why");
    expect(failed.closest(".turn")!.className).toContain("border-l-stop");
    expect(failed.closest(".turn")!.className).not.toContain("border-l-line-hi");
    screen.getByRole("button", { name: /^Retry/ }).click();
    expect(onSend).toHaveBeenCalledWith("what is the bike called", { replaces: 1 });
  });

  it("still draws a status it does not know as pending, which is what the look is for", () => {
    thread([Q(1, 1), A(2, 2, { status: "queued", content: "Working on it." })]);
    expect(screen.getByText("Working on it.").closest(".turn")!.className).toContain("border-l-line-hi");
  });

  it("draws cancelled as a plain ended turn: its words, no failure, no pending look", () => {
    thread([Q(1, 1), A(2, 2, { status: "cancelled", content: "Stopped while the room was restarting." })]);
    const words = screen.getByText("Stopped while the room was restarting.");
    expect(screen.queryByTestId("failed-turn")).toBeNull();
    expect(words.closest(".turn")!.className).not.toContain("border-l-line-hi");
    expect(words.closest(".turn")!.className).not.toContain("border-l-stop");
  });
});
