/* The map as data: which runs stand on the left and where, which rooms are rows and which fold, and what each wall holds at each row. Everything here is read from `OverviewLive` at a
 * moment (`at`: now, or one the owner scrubbed to); nothing is drawn that the read did not carry. */
import type { OverviewLive, OverviewSpan } from "../../../contract/wire";
import {
  BUILTIN_ROOM, EDGE_ROOM, busyRooms, callsOf, crossings, decisionsOf, familyOf, fromBetween, foldRooms, forwardsOf, hasEgress, lastMarks, marksOf, readersOf, roomOfFlying, roomOfPlugin, roomOrder, roomState,
  runViews, waitsOf, wallMarks, working, type Cross, type Mark, type Room, type RoomState, type RunView,
} from "../model";
import { LINGER_MS, READERS_SHOWN, ROOMS_SHOWN, WALL_MARKS } from "../scale";
import { MAP, bytes as formatBytes } from "../words";
import { AGT0, PITCH, ROW0, SW_TOP } from "./geometry";

type RunSlot = { view: RunView; y: number; top: boolean; parentY?: number };
type MoreReaders = { parent: string; n: number; y: number; parentY: number };
type HostBox = { text: string; tag: string; lan: boolean; lit: boolean; bytes: string | null };

export type Row = {
  room: Room; y: number; state: RoomState; held: boolean; busy: boolean; unwitnessed: boolean;
  sentinel: Mark[]; smoke: Cross[]; host: HostBox | null; egress: boolean;
};

type Flight = { trace: string; room: string; rowY: number; callerY: number; colour: number; held: boolean; tool: string | null };
type ModelFlight = { trace: string; callerY: number; colour: number };

export type MapModel = {
  H: number; quiet: boolean; working: number; held: number; asked: number;
  runs: RunSlot[]; readers: MoreReaders[]; moreRuns: { n: number; y: number } | null;
  rows: Row[]; fold: { y: number; rooms: Room[]; open: boolean } | null;
  keys: { lit: boolean; chain: string }; provider: { shown: boolean; lit: boolean; text: string };
  forwards: OverviewSpan[]; flights: Flight[]; modelFlights: ModelFlight[];
  smokeRead: boolean;
};

/** `recorded` is a replayed run: it is never quiet, and its runs stay drawn once they have ended. */
type MapCtx = { read: OverviewLive; spans: readonly OverviewSpan[]; at: number; scrubbed: boolean; colours: ReadonlyMap<string, number>; roomsOpen: boolean; recorded?: boolean };

const last = <T,>(list: readonly T[]): T | undefined => list[list.length - 1];

/** How the room row reads: the host it last reached (from the day's hosts), else the one it declared. */
function hostBox(room: Room, read: OverviewLive, cross: readonly Cross[], lit: boolean, past: boolean): HostBox | null {
  if (!hasEgress(room)) return null;
  const mine = new Set(room.members ? room.members.map((m) => m.key) : [room.key]);
  const reached = last([...cross].sort((a, b) => a.t - b.t).filter((c) => c.allowed));
  const named = past ? undefined : read.hosts.filter((h) => h.via.some((v) => mine.has(v))).sort((a, b) => b.last_ms - a.last_ms)[0]?.host;
  const declared = room.hosts[0] ?? room.lan[0] ?? null;
  const many = room.members ? room.members.filter(hasEgress).length : 0;
  const name = room.members ? MAP.declaredHosts(many) : room.kind === "edge" ? reached?.host ?? named ?? MAP.publicHosts : reached?.host ?? named ?? declared ?? "";
  const more = !room.members && room.kind !== "edge" ? room.hosts.length + room.lan.length - 1 : 0;
  const lan = room.group === "lan";
  const tag = lan ? MAP.lan : room.kind === "edge" ? MAP.webOnly : MAP.public;
  return { text: more > 0 && name === declared ? `${name} +${more}` : name, tag, lan, lit, bytes: reached && reached.host === name ? formatBytes(reached.bytes) : null };
}

export function buildMap(ctx: MapCtx): MapModel {
  const { read, spans, at, scrubbed } = ctx;
  const seen = scrubbed ? spans.filter((s) => s.ts <= at) : spans;
  const views = runViews(read, ctx.colours, at, scrubbed, ctx.recorded ? Infinity : LINGER_MS);
  const asked = scrubbed ? [] : read.needs;
  /* QUIET: nothing is working. A run waiting on the owner is the chip's and its own card's to say, however old; it is no reason to hide the day. A run that ended a moment ago still draws, so it is not quiet yet. */
  const quiet = !ctx.recorded && views.every((v) => v.phase === "waiting");
  /* HELD WITHOUT A CARD: a run parked on the owner that no card names, which no count of cards says. A run held at its plan is left out: the one number counts it as a plan (`HeldPlan`), so it is said once. It is a different thing from the cards, so it is counted apart. */
  const kids = readersOf(read.runs);
  const held = views.filter((v) => v.phase === "waiting" && v.run.waits_on !== "plan" && !read.needs.some((c) => c.trace_id && familyOf(v.run.trace_id, kids).includes(c.trace_id))).length;
  const decisions = decisionsOf(read.decided);

  /* WHAT THE WALLS HOLD. Quiet, the day's newest marks join the hour's and all draw dim: they are the record, not the moment. */
  const day = quiet ? [...read.wall_marks.sentinel].filter((s) => !scrubbed || s.ts <= at) : [];
  const calls = callsOf([...seen, ...day]);
  const marks = marksOf(calls, decisions);
  const crossed = crossings(seen, read.between_calls.filter((c) => !scrubbed || c.opened_ms <= at));
  if (quiet) for (const m of read.wall_marks.smokescreen) if (!scrubbed || m.opened_ms <= at) crossed.push(fromBetween(m));
  const crossDay = [...new Map(crossed.map((c) => [c.key, c])).values()];

  /* WHICH ROOMS ARE ROWS: those a call, a crossing or a card touched, and every one that is up; the rest fold into one line. */
  const flying = scrubbed ? [] : read.flying.filter((f) => f.tool);
  const busy = busyRooms(read, at, scrubbed);
  const used = new Set<string>([...marks.map((m) => m.room), ...crossDay.map((c) => c.room), ...flying.map(roomOfFlying), ...asked.map((c) => roomOfFlying({ plugin: c.plugin ?? null, tool: c.tool ?? null }))]);
  const plugins = read.plugins.map(roomOfPlugin);
  const fixed = [EDGE_ROOM, BUILTIN_ROOM].filter((r) => used.has(r.key));
  const wanted = (r: Room): boolean => used.has(r.key) || ctx.roomsOpen || (!scrubbed && (!!r.plugin?.live || !!r.plugin?.busy));
  const shown = [...plugins.filter(wanted), ...fixed];
  const rest = plugins.filter((r) => !wanted(r));
  const lastUsed = (key: string): number => Math.max(0, ...marks.filter((m) => m.room === key).map((m) => m.t), ...crossDay.filter((c) => c.room === key).map((c) => c.t));
  const askedRooms = new Set(asked.map((c) => roomOfFlying({ plugin: c.plugin ?? null, tool: c.tool ?? null })));
  const { kept, groups } = ctx.roomsOpen ? { kept: [...shown].sort(roomOrder), groups: [] } : foldRooms(shown, (r) => lastUsed(r.key), (r) => busy.has(r.key) || askedRooms.has(r.key), ROOMS_SHOWN);
  const list = [...kept, ...groups];
  const past = scrubbed ? new Set(marks.map((m) => m.room)) : null;
  const rowOf = new Map<string, string>(list.flatMap((r) => (r.members ? r.members.map((m): [string, string] => [m.key, r.key]) : [[r.key, r.key] as [string, string]])));

  const sentinel = wallMarks(marks.map((m) => ({ ...m, room: rowOf.get(m.room) ?? m.room })));
  const byRow = new Map<string, Cross[]>();
  for (const c of crossDay) { const k = rowOf.get(c.room); if (k) byRow.set(k, [...(byRow.get(k) ?? []), c]); }
  const unwitnessed = new Set(read.unwitnessed.map((u) => rowOf.get(u.plugin)).filter((k): k is string => !!k));
  const rows: Row[] = list.map((room, i) => {
    const y = ROW0 + i * PITCH;
    const members = room.members ? room.members.map((m) => m.key) : [room.key];
    const cross = lastMarks(byRow.get(room.key) ?? [], (c) => !c.allowed);
    const isBusy = members.some((k) => busy.has(k));
    const state = roomState(room, busy, read.rooms_read, past);
    const open = cross.some((c) => c.open) && !quiet;
    const held = members.some((k) => askedRooms.has(k));
    return { room, y, state, held, busy: isBusy, unwitnessed: unwitnessed.has(room.key), sentinel: sentinel.get(room.key) ?? [], smoke: cross,
             host: hostBox(room, read, byRow.get(room.key) ?? [], isBusy || open, scrubbed), egress: hasEgress(room) };
  });

  let y = ROW0 + list.length * PITCH;
  const fold = rest.length > 0 || (ctx.roomsOpen && plugins.length > 0) ? { y: y - 8, rooms: rest, open: ctx.roomsOpen } : null;
  if (fold) y += 32;
  const roomsEnd = y;

  /* THE RUNS: each a card, its readers under it (two, then "+n"), as many as the rows are tall. */
  const cap = Math.max(roomsEnd, 470) - 30;
  const runSlots: RunSlot[] = [];
  const readers: MoreReaders[] = [];
  let ay = AGT0;
  let more = 0;
  for (const v of views) {
    const need = 42 + Math.min(v.readers.length, READERS_SHOWN) * 28 + (v.readers.length > READERS_SHOWN ? 26 : 0);
    if (ay + need > cap && runSlots.length) { more += 1; continue; }
    runSlots.push({ view: v, y: ay, top: true });
    const parentY = ay;
    ay += 46;
    for (const k of v.readers.slice(0, READERS_SHOWN)) { runSlots.push({ view: k, y: ay, top: false, parentY }); ay += 28; }
    if (v.readers.length > READERS_SHOWN) { readers.push({ parent: v.run.trace_id, n: v.readers.length - READERS_SHOWN, y: ay, parentY }); ay += 26; }
    ay += 8;
  }
  const moreRuns = more ? { n: more, y: ay } : null;
  if (moreRuns) ay += 30;
  const H = Math.max(roomsEnd + 14, ay + 10, rows.length ? SW_TOP + 150 : SW_TOP + 78);

  const callerY = new Map<string, number>();
  for (const s of runSlots) callerY.set(s.view.run.trace_id, s.top ? s.y + 21 : s.y + 12);
  for (const r of readers) {
    const parent = runSlots.find((s) => s.view.run.trace_id === r.parent);
    for (const k of parent?.view.readers.slice(READERS_SHOWN) ?? []) callerY.set(k.run.trace_id, r.y + 10);
  }
  const rowY = (room: string): number | null => rows.find((r) => r.room.key === rowOf.get(room))?.y ?? null;
  const colourOf = (trace: string): number => [...runSlots.map((s) => s.view), ...runSlots.flatMap((s) => s.view.readers)].find((v) => v.run.trace_id === trace)?.colour ?? 1;

  const flights: Flight[] = [];
  for (const f of flying) {
    const room = roomOfFlying(f), ry = rowY(room), cy = callerY.get(f.trace_id);
    if (ry !== null && cy !== undefined) flights.push({ trace: f.trace_id, room, rowY: ry, callerY: cy, colour: colourOf(f.trace_id), held: false, tool: f.tool });
  }
  for (const c of asked) {
    const room = roomOfFlying({ plugin: c.plugin ?? null, tool: c.tool ?? null }), ry = rowY(room), cy = c.trace_id ? callerY.get(c.trace_id) : undefined;
    if (ry !== null && cy !== undefined && c.trace_id) flights.push({ trace: c.trace_id, room, rowY: ry, callerY: cy, colour: colourOf(c.trace_id), held: true, tool: c.tool ?? null });
  }
  const modelFlying = scrubbed ? [] : read.flying.filter((f) => f.last === "routed" || f.last === "delta");
  const modelFlights: ModelFlight[] = modelFlying.flatMap((f) => (callerY.has(f.trace_id) ? [{ trace: f.trace_id, callerY: callerY.get(f.trace_id)!, colour: colourOf(f.trace_id) }] : []));

  const models = seen.filter((s) => s.kind === "model_call");
  const latest = last(models);
  const provider = read.providers.find((p) => p.slug === latest?.provider);
  const live = modelFlying[0];
  const chain = read.providers.filter((p) => p.in_chain).map((p) => p.name).join(" → ");

  return {
    H, quiet, working: views.filter(working).length, held, asked: waitsOf(read).filter((w) => w.from <= at).length, runs: runSlots, readers, moreRuns, rows, fold, smokeRead: read.egress_read,
    keys: { lit: modelFlights.length > 0, chain }, forwards: forwardsOf(seen).slice(-WALL_MARKS), flights, modelFlights,
    provider: { shown: models.length > 0 || modelFlights.length > 0, lit: modelFlights.length > 0, text: provider ? `${provider.name}${latest?.model ? ` · ${latest.model}` : ""}` : live?.model ?? latest?.model ?? MAP.provider },
  };
}
