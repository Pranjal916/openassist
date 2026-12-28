/* COPY AN ANSWER'S TEXT, and say in words what happened. The words are the toast's: the clipboard is refused where a page is not
 * a secure context or has not been given it, and a press that did nothing must not read as one that worked. */
export async function copyAnswer(text: string): Promise<string> {
  try {
    await navigator.clipboard.writeText(text);
    return "Copied.";
  } catch {
    return "Could not copy. Select the text and copy it.";
  }
}
