/* The floating approval sheet: a paused turn's decide card is bottom-anchored above the
 * composer — a sheet, never a transcript row. `ApprovalSheet` answers "is anything here
 * paused" from the live turns and the stored pause rows, and reuses `PausedForApproval`
 * and `ApprovalCard` for the cards themselves, so the decide POST, the fingerprint and
 * the stale-card semantics are the one implementation, not a second.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApprovalSheet } from "../src/surfaces/chat/ApprovalSheet";
import { forgetHistory } from "../src/kernel/shell/decisionRecords";
import type { Message, Turn } from "../src/kernel/lib/turntypes";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const CARD = {
  id: 472, trace_id: "t-pause", ns: "work", tool: "web_search", rule: "web-search-asks",
  reason: "It wants to send this search query to the search host shown above.",
  requested_at: Date.now(), input_digest: "today's weather",
  preview: { kind: "tool_call", tool: "web_search",
            action: 'search html.duckduckgo.com for "today\'s weather"' },
  risk: "leaves-box", actionable: true, decided_at: null, decision: null,
  content_sha256: "d".repeat(64),
} as never;

function pausedTurn(extra: Partial<Turn> = {}): Turn {
  return {
    key: 1, startedMs: 1_000, session: "s1", prompt: "what's the weather",
    output: "Paused: web_search needs your approval before it can run.",
    trace: [], state: "paused", approvals: [CARD], spent: 0, steps: [],
    traceId: "t-pause", ...extra,
  };
}

const STORED_PAUSE: Message = {
  id: 5, seq: 5, role: "assistant", status: "needs_approval", trace_id: "t-stored",
  created_ms: 1_500, content: "Paused: web_search needs your approval before it can run.",
};

beforeEach(() => {
  mocks.api.mockReset();
  forgetHistory();
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path.endsWith("/decide") && init?.method === "POST") {
      return Promise.resolve({ resumed: true, decision: "approved" });
    }
    // The sheet's own fetch for stored pause rows, plus `DecisionRecords`' history read.
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
});

function mount(messages: Message[], turns: Turn[],
               onApprovalDecided?: (t: string, v: string, answered?: Promise<unknown>) => void) {
  return render(
    <MemoryRouter>
      <ApprovalSheet messages={messages} turns={turns} onApprovalDecided={onApprovalDecided} />
    </MemoryRouter>);
}

describe("the floating approval sheet", () => {
  it("shows the paused turn's card above the composer, with no burial condition", () => {
    mount([], [pausedTurn()]);
    expect(screen.getByTestId("approval-sheet")).toBeTruthy();
    expect(screen.getByTestId("approval-card")).toBeTruthy();
  });

  it("says it waits only by the card's chip: no section label over the card and no sentence under it", () => {
    mount([], [pausedTurn()]);
    const sheet = screen.getByTestId("approval-sheet");
    expect(sheet.textContent).not.toMatch(/Waiting on you|resumes here/);
    expect(screen.getAllByText("Waiting for you")).toHaveLength(1);
    expect(screen.getByTestId("approval-sheet-hide")).toBeTruthy();
  });

  it("stays hidden when nothing is paused", () => {
    mount([], []);
    expect(screen.queryByTestId("approval-sheet")).toBeNull();
  });

  it("stays hidden for a running turn with no approvals", () => {
    mount([], [pausedTurn({ state: "running", approvals: [] })]);
    expect(screen.queryByTestId("approval-sheet")).toBeNull();
  });

  it("shows the exact action, the guard's reason, and the three verbs", () => {
    mount([], [pausedTurn()]);
    expect(screen.getByTestId("approval-action").textContent).toContain("today's weather");
    expect(screen.getByTestId("approval-reason").textContent).toContain("search host shown above");
    expect(screen.getByRole("button", { name: /^Allow once/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Allow for this task/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Don't allow/ })).toBeTruthy();
  });

  it("approving from the sheet decides the card and tells the caller to resume it", async () => {
    const onApprovalDecided = vi.fn();
    mount([], [pausedTurn()], onApprovalDecided);
    fireEvent.click(screen.getByRole("button", { name: /^Allow once/ }));
    // Recorded at the tap, same as `ApprovalCard.decide()` — before the POST settles, which
    // rides along as the third argument.
    expect(onApprovalDecided).toHaveBeenCalledWith("t-pause", "once", expect.any(Promise));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith(
      "/approvals/472/decide", expect.objectContaining({ method: "POST" })));
  });

  it("denying from the sheet records the denial for this trace, and hands on the decide "
    + "route's own answer", async () => {
    // The plain deny's REAL shape (`core/api/v1/approvals.py`, the `close_denied_run` arm):
    // `resumed: false`, `status: "refused"`, and what the tap stamped on the row.
    const denied = { id: 473, decision: "denied", resumed: false, trace_id: "t-pause",
                     status: "refused", span_id: "call-web_search",
                     decided_at: 1_760_000_001_200, decided_via: "single", scope: null };
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
      if (path.endsWith("/decide") && init?.method === "POST") return Promise.resolve(denied);
      if (path === "/approvals") return Promise.resolve([]);
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
    const onApprovalDecided = vi.fn();
    // A fresh card id: the approve test's tap is remembered by id, and a remembered
    // card renders its record line instead of buttons.
    mount([], [pausedTurn({ approvals: [{ ...(CARD as object), id: 473 } as never] })],
      onApprovalDecided);
    fireEvent.click(screen.getByRole("button", { name: /^Don't allow/ }));
    expect(onApprovalDecided).toHaveBeenCalledWith("t-pause", "deny", expect.any(Promise));
    // `resume()` folds this onto the pause; what it is handed is the server's answer as sent.
    await expect(onApprovalDecided.mock.calls[0]![2]).resolves.toEqual(denied);
  });

  it("a live card's password lock is read again from the list, so it says what the decide will ask (K2)", async () => {
    // The frame drew the lock; the list, read over the same link as the decide, says Allow once is one tap.
    const framed = { ...(CARD as object), id: 474, password_for: ["once"] } as never;
    mocks.api.mockImplementation((path: string) => {
      if (path === "/approvals") return Promise.resolve([{ ...(framed as object), password_for: [] }]);
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
    mount([], [pausedTurn({ approvals: [framed] })]);
    await waitFor(() => expect(screen.getByTestId("approval-sheet").textContent).not.toMatch(/asks for your password/));
  });

  /* A STORED PAUSE, after a reload. No live `Turn` at all — the tab that watched it
     happen is gone — so the only trace of the pause is the served row, and the sheet
     draws its card from the same `/approvals` read `HeldHere` used to. */
  it("shows a stored pause row's card, with no live turn behind it at all", async () => {
    mocks.api.mockImplementation((path: string) => {
      if (path === "/approvals") {
        return Promise.resolve([{ ...(CARD as object), id: 900, trace_id: "t-stored" }]);
      }
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
    mount([STORED_PAUSE], []);
    expect(await screen.findByTestId("approval-sheet")).toBeTruthy();
    expect(screen.getByTestId("approval-card")).toBeTruthy();
    expect(screen.getByTestId("approval-action").textContent).toContain("today's weather");
  });

  it("stays hidden for a stored pause row the fetch no longer returns", async () => {
    mount([STORED_PAUSE], []);
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/approvals"));
    expect(screen.queryByTestId("approval-sheet")).toBeNull();
  });

  it("closes on a stored row's decision at the tap, not at the next fetch", async () => {
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
      if (path.endsWith("/decide") && init?.method === "POST") {
        return Promise.resolve({ resumed: true, decision: "approved" });
      }
      if (path === "/approvals") {
        return Promise.resolve([{ ...(CARD as object), id: 901, trace_id: "t-stored" }]);
      }
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
    mount([STORED_PAUSE], []);
    expect(await screen.findByTestId("approval-sheet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Allow once/ }));
    expect(screen.queryByTestId("approval-sheet")).toBeNull();
  });

  /* A LONG CARD MUST NOT PUSH ITS OWN VERBS OFF THE SCREEN. jsdom has no layout, so
     this holds the classes that do it; the real-viewport check belongs to the browser story.
     THE CARD IS THE ONE FRAME: the sheet around it wears no border of its own (a card inside a card was drawn once), the card is capped, the action box
     is the part that gives, and the verbs are a foot under the box that never shrinks, not a bar laid over its rows. */
  it("caps the card and its action block, and keeps the verbs in a foot under them, in one frame", () => {
    mount([], [pausedTurn({ approvals: [{ ...(CARD as object), id: 601 } as never] })]);
    const sheet = screen.getByTestId("approval-sheet");
    expect(sheet.className).toMatch(/overflow-y-auto/);
    expect(sheet.className).not.toMatch(/border|rounded|bg-surface/);
    expect(screen.getByTestId("approval-card").className, "under half the window, so the owner's own message above it stays in sight").toMatch(/max-h-\[max\(46vh,22rem\)\]/);
    expect(screen.getByTestId("approval-card").className, "a card is never shrunk by the sheet it sits in: two cards make the sheet scroll").toMatch(/(^|\s)shrink-0(\s|$)/);
    expect(screen.getByTestId("approval-body").className, "and its body keeps a floor, so the exact call is never squeezed out").toMatch(/min-h-24/);
    expect(screen.getByTestId("approval-action").className).toMatch(/max-h-\[12\.5rem\]/);
    expect(screen.getByTestId("approval-verbs").className).toMatch(/shrink-0/);
    expect(screen.getByTestId("approval-verbs").className).not.toMatch(/sticky/);
  });

  it("shows a memory line replace as the changed words, before and after", () => {
    const action = "memory_edit_head(action, file, new_text, old_text)\naction: replace\nfile: MEMORY.md\nnew_text: The owner prefers tea and works at Example Corp on search.\n"
      + "old_text: The owner prefers coffee and works at Example Corp on search.";
    const card = { ...(CARD as object), id: 602, tool: "memory_edit_head", rule: "memory-edit-asks",
                   preview: { kind: "tool_call", tool: "memory_edit_head", action } };
    mount([], [pausedTurn({ approvals: [card as never] })]);
    const pair = screen.getByTestId("approval-edit-pair").textContent || "";
    expect(pair).toContain("− … coffee …");
    expect(pair).toContain("+ … tea …");
    // The tail the replace will stamp rides on the same card, and the fold keeps the whole line.
    expect(screen.getByTestId("approval-edit-tail").textContent).toContain("[own] owner, in chat, ");
    expect(screen.getByTestId("approval-action").textContent).toContain("→ The owner prefers tea");
  });

  it("does not stack decided cards above a live one", () => {
    const decided = { ...(CARD as object), id: 603, decided_at: 1_760_000_000_000, decision: "approved" };
    const live = { ...(CARD as object), id: 604 };
    mount([], [pausedTurn({ approvals: [decided as never, live as never] })]);
    expect(screen.getAllByTestId("approval-card")).toHaveLength(1);
    expect(screen.queryByTestId("approval-record")).toBeNull();
  });

  /* After Allow once or Deny, the turn was drawn twice — the sheet kept its copy of the
     decided card beside the record line in the thread — and the sheet itself stayed on
     screen until the resumed frame or the refetch, seconds later. The tap writes the
     decision into the records map at once, so the sheet closes on the decision: the
     quiet record line lives in the thread (`DecisionRecords`), never here. */
  it("closes the sheet the moment Allow once is tapped", () => {
    mount([], [pausedTurn({ approvals: [{ ...(CARD as object), id: 701 } as never] })]);
    expect(screen.getByTestId("approval-sheet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Allow once/ }));
    expect(screen.queryByTestId("approval-sheet")).toBeNull();
    expect(screen.queryByTestId("approval-card")).toBeNull();
  });

  it("closes the sheet the moment Deny is tapped", () => {
    mount([], [pausedTurn({ approvals: [{ ...(CARD as object), id: 702 } as never] })]);
    fireEvent.click(screen.getByRole("button", { name: /^Don't allow/ }));
    expect(screen.queryByTestId("approval-sheet")).toBeNull();
    expect(screen.queryByTestId("approval-card")).toBeNull();
  });

  it("a tap the server never heard brings the card back — the record is undone, not kept", async () => {
    mocks.api.mockImplementation((path: string) => {
      if (path.endsWith("/decide")) return Promise.reject(new Error("the network dropped"));
      if (path === "/approvals") return Promise.resolve([]);
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
    mount([], [pausedTurn({ approvals: [{ ...(CARD as object), id: 703 } as never] })]);
    fireEvent.click(screen.getByRole("button", { name: /^Allow once/ }));
    // The card's own catch removes the optimistic record, so the sheet reopens with the
    // live, tappable card — a failed tap must stay retryable.
    await waitFor(() => expect(screen.getByTestId("approval-sheet")).toBeTruthy());
    expect(screen.getByTestId("approval-card")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("the network dropped");
  });
});

describe("sheet fold", () => {
  const card = (id: number, trace: string) => ({
    id, trace_id: trace, ns: "work", tool: "web_search", rule: "web-search-asks",
    reason: "It wants to send this search query to the search host shown above.",
    requested_at: Date.now(), input_digest: "today's weather",
    preview: { kind: "tool_call", tool: "web_search", action: 'search html.duckduckgo.com for "today\'s weather"' },
    risk: "leaves-box", actionable: true, decided_at: null, decision: null, content_sha256: "d".repeat(64),
  }) as never;

  const turn = (key: number, extra: Partial<Turn> = {}): Turn => ({
    key, startedMs: 1_000, session: "s1", prompt: "what's the weather", output: "", trace: [], state: "paused",
    approvals: [card(400 + key, `t-${key}`)], spent: 0, steps: [], traceId: `t-${key}`, ...extra,
  });

  beforeEach(() => {
    mocks.api.mockReset();
    forgetHistory();
    mocks.api.mockImplementation((path: string) => {
      if (path === "/approvals") return Promise.resolve([]);
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  });

  const sheet = (turns: Turn[], session: string) => (
    <MemoryRouter><ApprovalSheet messages={[]} turns={turns} session={session} /></MemoryRouter>);

  describe("the approval sheet folds to one line", () => {
    it("Hide folds the cards to one bar that counts them and names the first, and Show brings them back", () => {
      render(sheet([turn(1)], "fold-a"));
      expect(screen.getByTestId("approval-card")).toBeTruthy();
      fireEvent.click(screen.getByTestId("approval-sheet-hide"));
      expect(screen.queryByTestId("approval-card")).toBeNull();
      expect(screen.queryByRole("button", { name: /^Allow once/ })).toBeNull();
      const bar = screen.getByTestId("approval-sheet-show");
      expect(bar.getAttribute("aria-expanded")).toBe("false");
      expect(bar.textContent).toContain("1 waiting on you");
      expect(bar.textContent?.toLowerCase()).toContain("search");
      fireEvent.click(bar);
      expect(screen.getByTestId("approval-card")).toBeTruthy();
    });

    it("folds by itself when the owner's next turn starts, and a card it has not shown opens it again", () => {
      const first = turn(1);
      const { rerender } = render(sheet([first], "fold-b"));
      expect(screen.getByTestId("approval-card")).toBeTruthy();
      // The owner sends a message: their new turn runs, the old card still waits (a helper's waits a day).
      rerender(sheet([first, turn(2, { state: "running", approvals: [] })], "fold-b"));
      expect(screen.queryByTestId("approval-card")).toBeNull();
      expect(screen.getByTestId("approval-sheet-show").textContent).toContain("1 waiting on you");
      // That turn pauses on a card of its own: new, so the sheet opens.
      rerender(sheet([first, turn(2)], "fold-b"));
      expect(screen.getAllByTestId("approval-card")).toHaveLength(2);
    });

    it("keeps the owner's Hide when the chat is drawn again with the same cards", () => {
      const { unmount } = render(sheet([turn(1)], "fold-c"));
      fireEvent.click(screen.getByTestId("approval-sheet-hide"));
      unmount();
      render(sheet([turn(1)], "fold-c"));
      expect(screen.queryByTestId("approval-card")).toBeNull();
      expect(screen.getByTestId("approval-sheet-show")).toBeTruthy();
    });
  });

  /* reopened, the sheet took 422px at 1366×768 and left the conversation two lines, and the owner's Hide was gone after a reload. It opens
   * folded when the thread has gone on past its cards, open only for the card the thread's last turn waits on, and Hide or Show is kept in the browser. */
  describe("the approval sheet on a chat opened again", () => {
    const helperCard = (id: number, session = "fold-r") => ({ ...(card(id, `child-${id}`) as object), session_id: session, parent_trace_id: "t-parent" }) as never;
    const row = (id: number, extra: Record<string, unknown>) => ({ id, seq: id, role: "user", content: "", created_ms: 1_000 + id, ...extra }) as never;
    const answered = [row(1, { content: "Research three things with helpers" }),
                      row(2, { role: "assistant", content: "Tap Allow on each card, and they go on.", trace_id: "t-parent", status: "ok" })];

    const reopen = async (session: string, messages: never[]) => {
      const view = render(<MemoryRouter><ApprovalSheet messages={messages} turns={[]} session={session} /></MemoryRouter>);
      await screen.findByTestId("approval-sheet");
      return view;
    };

    it("opens folded to its bar when the answer under the helpers' cards ends the thread", async () => {
      mocks.api.mockImplementation((path: string) => (path === "/approvals"
        ? Promise.resolve([helperCard(501), helperCard(502), helperCard(503)]) : Promise.reject(new Error(path))));
      await reopen("fold-r", answered);
      expect(screen.queryByTestId("approval-card")).toBeNull();
      expect(screen.getByTestId("approval-sheet-show").textContent).toContain("3 waiting on you");
    });

    it("opens on the card the thread's last turn is paused on", async () => {
      const paused = { ...(card(601, "t-last") as object), session_id: "fold-p" };
      mocks.api.mockImplementation((path: string) => (path === "/approvals" ? Promise.resolve([paused]) : Promise.reject(new Error(path))));
      await reopen("fold-p", [row(1, { content: "search the weather" }),
                              row(2, { role: "assistant", content: "", trace_id: "t-last", status: "needs_approval" })]);
      expect(await screen.findByTestId("approval-card")).toBeTruthy();
    });

    it("keeps the owner's Show and Hide in the browser, so a reload keeps them", async () => {
      mocks.api.mockImplementation((path: string) => (path === "/approvals"
        ? Promise.resolve([helperCard(701, "fold-s")]) : Promise.reject(new Error(path))));
      const first = await reopen("fold-s", answered);
      fireEvent.click(screen.getByTestId("approval-sheet-show"));
      expect(screen.getByTestId("approval-card")).toBeTruthy();
      expect(JSON.parse(localStorage.getItem("oa.sheet.fold-s") ?? "null")).toEqual({ folded: false, ids: [701] });
      first.unmount();
      const shown = await reopen("fold-s", answered);
      expect(screen.getByTestId("approval-card")).toBeTruthy();
      fireEvent.click(screen.getByTestId("approval-sheet-hide"));
      expect(JSON.parse(localStorage.getItem("oa.sheet.fold-s") ?? "null")).toEqual({ folded: true, ids: [701] });
      shown.unmount();
      // What the browser kept is what a reload reads: a Show kept there opens the sheet on a page that never tapped it.
      localStorage.setItem("oa.sheet.fold-s", JSON.stringify({ folded: false, ids: [701] }));
      await reopen("fold-s", answered);
      expect(screen.getByTestId("approval-card")).toBeTruthy();
    });
  });
});

describe("the keyboard and a waiting card (m18)", () => {
  it("is said as it arrives; Tab from the message box walks on to the mode and Send, and Shift+Tab lands on the card", async () => {
    const { Composer } = await import("../src/surfaces/chat/Composer");
    const { TurnProvider } = await import("../src/kernel/lib/TurnStore");
    render(<MemoryRouter><TurnProvider>
      <Composer draft="" onDraft={() => {}} onSend={() => {}} onStop={() => {}} busy={false} pinned onJumpToLatest={() => {}}
        sheet={<ApprovalSheet messages={[]} turns={[pausedTurn({ traceId: "t-keys", approvals: [{ ...(CARD as object), id: 9001, trace_id: "t-keys" } as never] })]} />} />
    </TurnProvider></MemoryRouter>);
    expect(screen.getByTestId("approval-sheet").querySelector("[role='status'].sr-only")?.textContent).toMatch(/^Waiting for you: .+Shift\+Tab from the message box reaches it\.$/);
    const box = screen.getByRole("textbox", { name: "message" });
    box.focus();
    // A forward Tab is the page's own: not taken, so the browser moves on to what follows the box.
    expect(fireEvent.keyDown(box, { key: "Tab" })).toBe(true);
    expect(document.activeElement).toBe(box);
    expect(fireEvent.keyDown(box, { key: "Tab", shiftKey: true })).toBe(false);
    expect(document.activeElement).toBe(screen.getByTestId("approval-card"));
  });
});
