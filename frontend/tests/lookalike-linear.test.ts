/* The lookalike passes over untrusted text are linear (`src/kernel/lib/lookalike.ts`): `urls` and `addresses` find what the two regular
 * expressions they replace found, on every string a seeded random walk makes, and a megabyte with one non-ASCII character and no space, or a long
 * run of combining marks or of one lookalike, is written out in well under the bound a quadratic pass blew through. */
import { describe, expect, it } from "vitest";

import { addresses, urls, visibleText } from "../src/kernel/lib/lookalike";

const URL_HOST = /([a-z][a-z0-9+.-]*:\/\/)([^ \t\n\f\r/?#]+)/giu;
const ADDRESS = /([^ \t\n\f\r@<>()[\]",;:]+)@([^ \t\n\f\r@<>()[\]",;:]+)/gu;
const ALPHABET = Array.from("ab:/@.-+ 9Zé#?<>KKſа\n,");

function random(seed: number): () => number {
  let x = seed;
  return () => { x = (x * 1103515245 + 12345) % 2147483648; return x / 2147483648; };
}

describe("the passes find what the regular expressions found", () => {
  it("on 50,000 random strings", () => {
    const next = random(7);
    const spell = (a: string, b: string) => `[${a}|${b}]`;
    for (let n = 0; n < 50_000; n++) {
      const text = Array.from({ length: Math.floor(next() * 15) }, () => ALPHABET[Math.floor(next() * ALPHABET.length)]).join("");
      expect(urls(text, spell)).toBe(text.replace(URL_HOST, (_m, a: string, b: string) => spell(a, b)));
      expect(addresses(text, spell)).toBe(text.replace(ADDRESS, (_m, a: string, b: string) => spell(a, b)));
    }
  });
});

describe("a megabyte is written out in bounded time", () => {
  const MB = 1 << 20;
  it.each([
    ["one accented letter and a megabyte of letters", "é" + "a".repeat(MB)],
    ["a run of letters before a scheme", "a".repeat(MB) + "é://x"],
    ["a run of letters before an @", "é" + "a".repeat(MB) + "@"],
    ["many combining marks", "a" + "́".repeat(MB)],
    ["a run of one lookalike", "а".repeat(MB)],
    ["a run of dots in a token", "é" + ".".repeat(MB) + "a"],
  ])("%s", (_name, text) => {
    const began = performance.now();
    visibleText(text);
    expect(performance.now() - began).toBeLessThan(15_000);
  });
});
