/* Reject on the plan card settles the turn on the page's own line, not the generic stop's — and
 * says why to the server, which stores that same line, so the thread keeps it through the refetch
 * and the reload that follow. */
import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ stream: vi.fn(), follow: vi.fn(), api: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  stream: mocks.stream, follow: mocks.follow, api: mocks.api,
}));

import { useChatTurn } from "../src/kernel/lib/useChatTurn";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import type { Message } from "../src/kernel/lib/turntypes";
import { mergeThread } from "../src/surfaces/chat/merge";

type FrameHandler = (name: string, payload: unknown) => void;
const wrapper = ({ children }: { children: React.ReactNode }) => <TurnProvider>{children}</TurnProvider>;

async function heldPlan() {
  mocks.stream.mockImplementation(async (_p: string, _b: unknown, onFrame: FrameHandler) => {
    onFrame("accepted", { trace_id: "t-plan" });
    onFrame("done", { status: "needs_spec", spec: { goal: "1. do it" }, trace_id: "t-plan" });
  });
  const hook = renderHook(() => useChatTurn("openassist-auto", "s1", "plan"), { wrapper });
  await act(async () => { await hook.result.current.send("do it", "s1", async () => "s1"); });
  return hook;
}

describe("rejectPlan", () => {
  it("cancels the run and keeps the plan-rejected line on the settled turn", async () => {
    mocks.api.mockResolvedValue({});
    const { result } = await heldPlan();
    expect(result.current.turns[0].state).toBe("paused");
    await act(async () => { result.current.rejectPlan(); });
    expect(mocks.api).toHaveBeenCalledWith("/runs/t-plan/cancel",
      { method: "POST", body: { reason: "plan-rejected" } });
    const turn = result.current.turns[0];
    expect(turn.state).toBe("stopped");
    expect(turn.spec).toBeUndefined();
    expect(turn.output).toBe("Plan rejected. Nothing ran.");
  });

  it("stop() on the same held plan still reads as a stop", async () => {
    mocks.api.mockResolvedValue({});
    const { result } = await heldPlan();
    await act(async () => { result.current.stop(); });
    expect(result.current.turns[0].output).toMatch(/^Stopped by you/);
    expect(mocks.api).toHaveBeenCalledWith("/runs/t-plan/cancel", { method: "POST" });
  });
});

describe("rejectPlan on a revived held plan", () => {
  it("cancels the revived trace and resolves true once it lands", async () => {
    mocks.api.mockReset();
    mocks.api.mockResolvedValue({});
    const hook = renderHook(() => useChatTurn("openassist-auto", "s1", "plan"), { wrapper });
    let landed: boolean | undefined;
    await act(async () => { landed = await hook.result.current.rejectPlan("t-revived"); });
    expect(mocks.api).toHaveBeenCalledWith("/runs/t-revived/cancel",
      { method: "POST", body: { reason: "plan-rejected" } });
    expect(landed).toBe(true);
  });

  it("resolves false when the cancel fails, so the card does not claim a rejection", async () => {
    mocks.api.mockReset();
    mocks.api.mockRejectedValue(new Error("nope"));
    const hook = renderHook(() => useChatTurn("openassist-auto", "s1", "plan"), { wrapper });
    let landed: boolean | undefined;
    await act(async () => { landed = await hook.result.current.rejectPlan("t-revived"); });
    expect(landed).toBe(false);
  });

  it("a local paused turn whose cancel fails resolves false and stays paused", async () => {
    const { result } = await heldPlan();
    mocks.api.mockReset();
    mocks.api.mockRejectedValue(new Error("nope"));
    let landed: boolean | undefined;
    await act(async () => { landed = await result.current.rejectPlan(); });
    expect(landed).toBe(false);
    expect(result.current.turns[0].state).toBe("paused");
  });
});

/* WHAT THE THREAD KEEPS. The cancel settles the pause bubble on the server and bumps the
 * conversation, the page refetches it, and `mergeThread` drops the local stopped turn (and the
 * revived card, whose `live` is gone) in favour of the stored row. So the words on screen after
 * the refetch, and after any reload, are the words the SERVER stored — which depends on what the
 * cancel said. This stands in for the server with its documented rule (`core/runs/cancel.py`: a
 * reject that says why keeps the page's line, a plain stop keeps the stop's) and reads the
 * conversation back through the real merge. */
const STOPPED = "Stopped by you while it was waiting; nothing it was waiting to do has run.";
const REJECTED = "Plan rejected. Nothing ran.";

function storedAfter(cancel: unknown, trace: string): Message[] {
  const reason = (cancel as { body?: { reason?: string } } | undefined)?.body?.reason;
  return [
    { id: 1, seq: 1, role: "user", status: null, trace_id: null, created_ms: 1_000,
      content: "do it" } as unknown as Message,
    { id: 2, seq: 2, role: "assistant", status: "cancelled", trace_id: trace, created_ms: 2_000,
      content: reason === "plan-rejected" ? REJECTED : STOPPED } as unknown as Message,
  ];
}

const cancelSent = (trace: string) =>
  mocks.api.mock.calls.find(([path]) => path === `/runs/${trace}/cancel`)?.[1];

/** Every assistant line a reader sees once the merge has settled: local turns, then stored rows. */
function readAfterRefetch(turns: Parameters<typeof mergeThread>[0], stored: Message[]) {
  const { shown, messages } = mergeThread(turns, stored, "s1", undefined);
  return [...shown.map((t) => t.output),
          ...messages.filter((m) => m.role !== "user").map((m) => m.content)];
}

describe("the refetch after a held plan is rejected", () => {
  it("reads the page's line, from the stored row, and the local turn is gone", async () => {
    mocks.api.mockReset();
    mocks.api.mockResolvedValue({});
    const { result } = await heldPlan();
    await act(async () => { result.current.rejectPlan(); });
    const optimistic = result.current.turns[0].output;

    const stored = storedAfter(cancelSent("t-plan"), "t-plan");
    const merged = mergeThread(result.current.turns, stored, "s1", undefined);

    expect(merged.live).toHaveLength(0);
    expect(readAfterRefetch(result.current.turns, stored)).toEqual([REJECTED]);
    expect(optimistic).toBe(REJECTED);
  });

  it("reads the page's line for a plan revived after a reload, where there is no local turn", async () => {
    mocks.api.mockReset();
    mocks.api.mockResolvedValue({});
    const hook = renderHook(() => useChatTurn("openassist-auto", "s1", "plan"), { wrapper });
    await act(async () => { await hook.result.current.rejectPlan("t-revived"); });

    const stored = storedAfter(cancelSent("t-revived"), "t-revived");

    expect(readAfterRefetch(hook.result.current.turns, stored)).toEqual([REJECTED]);
  });

  it("a plain stop on the same held plan reads as a stop (the control)", async () => {
    mocks.api.mockReset();
    mocks.api.mockResolvedValue({});
    const { result } = await heldPlan();
    await act(async () => { result.current.stop(); });

    const stored = storedAfter(cancelSent("t-plan"), "t-plan");

    expect(readAfterRefetch(result.current.turns, stored)).toEqual([STOPPED]);
  });
});

/* ACCEPTING A PLAN REVIVED AFTER A RELOAD. The card is the stored thread's and the thread is not read again while a turn is in flight, so
 * the card has to give way to the turn that answers it at once (`merge.ts`), and an Accept sent while the conversation is busy with
 * something else stops that and must still be an Accept when it goes out. */
describe("an accepted plan", () => {
  const revived = { state: "paused", trace_id: "t-spec", spec: { goal: "g" } as never, spec_prompt: "go?", asked_id: 7 };
  const stored = [
    { id: 7, seq: 7, role: "user", status: null, trace_id: null, created_ms: 1_500, content: "plan the bike" },
    { id: 8, seq: 8, role: "assistant", status: "needs_spec", trace_id: "t-spec", created_ms: 2_000, content: "held" },
  ] as unknown as Message[];

  it("takes its card away at once and a second Accept finds none to press", async () => {
    mocks.stream.mockReset();
    mocks.stream.mockImplementation(() => new Promise(() => undefined));          // the run it starts is still going
    const hook = renderHook(() => useChatTurn("openassist-auto", "s1", "plan"), { wrapper });
    expect(mergeThread(hook.result.current.turns, stored, "s1", revived).shown).toHaveLength(1);

    await act(async () => { void hook.result.current.send("go?", "s1", async () => "s1", { replaces: 7, planApproved: true }); });

    const shown = mergeThread(hook.result.current.turns, stored, "s1", revived).shown;
    expect(shown.map((t) => t.state)).toEqual(["running"]);
    expect(shown.some((t) => t.spec)).toBe(false);
  });

  it("is still an Accept when a run was going: that run is stopped and this goes out as the Accept, in one press", async () => {
    mocks.stream.mockReset();
    mocks.api.mockReset();
    const bodies: Record<string, unknown>[] = [];
    let release: () => void = () => undefined;
    mocks.stream.mockImplementation(async (_p: string, body: Record<string, unknown>, onFrame: FrameHandler) => {
      bodies.push(body);
      onFrame("accepted", { trace_id: `t-${bodies.length}` });
      if (bodies.length === 1) await new Promise<void>((resolve) => { release = resolve; });
      onFrame("done", { status: bodies.length === 1 ? "cancelled" : "ok", output: "ok", trace_id: `t-${bodies.length}` });
    });
    mocks.api.mockImplementation(async (path: string) => { if (path.endsWith("/cancel")) release(); return {}; });
    const hook = renderHook(() => useChatTurn("openassist-auto", "s1", "plan"), { wrapper });
    await act(async () => { void hook.result.current.send("first", "s1", async () => "s1"); });
    await act(async () => { void hook.result.current.send("go?", "s1", async () => "s1", { replaces: 7, planApproved: true }); });

    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 200)); });

    expect(mocks.api).toHaveBeenCalledWith("/runs/t-1/cancel", { method: "POST" });
    expect(bodies).toHaveLength(2);
    expect(bodies[1]).toMatchObject({ content: "go?", plan_approved: true, replaces: 7 });
  });
});
