/* `/compact`'s rule (the word alone, or the word and the owner's focus) and its reason words — pulled out of `Chat.tsx` into
 * `surfaces/chat/compact.ts` precisely so this is testable without mounting the whole chat
 * surface (`useResource`, `useRevision`, `TurnProvider`, `StreamProvider`, routing) for a
 * three-line classifier. What the classifier decides is exercised end to end in
 * `Chat.tsx`'s `submitOrCompact`/`runCompact`, which either sends the text as chat or POSTs
 * `/sessions/{id}/compact` and never both.
 */
import { describe, expect, it } from "vitest";

import { compactReasonWords, compactRequest } from "../src/surfaces/chat/compact";

describe("compactRequest", () => {
  it("is the empty focus for /compact alone, trimmed", () => {
    expect(compactRequest("/compact")).toEqual({ instructions: "" });
    expect(compactRequest("  /compact  ")).toEqual({ instructions: "" });
    expect(compactRequest("\n/compact\n")).toEqual({ instructions: "" });
  });

  it("is the words after it, as the focus of the summary, for /compact and a space", () => {
    expect(compactRequest("/compact keep the invoice numbers")).toEqual({ instructions: "keep the invoice numbers" });
    expect(compactRequest("  /compact   keep the tax numbers  ")).toEqual({ instructions: "keep the tax numbers" });
    expect(compactRequest("/compact\nkeep\nthis")).toEqual({ instructions: "keep\nthis" });
  });

  it("is null for anything that only starts with the word or has it elsewhere: an ordinary question", () => {
    expect(compactRequest("/compactness")).toBeNull();
    expect(compactRequest("/compact-now")).toBeNull();
    expect(compactRequest("please /compact")).toBeNull();
    expect(compactRequest("")).toBeNull();
    expect(compactRequest("hello")).toBeNull();
  });
});

describe("compactReasonWords", () => {
  it("says each server reason in plain words", () => {
    expect(compactReasonWords("nothing to compact")).toMatch(/still short/);
    expect(compactReasonWords("no summariser")).toMatch(/no local or chat model/);
    expect(compactReasonWords("not-smaller")).toMatch(/did not come out smaller/);
  });

  it("says a chat is too short to compact, with how much a summary would replace", () => {
    const said = compactReasonWords("too short", 1157);
    expect(said).toMatch(/^This chat is too short to compact/);
    expect(said).toContain("about 1,157 tokens");
    expect(said).not.toMatch(/nothing to compact/i);
  });

  it("falls back to a plain sentence for a reason it does not recognise", () => {
    expect(compactReasonWords(undefined)).toMatch(/nothing changed/i);
    expect(compactReasonWords(null)).toMatch(/nothing changed/i);
    expect(compactReasonWords("something-new")).toMatch(/nothing changed/i);
  });
});
