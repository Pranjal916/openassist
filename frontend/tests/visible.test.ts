/* A card's values are untrusted text: whatever the agent's container wrote into an approval row reaches the screen, and a character that
 * acts instead of printing (a terminal escape, a bidirectional override, a line break where a single line is expected) is written out
 * as what it is. The rule is the console's own (`core/cli/plugins.py`: `str.isprintable`) and the gateway's (`digest.leadValue`). */
import { describe, expect, it } from "vitest";

import { pieces, visible } from "../src/kernel/lib/visible";

describe("what is printed is printed", () => {
  it("leaves text of every script, an emoji and a space alone", () => {
    for (const text of ["read_file", "Zoë wrote: ünïcödé", "日本語のファイル", "نص عربي", "ok 👍🏽", "a  b", ""]) {
      expect(visible(text)).toBe(text);
      expect(pieces(text).every((p) => !p.escaped)).toBe(true);
    }
  });
});

describe("what acts is written out", () => {
  it("shows an OSC and a CSI sequence, and the C1 introducer, as characters", () => {
    expect(visible("\x1b]0;you are owned\x07")).toBe("\\x1b]0;you are owned\\x07");
    expect(visible("\x1b[2J\x1b[31mred")).toBe("\\x1b[2J\\x1b[31mred");
    expect(visible("\u009b2J")).toBe("\\x9b2J");
  });

  it("shows a bidirectional override, embedding, isolate and mark", () => {
    expect(visible("evil\u202egpj.exe")).toBe("evil\\u202egpj.exe");
    for (const mark of ["\u202a", "\u202b", "\u202c", "\u202d", "\u2066", "\u2067", "\u2068", "\u2069", "\u200e", "\u200f", "\u061c"]) {
      expect(visible(`a${mark}b`)).toBe(`a\\u${mark.codePointAt(0)!.toString(16).padStart(4, "0")}b`);
    }
  });

  it("shows a zero-width character, a line separator, a no-break space and a tag character", () => {
    expect(visible("a\u200bb")).toBe("a\\u200bb");
    expect(visible("a\u2028b\u2029c")).toBe("a\\u2028b\\u2029c");
    expect(visible("a\u00a0b")).toBe("a\\xa0b");
    expect(visible("a\u{e0041}b")).toBe("a\\U000e0041b");
  });

  it("shows every character that draws nothing and is no control: the fillers, the grapheme joiner and the variation selectors", () => {
    const hidden = [0x034f, 0x115f, 0x1160, 0x17b4, 0x17b5, 0x180b, 0x180c, 0x180d, 0x180f, 0x3164, 0xfe00, 0xfe0f, 0xffa0, 0xe0100, 0xe01ef];
    for (const code of hidden) {
      const ch = String.fromCodePoint(code);
      const name = code < 0x10000 ? `\\u${code.toString(16).padStart(4, "0")}` : `\\U${code.toString(16).padStart(8, "0")}`;
      expect(visible(`a${ch}b`)).toBe(`a${name}b`);
      expect(pieces(`a${ch}b`).map((p) => p.escaped)).toEqual([false, true, false]);
    }
    expect(visible(`Mail tools${Array.from({ length: 18 }, (_, n) => String.fromCodePoint(0xe0100 + n)).join("")}`)).toBe(`Mail tools${Array.from({ length: 18 }, (_, n) => `\\U${(0xe0100 + n).toString(16).padStart(8, "0")}`).join("")}`);
  });

  it("shows a line break, a carriage return and a tab as themselves, and keeps the line break only where a card has lines", () => {
    expect(visible("one\ntwo")).toBe("one\\ntwo");
    expect(visible("one\r\ntwo\tthree")).toBe("one\\r\\ntwo\\tthree");
    expect(visible("one\ntwo", true)).toBe("one\ntwo");
    expect(visible("one\r\ntwo\ttab", true)).toBe("one\\r\ntwo\\ttab");
  });

  it("marks exactly the characters it wrote out, so a screen can draw them apart from the text around them", () => {
    expect(pieces("ab\u202ecd")).toEqual([
      { text: "ab", escaped: false }, { text: "\\u202e", escaped: true }, { text: "cd", escaped: false }]);
    expect(pieces("\x1b[0m").map((p) => p.escaped)).toEqual([true, false]);
  });

  it("writes out a lone surrogate, which no text holds", () => {
    expect(visible("a\ud800b")).toBe("a\\ud800b");
  });
});
