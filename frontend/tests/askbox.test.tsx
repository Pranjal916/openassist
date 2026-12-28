/* The ask box, as Chat draws it: the caller can hold the text, and a run it can end turns Send into Stop.
 * Alone (Today) the box holds and clears its own text. */
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useState } from "react";

import { AskBox } from "../src/kernel/ui/AskBox";

const base = { label: "message", placeholder: "Ask", sendLabel: "send" };

describe("an ask box on its own", () => {
  it("holds its text, sends it trimmed and clears itself", () => {
    const onSend = vi.fn();
    render(<AskBox {...base} onSend={onSend} />);
    const area = screen.getByLabelText("message") as HTMLTextAreaElement;
    fireEvent.change(area, { target: { value: "  hello  " } });
    fireEvent.keyDown(area, { key: "Enter" });
    expect(onSend).toHaveBeenCalledWith("hello");
    expect(area.value).toBe("");
  });

  it("sends nothing for spaces, and Shift+Enter is a new line", () => {
    const onSend = vi.fn();
    render(<AskBox {...base} onSend={onSend} />);
    const area = screen.getByLabelText("message");
    fireEvent.change(area, { target: { value: "   " } });
    fireEvent.keyDown(area, { key: "Enter" });
    fireEvent.change(area, { target: { value: "a" } });
    fireEvent.keyDown(area, { key: "Enter", shiftKey: true });
    expect(onSend).not.toHaveBeenCalled();
    expect((screen.getByRole("button", { name: "send" }) as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("an ask box whose caller holds the text", () => {
  function Held({ onSend }: { onSend: (t: string) => void }) {
    const [draft, setDraft] = useState("seeded");
    return <AskBox {...base} value={draft} onChange={setDraft} onSend={onSend} />;
  }

  it("shows the caller's words and leaves clearing them to the caller", () => {
    const onSend = vi.fn();
    render(<Held onSend={onSend} />);
    const area = screen.getByLabelText("message") as HTMLTextAreaElement;
    expect(area.value).toBe("seeded");
    fireEvent.keyDown(area, { key: "Enter" });
    expect(onSend).toHaveBeenCalledWith("seeded");
    expect(area.value).toBe("seeded");
  });
});

describe("an ask box that can end a run", () => {
  const run = (busy: boolean, extra: Partial<React.ComponentProps<typeof AskBox>> = {}) => {
    const onStop = vi.fn();
    const onSend = vi.fn();
    render(<AskBox {...base} value="typed while busy" onChange={() => {}} onSend={onSend}
      busy={busy} onStop={onStop} stopLabel="stop this run" {...extra} />);
    return { onStop, onSend };
  };

  it("is Send while idle", () => {
    run(false);
    expect(screen.getByRole("button", { name: "send" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "stop this run" })).toBeNull();
  });

  it("is Stop while a run goes, drawn as a neutral line button, and Send is gone while the box is empty", () => {
    const { onStop } = run(true, { value: "" });
    expect(screen.getByRole("button", { name: "stop this run" }).className).not.toContain("bg-stop");
    expect(screen.queryByRole("button", { name: "send" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "stop this run" }));
    expect(onStop).toHaveBeenCalledTimes(1);
  });

  it("puts Send beside Stop once there are words in the box, so a phone, which has no Enter to press, can steer the run", () => {
    const { onStop, onSend } = run(true);
    const buttons = screen.getAllByRole("button").map((button) => button.getAttribute("aria-label"));
    expect(buttons, "Stop, then Send at the right, where the idle Send is").toEqual(["stop this run", "send"]);
    fireEvent.click(screen.getByRole("button", { name: "send" }));
    expect(onSend).toHaveBeenCalledWith("typed while busy");
    expect(onStop).not.toHaveBeenCalled();
  });

  it("offers no Send to a run that is being stopped: nothing would read it", () => {
    run(true, { stopping: true });
    expect(screen.queryByRole("button", { name: "send" })).toBeNull();
  });

  it("⌘/Ctrl+Enter stops and sends nothing; plain Enter still queues a send", () => {
    const { onStop, onSend } = run(true);
    const area = screen.getByLabelText("message");
    fireEvent.keyDown(area, { key: "Enter", metaKey: true });
    expect(onStop).toHaveBeenCalledTimes(1);
    expect(onSend).not.toHaveBeenCalled();
    fireEvent.keyDown(area, { key: "Enter" });
    expect(onSend).toHaveBeenCalledWith("typed while busy");
  });

  it("Stop is disabled while the stop is pending", () => {
    run(true, { stopping: true });
    expect((screen.getByRole("button", { name: "stop this run" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("a box with no stop keeps Send even while its caller is busy (Today)", () => {
    render(<AskBox {...base} onSend={() => {}} busy />);
    expect(screen.getByRole("button", { name: "send" })).toBeTruthy();
  });
});
