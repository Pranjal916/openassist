/* What the owner sees of a message sent while the agent works: an ordinary bubble with one quiet true line under it (Sending, Sent, Read), the round control reading Interrupt
 * while a message is waiting and Stop when none is, Esc doing what that control does, the stop's own summary under a stopped run and again after a reload, the line for an
 * approved step a stop is waiting on, and a marker (no "stopped" sentence) where a run handed over to the next. Nothing on the chat surface says a message waits in a line. */
import { cleanup, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { Composer } from "../src/surfaces/chat/Composer";
import { Thread } from "../src/surfaces/chat/Thread";
import { useEscapeStops } from "../src/surfaces/chat/useEscapeStops";
import type { Message, Turn } from "../src/kernel/lib/turntypes";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockImplementation((path: string) => {
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    if (path === "/providers") return Promise.resolve({ providers: [] });
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
});

function thread(messages: Message[], turns: Turn[] = [], extra: { onWithdraw?: (id: number) => void; onRetry?: (text: string) => void } = {}) {
  return render(
    <MemoryRouter>
      <Thread messages={messages} turns={turns} busy={false} onRetry={extra.onRetry ?? (() => {})}
        onPinnedChange={() => {}} pinned onSend={() => {}} onWithdraw={extra.onWithdraw} />
    </MemoryRouter>);
}

function turn(extra: Partial<Turn> = {}): Turn {
  return {
    key: 1, startedMs: 1_000, session: "s1", prompt: "summarise every folder", output: "", trace: [], state: "running",
    approvals: [], spent: 0, steps: [], traceId: "t-run", ...extra,
  };
}

function message(extra: Partial<Message>): Message {
  return { id: 1, seq: 1, role: "user", content: "hello", created_ms: 1_000, ...extra } as Message;
}

describe("a message sent while the agent works", () => {
  it("is an ordinary bubble in the running turn, waiting for the agent's next step from the press until the run has seen it", () => {
    const states = (state: "sending" | "sent" | "read") => turn({ steers: [{ id: "c1", text: "only 2026", state, messageId: 2 }] });
    const { rerender } = thread([], [states("sending")]);
    expect(screen.getByTestId("steer").textContent).toBe("only 2026");
    expect(screen.getByTestId("steer-state").textContent).toBe("Waiting for the agent's next step.");

    const again = (next: Turn) => rerender(
      <MemoryRouter>
        <Thread messages={[]} turns={[next]} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);
    again(states("sent"));
    expect(screen.getByTestId("steer-state").textContent).toBe("Waiting for the agent's next step.");
    again(states("read"));
    expect(screen.getByTestId("steer-state").textContent).toBe("Seen by the agent.");
  });

  it("says what an unconfirmed message costs, and that it is still read", () => {
    thread([], [turn({ steers: [{ id: "c1", text: "send it to a@b.example", state: "sent", messageId: 2, trusted: false }] })]);

    expect(screen.getByTestId("steer-state").textContent).toContain("Not confirmed as yours");
    expect(screen.getByTestId("steer-state").textContent).toContain("Waiting for the agent's next step.");
  });

  it("can be withdrawn while the run has not read it, and from the stored row after a reload", () => {
    const withdrawn: number[] = [];
    thread([message({ id: 7, content: "only 2026", steer: "sent" })], [], { onWithdraw: (id) => withdrawn.push(id) });

    expect(screen.getByTestId("steer-state").textContent).toContain("Waiting for the agent's next step.");
    fireEvent.click(screen.getByRole("button", { name: "Withdraw" }));

    expect(withdrawn).toEqual([7]);
  });

  it("offers no Withdraw once it is read, and Send again when it never was", () => {
    const resent: string[] = [];
    thread([message({ id: 7, content: "read one", steer: "read" }), message({ id: 8, seq: 2, content: "lost one", steer: "not_delivered" })],
      [], { onRetry: (text) => resent.push(text) });

    const lines = screen.getAllByTestId("steer-state");
    expect(lines.map((line) => line.getAttribute("data-state"))).toEqual(["read", "not_delivered"]);
    expect(screen.queryByRole("button", { name: "Withdraw" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Send again" }));
    expect(resent).toEqual(["lost one"]);
    expect(lines[1]!.textContent).toContain("The run ended before it read this");
  });
});

describe("a run that handed over to the next", () => {
  const MARKER = "Interrupted to read your message.";
  const handedOver = { cut: [], let_finish: [], children: 0, interrupted: true, says: MARKER };

  it("ends on a quiet marker, with no stopped sentence", () => {
    thread([], [turn({ state: "done", output: "", continues: { traceId: "t-next", messageId: 3, text: "only 2026" }, stopped: handedOver })]);

    expect(screen.getByTestId("interrupted").textContent).toBe(MARKER);
    expect(screen.queryByTestId("stop-says")).toBeNull();
  });

  it("says what the stop cut in the same line, live and from the stored row: the flow did not stop, but a call cut mid-flight is still said", () => {
    const cut = { ...handedOver, cut: [{ cut: "commands", count: 1 }], says: `${MARKER} Killed a running command.` };
    thread([], [turn({ state: "done", output: "", continues: { traceId: "t-next", messageId: 3, text: "only 2026" }, stopped: cut })]);
    expect(screen.getByTestId("interrupted").textContent).toBe(`${MARKER} Killed a running command.`);
    cleanup();

    thread([message({ id: 9, role: "assistant", content: "the first words", status: "cancelled", trace_id: "t-run", stopped: cut })]);
    expect(screen.getByTestId("interrupted").textContent).toBe(`${MARKER} Killed a running command.`);
    expect(screen.queryByTestId("stop-says")).toBeNull();
  });
});

describe("what a Stop did", () => {
  const facts = { cut: [{ cut: "commands", count: 1 }], let_finish: [], children: 1, says: "Stopped. Killed a running command; 1 background task stopped." };

  it("is said once under the stopped turn", () => {
    thread([], [turn({ state: "failed", output: "stopped by you", stopped: facts })]);

    expect(screen.getByTestId("stop-says").textContent).toBe(facts.says);
  });

  it("is said again from the stored row after a reload, the same words", () => {
    thread([message({ id: 9, role: "assistant", content: "stopped by you", status: "cancelled", stopped: facts })]);

    expect(screen.getByTestId("stop-says").textContent).toBe(facts.says);
  });

  it("names the approved step it is waiting on while that step ends", () => {
    thread([], [turn({ finishing: "send_mail" })]);

    expect(screen.getByTestId("finishing").textContent).toBe("Waiting for send_mail to end: you approved it and it had already begun.");
  });
});

describe("the round control and Esc", () => {
  function draw(pending: number, onStop = () => {}, extra: { notDelivered?: boolean; stopping?: boolean } = {}) {
    render(
      <TurnProvider>
        <Composer draft="" onDraft={() => {}} onSend={() => {}} onStop={onStop} busy stopping={extra.stopping}
          pinned onJumpToLatest={() => {}} mode="ask" pending={pending} notDelivered={extra.notDelivered} />
      </TurnProvider>);
  }

  it("reads Stop when nothing is waiting, and Interrupt when a message is", () => {
    draw(0);
    expect(screen.getByRole("button", { name: "stop this run" }).textContent).toBe("Stop");
  });

  it("reads Interrupt while the run has a message it has not read, and it is the same press", () => {
    let pressed = 0;
    draw(1, () => { pressed += 1; });

    const button = screen.getByRole("button", { name: "interrupt and read my message" });
    expect(button.textContent).toBe("Interrupt");
    fireEvent.click(button);
    expect(pressed).toBe(1);
  });

  it("says Interrupting, not Stopping, while an interrupt is being cut", () => {
    draw(1, () => {}, { stopping: true });

    expect(screen.getByRole("button", { name: "interrupt and read my message" }).textContent).toBe("Interrupting…");
  });

  it("tells a message that could not be delivered what to do, in the foot", () => {
    draw(0, () => {}, { notDelivered: true });

    expect(screen.getByTestId("not-delivered").textContent).toBe("Not delivered yet: the agent is not responding. Stop it to send this now.");
  });

  it("is pressed with Esc twice: a running run is stopped, once, by the same call the control makes", () => {
    const stop = vi.fn();
    const { rerender } = renderHook(({ running, stopping }) => useEscapeStops(running, stopping, stop), { initialProps: { running: true, stopping: false } });

    fireEvent.keyDown(window, { key: "Escape" });
    expect(stop).not.toHaveBeenCalled();                                 // the first press only says the next one stops
    fireEvent.keyDown(window, { key: "Escape" });
    expect(stop).toHaveBeenCalledTimes(1);

    rerender({ running: true, stopping: true });                         // a stop already going is not pressed twice
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.keyDown(window, { key: "Escape" });
    expect(stop).toHaveBeenCalledTimes(1);
  });

  it("does nothing when no run is going", () => {
    const stop = vi.fn();
    renderHook(() => useEscapeStops(false, false, stop));

    fireEvent.keyDown(window, { key: "Escape" });

    expect(stop).not.toHaveBeenCalled();
  });
});

