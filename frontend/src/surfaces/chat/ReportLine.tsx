/* "Report: Planets · Open · Download · Delete": a quiet line under a reply whose run saved an HTML page (`save_report`).
 *
 * Read only for a reply whose steps hold a `save_report` call: `GET /sessions/{id}/reports`, matched to the reply by its trace id. Open is a new tab
 * on the page itself, which the console serves under a bare sandbox CSP (no script, an opaque origin, nothing loaded from anywhere), so the page is
 * never drawn inside this app: it is the model's words. Delete asks "Delete? Yes · No" in the line first, and a deleted report says so in place of its line. */
import { useState } from "react";

import type { SpanFrame, TraceStep } from "../../contract/wire";
import { api, API_BASE } from "../../kernel/lib/api";
import { answered, useResource } from "../../kernel/lib/useResource";

/** One HTML report a chat saved, from `GET /sessions/{id}/reports`; the page itself is `GET /sessions/{id}/reports/{id}`, served sandboxed. */
export type HtmlReport = { id: string; title: string; trace_id: string; created_ms: number; bytes: number };

type Row = { kind?: string; tool?: string };

/** Whether this reply's run called `save_report`. */
export const savedAReport = (rows: readonly (SpanFrame | TraceStep)[] | undefined): boolean =>
  ((rows ?? []) as Row[]).some((row) => row.kind === "tool_call" && row.tool === "save_report");

const LINK = "whitespace-nowrap text-meta text-fg-dim underline";
const BUTTON = "cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dim underline";
const LINE = "m-0 mt-1 text-meta text-fg-dimmer [overflow-wrap:anywhere]";
const DOT = <><span aria-hidden="true">{" ·"}</span>{" "}</>;

export function ReportLine({ session, traceId, rows }: { session?: string | null; traceId?: string | null; rows: readonly (SpanFrame | TraceStep)[] | undefined }) {
  const asked = Boolean(session && traceId && savedAReport(rows));
  const [version, setVersion] = useState(0);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [deleted, setDeleted] = useState<HtmlReport[]>([]);
  const [trouble, setTrouble] = useState<string | null>(null);
  const read = useResource<HtmlReport[]>(
    () => (asked ? api<HtmlReport[]>(`/sessions/${encodeURIComponent(session!)}/reports`) : Promise.resolve([])), [asked, session, rows?.length, version]);
  const listed = answered(read);
  const gone = new Set(deleted.map((report) => report.id));
  const mine = Array.isArray(listed) ? listed.filter((report) => report.trace_id === traceId && !gone.has(report.id)) : [];
  if (asked && read.error) {
    return (
      <p role="alert" data-testid="report-unread" className={LINE}>
        This reply saved a report, and the list of reports could not be read ({read.error}).{" "}
        <button type="button" onClick={read.reload} className={BUTTON}>Try again</button>
      </p>
    );
  }
  if (!asked || (!mine.length && !deleted.length)) return null;

  async function drop(report: HtmlReport) {
    setTrouble(null);
    setConfirming(null);
    try {
      await api(`/sessions/${encodeURIComponent(session!)}/reports/${encodeURIComponent(report.id)}`, { method: "DELETE" });
      setDeleted((was) => [...was, report]);
      setVersion((n) => n + 1);
    } catch (error) {
      setTrouble(error instanceof Error ? error.message : String(error));
    }
  }

  return (
    <>
      {mine.map((report) => {
        const href = `${API_BASE}/sessions/${encodeURIComponent(session!)}/reports/${encodeURIComponent(report.id)}`;
        return (
          <p key={report.id} data-testid="report-line" className={LINE}>
            Report: <span className="text-fg-dim">{report.title}</span>{DOT}
            <a href={href} target="_blank" rel="noopener noreferrer" className={LINK}>Open</a>{DOT}
            <a href={`${href}?download=1`} download className={LINK}>Download</a>{DOT}
            {confirming === report.id ? (
              <>
                Delete?{" "}
                <button type="button" onClick={() => void drop(report)} className={BUTTON}>Yes</button>{DOT}
                <button type="button" onClick={() => setConfirming(null)} className={BUTTON}>No</button>
              </>
            ) : <button type="button" onClick={() => setConfirming(report.id)} className={BUTTON}>Delete</button>}
          </p>
        );
      })}
      {deleted.map((report) => (
        <p key={report.id} data-testid="report-deleted" className={LINE}>Report deleted: {report.title}</p>
      ))}
      {trouble ? <p role="alert" className="m-0 mt-1 text-meta text-stop">{trouble}</p> : null}
    </>
  );
}
