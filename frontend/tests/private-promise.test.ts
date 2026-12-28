/* THE PROMISE, AND NO WORD THAT CLAIMS MORE (docs/specs/read-leak.md, the promise at the top). The check on what a chat read catches a model pasting what it read; it does not stop a
 * model or an agent that means to leak. So every card, title and setting that speaks of it says: a card means the model pasted your words, and the check sees only pasted words,
 * so something can leave without a card. This holds the words that say it, in the screen's code, against a word that says more. The console's twins are `tests/security/test_private_promise.py`. */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import ts from "typescript";
import { describe, expect, it } from "vitest";

import { GAP_TITLE, GAP_WORDS, NEVER_ALWAYS, PRIVATE_TITLE, PROMISE, READ_PROMISE, readReach } from "../src/kernel/shell/words";

/** Words that claim nothing left, nothing can leave, or that the check makes anything safe. The promise itself says "something can leave without a card" and is cut out first. */
const OVERCLAIM = /\b(nothing (has |ever )?(left|leaked|leaves|leaks)|never leaves|cannot leave|can(?:no|')t leave|won'?t leave|will not leave|stays? (on|in) (this|your) (machine|box|computer)|is safe|are safe|stays safe|protected|protects|guarantee[sd]?|secure[sd]?|no (private )?data (left|leaves|leaked))\b/i;
const PROMISES = [PROMISE, READ_PROMISE];
const without = (text: string) => PROMISES.reduce((t, p) => t.split(p).join(""), text);

const SHIPPED = {
  PROMISE, READ_PROMISE, GAP_TITLE, GAP_WORDS, PRIVATE_TITLE, NEVER_ALWAYS, reach: readReach("html.duckduckgo.com"),
  settingsRow: readFileSync("src/surfaces/settings/Safety.tsx", "utf8").split("\n").find((l) => l.includes('name: "Private data leaving"')) ?? "",
  blocks: readFileSync("src/kernel/shell/PrivateBlocks.tsx", "utf8"),
  words: readFileSync("src/kernel/shell/words.ts", "utf8"),
};

describe("the promise", () => {
  it("is the design's sentence, and the card's own sentence says it too", () => {
    expect(PROMISE).toBe("A card means the model pasted your words. The check sees only pasted words, so something can leave without a card.");
    expect(READ_PROMISE).toBe("The agent pasted your words. The check sees only pasted words, so something can leave without a card.");
    /* SAID WITHOUT A DOUBLE NEGATIVE. */
    for (const said of PROMISES) expect(said).not.toMatch(/\bno card never\b|never means nothing/);
  });

  it("is on Settings' Private data leaving row, which carries the same promise as the card", () => {
    expect(SHIPPED.settingsRow).toContain(PROMISE);
    expect(SHIPPED.settingsRow).toContain("When your private words (an ID number, a line from your notes, text this chat read) would be sent in a search or a web address.");
  });

  it("is said by the setting's description on the console, word for word", () => {
    const store = readFileSync("../core/settings/store.py", "utf8").replace(/"\s*\n\s*"/g, "");
    const rules = readFileSync("../core/security/rulewords.py", "utf8").replace(/"\s*\n\s*"/g, "");
    expect(store).toContain(PROMISE);
    expect(rules).toContain(PROMISE);
  });
});

describe("no word of it claims more", () => {
  it.each(Object.entries(SHIPPED).filter(([name]) => name !== "blocks" && name !== "words"))("%s says nothing that claims nothing left", (_name, text) => {
    expect(without(text)).not.toMatch(OVERCLAIM);
  });

  it("holds for the strings a card draws, found in the code that draws them", () => {
    const quoted = [...(SHIPPED.blocks + SHIPPED.words).matchAll(/(?:"([^"\n]{12,})"|`([^`\n]{12,})`)/g)].map((m) => m[1] ?? m[2] ?? "");
    for (const text of quoted) expect(without(text), text).not.toMatch(OVERCLAIM);
  });

  it("catches what it is meant to: the check is sound against a sentence that overclaims", () => {
    for (const bad of ["Nothing left your machine.", "Private data never leaves.", "Your data is safe.", "No data left.", "This is protected", "We guarantee it"]) {
      expect(bad).toMatch(OVERCLAIM);
    }
    expect(without(`Words. ${PROMISE}`)).not.toMatch(OVERCLAIM);
  });
});

/* THE WALL REACHES EVERY WORD THE SCREEN SAYS. The cards, Settings and the rule's words were held first; three other screens still said more than the promise (a Memory
 * panel that "stays on this machine", Start clean's "still ask before they leave", a trace that said "Nothing left this machine." beside a connector call). So this reads
 * every string, template and piece of JSX text in `src`, comments excluded, for a claim that nothing leaves or that something is safe. A phrase that is true of something
 * else is allowed by name, with its reason, and an allowance that no longer matches anything fails: the list cannot go stale. */
const CLAIM = new RegExp([
  String.raw`\bnothing (has |ever |was |is )?(left|leaked|leaves|leaks)\b`,
  String.raw`\bnever (leaves?|leaked|leaks?)\b`,
  String.raw`\b(cannot|can't|won't|will not|does not|doesn't) leave\b`,
  String.raw`\bstays? on this (machine|mac|box|computer)\b`,
  String.raw`\bstill ask before\b`,
  String.raw`\b(is|are|stays?) safe\b`,
  String.raw`\bguarantee[sd]?\b`,
  String.raw`\bno (private )?data (left|leaves|leaked)\b`,
].join("|"), "i");

/** What each allowed phrase is about, none of it the check on what a chat read. A phrase is cut from the text before the claim is looked for. */
const ALLOWED: { file: string; phrase: string; why: string }[] = [
  { file: "src/surfaces/models/ProviderSheet.tsx", phrase: "Runs on your network. Nothing leaves.", why: "an on-machine model: its prompts stay on the owner's network, which is routing" },
  { file: "src/surfaces/settings/Backup.tsx", phrase: "its credentials never leave it", why: "the vault's custody (invariant 1), which no search or URL touches" },
  { file: "src/surfaces/spaces/words.ts", phrase: "The index and full text stay on this computer.", why: "the file index, which lives on a volume only the console mounts" },
  { file: "src/surfaces/tasks/words.ts", phrase: "Stays on this machine", why: "a task with a budget of 0 uses no metered model: routing of its model calls" },
];

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return walk(path);
    return /\.(ts|tsx)$/.test(name) && !name.endsWith(".d.ts") ? [path] : [];
  });
}

/** Every piece of text a file shows or builds: strings, templates and JSX text. Comments are not text. */
function texts(path: string): string[] {
  const source = readFileSync(path, "utf8");
  const file = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true, path.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const out: string[] = [];
  const visit = (node: ts.Node) => {
    if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node) || ts.isJsxText(node)
        || ts.isTemplateHead(node) || ts.isTemplateMiddle(node) || ts.isTemplateTail(node)) out.push(node.text.replace(/\s+/g, " "));
    ts.forEachChild(node, visit);
  };
  visit(file);
  return out;
}

describe("the wall reaches every word the screen says", () => {
  const files = walk("src");
  const cut = (path: string, text: string) => [...PROMISES, ...ALLOWED.filter((a) => path.endsWith(a.file)).map((a) => a.phrase)].reduce((t, p) => t.split(p).join(""), text);

  it("finds no claim that nothing leaves or that something is safe, outside the promise and the phrases allowed by name", () => {
    expect(files.length).toBeGreaterThan(100);
    const found: string[] = [];
    for (const path of files) for (const text of texts(path)) if (CLAIM.test(cut(path, text))) found.push(`${path}: ${text.slice(0, 120)}`);
    expect(found).toEqual([]);
  });

  it("allows only phrases that are still there", () => {
    for (const allowed of ALLOWED) expect(texts(allowed.file).some((t) => t.includes(allowed.phrase)), `${allowed.file}: ${allowed.phrase}`).toBe(true);
  });

  it("would have caught the three screens it missed", () => {
    for (const old of ["What it has written down. It stays on this machine.", "Names and numbers from your notes still ask before they leave.", "Nothing left this machine.",
                       "Nothing is stored. Your data is safe here.", "We guarantee it stays private."]) {
      expect(CLAIM.test(old), old).toBe(true);
    }
    // And lets the words that replaced them stand, which say what is true and what is not known.
    for (const fine of ["What it has written down, kept as files on this machine. Notes it uses go to the model you chose.",
                        "Names and numbers from your notes can still raise a card.", "Where 2 calls went is not recorded.", PROMISE, READ_PROMISE]) {
      expect(CLAIM.test(without(fine)), fine).toBe(false);
    }
  });
});
