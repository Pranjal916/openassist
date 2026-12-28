/* A card's value as text a reader can trust to be what it says: React draws it as a text node (never markup), and each character that
 * acts is written out and set apart on a plate of its own (`kernel/lib/visible.ts`), so what was hidden in the value is the part that
 * stands out. */
import { pieces } from "../lib/visible";

export function Shown({ text, lines }: { text: string; lines?: boolean }) {
  return (
    <>
      {pieces(text, lines).map((piece, i) => piece.escaped ? (
        <span key={i} title="a character that acts, written out as what it is"
          className="rounded-sm bg-surface-3 px-0.5 font-mono normal-case text-fg-dim">{piece.text}</span>
      ) : piece.text)}
    </>
  );
}
