/* Untrusted text, drawn so that nothing in it acts.
 *
 * The values of an approval card are the agent container's to rewrite, and a character that acts instead of printing does its work on a
 * reader: an escape sequence a terminal obeys when the text is copied into one, a bidirectional override that reverses what the eye reads
 * as the end of a name, a zero-width character that hides a difference, a line break where one line was promised. Each is written out as
 * what it is (`\x1b`, `\u202e`, `\n`), the way the console's CLI (`core/cli/plugins.py`: `str.isprintable`) and the gateway's card
 * lead (`digest.leadValue`) write them. A character is left alone when it prints: a letter, mark, number, punctuation or symbol of any
 * script, and the ordinary space. `lines` keeps the line break and no other, for the one box that holds a call's own lines. */
export type Piece = { text: string; escaped: boolean };

/** Controls, format characters, surrogates, private use, the unassigned, the line and paragraph separators, every space but " ", and every character the standard says to ignore
 *  by default, which draws nothing whatever its category: the grapheme joiner, the Hangul and Khmer fillers, the Mongolian and the ordinary variation selectors. A run of
 *  those is text a reader cannot see and a model can read (`core/plugins/domain/describe.py` drops the same set from what it seals). */
const ACTS = /[\p{C}\p{Zl}\p{Zp}\p{Zs}\p{Default_Ignorable_Code_Point}]/u;
const NAMED: Record<string, string> = { "\n": "\\n", "\r": "\\r", "\t": "\\t" };

function written(ch: string): string {
  const named = NAMED[ch];
  if (named) return named;
  const code = ch.codePointAt(0)!;
  const hex = (digits: number) => code.toString(16).padStart(digits, "0");
  return code < 0x100 ? `\\x${hex(2)}` : code < 0x10000 ? `\\u${hex(4)}` : `\\U${hex(8)}`;
}

export function pieces(text: string, lines = false): Piece[] {
  const out: Piece[] = [];
  let plain = "";
  for (const ch of text) {
    if (ch === " " || (lines && ch === "\n") || !ACTS.test(ch)) {
      plain += ch;
      continue;
    }
    if (plain) out.push({ text: plain, escaped: false });
    plain = "";
    out.push({ text: written(ch), escaped: true });
  }
  if (plain) out.push({ text: plain, escaped: false });
  return out;
}

export const visible = (text: string, lines = false): string => pieces(text, lines).map((p) => p.text).join("");
