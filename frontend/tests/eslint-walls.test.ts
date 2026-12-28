// @vitest-environment node
/* The lint walls, each one shown to fail.
 *
 * `eslint.config.js` holds three architecture walls that used to be greps over the source in
 * Python: the three rings (`contract/` imports nothing, `kernel/` never imports a surface,
 * a surface never imports another surface), no raw network call outside `kernel/lib/api.ts`,
 * and no timer poll. `npm run lint` proves the tree obeys them; a rule that was mistyped, or
 * silently replaced by a later block (a flat-config `no-restricted-globals` REPLACES the one
 * before it), would prove the same thing and hold nothing. So each wall is planted here, as a
 * file of a given path, and the lint is asked.
 *
 * `lintText` takes a path that need not exist, which is what lets a violation be planted
 * without writing a file into `src/`. */
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { ESLint } from "eslint";
import { beforeAll, describe, expect, it } from "vitest";

const FRONTEND = join(dirname(fileURLToPath(import.meta.url)), "..");
const eslint = new ESLint({ cwd: FRONTEND });

/* One ESLint, warmed once. Its first lint is the expensive one: it imports `eslint.config.js` and
 * with it typescript-eslint, every plugin and the parser. That took 0.4 s on a quiet Mac and went
 * past the 20 s test timeout on a CI runner shared by several checks, failing whichever test
 * happened to lint first ("refuses the kernel"). So the cold start is paid here, by an empty file
 * at a path the config covers, under a hook timeout of its own sized for a loaded runner; every
 * test after it lints a few lines with a warm instance. */
beforeAll(async () => {
  await eslint.lintText("", { filePath: join(FRONTEND, "src/contract/warm.ts") });
}, 120_000);

const IMPORTS = "@typescript-eslint/no-restricted-imports";
const GLOBALS = "no-restricted-globals";
const PROPERTIES = "no-restricted-properties";

/** The messages of one rule that the lint raises for `code` written at `file`. */
async function raised(rule: string, file: string, code: string): Promise<string[]> {
  const [result] = await eslint.lintText(code, { filePath: join(FRONTEND, file) });
  return result!.messages.filter((m) => m.ruleId === rule).map((m) => m.message);
}

/** One import statement, assembled at run time. It is not written out whole on purpose: the wire
 *  wall in tests/contract/test_wire_contract.py reads every module specifier that follows a
 *  `from` in this folder as a real import, and would resolve these planted ones against this file. */
function imp(what: string, specifier: string): string {
  return `import ${what} from ${JSON.stringify(specifier)};\n`;
}

describe("ring 0: contract/ imports nothing outside itself", () => {
  const at = "src/contract/planted.ts";

  it("refuses the kernel", async () => {
    const code = imp("{ api }", "../kernel/lib/api") + "export const x = api;\n";
    expect(await raised(IMPORTS, at, code)).toHaveLength(1);
  });

  it("refuses a package, React included", async () => {
    const code = imp("{ useState }", "react") + "export { useState };\n";
    expect(await raised(IMPORTS, at, code)).toHaveLength(1);
  });

  it("refuses a type from the kernel too: the published surface carries no outside shape", async () => {
    const code = imp("type { Foo }", "../kernel/lib/api") + "export type Bar = Foo;\n";
    expect(await raised(IMPORTS, at, code)).toHaveLength(1);
  });

  it("allows its own files", async () => {
    const icons = imp("type { IconName }", "./icons") + "export type X = IconName;\n";
    const index = imp("type { SlotId }", ".") + "export type Y = SlotId;\n";
    expect(await raised(IMPORTS, at, icons)).toEqual([]);
    expect(await raised(IMPORTS, at, index)).toEqual([]);
  });
});

describe("ring 1: kernel/ never imports a surface, except for a type", () => {
  const at = "src/kernel/ui/planted.tsx";
  const chat = "../../surfaces/chat/Chat";

  it("refuses a surface's component", async () => {
    expect(await raised(IMPORTS, at, imp("{ Chat }", chat) + "export { Chat };\n")).toHaveLength(1);
  });

  it("allows a surface's type, written either way", async () => {
    expect(await raised(IMPORTS, at, imp("type { Row }", chat) + "export type X = Row;\n")).toEqual([]);
    expect(await raised(IMPORTS, at, imp("{ type Row }", chat) + "export type X = Row;\n")).toEqual([]);
  });

  it("allows the contract", async () => {
    const code = imp("type { Turn }", "../../contract/wire") + "export type X = Turn;\n";
    expect(await raised(IMPORTS, at, code)).toEqual([]);
  });

  it("names App.tsx as the one exception, and no other file in the shell", async () => {
    const code = imp("{ Chat }", chat) + "export { Chat };\n";
    expect(await raised(IMPORTS, "src/kernel/shell/App.tsx", code)).toEqual([]);
    expect(await raised(IMPORTS, "src/kernel/shell/Rail.tsx", code)).toHaveLength(1);
  });
});

describe("ring 2: a surface never imports another surface, except for a type", () => {
  const at = "src/surfaces/chat/planted.tsx";
  const memory = "../memory/Memory";

  it("refuses a sibling surface's component", async () => {
    expect(await raised(IMPORTS, at, imp("{ Memory }", memory) + "export { Memory };\n")).toHaveLength(1);
  });

  it("allows a sibling surface's type, written either way", async () => {
    expect(await raised(IMPORTS, at, imp("type { Note }", memory) + "export type X = Note;\n")).toEqual([]);
    expect(await raised(IMPORTS, at, imp("{ type Note }", memory) + "export type X = Note;\n")).toEqual([]);
  });

  it("allows its own files, the kernel and the contract", async () => {
    const code = [
      imp("{ Composer }", "./Composer"),
      imp("{ Sheet }", "../../kernel/ui/Sheet"),
      imp("type { Turn }", "../../contract/wire"),
      "export { Composer, Sheet };\n",
      "export type X = Turn;\n",
    ].join("");
    expect(await raised(IMPORTS, at, code)).toEqual([]);
  });
});

describe("the network is api.ts's alone", () => {
  const view = "src/surfaces/chat/planted.ts";

  it.each([
    ["fetch", 'export const go = () => fetch("/x");\n', GLOBALS],
    ["EventSource", 'export const go = () => new EventSource("/x");\n', GLOBALS],
    ["window.fetch", 'export const go = () => window.fetch("/x");\n', PROPERTIES],
    ["globalThis.fetch", 'export const go = () => globalThis.fetch("/x");\n', PROPERTIES],
    ["window.EventSource", 'export const go = () => new window.EventSource("/x");\n', PROPERTIES],
  ])("refuses %s in a view", async (_name, code, rule) => {
    expect(await raised(rule, view, code)).toHaveLength(1);
  });

  it("refuses it in the kernel's other files as well", async () => {
    expect(await raised(GLOBALS, "src/kernel/lib/stream.tsx", 'export const go = () => fetch("/x");\n'))
      .toHaveLength(1);
  });

  it("lets kernel/lib/api.ts open the connection", async () => {
    const code = [
      'export const a = () => fetch("/x");',
      'export const b = () => window.fetch("/x");',
      'export const c = () => new EventSource("/x");',
      "",
    ].join("\n");
    expect(await raised(GLOBALS, "src/kernel/lib/api.ts", code)).toEqual([]);
    expect(await raised(PROPERTIES, "src/kernel/lib/api.ts", code)).toEqual([]);
  });

  it("still bans the timer poll everywhere, api.ts included", async () => {
    // The exception for api.ts restates `no-restricted-globals`, because a later block replaces
    // the earlier one. If it forgot `setInterval`, this is the test that notices.
    const code = "export const t = setInterval(() => 1, 1000);\n";
    expect(await raised(GLOBALS, view, code)).toHaveLength(1);
    expect(await raised(GLOBALS, "src/kernel/lib/api.ts", code)).toHaveLength(1);
  });
});
