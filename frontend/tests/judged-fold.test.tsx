/* A Heavy answer's judging folds under its own heading (`surfaces/chat/judged.ts`): the answer reads first, and the fold's `[n]` marks are
 * the same chips as the answer's. Only a turn that ran Heavy (it called `heavy`) folds; any other answer with the heading is whole. */
import { render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { JUDGED_HEAD, ranHeavy, splitJudged, splitNoticed } from "../src/surfaces/chat/judged";
import { SettledAnswer } from "../src/surfaces/chat/Thread";

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => Promise.resolve(path.endsWith("/sources")
    ? { trace_id: "t1", sources: [{ n: 1, span_id: "c1", plugin: null, tool: "web_fetch", about: "https://example.com/a", says: "A says", truncated: false },
      { n: 2, span_id: "c2", plugin: null, tool: "web_fetch", about: "https://example.com/b", says: "B says", truncated: false }] }
    : []));
});

const JUDGED = `The tallest is 116 m [1].\n\n${JUDGED_HEAD}\n- agreed: 116 m, from the checker's page [2]`;

describe("the judged fold", () => {
  it("splits at the heading line and keeps both halves", () => {
    const got = splitJudged(`The answer [1].\n\n${JUDGED_HEAD}\n- agreed: x\n- disagreed: y`);
    expect(got).toEqual({ answer: "The answer [1].", judged: "- agreed: x\n- disagreed: y" });
  });

  it("leaves an answer whole when the heading is not a line of its own", () => {
    const text = `Ask me ${JUDGED_HEAD} later`;
    expect(splitJudged(text)).toEqual({ answer: text, judged: null });
  });

  it("knows a Heavy turn by its own call to heavy, not by the heading", () => {
    expect(ranHeavy([{ kind: "tool_call", tool: "heavy" } as never])).toBe(true);
    expect(ranHeavy([{ kind: "tool_call", tool: "web_fetch" } as never])).toBe(false);
    expect(ranHeavy(undefined)).toBe(false);
  });

  it("links the fold's [n] marks as chips, as the answer's", async () => {
    render(<MemoryRouter><SettledAnswer source={JUDGED} traceId="t1" heavy /></MemoryRouter>);
    const fold = screen.getByTestId("judged-fold");
    await waitFor(() => expect(within(fold).getAllByTestId("cite").map((chip) => chip.textContent)).toEqual(["2"]));
  });

  it("folds nothing for an answer that did not run Heavy", () => {
    render(<MemoryRouter><SettledAnswer source={JUDGED} traceId={null} /></MemoryRouter>);
    expect(screen.queryByTestId("judged-fold")).toBeNull();
    expect(screen.getByText("How this was judged")).toBeTruthy();
  });
});

/* O2 (`docs/specs/browser.md`): an answer still leaning on steps that never ran or failed, after it was asked again, opens on the server's notice
 * (`core/runs/markup.py`); the notice reads and the words fold under "Show what it wrote". */
const CITED = "> This answer cites tool results that no step returned.\n\nClicked Next; the cart shows two items.";

describe("the unverified fold", () => {
  it("splits the server's notice from what the model wrote, and leaves any other quote whole", () => {
    expect(splitNoticed(CITED)).toEqual({ notice: "> This answer cites tool results that no step returned.", rest: "Clicked Next; the cart shows two items." });
    const quoted = "> A quote the owner asked for.\n\nIt is from a page.";
    expect(splitNoticed(quoted)).toEqual({ notice: null, rest: quoted });
  });

  it("shows the notice and folds the words", () => {
    render(<MemoryRouter><SettledAnswer source={CITED} traceId={null} /></MemoryRouter>);
    expect(screen.getByText("This answer cites tool results that no step returned.")).toBeTruthy();
    const fold = screen.getByTestId("unverified-fold");
    expect(fold.hasAttribute("open")).toBe(false);
    expect(within(fold).getByText("Show what it wrote")).toBeTruthy();
    expect(within(fold).getByText("Clicked Next; the cart shows two items.")).toBeTruthy();
  });
});
