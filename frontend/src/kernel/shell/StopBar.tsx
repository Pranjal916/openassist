/* The kill switch that is always on screen. Stop lives in the composer's send slot, but the
 * run deliberately outlives the screen that started it — `TurnStore` exists precisely so that
 * navigating away stops WATCHING a run instead of destroying it — so a stop reachable only
 * from the composer leaves no way to end a run from anywhere else. "I want this to stop" is
 * the one intention a person has that cannot wait for navigation.
 *
 * **It renders nothing when nothing is running**, which is most of the time. A persistent
 * chrome element that is usually inert trains the eye to skip the region, and this is the
 * one element that must never be skipped.
 *
 * **It does not duplicate the composer's button, it calls the same function.** `stop()` is on
 * the store for that reason. Two implementations of "stop a run" is two chances to ship one
 * that only closes the stream.
 */
import { useTurnStore } from "../lib/TurnStore";
import { Button } from "../ui/kit";

export function StopBar() {
  /* `stopping` comes from the store rather than being latched here: a stop is not instant
     (the loop honours it at its next turn boundary), so between the tap and the run actually
     ending there is a real interval, and only the store knows when it ends. */
  const { running, stopAll, stoppingIn, composers } = useTurnStore();

  /* IT SPEAKS FOR EVERY CONVERSATION, because it is the control shown when none of them is on
     screen. `running` is the list of conversations with a run in flight; a pill that says "a
     run is going" while two are would be a lie. */
  if (running.length === 0) return null;
  const allStopping = running.every((session) => stoppingIn(session));
  /* A composer is on screen and it carries its own stop. Two controls with one name is
     noise sighted and ambiguity unsighted — and the pill was never meant to be a second
     button, only a reachable one. This is what makes it a fallback rather than a duplicate. */
  if (composers > 0) return null;

  return (
    <div className="fixed bottom-4 left-1/2 -translate-x-1/2 z-40 pointer-events-none
                    flex justify-center px-3 max-nav:bottom-20"
         data-testid="always-visible-stop">
      {/* A neutral `Button`: ending a run is not a refusal, a failure or an expiry, which are the only things `--stop` says, and the prototype draws every Stop as a neutral line button. */}
      <div className="pointer-events-auto flex items-center gap-3 rounded-full border
                      border-line bg-surface-2 backdrop-blur px-4 py-2 shadow-lg">
        {/* `aria-live` on the status rather than on the button: a screen reader should hear
            that something is running and then that it is stopping, and should not have the
            button's own label re-announced as if it were news. */}
        <span className="flex items-center gap-2 text-sm text-fg-dim" aria-live="polite">
          {/* `working-pulse`, which is a named entry in the motion budget and already means
              exactly this — a thing is happening. An `animate-pulse` utility would be a
              second, unnamed motion outside the budget, and reduced-motion would not kill it:
              the budget is the list precisely so that one switch reaches all of it. */}
          <span aria-hidden="true"
                className="working-pulse inline-block h-2 w-2 rounded-full bg-fg" />
          {allStopping ? "stopping…"
            : running.length > 1 ? `${running.length} runs are going` : "a run is going"}
        </span>
        <span data-testid="always-visible-stop-button">
          <Button disabled={allStopping} onClick={stopAll}
                  title="stop every run that is going, from wherever you are">
            {running.length > 1 ? `stop ${running.length}` : "stop"}
          </Button>
        </span>
      </div>
    </div>
  );
}
