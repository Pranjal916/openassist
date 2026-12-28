/* What the model menu offers, from the two reads the product already has: `GET /models` (every model an enrolled provider lists, each with where it runs and what the chain remembers
 * of it) and `GET /models/chain` (the owner's order, and which member would answer now). The menu is ONE component for the composer, Today's box, a task, Settings and the reviewer
 * (`ui/ModelMenu.tsx`), so what it groups and says lives here, once.
 *
 * Three groups, as the prototype draws them: Local (answers on this machine), Free cloud (a free pool, FreeLLMAPI) and Your endpoints (everything else the owner connected). A model
 * that cannot be used (no key, switched off, answers 404) is left out entirely and one that is only cooling is shown with when it is back (`lib/usable`: the endpoint's own word hides,
 * never widens). Invariant 6: the user picks the model and nothing picks silently; Auto is the owner's own chain in the owner's order. */
import { api } from "./api";
import { useRevision } from "./stream";
import { useResource, type Resource } from "./useResource";
import { memberSlug } from "./words";
import { clock } from "../ui/clock";
import { unusableWhy } from "./usable";

/** What the chain remembers of one model: a chain member's own row, or the same fields on a picker row (`GET /models`' `health`). */
export type Health = {
  available: boolean; reason?: string | null; unavailable_until_ms?: number | null; answers_now?: boolean;
  /** Why its last call failed, once its wait is over: it is asked again, and it is not the one that answers. */
  last_failed?: string | null;
};

/** `GET /models/chain`: the members in order, each with its health. */
export type ChainMember = {
  model: string; available: boolean; answers_now: boolean;
  reason?: string | null; unavailable_until_ms?: number | null; last_failed?: string | null;
  /** When it last answered a call: null for a member that never has, which only the gate has admitted so far. */
  last_ok_ms?: number | null;
  /** The model's own name without its provider (`core/inference/chain.py`), as the pickers print it. */
  label?: string;
};
/** `answers_now_label` and `first_label` are the names of the model that would answer and of the first choice; `note` says in a sentence why they differ. */
/** `asked_first` is the member a turn asks first (`core/inference/chain.asked_first`): what the door checks an image against under Auto. */
export type ChainHealth = { chain?: ChainMember[]; answers_now?: string | null; asked_first?: string | null; answers_now_label?: string | null; first_label?: string | null;
  note?: string };

/** One row of `GET /models`. A pick is a row of `kind: "provider"`, named `<provider>/<model>`: the server gives every other row (Auto, Raw) a provider word too ("the chat chain"), so
 *  `provider` alone does not say whose it is. `local` is whether it runs on this machine. `typical_ms` is how long its answers usually take, once the server measures it. */
export type Listed = {
  id: string; kind?: string; provider?: string; label?: string; tags?: string[]; available?: boolean; local?: boolean;
  /** Why the endpoint says it cannot serve this model now (its own word: no key, switched off). */
  unavailable_why?: string | null;
  /** What the chain remembers of it, when it has been asked (`health` on `GET /models`). */
  health?: Health & { last_ok_ms: number | null };
  typical_ms?: number | null;
  /** Whether it takes an image in a chat (`config/providers.json` `images`). */
  images?: boolean;
};

/** The picker's Auto option: the chain on the Models page, in order. */
export const AUTO_MODEL = "openassist-auto";

/** A reason that is the model not answering at all, with the wire's status: `dead (404)`, `failing (503)`. */
const NO_ANSWER = /^(?:dead|failing) \((\d{3})\)$/;

/** One model's health, as the chain reports it. A model that did not answer says so with the status and no clock (it is not waiting for a time); one that is busy says when it is back. */
export function healthWords(member: Health): string {
  if (member.available) {
    /* ASKED FIRST AGAIN, AND NOT ANSWERING: its last call failed. "Answers now" over a model that returns a 502 each turn is the picker saying the opposite of what happens. */
    if (member.last_failed) {
      const code = NO_ANSWER.exec(member.last_failed)?.[1];
      return code ? `did not answer last time · ${code}` : `did not answer last time: ${member.last_failed}`;
    }
    return member.answers_now ? "answers now" : "available";
  }
  const didNot = NO_ANSWER.exec(member.reason || "");
  if (didNot) return `did not answer · ${didNot[1]}`;
  const until = member.unavailable_until_ms ? ` until ${clock(member.unavailable_until_ms)}` : "";
  return `${member.reason || "unavailable"}${until}`;
}

/** The conversation's model, read from one place: the pick when it names a model, else the chain member Auto asks first. The header, the picker's Auto label and the badge all name
 *  this, so the three can never disagree.
 *
 *  AUTO NAMES THE MEMBER A TURN ASKS FIRST: the first one the gate admits and that is not cooling (`available`), which is where the chat chain sends the next message. A
 *  member whose last try failed is asked again once its wait is over, so it is still the one named; the chain's note says who answers if it fails again. The pill had named the
 *  member the server reads as `answers_now`, which passes over one that failed last time, and read "Auto · qwen" while every Auto turn ran on claude/haiku.
 *
 *  AUTO NAMES A MODEL ONLY ONCE IT HAS ANSWERED A CALL. A member nobody has heard from (a key that is refused when a call is made, a cloud member on a turn that stays on this
 *  machine) may be skipped, and the pill had named it, "claude/haiku", over an instance that answers with a local model. Until it has answered, Auto is just Auto. */
export function answeredBy(pick: string, chain?: ChainHealth | null): string | null {
  if (pick !== AUTO_MODEL) return pick;
  const first = chain?.chain?.find((member) => member.available);
  return first?.last_ok_ms ? first.model : null;
}

export type GroupName = "Local" | "Free cloud" | "Your endpoints";
export type Group = { name: GroupName; rows: Listed[] };

const isFree = (row: Listed): boolean => /free/i.test(row.provider ?? memberSlug(row.id)[0]);

/** Where a model lives, for the menu's headings. */
export function groupOf(row: Listed): GroupName {
  return row.local === true || row.tags?.includes("local") ? "Local" : isFree(row) ? "Free cloud" : "Your endpoints";
}

/** The models an owner can pick, grouped Local, Free cloud, Your endpoints (a group with none is not drawn). Inside a group, the ones that answered most recently come first, then
 *  the server's order. A model that cannot be used is left out, except the one the conversation is on (`keep`), so a current pick never vanishes from its own menu. */
export function groupModels(models: readonly Listed[], chain?: ChainHealth | null, keep?: string): Group[] {
  const members = new Map((chain?.chain ?? []).map((m) => [m.model, m]));
  const usable = models.filter((row) => row.kind === "provider" && row.provider
    && (row.id === keep || unusableWhy({ ...row, health: members.get(row.id) ?? row.health }) === null));
  const out: Group[] = (["Local", "Free cloud", "Your endpoints"] as const).map((name) => ({
    name,
    rows: usable.filter((row) => groupOf(row) === name).map((row, at) => ({ row, at }))
      .sort((a, b) => (b.row.health?.last_ok_ms ?? 0) - (a.row.health?.last_ok_ms ?? 0) || a.at - b.at).map(({ row }) => row),
  }));
  return out.filter((group) => group.rows.length > 0);
}

/** How long a model usually takes to say its first word, in the owner's words, once the server has watched it (`typical_ms`); nothing before. It is the measurement and never a word the
 *  catalog gave: a model is not "Fast" because of its size or its name, and the label says what was measured, so a slow answer is not hidden behind a quick first word. */
export function speedWords(row: Listed): string | null {
  const ms = row.typical_ms;
  return typeof ms === "number" && ms > 0 ? (ms < 950 ? "First word in under 1 s" : `First word in about ${Math.round(ms / 1000)} s`) : null;
}

/** The line under a model in the menu: its speed when known, then where it runs. Local stays on this machine; cloud names who it is sent to. */
export function hintWords(row: Listed): string {
  const where = groupOf(row) === "Local" ? "private, stays on your network" : `cloud · sent to ${memberSlug(row.id)[0] || row.provider || "its provider"}`;
  return [speedWords(row), where].filter(Boolean).join(" · ");
}

/** One-line reason under Auto: what Auto is, in the name Settings and Models give the setting it follows ("Main model"), and which member answers now. */
export function autoWords(chain?: ChainHealth | null): string {
  const heard = answeredBy(AUTO_MODEL, chain);
  const now = heard ? memberSlug(heard)[1] : null;
  /* A first choice that failed its last try is said in the server's own sentence ("X is asked first; its last try failed (502), so Y answers if it fails again."), which names who answers too. */
  const said = heard && chain?.note ? ` ${chain.note}` : now ? ` Answering now: ${now}.` : chain && !chain.answers_now ? " None answers right now." : "";
  return `Your main model, then your fallbacks in order; the first that answers takes the message.${said}`;
}

/** The two reads the menu draws from, asked again when a run lands (a run is what moves a model's health). */
export function useModelChoices(): { models: Resource<{ data?: Listed[] }>; chain: Resource<ChainHealth> } {
  const runs = useRevision("runs");
  return {
    models: useResource<{ data?: Listed[] }>(() => api<{ data?: Listed[] }>("/models"), [runs]),
    chain: useResource<ChainHealth>(() => api<ChainHealth>("/models/chain"), [runs]),
  };
}
