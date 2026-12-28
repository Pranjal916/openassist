/** Shared feedback atoms: the status line every surface reports through, and the one-line
 * error renderer. A shared component belongs in `kernel/ui/`, not imported across surfaces
 * (the three-rings rule). */

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** The owner cancelled the password sheet this failure asked through (`api()`): its message is the act the sheet named. */
export const declined = (error: unknown): boolean => error instanceof Error && Boolean((error as { declined?: boolean }).declined);

/** What a cancelled sheet leaves: the act it named, quoted as the thing cancelled. Bare after "Not saved: ", the act's own words ("Let Filesystem
 *  change files in <folder>") read as an instruction to do it. */
export const cancelledAct = (error: unknown): string => `you cancelled “${errorText(error)}”.`;

/** "Not saved: <why>", for a failure or its sentence: the ONE place the lead is written. A sentence that already says it is not said twice. A
 *  cancelled sheet's why is `cancelledAct`. */
export function notSaved(why: unknown): string {
  const text = typeof why === "string" ? why : declined(why) ? cancelledAct(why) : errorText(why);
  return text.startsWith("Not saved: ") ? text : `Not saved: ${text}`;
}

/** A failed save a page says bare: a cancelled sheet says "Not saved: you cancelled “<the act>”." (`notSaved`), anything else the error's own sentence. */
export function saidOf(error: unknown): string {
  return declined(error) ? notSaved(error) : errorText(error);
}

/** A page's own sentence for a failed change ("<task> was not switched on — <why>"), except a cancelled sheet, which says what `notSaved` says. */
export function failedAs(lead: string, error: unknown): string {
  return declined(error) ? notSaved(error) : `${lead} — ${errorText(error)}`;
}

/** `plain`: a sentence in words, in the sans; the default is the mono a raw status line is read in (a path, an id, a command's own output). */
export function Said({ text, bad, plain }: { text: string | null; bad?: boolean; plain?: boolean }) {
  if (!text) return null;
  return (
    <p role={bad ? "alert" : "status"}
      className={`m-0 mt-1.5 ${plain ? "" : "font-mono "}text-meta ${bad ? "text-stop" : "text-fg-dim"}`}>
      {text}
    </p>
  );
}
