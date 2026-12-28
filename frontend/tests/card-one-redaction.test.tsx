/* THE WALL FOR WALK SAFETY-1, 3.2: a card's box hid two folders of a host path as «redacted», and the guard's reason under Details, the password heading over
 * the field and the trace's row for the same held call printed them whole. One redaction (`kernel/lib/boxmask`) holds all four places to what the box hides.
 * Every value here is made up. */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: vi.fn(() => new Promise(() => {})) }));

import { HIDDEN, asTheBoxShows, hiddenRuns } from "../src/kernel/lib/boxmask";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";
import { traceRows } from "../src/surfaces/chat/traceRows";

/** Two folders the gateway's digest hides (one a host temp folder, one a run id), built at run time. */
const folder = ["-private-var-folders-9q", "abcdq8x7p2kz4mn0000gn-T-shim-x1y2z3w4"].join("-");
const runId = ["1f2e3d4c", "5b6a", "4789", "9abc", "def012345678"].join("-");
const path = `/private/tmp/agent-77/${folder}/${runId}/scratchpad/notes.txt`;
const command = `cat > ${path} << 'EOF'\nhello\nEOF`;
/** The password heading as the server cuts it (`presenceacts.shown`: 80 characters, the last an ellipsis). */
const act = `Allow bash once to run ${`${command.replace(/\n/g, "\\n")}`.slice(0, 79 - "Allow bash once to run ".length)}…`;

const row = {
  id: 91, trace_id: "t-mask", span_id: "call-mask", ns: "memory", tool: "bash", rule: "path-outside-namespace-needs-grant",
  reason: `It wants to write a file outside its own space: this writes ${path}, which is outside the "memory" folder.`,
  sentence: `It wants to write a file outside its own space: ${path}.`, requested_at: Date.now(), input_digest: "",
  preview: {
    kind: "tool_call", tool: "bash", arguments: JSON.stringify({ command }),
    action: `bash(command)\ncat > /private/tmp/agent-77/${HIDDEN}/${HIDDEN}/scratchpad/notes.txt << 'EOF'\nhello\nEOF\n\nworking directory: /workspace`,
  },
  risk: "contained", actionable: true, decided_at: null, decision: null, content_sha256: "c".repeat(64),
  critic_verdict: "challenge", critic_reason: `the task asked for a note, and this writes ${path}`,
  scopes: ["once", "run"], password_for: ["once"], password_acts: { once: act },
} as never;

describe("one redaction for a card", () => {
  it("reads off the box which runs of the call it hid", () => {
    expect(hiddenRuns(row)).toEqual([folder, runId].sort((a, b) => b.length - a.length));
    expect(asTheBoxShows(`writes ${path} now`, hiddenRuns(row))).toBe(`writes /private/tmp/agent-77/${HIDDEN}/${HIDDEN}/scratchpad/notes.txt now`);
  });

  it("shows nothing the box hides on the card, under Details, over the password field or in the trace", () => {
    render(<ApprovalCard row={row} />);
    fireEvent.click(screen.getByTestId("approval-details"));
    fireEvent.click(within(screen.getByTestId("approval-verbs")).getByRole("button", { name: /^Allow once/ }));
    expect(screen.getByTestId("approval-password-act").textContent).toContain(HIDDEN);
    expect(screen.getByTestId("approval-reason").textContent).toContain(HIDDEN);
    const trace = traceRows([{ kind: "tool_call", seq: 1, span_id: "call-mask", tool: "bash", ts: 1, status: "needs_approval",
      input: { command }, input_summary: command, reason: `this writes ${path}` } as never], "normal", [row]).rows;
    const drawn = [document.body.textContent ?? "", ...trace.flatMap((r) => [r.name, r.args ?? "", r.why ?? "", r.critic ?? ""])].join("\n");
    for (const secret of [folder, runId, folder.slice(0, 12), runId.slice(0, 8)]) expect(drawn).not.toContain(secret);
  });
});
