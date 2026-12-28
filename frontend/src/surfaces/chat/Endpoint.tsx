/* WHICH ENDPOINT ANSWERED, in the words a person tells two of them apart by: the slug, and
 * the port (or host:port) its base URL points at; `EndpointHost` is the same endpoint as the host
 * the receipt names when a model call left (its base URL's hostname) or the slug when it stayed.
 */
import { useEffect, useState } from "react";

import { api } from "../../kernel/lib/api";

type ProviderRow = { slug: string; name?: string; base_url?: string | null; on_machine?: boolean };

/* ONE read of the endpoint list per page load, shared by every turn on screen — the same
   cache `Steps.tsx` kept, moved here with the collapsed line it fed. A failure clears it so
   the next mount asks again. */
let endpoints: Promise<Map<string, ProviderRow>> | null = null;
function endpointMap(): Promise<Map<string, ProviderRow>> {
  endpoints ??= api<{ providers?: ProviderRow[] }>("/providers")
    .then((got) => new Map((got.providers || []).map((row) => [row.slug, row])))
    .catch(() => { endpoints = null; return new Map<string, ProviderRow>(); });
  return endpoints;
}

export function useEndpoint(slug: string | null | undefined): ProviderRow | undefined {
  const [row, setRow] = useState<ProviderRow | undefined>(undefined);
  useEffect(() => {
    if (!slug) return undefined;
    let live = true;
    void endpointMap().then((map) => { if (live) setRow(map.get(slug)); })
      .catch(() => { if (live) setRow(undefined); });
    return () => { live = false; };
  }, [slug]);
  return row;
}

/** `host:port` for a base URL, or the port alone when the host is the container's own
 *  alias for the machine it runs on — the part a person tells two endpoints apart by. */
export function endpointWords(slug: string | undefined, row?: ProviderRow): string {
  if (!slug) return "";
  if (!row?.base_url) return slug;
  try {
    const url = new URL(row.base_url);
    const local = /^(localhost|127\.|host\.docker\.internal|::1)/.test(url.hostname);
    return `${slug} ${local && url.port ? `:${url.port}` : url.host}`;
  } catch {
    return slug;
  }
}

/** A host that is this machine under another name: a container's own alias for the machine it runs on, or loopback. A router the owner runs there answers on it. */
const THIS_MACHINE = /^(localhost|127\.|host\.docker\.internal|\[?::1\]?$)/;

/** The provider as its own name says it, without the bracket that describes it ("FreeLLMAPI (free models, one endpoint)" is FreeLLMAPI). The row for an address the owner typed is the catalog's
 *  "Custom OpenAI-compatible endpoint", which reads as the owner's own. */
const shortName = (row: ProviderRow | undefined, slug: string): string => (slug === "custom" ? "your own endpoint" : (row?.name ?? "").replace(/\s*\(.*$/, "").trim() || slug);

/** The vendor a router's model id names ("poolside/laguna-xs-2.1" is poolside), or null when the id names none or only the router itself. */
export function vendorOf(model: string | null | undefined, slug: string): string | null {
  const head = (model ?? "").includes("/") ? (model ?? "").split("/", 1)[0]!.trim() : "";
  return head && head.toLowerCase() !== slug.toLowerCase() && head.toLowerCase() !== "auto" ? head : null;
}

/** Where a model call that left this machine went, in words an owner can use. A call to a cloud provider names its host ("api.anthropic.com"). A call to a router the
 *  owner runs on this machine (its address is the machine's own alias, which says "here" and not where the words went) names who answered behind it, "poolside, via
 *  FreeLLMAPI", or "a cloud model, via FreeLLMAPI" when the model id names no vendor. The slug alone while the provider list loads or when it fails. */
export function leftWords(slug: string, row: ProviderRow | undefined, model?: string | null): string {
  if (!row?.base_url) return slug;
  let host = "";
  try { host = new URL(row.base_url).hostname; } catch { return slug; }
  if (!host) return slug;
  if (!THIS_MACHINE.test(host)) return host;
  return `${vendorOf(model, slug) ?? "a cloud model"}, via ${shortName(row, slug)}`;
}

/** The endpoint a model call went to, for the receipt: where it went when the call left this machine (`leftWords`), else the provider's own name ("Ollama on this machine"),
 *  or the slug while the provider list loads. */
export function EndpointHost({ slug, left, model }: { slug: string; left: boolean; model?: string | null }) {
  const row = useEndpoint(slug);
  return <span title={row?.base_url || undefined}>{left ? leftWords(slug, row, model) : shortName(row, slug)}</span>;
}

export default function Endpoint({ slug }: { slug: string }) {
  const row = useEndpoint(slug);
  return <span title={row?.base_url || undefined}>{endpointWords(slug, row)}</span>;
}
