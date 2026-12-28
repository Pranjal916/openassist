/* A message the owner sent while the agent worked, as the running turn draws it: an ordinary bubble, drawn the moment it is sent, and under it one quiet line that is true.
 *
 * `Waiting for the agent's next step.` from the press until the run takes it (the door answering in between changes nothing the owner can act on, so the words do
 * not change under them); `Seen by the agent.` once the run took it into its work (the step list says so too). A message the sentinel did not confirm as the owner's is sent all the same,
 * and the line says what that costs. The server is the only authority on what a run has taken: the next step is the run's, and nothing waits in a line here.
 */
import type { Steer, StoppedFacts, Turn } from "../../kernel/lib/turntypes";
import { Bubble } from "./Turn";

export const STEER_WORDS: Record<Steer["state"], string> = {
  sending: "Waiting for the agent's next step.",
  sent: "Waiting for the agent's next step.",
  read: "Seen by the agent.",
  failed: "Not sent. Send it again.",
};

/** What the line under a steer says. An unconfirmed message is still read by the agent; what it loses is being the words something may be sent out from. */
export function steerLine(steer: Steer): string {
  if (steer.trusted === false && steer.state !== "failed") {
    return `${steer.state === "read" ? "Seen by the agent" : "Waiting for the agent's next step"}. Not confirmed as yours, so nothing it asks for will be sent out without asking you.`;
  }
  return STEER_WORDS[steer.state];
}

/** The line under a message the owner sent a running turn. A message still waiting can be taken back; one that never reached a run can be sent again. */
export function SteerLine({ state, trusted, onWithdraw, onResend }: {
  state: Steer["state"] | "not_delivered"; trusted?: boolean; onWithdraw?: () => void; onResend?: () => void;
}) {
  const words = state === "not_delivered" ? "Not delivered. The run ended before it read this."
    : steerLine({ id: "", text: "", state, trusted });
  return (
    /* UNDER ITS BUBBLE, AT THE RIGHT where the bubble is, as the question's own bar is: at the left it read as a line of the answer. */
    <p role="status" data-testid="steer-state" data-state={state} className="m-0 mt-1 flex items-center justify-end gap-2 text-meta text-fg-dimmer">
      <span>{words}</span>
      {state === "sent" && onWithdraw ? (
        <button type="button" onClick={onWithdraw} className="cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dim underline">Withdraw</button>
      ) : null}
      {(state === "not_delivered" || state === "failed") && onResend ? (
        <button type="button" onClick={onResend} className="cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dim underline">Send again</button>
      ) : null}
    </p>
  );
}

/** `onResend` gets the bubble's own id with its words: a message sent again is the same message to the server (`client_msg_id`), so one it had already saved is not saved twice. */
export function SteerBubble({ steer, onWithdraw, onResend }: { steer: Steer; onWithdraw?: (messageId: number) => void; onResend?: (text: string, clientMsgId: string) => void }) {
  return (
    <Bubble role="user"
      below={<SteerLine state={steer.state} trusted={steer.trusted}
        onWithdraw={onWithdraw && steer.messageId != null ? () => onWithdraw(steer.messageId as number) : undefined}
        onResend={onResend ? () => onResend(steer.text, steer.id) : undefined} />}>
      <p data-testid="steer" className="whitespace-pre-wrap m-0">{steer.text}</p>
    </Bubble>
  );
}

/** The messages the loop has not read yet: drawn after what the run is saying. The ones it has read are drawn where the thread stores them, after the answer it had given (`Turn.said`). */
export function unreadSteers(turn: Turn): Steer[] {
  const read = new Set((turn.said ?? []).flatMap((piece) => piece.messageIds));
  return (turn.steers ?? []).filter((steer) => steer.messageId == null || !read.has(steer.messageId));
}

/** What a Stop did, said once under the run it stopped, from the server's own words (`core/runs/stopfacts.py`): a reload, a second tab and a phone read the same line. A Stop that
 *  handed over to a message the run had not read is an interrupt, and says so in the same place (`interrupted`), what it cut following in the same line. */
export function StopNote({ facts }: { facts: StoppedFacts }) {
  return <p data-testid={facts.interrupted ? "interrupted" : "stop-says"} className="m-0 mt-1 text-meta text-fg-dimmer">{facts.says}</p>;
}

/** A Stop landed while a step the owner approved was already running: it is not cut (an effect may be half done), and until it returns this says what the box is waiting for. */
export function FinishingNote({ tool }: { tool: string }) {
  return <p role="status" data-testid="finishing" className="m-0 mt-1 text-meta text-fg-dimmer">Waiting for {tool} to end: you approved it and it had already begun.</p>;
}
