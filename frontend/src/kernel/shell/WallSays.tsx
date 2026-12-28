/* WHAT THE WALL DECIDED, AND WHY, LEADS THE CARD. A card led with its second check's opinion, wrong twice ("…without reading
 * the first one"; "the task asked for a file in the memory namespace"), while the guard's own reason and what would leave sat folded under Details. The face
 * now leads as the private-data card does: why the wall held the call, in the rule's own words (`Approval.plain`, the console's sentence for the rule, never a
 * value of the call and never a word of the model's); for a call that leaves this machine, From → To and what leaves. The exact call follows, and the
 * second check's note comes after it, labelled as the reviewer's (`CriticFlag`). A card the chat's reads are why it waits offers the way to end that
 * (`StartClean`) in its foot, beside the verbs, where a phone's short body cannot scroll it out of sight.
 *
 * COMPACT ON PURPOSE: a line each, so the exact call stays in sight in a card held to half the window, and Allow is not held back for a call pushed out of view.
 * Every value is drawn as text (`Shown`), through the card's one redaction (`boxmask`): what the box hides, this hides. */
import { useState } from "react";

import type { Approval } from "../lib/approvaltypes";
import { backgroundOf } from "../lib/background";
import { maskedLike } from "../lib/boxmask";
import { lookalike } from "../lib/lookalike";
import { pluginName, type Named } from "../lib/pluginName";
import { START_CLEAN_DOES, STARTED_CLEAN, useStartClean } from "../lib/startClean";
import { Icon } from "../ui/Icon";
import { Shown } from "../ui/Shown";

/** The rules that hold a call because the chat read something from outside (doctrine rule 8): Start clean is what ends them for the chat. */
const READ_OUTSIDE = ["tainted-turn-asks", "fetch-url-not-issued", "outbound-string-asks", "outside-span-asks", "recipient-from-outside-asks"];
export const readOutside = (row: Pick<Approval, "rule">): boolean => READ_OUTSIDE.some((rule) => String(row.rule || "").endsWith(rule));

/** The most query values named under What leaves before the rest are counted. */
const LEAVES_SHOWN = 4;

/** The host a search's action names (`digest.SearchAction`'s own shape, `search <host> for "<query>"`), or "". THIS RE-PARSES A STRING THE SERVER RENDERED,
 *  safe only because the gateway renders a bare host there (`egress.HostOf` strips any userinfo first). Display only. */
export function searchHost(action: string): string {
  return /^search (\S+) for "/.exec(action)?.[1] ?? "";
}

function argumentsOf(row: Approval): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(row.preview?.arguments || "");
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed as Record<string, unknown> : {};
  } catch {
    return {};
  }
}

type Flow = { to: string; via: string; leaves: string[] };

/** Where a call that leaves this machine goes and what goes with it, from its own arguments; null for a call that does not leave. A host is spelled as the
 *  card's Address field spells it (`lookalike`), so a lookalike host never reads as the one it imitates. */
export function flowOf(row: Approval, plugins: readonly Named[] = []): Flow | null {
  if (row.risk !== "leaves-box") return null;
  const args = argumentsOf(row);
  const tool = row.tool ?? "";
  if (/^(web_fetch|WebFetch)$/.test(tool) && typeof args.url === "string") {
    try {
      const url = new URL(args.url);
      const pairs = [...url.searchParams.entries()].map(([name, value]) => `${name}=${value}`);
      const leaves = pairs.length ? [...pairs.slice(0, LEAVES_SHOWN), ...(pairs.length > LEAVES_SHOWN ? [`and ${pairs.length - LEAVES_SHOWN} more`] : [])]
        : ["the address itself"];
      return { to: lookalike(url.host, true).text, via: tool, leaves };
    } catch {
      return null;
    }
  }
  if (/^(web_search|WebSearch)$/.test(tool)) {
    const host = searchHost(row.preview?.action || row.input_digest || "");
    return { to: host || "the search host", via: tool, leaves: [] };
  }
  const plugin = /^mcp__([^_].*?)__(.+)$/.exec(tool);
  return plugin ? { to: pluginName(row.plugin || plugin[1]!, plugins), via: plugin[2]!, leaves: [] } : null;
}

/** "Start a clean chat", in the foot of a card the chat's reads are why it waits (`readOutside`): the chat's own Start clean (its menu's), which does not
 *  decide this card. */
export function StartClean({ session }: { session: string }) {
  const [cleaned, setCleaned] = useState(false);
  const { go, busy, failed } = useStartClean(session, () => setCleaned(true));
  const said = failed ? { text: failed, bad: true } : cleaned ? { text: `${STARTED_CLEAN} This card still waits for your answer; what you ask next starts clean.` } : null;
  if (said) {
    return <span data-testid={said.bad ? undefined : "wall-started-clean"} role={said.bad ? "alert" : "status"}
      className={`block text-meta font-normal ${said.bad ? "text-stop" : "text-fg-dim"}`}><Shown text={said.text} /></span>;
  }
  return (
    <button type="button" data-testid="wall-start-clean" onClick={go} disabled={busy} title={START_CLEAN_DOES} aria-busy={busy || undefined}
      className="inline-flex cursor-pointer items-center gap-1 border-0 bg-transparent p-0 text-ui font-semibold text-brand hover:underline disabled:opacity-40 max-nav:min-h-11">
      <Icon name="refresh" size={12} />Start a clean chat
    </button>
  );
}

/** `part` draws one half on the short card, whose Details holds the why under Rule and the flow under Where. */
export function WallSays({ row, plugins = [], part }: { row: Approval; plugins?: readonly Named[]; part?: "why" | "flow" }) {
  const mask = maskedLike(row);
  const why = part === "flow" ? "" : (row.plain ?? "").trim();
  const flow = part === "why" ? null : flowOf(row, plugins);
  if (!why && !flow) return null;
  /* Whose call it is, never why: two of the read rules also hold after a read of the owner's own notes, so "after it read something from outside" could be untrue. */
  const from = row.parent_trace_id ? backgroundOf(row.run_title) : "this chat";
  return (
    <div data-testid="wall-says" className="mb-1.5">
      {why ? (
        <p className="m-0 text-body font-medium text-fg [overflow-wrap:anywhere]">
          <span data-testid="wall-why"><Shown text={why} /></span>
        </p>
      ) : null}
      {flow ? (
        <p data-testid="wall-flow" className="m-0 mt-1 text-meta text-fg-dim [overflow-wrap:anywhere]">
          From <b className="font-semibold text-fg"><Shown text={from} /></b>
          <Icon name="arrow-right" size={12} className="mx-1 inline-block align-[-0.125rem] text-sent" />
          to <b data-testid="wall-to" className="font-mono font-semibold text-fg"><Shown text={flow.to} /></b> · <Shown text={flow.via} />
          {flow.leaves.length ? <> · what leaves: <span data-testid="wall-leaves" className="font-mono text-fg"><Shown text={mask(flow.leaves.join(", "))} /></span></> : null}
        </p>
      ) : null}
    </div>
  );
}
