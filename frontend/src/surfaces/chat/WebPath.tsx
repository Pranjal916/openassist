/* THE WEB PATH under a turn's waterfall, as the prototype's `pathflow` draws it: how a page the model asked about reached its answer. The
 * search and the fetch go out through the guard's edge; a small toolless model reads the page and answers the one question; only that capped
 * answer goes on to the chat model, which never saw the page. It is drawn only for a turn that fetched a page, and from the turn's own
 * steps (`web_search`, `web_fetch`, and the reader's call, which the trace names by its purpose): nothing here is typed in.
 */
import type { IconName } from "../../contract/icons";
import type { TraceStep } from "../../contract/wire";
import { num } from "../../kernel/lib/format";
import { Icon } from "../../kernel/ui/Icon";
import { pageHost } from "./receiptFacts";

type ToolStep = Extract<TraceStep, { kind: "tool_call" }>;
type ModelStep = Extract<TraceStep, { kind: "model_call" | "model_skip" }>;

export type Hop = { key: string; icon: IconName; text: string; title?: string; cap?: boolean };

/** The hops this turn's pages took, or null when it fetched none. */
export function webPath(steps: TraceStep[]): Hop[] | null {
  const tools = steps.filter((s): s is ToolStep => s.kind === "tool_call");
  const fetched = tools.filter((s) => s.tool === "web_fetch");
  if (!fetched.length) return null;
  const readers = steps.filter((s): s is ModelStep => s.kind === "model_call" && s.purpose === "reader");
  const hosts = [...new Set(fetched.map((step) => pageHost(step) || "a page"))];
  const hops: Hop[] = [];
  if (tools.some((s) => s.tool === "web_search")) hops.push({ key: "search", icon: "search", text: "web_search · edge" });
  hops.push({ key: "fetch", icon: "globe", text: `fetch ${hosts[0]}${hosts.length > 1 ? ` and ${hosts.length - 1} more` : ""} · edge`, title: hosts.join(", ") });
  if (readers.length) {
    /* Said only when every reader recorded where it ran, and the same for all: a reader with no record is not drawn as cloud. */
    const where = readers.every((r) => r.local === true) ? " · local" : readers.every((r) => r.local === false) ? " · cloud" : "";
    const tokens = readers.reduce((n, r) => n + (r.tokens_out || 0), 0);
    hops.push({ key: "reader", icon: "reader", text: `page reader · toolless${where}`, title: [...new Set(readers.map((r) => r.model).filter(Boolean))].join(", ") || undefined });
    hops.push({ key: "capped", icon: "spark", text: `capped answer · ${num(tokens)} tokens`, cap: true });
  } else if (fetched.some((s) => s.status === "ok")) {
    /* A FETCH THAT CAME BACK OK CARRIES THE READER'S ANSWER (a reader that fails makes the fetch fail), so a turn whose reader call is not among its
       steps still had one answer: said, with no figure this turn did not record ("did not answer" under a correct summary). */
    hops.push({ key: "reader", icon: "reader", text: "page reader · answered" });
  } else {
    hops.push({ key: "reader", icon: "reader", text: "page reader · did not answer" });
  }
  hops.push({ key: "chat", icon: "spark", text: "chat model" });
  return hops;
}

export function WebPath({ steps }: { steps: TraceStep[] }) {
  const hops = webPath(steps);
  if (!hops) return null;
  return (
    <div data-testid="web-path" aria-label="How web content reached the answer" role="group"
      className="flex flex-wrap items-center gap-1.5 border-t border-line px-4 py-2.5 text-meta text-fg-dim">
      {hops.map((hop, i) => (
        <span key={hop.key} className="contents">
          {i ? <Icon name="chevron-right" size={13} /> : null}
          <span title={hop.title}
            className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-[7px] px-2 py-1 ${hop.cap ? "bg-brand-soft font-semibold text-brand" : "bg-surface-2"}`}>
            <Icon name={hop.icon} size={13} />{hop.text}
          </span>
        </span>
      ))}
      <span className="ml-1 text-fg-dimmer">The chat model never saw the page.</span>
    </div>
  );
}
