/* THE BROWSER DOCK.
 *
 * WHERE THE PROTOTYPE PUT IT. A bottom-anchored section between the thread and the
 * composer — the same in-flow home the approval sheet has, so it can never
 * scroll away and never sits inside the scroll flow. The prototype's `browser-dock`
 * section is the visual contract: headed session (mark, title, subtitle, scope chip,
 * Collapse / Pause / Stop), a live viewport (chrome bar, watch-mode banner, page,
 * agent cursor, take-over shade) beside narrated steps with Take over and Save as
 * recipe.
 *
 * HONESTY. The backend has no browser automation — no wire frame carries a session,
 * so the dock's only session producer is the replay harness (`dev/replay/`), which is
 * also the only place the live chrome can ever appear. With no session the inline dock
 * renders nothing: the chat page stays closed by default, and the header's overlay is the
 * one place that says the capability is Planned.
 *
 * The viewport page is a harness-supplied sketch (`BrowserSession.page`), not a real
 * page — the prototype's own demonstrative device. The Collapse / Pause / Stop /
 * Take-over controls are wired to the session reducer: they change the session state
 * the dock renders, which is what a control on an unbuilt capability can honestly do.
 */
import { useEffect, useRef, useState } from "react";

import { Button, TAP } from "../../kernel/ui/kit";
import { Mark } from "../../kernel/ui/Mark";
import { api } from "../../kernel/lib/api";
import { type BrowserRunState, type BrowserSession, useBrowserSession } from "../../kernel/lib/browserSession";
import { pluginTitle } from "../../kernel/lib/pluginName";
import { usePluginNames } from "../../kernel/lib/pluginNames";
import { type RoomRow } from "../../kernel/lib/rooms";
import { usePoll } from "../../kernel/lib/poll";
import { useResource } from "../../kernel/lib/useResource";

function StepBadge({ n, state }: { n: number; state: string }) {
  return (
    <b className={`grid h-5 w-5 shrink-0 place-items-center rounded-full border font-mono
                    text-[0.625rem] font-semibold
                    ${state === "done"
                      ? "border-line-hi bg-surface-3 text-fg-dim"
                      : state === "live"
                        ? "border-brand bg-brand-soft text-brand"
                        : "border-line text-fg-dimmer"}`}>
      {n}
    </b>
  );
}

function LiveDock({ session }: { session: BrowserSession }) {
  const { dispatch } = useBrowserSession();
  const takeover = session.state === "takeover";
  const paused = session.state === "paused";
  const page = session.page;

  const setRun = (state: BrowserRunState) => dispatch({ type: "run", state });

  return (
    <section data-testid="browser-dock" aria-label="Browser session"
      className="mx-auto mb-2 w-[calc(100%-1.5rem)] max-w-[700px] overflow-hidden rounded
                 border border-line bg-surface">
      <div className="flex items-start justify-between gap-2 border-b border-line px-3.5 py-3">
        <div className="flex min-w-0 items-center gap-2">
          <Mark size={17} className="shrink-0 text-fg-dim" />
          <span className="min-w-0">
            <strong className="block truncate text-[0.8125rem] font-semibold text-fg">
              {session.title}
            </strong>
            <small className="block truncate font-mono text-[0.6875rem] text-fg-dim">
              {session.subtitle}
            </small>
          </span>
        </div>
        <div className="flex flex-wrap items-center justify-end gap-1.5">
          <span className="rounded-full bg-brand-soft px-2 py-1 font-mono text-[0.625rem]
                           font-medium text-brand">
            {session.scopeChip}
          </span>
          <Button tone="neutral" title={session.collapsed ? "Expand the browser dock" : "Collapse the browser dock"}
            onClick={() => dispatch({ type: "collapse", collapsed: !session.collapsed })}>
            {session.collapsed ? "Expand" : "Collapse"}
          </Button>
          {paused ? (
            <Button tone="neutral" title="Resume the agent's browsing"
              onClick={() => setRun("live")}>Resume</Button>
          ) : (
            <Button tone="neutral" title="Pause the agent's browsing"
              onClick={() => setRun("paused")}>Pause</Button>
          )}
          <Button title="Stop this browser session"
            onClick={() => setRun("closed")}>Stop</Button>
        </div>
      </div>

      {session.collapsed || session.state === "closed" ? null : (
        <div className="grid grid-cols-1 md:grid-cols-[minmax(0,1fr)_230px]">
          <div className="bg-surface-2 p-3">
            <div className="flex h-[30px] items-center gap-1.5 rounded-t-lg bg-surface-3
                            px-2 font-mono text-[0.625rem] text-fg-dim">
              <i className="h-2 w-2 rounded-full bg-fg-dimmer" />
              <i className="h-2 w-2 rounded-full bg-fg-dimmer" />
              <i className="h-2 w-2 rounded-full bg-fg-dimmer" />
              <span className="ml-1 truncate">{session.url}</span>
            </div>
            {session.watchBanner ? (
              <div className="bg-surface-2 px-2.5 py-2 text-[0.6875rem] text-fg-dim">
                {session.watchBanner}
              </div>
            ) : null}
            <div className="relative grid h-[300px] grid-cols-[88px_1fr] overflow-hidden
                            bg-surface text-fg">
              <div className="bg-surface-2" aria-hidden />
              <div className="p-7">
                <p className="m-0 text-[0.6875rem] font-semibold text-fg-dim">
                  {page?.kicker ?? "—"}
                </p>
                <p className="my-2.5 rounded border border-line p-2 text-[0.6875rem]">
                  {page?.field ?? "—"}
                </p>
                <span className="inline-block rounded bg-brand px-2.5 py-2 text-[0.6875rem]
                                 text-brand-ink">
                  {page?.submit ?? "—"}
                </span>
              </div>
              {!takeover ? (
                <span className="pointer-events-none absolute left-[66%] top-[62%] w-20
                                 text-[1.125rem] text-brand"
                  aria-hidden>
                  ↖<em className="ml-0.5 align-top font-sans text-[0.625rem] not-italic">OpenAssist</em>
                </span>
              ) : null}
              {takeover ? (
                <div className="absolute inset-0 grid place-items-center bg-scrim
                                p-5 text-center text-fg">
                  <div>
                    <p className="m-0 text-[0.8125rem] font-semibold">You are driving</p>
                    <p className="m-0 mt-1 text-[0.6875rem] text-fg-dim">
                      The agent is paused. Keystrokes and page contents are not captured.
                    </p>
                    <Button tone="neutral" title="Hand control back to the agent"
                      onClick={() => setRun("live")}>
                      Hand back to OpenAssist
                    </Button>
                  </div>
                </div>
              ) : null}
            </div>
          </div>
          <aside className="p-3.5">
            <div className="mb-2.5 font-mono text-[0.625rem] font-medium uppercase
                            tracking-[0.08em] text-fg-dimmer">
              Narrated steps
            </div>
            {session.steps.map((step) => (
              <div key={step.n} data-testid={`browser-step-${step.state}`}
                className={`grid grid-cols-[20px_1fr] gap-1.5 py-2
                            ${step.state === "todo" ? "text-fg-dimmer" : "text-fg-dim"}`}>
                <StepBadge n={step.n} state={step.state} />
                <span className={`text-[0.75rem] leading-snug
                                  ${step.state === "live" ? "font-medium text-fg" : ""}`}>
                  {step.text}
                </span>
              </div>
            ))}
            <div className="mt-3 flex flex-col gap-1.5">
              {takeover ? null : (
                <Button tone="neutral" title="Take over the browser yourself"
                  onClick={() => setRun("takeover")}>
                  Take over
                </Button>
              )}
              {/* Unbuilt: no recipe store exists on the backend, so the button stays off
                  and says why — a disabled control that will not explain itself is a
                  reader guessing at what they did wrong (`kit.tsx` warns on exactly
                  that in dev). */}
              <Button tone="neutral" disabled
                title="Saving a run as a replayable recipe is not built yet — this control turns on when the backend can store one.">
                Save as recipe
              </Button>
            </div>
          </aside>
        </div>
      )}
      {session.state === "closed" ? (
        <p className="m-0 px-3.5 py-3 font-mono text-[0.6875rem] text-fg-dim">
          Session stopped — the isolated container was discarded.
        </p>
      ) : null}
    </section>
  );
}

export function BrowserDock() {
  const { session } = useBrowserSession();
  return session ? <LiveDock session={session} /> : null;
}

/* A PLUGIN'S ROOM KEPT FOR THIS CHAT (`docs/specs/browser.md`): it outlives the turn, so an approved click lands on the page its card showed, and the broker
 * closes it after 10 minutes idle. The chip by the composer says it is open; Close stops it (`DELETE /rooms/{room}`, refused for a turn's own room).
 * A FULL `GET /rooms` HAS THE BROKER SAMPLE EVERY LIVE ROOM, so the chip reads the lean list (`?stats=0`: no memory sample, which it never shows), and only when a room
 * may have been kept: when the chat opens, and when a turn ends (`busy` falls); it polls only while a room is kept for it, to see the idle close, and stops once none is. */
export function KeptRooms({ session, busy = false }: { session: string; busy?: boolean }) {
  const [ended, setEnded] = useState(0);
  const was = useRef(busy);
  useEffect(() => {
    if (was.current && !busy) setEnded((n) => n + 1);
    was.current = busy;
  }, [busy]);
  const read = useResource<RoomRow[]>(() => api<RoomRow[]>("/rooms?stats=0"), [session, ended]);
  const rows = Array.isArray(read.data) ? read.data.filter((row) => row.chat === session) : [];
  usePoll({ reload: read.reload, loading: read.loading || !rows.length, error: read.error });
  const reload = read.reload;
  const plugins = usePluginNames();
  const [closing, setClosing] = useState("");
  const [failed, setFailed] = useState("");
  const close = (room: string) => {
    setClosing(room);
    setFailed("");
    api(`/rooms/${encodeURIComponent(room)}`, { method: "DELETE" })
      .then(reload, () => setFailed("It could not be closed; it closes by itself after 10 minutes idle."))
      .finally(() => setClosing(""));
  };
  return (
    <>
      {rows.map((row) => (
        <span key={row.room} data-testid="kept-room" className="inline-flex items-center gap-1.5 rounded-pill bg-surface-2 px-2 py-0.5 text-meta text-fg">
          {pluginTitle(row.plugin, plugins)} open · closes after 10 min idle
          <span aria-hidden="true" className="text-fg-dimmer">·</span>
          <button type="button" disabled={closing === row.room} onClick={() => close(row.room)}
            className={`cursor-pointer border-0 bg-transparent p-0 text-meta font-medium text-brand hover:underline disabled:opacity-60 ${TAP}`}>Close</button>
          {failed ? <span role="alert" className="text-stop">{failed}</span> : null}
        </span>
      ))}
    </>
  );
}
