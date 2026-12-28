/* Did a call's host stay on this machine's network? An ALLOWLIST, so the claim "stayed" always has a reason and anything this does not
 * name is read as having left: loopback (`localhost`, 127/8, ::1), the RFC 1918 ranges (10/8, 172.16/12, 192.168/16), a name under
 * `.local` or `.home.arpa`, and `host.docker.internal`. Nothing else is green, and these are not: a bare name (`nas`), a name that is only
 * digits (`134744072`) or hex (`0x08080808`), which a URL parser reads as a public address, a dotted quad with a leading zero (`010.0.0.1`,
 * octal to a parser), the shared 100.64/10 range a tailnet node can sit in across the internet, link-local, `.internal`, `.lan`, IPv6
 * ULA. The egress check (`core/rooms/domain/egress.py`) fails towards refusing a private name; this fails towards not reassuring. */

/** The four numbers of a dotted decimal quad with no leading zeros, or null for any other spelling. */
function v4(host: string): [number, number, number, number] | null {
  const m = /^(0|[1-9]\d{0,2})\.(0|[1-9]\d{0,2})\.(0|[1-9]\d{0,2})\.(0|[1-9]\d{0,2})$/.exec(host);
  const parts = m?.slice(1).map(Number);
  return parts && parts.every((n) => n <= 255) ? (parts as [number, number, number, number]) : null;
}

/** A host as a name: lower case, without a port or the brackets of an IPv6 literal or a trailing dot. */
function bare(host: string): string {
  let name = host.trim().toLowerCase();
  const bracketed = /^\[([^\]]+)\](?::\d+)?$/.exec(name);
  if (bracketed) return bracketed[1]!;
  if (name.split(":").length === 2) name = name.split(":")[0]!;
  return name.endsWith(".") ? name.slice(0, -1) : name;
}

export function staysHere(host: string): boolean {
  const name = bare(host);
  if (name === "localhost" || name === "::1" || name === "host.docker.internal") return true;
  const ip = v4(name);
  if (ip) {
    const [a, b] = ip;
    return a === 127 || a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168);
  }
  return /^[a-z0-9-]+(\.[a-z0-9-]+)*\.(local|home\.arpa)$/.test(name);
}
