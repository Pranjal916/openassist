/* The Room card at the side of a plugin's page: whether its room is up and for how long, from `GET /rooms`, and the one line every room has in common. A plugin whose room
 * is not up is Idle while it is installed and fine, with WHEN IT LAST RAN beside it (`last_call_ms`, the gateway's record: a room starts for a call and stops after it, so a
 * plugin a space reads every 15 minutes is Idle between reads, and "starts on first use" beside those reads would contradict them), and Stopped while it is not. A read that
 * failed is said and never drawn as Idle. How much memory the room holds is the engine's own count; when the engine could not say, none is drawn.
 *
 * Restart (`POST /plugins/{name}/restart`) stops the plugin's rooms that have no call running, through the broker's own stop: the next call starts a fresh room, which reads the
 * plugin's files as they are then. A room with a call running is left to finish, and the sentence under the button says so. It never lifts a rest; that is Try now, on the refusal. */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { agoWords } from "../../kernel/lib/morning";
import { memoryWord, upWord, type Rooms } from "../../kernel/lib/rooms";
import { Side } from "./Side";
import type { Plugin, RestartAnswer } from "./types";

export const RESTART_WORDS = {
  stopped: (n: number) => (n === 1 ? "Its room was stopped; the next call starts a fresh one." : `Its ${n} rooms were stopped; the next call starts a fresh one.`),
  none: "No room was running; the next call starts one.",
  hint: "Stops its room when no call is running in it. The next call starts a fresh one.",
} as const;

/** What Restart did, in words: the broker's own sentence for a room left to finish, else how many were stopped. */
export const restartSaid = (answer: RestartAnswer): string => answer.says || (answer.stopped > 0 ? RESTART_WORDS.stopped(answer.stopped) : RESTART_WORDS.none);

export function RoomCard({ plugin, rooms }: { plugin: Pick<Plugin, "name" | "state" | "last_call_ms">; rooms: Rooms }) {
  const room = rooms.by?.get(plugin.name);
  const line = plugin.state !== "installed" ? "Stopped"
    : room ? `Running · ${upWord(room.up_s)}${typeof room.memory_bytes === "number" ? ` · ${memoryWord(room.memory_bytes)}` : ""}${room.busy ? " · a call is running" : ""}`
    : plugin.last_call_ms ? `Idle · last call ${agoWords(plugin.last_call_ms, Date.now())}` : "Idle · starts when a chat needs it";
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  /* Restart is the broker's own stop of the idle rooms (`POST /plugins/{name}/restart`); the card reads the rooms again to show the room gone. */
  const restart = () => {
    setBusy(true);
    setSaid(null);
    api<RestartAnswer>(`/plugins/${encodeURIComponent(plugin.name)}/restart`, { method: "POST" })
      .then((answer) => { setBusy(false); setSaid({ text: restartSaid(answer) }); rooms.reload(); })
      .catch((e: unknown) => { setBusy(false); setSaid({ text: `Not restarted — ${errorText(e)}`, bad: true }); });
  };
  return (
    <Side title="Room">
      {rooms.error ? <Said text={`Could not ask which rooms run: ${rooms.error}`} bad /> : rooms.by === null && plugin.state === "installed" ? (
        <p className="m-0 text-ui text-fg-dim">Reading its sandbox…</p>
      ) : <p className="m-0 text-ui text-fg-dim">{line}</p>}
      <p className="m-0 mt-1 text-meta italic text-fg-dimmer">Non-root, read-only root, its own hosts only.</p>
      {plugin.state === "installed" ? (
        <div className="mt-2">
          <Button size="xs" label={`Restart ${plugin.name}'s room`} title={RESTART_WORDS.hint} busy={busy} busyLabel="Restarting…" onClick={restart}>Restart</Button>
        </div>
      ) : null}
      <Said text={said?.text ?? null} bad={said?.bad} plain />
    </Side>
  );
}
