/* A question as the owner sent it. A very long one (a pasted log, a whole document) is drawn to its first lines with "Show more", so one message
 * does not become the whole thread: the rest is in the page, folded, and the button shows it all. The words are text, never markup. */
import { useState } from "react";

/** Past this many characters, or this many lines, a question is folded. */
export const ASKED_FOLD_CHARS = 2_000;
export const ASKED_FOLD_LINES = 24;
/** What a folded question shows before "Show more". */
const SHOWN_CHARS = 600;

function folds(text: string): boolean {
  return text.length > ASKED_FOLD_CHARS || text.split("\n").length > ASKED_FOLD_LINES;
}

function head(text: string): string {
  const lines = text.split("\n").slice(0, 8).join("\n");
  return lines.length > SHOWN_CHARS ? lines.slice(0, SHOWN_CHARS) : lines;
}

export function AskedText({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  if (!folds(text)) return <p data-testid="asked" className="whitespace-pre-wrap m-0 [overflow-wrap:anywhere]">{text}</p>;
  return (
    <div>
      <p data-testid="asked" className="whitespace-pre-wrap m-0 [overflow-wrap:anywhere]">{open ? text : `${head(text)}…`}</p>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} data-testid="asked-more"
        className="mt-1 cursor-pointer border-0 bg-transparent p-0 text-meta font-medium text-fg-dim underline underline-offset-2 hover:text-fg max-nav:min-h-11">
        {open ? "Show less" : `Show more (${text.length.toLocaleString()} characters)`}
      </button>
    </div>
  );
}
