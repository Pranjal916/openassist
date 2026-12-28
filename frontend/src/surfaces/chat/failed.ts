/* The stored statuses of an assistant row that mean the turn failed and wants a Retry: `error`, `thinking_only` (a model that spent the whole turn thinking and wrote no
 * answer, `core/agent/turn.py`), `refused` (nothing was sent: the tools fill the window, no model could be admitted; a denied card closes its run this way too), `abandoned` (a
 * restart took the room, `core/loop/reap.py`: the answer is lost) and `budget_exceeded` (the run hit its cap, `core/agent/turn.py`). A live turn is `failed` for any status that is
 * not ok-shaped; a reloaded row has only its status to go by, so each status a turn can end on is named here, or it is drawn as a plain pending bubble with no Retry (and
 * `refused` as the assistant's own words). `denied` and `timeout` are not here: nothing writes them as a message status (a denial closes the run `refused`; `timeout` is a tool call's). */
const FAILED = new Set(["error", "thinking_only", "refused", "abandoned", "budget_exceeded"]);

export const failedStatus = (status: string | null | undefined): boolean => FAILED.has(status ?? "");

/** A stored status that is over and is not a failure: `cancelled`, a stop. It is drawn as its words with no tone, as the live turn the owner stopped is. */
export const stoppedStatus = (status: string | null | undefined): boolean => status === "cancelled";

/** How the server's words begin for a run the owner's No closed (`core/security/approval_decide.py`, held to this file by `tests/security/test_denied_words.py`): a denial closes the run
 *  `refused`, like a failure, so the page reads the words. It draws "You declined this" for them, and offers Retry only when the words say asking again works. */
export const DENIED = "Denied — recorded.";
export const ASK_AGAIN = "ask again and it will run on the local model";

/** The heading over the words a turn had already written when it stopped. They arrive as their own field (`kept` on the stored row and on the `done` frame, `core/runs/kept`), so this is only a label:
 *  the page never searches a text for a line. */
export const KEPT = "What it had written before it stopped";
