/* What the Models page's rows share: the chain's health, the roles `GET /models/roles` sends, a
 * provider's listing and `GET /providers`' rows, and two helpers that read a model's name. Lever shapes stay
 * in Settings' parts. */
import type { WindowFacts } from "../../kernel/lib/words";

export type Member = {
  model: string; available: boolean; answers_now: boolean;
  reason?: string | null; unavailable_until_ms?: number | null; last_ok_ms?: number | null;
  /** Why its last call failed, once its wait is over: it is asked again but is not the one that answers. */
  last_failed?: string | null;
  last_error?: string | null;
  /** How long it usually takes to say its first word, in ms; null when nobody has watched it. */
  typical_ms?: number | null;
  /** The window its turns are held to, who said it, and what is assumed while nobody has; absent for a member on this machine. */
  window?: WindowFacts | null;
};
export type Chain = { chain?: Member[]; answers_now?: string | null; note?: string };

export type Provider = {
  slug: string; name?: string; group: string; base_url?: string | null;
  on_machine?: boolean; needs_key?: boolean; has_key?: boolean;
  endpoint_source?: "approved" | "shipped" | null;
  granted?: { free?: boolean } | null;
  state: "ready" | "needs-key" | "needs-endpoint";
  /** What the provider last said of the key (`model_health`): a call or listing it accepted, or refused. */
  last_auth?: "ok" | "refused" | "unknown";
  /** Set when every try of its own models last failed for the provider's own reason (a 502 on every turn): the key is fine and the provider is not answering. */
  trouble?: { reason: string; said?: string | null } | null;
  /** Hints for a preset's sheet, never an endpoint: the URL to type, and the model to put first in the chain. */
  suggest_base_url?: string | null; suggest_chain_head?: string | null;
  /** The preset this row's endpoint really is (a Custom row on FreeLLMAPI's host and port). */
  known_as?: string | null;
  /** Whether the vault's proxy carries the address the owner saved for it (`hostd/egress.py`); null or absent when none was saved or the vault could not say. */
  proxy_listed?: boolean | null;
};
export type Providers = { providers?: Provider[] };

/** Enrolled: it can answer now, or it holds a key or an approved host the owner gave it. */
export const isHeld = (p: Provider) => p.state === "ready" || Boolean(p.has_key) || p.endpoint_source === "approved";

/** What kind of endpoint it is, from the catalog's own fields. */
export const kindWord = (p: Provider) => (p.on_machine ? "On this machine" : p.group === "custom" ? "OpenAI-compatible" : "API key");

/** One row of `GET /models/roles`. `choices` are the models an enrolled provider lists now; `auto_means` is what the role answers with
 *  while the owner has set nothing ("" when set, or for a role with no `auto`). */
export type Role = {
  role: "chat" | "background" | "reader" | "utility" | "summariser"; key: string; value: unknown; choices: string[];
  auto_means: string; editable: boolean; reason?: string;
};

/** `GET /providers/{slug}/models`: what the endpoint itself says it can run. */
export type Listing = { models?: { id: string; window?: WindowFacts }[] };


/** WHY A LISTING FAILED, IN ONE PLAIN SENTENCE: the server's own sentence where it wrote one, and never a provider's raw body. A listing the endpoint refused
 *  for want of a key ("the provider answered 403: {…none is enrolled…}") says to add the key; any other answer that carries the endpoint's own JSON says only its status. */
export function listingWords(error: string, waiting = false): string {
  /* AN ADDRESS WAITING ON ITS CARD is not a failure: the listing is refused until the owner taps, and the row's card is drawn just under this. */
  if (waiting) return "Waiting for your OK on its address card below. It lists its models once you allow it.";
  if (/has no endpoint/i.test(error)) return "It has no address yet. Press Edit and type its address.";
  if (/none is enrolled|needs a key/i.test(error)) return "It needs an API key before it can list its models. Press Edit and paste the key.";
  /* Only the provider's own answer passed through ("the provider answered 403: <its body>") or a body in braces is reworded; a sentence of ours is kept whole. */
  const answered = /^the provider answered (\d{3})/.exec(error)?.[1];
  if (/[{}]/.test(error) || answered) {
    if (answered === "401" || answered === "403") return `It refused the request (${answered}). Check the key under Edit.`;
    return answered ? `It answered with an error (${answered}) when asked which models it has.` : "It answered with an error when asked which models it has.";
  }
  return error;
}

/** THE VAULT'S PROXY REFUSED THE ENDPOINT (`core/inference/proxy_refusal.sentence`): the host and port it names, or null for any other failure. */
export function proxyRefused(error: string | null | undefined): { host: string; port: number } | null {
  const found = /^The vault's proxy refused \[?([^\]\s]+?)\]?:(\d+):/.exec(error ?? "");
  return found?.[1] && found[2] ? { host: found[1], port: Number(found[2]) } : null;
}

/** A lever's help sentence cut to its first clause, which is all the page says inline: the registry's
 *  sentences are paragraphs, and the full text stays on the line as its title. A stop needs
 *  whitespace after it, so `qwen2.5:14b` is not a clause end. */
export function firstClause(help: string): string {
  return help.split(/[.:;](?:\s|$)/)[0]?.trim() ?? "";
}

export { memberSlug, providerWord, standing, troubleWords, windowWords } from "../../kernel/lib/words";
export type { WindowFacts } from "../../kernel/lib/words";
