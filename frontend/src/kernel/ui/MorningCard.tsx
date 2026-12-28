/* A MORNING CARD: one call a task's run kept for the owner while nobody was there to ask, drawn as the prototype's `mcard`: who and when, why it
 * asked, the exact call, what the run had read, and Allow once, Deny and Details. Nothing else is offered (docs/specs/park-resume.md, "What the card says"):
 * a tap runs this one step once with no model after it, so there is no "for this task", no "Always allow", no "every run", no edit and no bulk.
 *
 * THE CARD IS THE SENTINEL'S FILE (`GET /parked`); the approval row supplies only the id the tap goes to and the fingerprint it echoes back.
 * Every word the model could have chosen (the call, the names of what the run read, what the agent reported) is drawn through `Shown`.
 *
 * A TAP IS HELD for the shell's Undo window, as any card's is (`decidehold`), and the card then says what happened from the next read, in the
 * agent's own words ("Allowed; the agent reported: …"), never a bare "Done": the sentinel's yes proves it said yes, not that the room ran.
 * A tap the console refuses (the run is still going, the task was removed, the card changed) says the console's sentence and decides nothing.
 * A HIGH-STAKES CARD (`password_for`) asks for the password before its Allow, and that Allow posts at the submit with no hold, so a wrong
 * password leaves the card waiting with the console's sentence. */
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { DecideResult, ParkedCard, ParkedOutcome } from "../../contract/wire";
import { api, ApiError } from "../lib/api";
import type { Approval } from "../lib/approvaltypes";
import { CONTINUES_WORDS, UNSEEN_WORDS, useBoxSeen } from "../lib/boxseen";
import { liftedScratchDir, splitContinues, withoutScratchDir } from "../lib/cardframe";
import { readableSentence, unclearLine } from "../lib/askTitle";
import { holdDecide, sendNow, useHeld } from "../lib/decidehold";
import { asksPassword, PasswordStep, PRESENCE_CODES } from "./PasswordStep";
import { agoWords, cardReport, MORNING, readLine, toolWords } from "../lib/morning";
import { pluginName, type Named } from "../lib/pluginName";
import { plainFailure, plainReport, plainWire } from "../lib/words";
import { Button } from "./kit";
import { PluginAvatar } from "./PluginAvatar";
import { Shown } from "./Shown";
import { Tag } from "./Tag";
import { WorkingFolder } from "./WorkingFolder";

/** How often a card whose deny is not yet confirmed closed asks the page to read the night again. */
const CLOSING_RETRY_MS = 8000;

const ACTION_BOX = "m-0 max-h-32 overflow-y-auto whitespace-pre-wrap [overflow-wrap:anywhere] rounded-sm bg-surface-2 px-2.5 py-2 font-mono text-meta text-fg-dim";

/** Where Details goes: the Approvals page with this card in front, or the page itself when the card has no row yet. */
export const detailsPath = (card: Pick<ParkedCard, "approval_id">): string => (card.approval_id == null ? "/approvals" : `/approvals?card=${card.approval_id}`);

function Frame({ label, id, avatar, title, note, sub, tag, children }: {
  label: string; id: string; avatar: string | null; title: string; note?: string | null; sub: string; tag: React.ReactNode; children: React.ReactNode;
}) {
  return (
    <article aria-label={label} data-testid="morning-card" data-park={id} className="card card-pad flex min-w-0 flex-col gap-2.5">
      <div className="flex items-center gap-2.5 text-body text-fg-dimmer">
        <PluginAvatar name={avatar} />
        <div className="min-w-0 flex-1">
          <b className="block text-ui font-semibold text-fg [overflow-wrap:anywhere]"><Shown text={title} /></b>
          {note ? <span data-testid="morning-unclear" className="block text-meta font-semibold text-signal">{note}</span> : null}
          <span className="block tnum [overflow-wrap:anywhere]"><Shown text={sub} /></span>
        </div>
        {tag}
      </div>
      {children}
    </article>
  );
}

function Reads({ card }: { card: ParkedCard }) {
  const read = readLine(card);
  if (!read) return null;
  return (
    <p data-testid="morning-read" className="m-0 text-body text-fg-dim [overflow-wrap:anywhere]">
      {read === "unnamed" ? MORNING.readUnnamed : (
        <>{MORNING.readNamed} {read.names.map((name, i) => <span key={name}>{i ? ", " : ""}<span className="font-mono"><Shown text={name} /></span></span>)}
          {read.more ? ` ${MORNING.readMore(read.more)}` : ""}</>
      )}
    </p>
  );
}

/** A card still waiting. `row` is the queue's row for it, which carries the fingerprint the tap echoes back; `onTapped` is told when the
 *  decide has been answered, so the page reads again. */
export function MorningCard({ card, row, plugins, now, onTapped }: {
  card: ParkedCard; row: Approval | null; plugins: Named[]; now: number; onTapped: () => void;
}) {
  const id = card.approval_id;
  const held = useHeld(id ?? -1);
  const [failed, setFailed] = useState<string | null>(null);
  const [sent, setSent] = useState(false);
  /* THE PASSWORD STEP: open while the owner types; `asked` is a card the console said asks though its row did not. */
  const [asking, setAsking] = useState(false);
  const [asked, setAsked] = useState(false);
  const boxRef = useRef<HTMLPreElement | null>(null);
  /* THE CALL AS THE CARD DRAWS IT: the gateway's row that says a card continues is lifted off (this card measures its own box and says so itself, outside it), and the folder
     it was made in leaves the box for a tool that does not run there, to be said quietly under it. */
  const call = splitContinues(card.action).rest;
  const box = useBoxSeen(boxRef, `${card.id}\n${call}`);
  /* THE PLACE IS THE SENTINEL'S: its own file says where the call was fingerprinted, so a card with no approval row (one just allowed, one still being filed) lifts its folder row too. */
  const cwd = card.cwd || row?.preview?.cwd;
  const folder = liftedScratchDir(call, card.wire_tool, cwd);
  const plugin = pluginName(card.plugin, plugins);
  /* THE HEADLINE IS THE APPROVALS PAGE'S (`readableSentence`, which `askTitle` leads with): the guard's own sentence for the call ("Writes /mnt/notes/a.txt — can't be undone."), else a plain question made from
     it, and the safety check's "can't tell what it does" kept as the line under it. The tool's own name ("Write file") is what the card says when its row has no sentence or is not read yet. */
  const title = (row ? readableSentence(row, plugins, row.plain ?? "") : "") || toolWords(card.tool);
  const unclear = row ? unclearLine(row, row.plain ?? "") : null;
  const sha = row?.content_sha256 ?? null;
  const report = cardReport(card);

  /* Why Allow is off, if it is: said on the button as its title and in words under the call, so a phone (no hover) reads it too. */
  /* THE SCROLL GATE IS FOR A CALL THAT OVERFLOWS ITS BOX: what is below the first screen is the model's to choose, so Allow waits until the box has been read to its end. A call that fits is all on the card, and
     nothing waits on it (a card below the fold of a tall page is not a card with something hidden in it). */
  const whyNot = id == null ? MORNING.noRow : !card.runnable ? MORNING.tooLarge : !row || !sha || row.preview_verified === false ? MORNING.changed
    : card.off_now ? MORNING.offNow : box.overflows && !box.atEnd ? UNSEEN_WORDS : null;
  const busy = held !== undefined || sent;

  function tap(verb: "allow" | "deny", password?: string) {
    if (id == null || busy) return;
    setFailed(null);
    if (verb === "allow" && password === undefined && (asked || (row !== null && asksPassword(row, "once")))) { setAsking(true); return; }
    if (verb === "allow" && password !== undefined) {
      setSent(true);
      const answered = api<DecideResult>(`/approvals/${id}/decide`, { method: "POST", body: { decision: "approve", content_sha256: sha, password } })
        .then(() => { setAsking(false); onTapped(); })
        .catch((error: unknown) => {
          if (error instanceof ApiError && PRESENCE_CODES.has(error.code ?? "")) {
            if (error.code === "presence_required") setAsked(true);
            setFailed(error.code === "presence_required" ? null : error.message);
            return;
          }
          setAsking(false);
          setFailed(error instanceof Error ? error.message : String(error));
        })
        .finally(() => setSent(false));
      sendNow(id, answered);
      return;
    }
    const body = verb === "allow" ? { decision: "approve", content_sha256: sha } : { decision: "deny" };
    const out = holdDecide({
      id, at: Date.now(), words: verb === "allow" ? MORNING.allowWhat : MORNING.denyWhat, what: title,
      post: ({ keepalive }) => {
        setSent(true);
        return api<DecideResult>(`/approvals/${id}/decide`, { method: "POST", body, ...(keepalive ? { keepalive: true } : {}) })
          .catch((error: unknown) => {
            if (error instanceof ApiError && error.code === "presence_required") { setAsked(true); setAsking(true); return; }
            setFailed(error instanceof ApiError ? error.message : error instanceof Error ? error.message : String(error));
          })
          .finally(() => { setSent(false); onTapped(); });
      },
      back: () => undefined,
    });
    if (out === null) setFailed(null);
  }

  /* A deny the sentinel has not confirmed closing: the page asks again every few seconds, so the card goes when the sentinel is back and not at some later read. */
  const closing = card.closing === true;
  const again = useRef(onTapped);
  again.current = onTapped;
  /* A timer and not the stream, said where it is written: the sentinel being back moves no revision this page hears, so nothing but a clock would ask it again. */
  const [round, setRound] = useState(0);
  useEffect(() => {
    if (!closing) return undefined;
    const timer = setTimeout(() => { again.current(); setRound((n) => n + 1); }, CLOSING_RETRY_MS);
    return () => clearTimeout(timer);
  }, [closing, round]);
  /* A CARD THE OWNER HAS ANSWERED SAYS SO, whether the tap is still inside its Undo time (the toast says "Denying"; the card does not go on saying Parked and waiting) or its deny is
     not yet closed at the sentinel. Neither has a verb: the toast's Undo is the one way back during the hold, and a closing card is closed by the sentinel, not by a second tap. */
  const settled = closing ? { tag: MORNING.tag.denied, says: MORNING.closing, id: "morning-closing" }
    : held ? (held.words === MORNING.denyWhat ? { tag: MORNING.tag.denying, says: MORNING.denying, id: "morning-held" } : { tag: MORNING.tag.allowing, says: MORNING.allowing, id: "morning-held" })
    : null;
  if (settled) {
    return (
      <Frame label={title} id={card.id} avatar={plugin} title={title} note={unclear}
        sub={`${plugin} · ${MORNING.from(card.task)} · ${agoWords(card.parked_ms, now)}`}
        tag={<Tag tone="neutral">{settled.tag}</Tag>}>
        <p role="status" data-testid={settled.id} className="m-0 text-ui text-fg-dim [overflow-wrap:anywhere]">{settled.says}</p>
        <pre ref={boxRef} data-testid="morning-action" className={ACTION_BOX}>
          {card.action ? <Shown text={withoutScratchDir(call, card.wire_tool, cwd)} lines /> : MORNING.noAction}
        </pre>
        <WorkingFolder path={folder} />
      </Frame>
    );
  }

  return (
    <Frame label={title} id={card.id} avatar={plugin} title={title} note={unclear}
      sub={`${plugin} · ${MORNING.from(card.task)} · ${agoWords(card.parked_ms, now)}`}
      tag={<Tag tone="signal">{MORNING.tag.waiting}</Tag>}>
      {card.why ? <p className="m-0 text-ui text-fg-dim [overflow-wrap:anywhere]" data-testid="morning-why"><Shown text={plainWire(card.why)} /></p> : null}
      <pre ref={boxRef} data-testid="morning-action" tabIndex={box.overflows ? 0 : undefined} className={ACTION_BOX}>
        {card.action ? <Shown text={withoutScratchDir(call, card.wire_tool, cwd)} lines /> : MORNING.noAction}
      </pre>
      <WorkingFolder path={folder} />
      {/* The reason Allow is off, in words under the call. A box that holds more than it shows has its own note, below (the scroll gate); the off-now words are drawn once, in red, below. */}
      {whyNot !== null && whyNot !== UNSEEN_WORDS && !card.off_now && !busy ? (
        <p role="note" data-testid="morning-whynot" className="m-0 text-body text-fg-dim [overflow-wrap:anywhere]">{whyNot}</p>
      ) : null}
      {box.overflows ? <p role="note" data-testid="morning-continues" className="m-0 text-meta font-semibold text-signal">{CONTINUES_WORDS}</p> : null}
      <Reads card={card} />
      {report ? <p role="status" data-testid="morning-report" className="m-0 text-body text-stop [overflow-wrap:anywhere]"><Shown text={plainReport(report)} /></p> : null}
      {card.off_now ? <p data-testid="morning-off" className="m-0 text-body text-stop">{MORNING.offNow}</p> : null}
      {failed && !asking ? <p role="alert" data-testid="morning-failed" className="m-0 text-body text-stop [overflow-wrap:anywhere]"><Shown text={failed} /></p> : null}
      {asking ? <PasswordStep verbLabel={MORNING.allow} busy={sent} error={failed} onCancel={() => { setAsking(false); setFailed(null); }}
        onSubmit={(password) => tap("allow", password)} /> : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button primary size="lg" onClick={() => tap("allow")} disabled={busy || whyNot !== null} title={whyNot ?? MORNING.allowTitle}>{MORNING.allow}</Button>
        <Button line size="lg" onClick={() => tap("deny")} disabled={busy || id == null} title={id == null ? MORNING.noRow : MORNING.denyTitle}>{MORNING.deny}</Button>
        <Link to={detailsPath(card)} className="ml-auto flex min-h-11 min-w-11 items-center justify-end text-meta text-fg-dimmer no-underline hover:underline">{MORNING.details}</Link>
      </div>
    </Frame>
  );
}

/** A card the owner has dealt with or the night closed, with the agent's own words and no buttons. */
export function DecidedCard({ item, plugins, now }: { item: ParkedOutcome; plugins: Named[]; now: number }) {
  const plugin = pluginName(item.plugin, plugins);
  const title = toolWords(item.tool);
  const tone = item.state === "left" || item.state === "failed" ? "stop" : "neutral";
  const said = item.says || (item.state === "running" ? MORNING.running : item.state === "denied" ? MORNING.closed : item.state === "left" ? MORNING.left : "");
  return (
    <Frame label={title} id={String(item.approval_id)} avatar={plugin} title={title}
      sub={`${plugin} · ${MORNING.tag[item.state]} · ${agoWords(item.decided_ms, now)}`}
      tag={<Tag tone={tone}>{MORNING.tag[item.state]}</Tag>}>
      {said ? (
        <p data-testid="morning-said" className={`m-0 text-ui [overflow-wrap:anywhere] ${item.state === "failed" ? "text-stop" : "text-fg-dim"}`}>
          <Shown text={item.state === "failed" ? plainFailure(said) : plainReport(said)} />
        </p>
      ) : null}
      {item.action ? <pre data-testid="morning-action" className={ACTION_BOX}><Shown text={item.action} lines /></pre> : null}
    </Frame>
  );
}
