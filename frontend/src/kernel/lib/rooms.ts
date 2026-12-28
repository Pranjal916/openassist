/* Which plugins have a room running, from `GET /rooms` (the rooms broker's own list): the Running and Idle of a plugin's row and page, how long its room has run, and
 * How it works' table. A plugin with no room here is Idle, its room starting on first use. A read that failed is said (`error`) and never drawn as "no room runs": the
 * tag then falls back to Installed, which claims nothing. Read again every quarter minute while a page is open and showing (`usePoll`), since rooms start and stop as calls come and go. */
import { api } from "./api";
import { usePoll } from "./poll";
import { useResource } from "./useResource";

/** `memory_bytes` is the engine's own count of what the room's container holds now, null when it could not say. `chat` is the chat a room is kept for, "" for a turn's own. */
export type RoomRow = { plugin: string; room: string; up_s: number; busy: boolean; runtime: string; memory_bytes?: number | null; chat?: string };
export type Rooms = { by: ReadonlyMap<string, RoomRow> | null; rows: readonly RoomRow[] | null; error: string | null; reload: () => void };

export function useRooms(): Rooms {
  const read = useResource<RoomRow[]>(() => api<RoomRow[]>("/rooms").then((rows) => {
    if (!Array.isArray(rows)) throw new Error("the answer was not a list of sandboxes");
    return rows;
  }), []);
  /* A timer, not the stream: a room starts when a call needs it and stops when it idles, and neither moves a revision the stream carries (`usePoll`). */
  usePoll(read);
  /* A failed read says so and keeps nothing: rooms last read are not rooms that run now. */
  if (read.error) return { by: null, rows: null, error: read.error, reload: read.reload };
  return { by: read.data ? new Map(read.data.map((row) => [row.plugin, row])) : null, rows: read.data ?? null, error: null, reload: read.reload };
}

/** `up 16 min`: how long a room has run, in the unit a glance wants. */
export function upWord(seconds: number): string {
  if (seconds < 60) return `up ${seconds} s`;
  if (seconds < 3600) return `up ${Math.round(seconds / 60)} min`;
  if (seconds < 86_400) return `up ${Math.floor(seconds / 3600)} h ${Math.round((seconds % 3600) / 60)} min`;
  return `up ${Math.floor(seconds / 86_400)} d ${Math.round((seconds % 86_400) / 3600)} h`;
}

/** `41 MB`: what a room holds, in the unit a glance wants. */
export function memoryWord(bytes: number): string {
  const mb = bytes / 1_048_576;
  if (mb < 1) return "under 1 MB";
  return mb < 1024 ? `${Math.round(mb)} MB` : `${(mb / 1024).toFixed(1)} GB`;
}
