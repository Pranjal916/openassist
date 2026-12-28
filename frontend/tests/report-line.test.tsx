/* "Report: <title> · Open · Download · Delete" under a reply whose run saved an HTML page: matched by the reply's trace id among the chat's reports,
 * opened in a new tab on the sandboxed page (never drawn inside the app), deleted only after an inline Yes, and said deleted in its place. A reply that
 * saved none reads nothing. */
import { fireEvent, render, screen, waitFor, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi, afterEach } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { ReportLine, type HtmlReport } from "../src/surfaces/chat/ReportLine";
import type { TraceStep } from "../src/contract/wire";
import { useReportNotices } from "../src/surfaces/chat/notify";
import type { Message, SessionDetail, Turn } from "../src/kernel/lib/turntypes";
import { applyFrame } from "../src/kernel/lib/chatframes";
import { turnSink } from "../src/kernel/lib/turnsink";
import { Thread } from "../src/surfaces/chat/Thread";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const SAVED = [{ kind: "tool_call", tool: "save_report", status: "ok" }] as unknown as TraceStep[];

function report(extra: Partial<HtmlReport>): HtmlReport {
  return { id: "a".repeat(32), title: "Planets", trace_id: "t-1", created_ms: 1, bytes: 900, ...extra };
}

beforeEach(() => mocks.api.mockReset());

describe("Report line", () => {
  it("shows the run's report with Open in a new tab on the sandboxed page and Download", async () => {
    let rows = [report({}), report({ id: "b".repeat(32), title: "Other", trace_id: "t-other" })];
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
      if (init?.method === "DELETE") { rows = rows.filter((row) => !path.endsWith(row.id)); return Promise.resolve({ deleted: true }); }
      return Promise.resolve(rows);
    });
    render(<ReportLine session="chat-1" traceId="t-1" rows={SAVED} />);
    const line = await screen.findByTestId("report-line");
    expect(line.textContent).toContain("Report: Planets");
    expect(screen.queryByText("Other")).toBeNull();
    const open = screen.getByRole("link", { name: "Open" });
    expect(open.getAttribute("href")).toBe(`/api/v1/sessions/chat-1/reports/${"a".repeat(32)}`);
    expect(open.getAttribute("target")).toBe("_blank");
    expect(open.getAttribute("rel")).toContain("noopener");
    expect(screen.getByRole("link", { name: "Download" }).getAttribute("href")).toContain("?download=1");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(line.textContent).toContain("Delete?");
    fireEvent.click(screen.getByRole("button", { name: "No" }));
    expect(screen.getByRole("button", { name: "Delete" })).toBeTruthy();
    expect(mocks.api).not.toHaveBeenCalledWith(expect.anything(), { method: "DELETE" });
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(screen.queryByTestId("report-line")).toBeNull());
    expect(mocks.api).toHaveBeenCalledWith(`/sessions/chat-1/reports/${"a".repeat(32)}`, { method: "DELETE" });
    expect(screen.getByTestId("report-deleted").textContent).toBe("Report deleted: Planets");
  });

  it("says a list that could not be read, and reads it again on Try again", async () => {
    mocks.api.mockRejectedValueOnce(new Error("the console is restarting")).mockResolvedValue([report({})]);
    render(<ReportLine session="chat-1" traceId="t-1" rows={SAVED} />);
    expect((await screen.findByTestId("report-unread")).textContent).toContain("the console is restarting");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect((await screen.findByTestId("report-line")).textContent).toContain("Report: Planets");
  });

  it("reads nothing for a reply that saved no report", () => {
    render(<ReportLine session="chat-1" traceId="t-1" rows={[{ kind: "tool_call", tool: "web_search" }] as unknown as TraceStep[]} />);
    expect(mocks.api).not.toHaveBeenCalled();
    expect(screen.queryByTestId("report-line")).toBeNull();
  });
});

describe("notices", () => {
  let hidden = true;
  let permission: NotificationPermission = "granted";
  const shown: { title: string; body?: string; tag?: string }[] = [];
  const asked = vi.fn();

  beforeEach(() => {
    hidden = true;
    permission = "granted";
    shown.length = 0;
    asked.mockClear();
    class Notice {
      static get permission() { return permission; }
      static requestPermission = asked;
      constructor(title: string, options?: NotificationOptions) {
        shown.push({ title, body: options?.body, tag: options?.tag });
      }
    }
    vi.stubGlobal("Notification", Notice);
    vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function report(id: number, content: string, status = "ok"): Message {
    return { id, seq: id, role: "assistant", content, trace_id: `t-${id}`, status,
             kind: "subagent" };
  }

  const ASKED: Message = { id: 1, seq: 1, role: "user", content: "look into bikes" };

  function detail(id: string, messages: Message[]): SessionDetail {
    return { id, messages };
  }

  describe("the report notice", () => {
    it("says nothing about the rows the conversation already had, then one per new row", () => {
      const old = report(2, "Background · old task · ok\n\nDone.");
      const { rerender } = renderHook(({ d }) => useReportNotices(d),
                                      { initialProps: { d: detail("c1", [ASKED, old]) } });
      expect(shown).toEqual([]);

      const fresh = report(3, "Background · bike name · ok\n\nThe bike is Nimbus.");
      rerender({ d: detail("c1", [ASKED, old, fresh]) });
      expect(shown).toHaveLength(1);
      expect(shown[0]!.title).toBe("Background · bike name");
      expect(shown[0]!.body).toBe("done — its report is in the conversation.");
      expect(shown[0]!.body).not.toContain("Nimbus");
      expect(shown[0]!.tag).toBe("subagent-3");

      rerender({ d: detail("c1", [ASKED, old, { ...fresh }]) });
      expect(shown).toHaveLength(1);
    });

    it("says a card is waiting when the new row is one", () => {
      const { rerender } = renderHook(({ d }) => useReportNotices(d),
                                      { initialProps: { d: detail("c1", [ASKED]) } });
      rerender({ d: detail("c1", [ASKED, report(4, "Background · bike price · needs_approval"
                                                     + "\n\nPaused.", "needs_approval")]) });
      expect(shown.map((s) => s.body)).toEqual(["It is waiting for your OK in the conversation."]);
    });

    it("stays quiet while the tab is being looked at, or without the owner's yes", () => {
      const { rerender } = renderHook(({ d }) => useReportNotices(d),
                                      { initialProps: { d: detail("c1", [ASKED]) } });
      hidden = false;
      rerender({ d: detail("c1", [ASKED, report(5, "Background · a · ok\n\nx")]) });
      hidden = true;
      permission = "default";
      rerender({ d: detail("c1", [ASKED, report(5, "Background · a · ok\n\nx"),
                                  report(6, "Background · b · ok\n\ny")]) });
      expect(shown).toEqual([]);
      expect(asked).not.toHaveBeenCalled();
    });

    it("reads another conversation's rows as its baseline, not as news", () => {
      const { rerender } = renderHook(({ d }) => useReportNotices(d),
                                      { initialProps: { d: detail("c1", [ASKED]) } });
      rerender({ d: detail("c2", [report(8, "Background · theirs · ok\n\nx")]) });
      expect(shown).toEqual([]);
    });
  });
});
