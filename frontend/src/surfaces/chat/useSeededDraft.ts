import { useEffect, useRef } from "react";
import { useLocation, useNavigate } from "react-router-dom";

/** Seed the composer from whatever carried a question here, once, then clear the carrier.
 *
 *  TWO CARRIERS FOR ONE SEED, and the second is not redundant. Home's ask bar is a React
 *  link and hands its draft over in router state. The morning briefing cannot: it is
 *  markdown all the way down — written to a file, rendered in a card, and legitimately read
 *  outside the app entirely — so its "ask about this" action can only ever be a plain
 *  href, and a plain href carries a query string and nothing else.
 *
 *  THE SAFETY RAIL IS THE SAME EITHER WAY AND IT IS THE ONE THAT MATTERS: a seeded draft is
 *  TEXT IN A BOX. It costs nothing, it sends nothing, and the same deliberate tap is still
 *  required. A URL that spends on refresh is forbidden here, which is why the carrier is
 *  cleared with a `replace` after it is read: a refresh must not re-prefill, and `?ask=`
 *  must never grow into an action verb. This paragraph is the thing that would have to be
 *  deleted first for that to happen.
 *
 *  THE ONE CARRIER THAT SENDS is router state `{ send }`, set by Today's ask box when the owner presses its Send. That
 *  press is the deliberate tap; nothing in a URL can set it, and the `replace` that clears it keeps a refresh from sending.
 *
 *  Extracted from `surfaces/chat/Chat.tsx` when explaining the second carrier pushed that file
 *  through the 550-line view ceiling. The ceiling is right and raising it is the wrong fix:
 *  a view entry is composition and routing, and this is neither.
 */
export function useSeededDraft(setDraft: (text: string) => void,
                               onSend: (text: string) => void = setDraft,
                               onModel?: (model: string) => void): void {
  const location = useLocation();
  const navigate = useNavigate();
  /* One send is one turn: React's development double-run of this effect must not send it twice. */
  const sent = useRef(false);
  useEffect(() => {
    const state = location.state as { draft?: string; send?: string; model?: string } | null;
    /* TODAY'S ASK BOX is the one carrier that sends: its submit is the deliberate act, so the words go as a typed
       message does. They ride router state only, which the `replace` below clears, and never the URL (`?ask=` still
       only seeds). A refresh finds no state and sends nothing. */
    const words = typeof state?.send === "string" ? state.send.trim() : "";
    if (words && !sent.current) {
      sent.current = true;
      /* THE MODEL PICKED IN TODAY'S BOX rides with the words, so the new chat answers on it (and pins it); absent, the chat starts on Auto. */
      if (typeof state?.model === "string" && state.model) onModel?.(state.model);
      onSend(words);
      navigate({ pathname: location.pathname, search: location.search }, { replace: true, state: null });
      return;
    }
    const carried = state?.draft;
    const asked = new URLSearchParams(location.search).get("ask");
    const seed = (typeof carried === "string" && carried) ? carried : asked;
    if (seed) setDraft(seed);
    if (seed) {
      const rest = new URLSearchParams(location.search);
      rest.delete("ask");
      const search = rest.toString();
      navigate({ pathname: location.pathname, search: search ? `?${search}` : "" },
               { replace: true, state: null });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
}
