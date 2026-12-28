/* Starting a card: `POST /plugins/install` files the plugins' one install card for a source, and nothing is installed by it; the owner takes the card. New space, the
 * first-run steps and Settings › Setup start the cards of a space and of its picks this one way. */
import type { PresetChosen, SpacePreset } from "../../contract/wire";
import { api } from "./api";
import { errorText } from "../ui/feedback";
import type { Checked } from "../../surfaces/plugins/types";

const CHECKED = "checked:";

/** A pick the page can start: a `checked:` source the checked list holds and the owner has not installed. */
export const startable = (source: string, list: Checked[]): boolean => {
  const entry = source.startsWith(CHECKED) ? list.find((e) => e.name === source.slice(CHECKED.length)) : undefined;
  return entry !== undefined && !entry.installed;
};

/** Start the card of a source; the install job (its page is `/plugins/install/<job>`). */
export const startSource = (source: string): Promise<{ job: string }> => api<{ job: string }>("/plugins/install", { method: "POST", body: { source } });

/** What starting a preset did: the plugins whose card waits (by name), the spaces whose card waits (by title), and what did not start, each with why. */
export type Started = { started: string[]; spaces: string[]; failed: { title: string; why: string }[] };

/** Choose a preset (`POST /spaces/presets/{id}`: remembered, and each space not held is asked for) and start the card of each of those spaces and of each plugin in `picks`.
 *  One that does not start is named in `failed` and does not stop the others. When the preset itself could not be chosen and `picksFollowIt` is set (they are the
 *  preset's own suggestions, not the owner's ticks), no plugin card is started either. */
export async function startPreset(preset: Pick<SpacePreset, "id" | "name">, picks: string[], list: Pick<Checked, "name" | "title">[], picksFollowIt = false): Promise<Started> {
  const out: Started = { started: [], spaces: [], failed: [] };
  try {
    const chosen = await api<PresetChosen>(`/spaces/presets/${encodeURIComponent(preset.id)}`, { method: "POST" });
    for (const space of chosen.spaces) {
      try { await startSource(space.source); out.spaces.push(space.title); }
      catch (e) { out.failed.push({ title: space.title, why: errorText(e) }); }
    }
  } catch (e) {
    out.failed.push({ title: preset.name, why: errorText(e) });
    if (picksFollowIt) return out;
  }
  return startPicks(picks, list, out);
}

/** Start the card of each plugin in `picks` (names on the checked list), added to `out`. */
export async function startPicks(picks: string[], list: Pick<Checked, "name" | "title">[], out: Started = { started: [], spaces: [], failed: [] }): Promise<Started> {
  for (const name of picks) {
    try { await startSource(`${CHECKED}${name}`); out.started.push(name); }
    catch (e) { out.failed.push({ title: list.find((c) => c.name === name)?.title ?? name, why: errorText(e) }); }
  }
  return out;
}
