/* A TRACE UNFOLDED UNDER A TURN THIS TAB WATCHED IS AS CURRENT AS ITS RECEIPT, AND A SPAWN ROW LEADS TO THE TASK IT STARTED.
 *
 * The turn's own rows are the frames it was watched through, which carry no count of the tasks a spawn started and no link to them. The receipt lays
 * the stored thread's copy over them (`withStoredReach`); the blocks under the trace are "the receipt's own facts", so they must read the same copy, or
 * they say "2 background tasks are not over" under a receipt that has settled. A spawn's own answer names its task (`{"subagent": id}`), which is the
 * link while nothing stored has been read.
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { reduce } from "../src/kernel/lib/tracesteps";
import { setDial } from "../src/kernel/lib/tracedial";
import { Timeline } from "../src/surfaces/chat/Timeline";
import fixture from "./fixtures/wire/child-reach.json";

import type { SpanFrame, TraceStep } from "../src/contract/wire";

class Watcher { observe() {} disconnect() {} unobserve() {} }

const watched = (): TraceStep[] => reduce([["span", fixture.live.model], ["span", fixture.live.spawn]], "read the two files");
const line = (stage: "running" | "ended") => fixture.stages[stage].work_line as unknown as SpanFrame;

beforeEach(() => {
  setDial("normal");
  vi.stubGlobal("ResizeObserver", Watcher);
  Element.prototype.scrollIntoView = vi.fn();
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => (path === "/providers"
    ? Promise.resolve({ providers: [{ slug: "openai", base_url: "https://api.openai.com/v1" }] })
    : Promise.reject(new Error(`unexpected call: ${path}`))));
});

async function unfolded(settled?: SpanFrame[]) {
  render(<MemoryRouter><Timeline steps={watched()} traceId="t-parent" onInspect={() => {}} model="qwen2.5:7b-instruct" settled={settled} /></MemoryRouter>);
  fireEvent.click(screen.getByTestId("timeline-toggle"));
  return await screen.findByTestId("trace-inline");
}

describe("the blocks under a watched turn's trace", () => {
  it("are final once the stored thread says its task ended, as the receipt is", async () => {
    const trace = await unfolded([line("ended")]);
    expect(screen.queryByTestId("receipt-partial")).toBeNull();
    expect(within(trace).queryByTestId("trace-still-going")).toBeNull();
    expect(within(trace).getByTestId("trace-blocks").textContent).toContain("api.openai.com");
  });

  it("still say it is not final while the stored thread says the task is going", async () => {
    const trace = await unfolded([line("running")]);
    expect(within(trace).getByTestId("trace-still-going").textContent).toMatch(/not over, so this is not final/);
  });

  it("say it is not final while nothing stored has been read", async () => {
    const trace = await unfolded();
    expect(within(trace).getByTestId("trace-still-going")).toBeTruthy();
  });
});

describe("a watched spawn row", () => {
  it("links to the task its answer names, without opening the row", async () => {
    const trace = await unfolded();
    const links = within(trace).getByTestId("row-children").querySelectorAll("a");
    expect(links).toHaveLength(1);
    expect(links[0]!.getAttribute("href")).toBe("/chat/run/t-child");
    expect(links[0]!.textContent).toContain("read");
  });
});
