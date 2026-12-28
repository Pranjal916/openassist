/* A tool's recorded output, cut where the platform fenced a stranger's words (`core/config/fence.py`, `wrap`): each fence's inside is outside
 * text, and the words round it are the harness's own to the model (a label line, the data banner, a note on what was kept). The trace shows the
 * inside in a box that says whose words they are, and the harness's words only when the owner asks for them raw: the tags and the banner are
 * the model's instructions, not the owner's reading.
 *
 * THE INSIDE IS ESCAPED ON THE SERVER (`fence.escape`), so no spelling of the tag in it can end a fence early: an opener, and the first closer
 * after it, are the platform's own. A tag the server did not write never parses, and the text is then drawn whole, as the tool's own output. */

const OPENER = String.raw`<plugin-output(?:-[0-9a-f]{16})? plugin="([^"\n]*)" tool="([^"\n]*)" trust="untrusted">\n?`;
const CLOSER = String.raw`\n?</plugin-output(?:-[0-9a-f]{16})?>`;

export type Piece = { outside: false; text: string } | { outside: true; plugin: string; tool: string; text: string };

/** `says` as the harness's words and the outside words they fence, in order; a single harness piece when nothing in it is fenced. */
export function pieces(says: string): Piece[] {
  const opener = new RegExp(OPENER, "g");
  const closer = new RegExp(CLOSER, "g");
  const out: Piece[] = [];
  let at = 0;
  for (let open = opener.exec(says); open; open = opener.exec(says)) {
    closer.lastIndex = opener.lastIndex;
    const close = closer.exec(says);
    if (!close) break;
    const said = says.slice(at, open.index).trim();
    if (said) out.push({ outside: false, text: said });
    out.push({ outside: true, plugin: open[1] ?? "", tool: open[2] ?? "", text: says.slice(opener.lastIndex, close.index) });
    at = closer.lastIndex;
    opener.lastIndex = at;
  }
  const rest = says.slice(at).trim();
  if (rest || !out.length) out.push({ outside: false, text: rest || says });
  return out;
}

/** The first line a one-line row shows of a call's output: the outside words' own when it was fenced, never the harness's label. */
export function firstLine(says: string): string {
  const outside = pieces(says).find((piece) => piece.outside);
  return ((outside ?? { text: says }).text.split("\n").find((line) => line.trim()) ?? "").trim();
}
