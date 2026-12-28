/* A plugin's state as one word on a tag, the same on every page that draws a plugin (the Plugins pages, a space's plugins): amber for what waits on the owner
 * (a card, a token, a sign-in, a plugin the sentinel read as off, a plugin whose tools drifted), the stop hue for what failed, neutral for the rest.
 * `GET /plugins` serves no room state, so a plugin that is fine is `Installed` until the rooms are read (`ROOM_WORD`). */
import { Tag } from "./Tag";

export const STATE_WORD: Record<string, string> = {
  installing: "Installing", needs_accept: "Needs accept", needs_secret: "Needs token", needs_reconnect: "Needs reconnect",
  installed: "Installed", updating: "Updating", failed: "Failed", off: "Off", drift: "Drift",
};

const WAITING = new Set(["needs_accept", "needs_secret", "needs_reconnect", "off", "drift"]);

export const stateTone = (state: string): "signal" | "stop" | "neutral" => (WAITING.has(state) ? "signal" : state === "failed" ? "stop" : "neutral");

/** What a plugin that is fine says once `GET /rooms` has been read: Running while its room is up and Idle while it is not (it starts on first use), neutral either way. */
export const ROOM_WORD = { running: "Running", idle: "Idle" } as const;

/** `code` is the sentinel's reason on an `off` row, a word that stays the same when its sentence is reworded. `room` is what the rooms read says of a plugin that is installed
 *  and fine; with none the tag says Installed and claims nothing about its room. */
export function StateTag({ state, code, room }: { state: string; code?: string; room?: keyof typeof ROOM_WORD }) {
  const word = state === "installed" && room ? ROOM_WORD[room] : Object.hasOwn(STATE_WORD, state) ? STATE_WORD[state] : state;
  return <Tag tone={stateTone(state)} title={code}>{word}</Tag>;
}
