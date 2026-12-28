/* The Clarity theme is one file in two sets. The dark set is written twice (the OS query and
 * the explicit attribute), so this holds the copies identical, and holds the light set to the
 * same names: a token only one set defines is a colour that goes missing in the other theme. */
import { describe, expect, it } from "vitest";

import { TOKENS_CSS } from "./fixtures/tokens";

function block(opener: string): string {
  const at = TOKENS_CSS.indexOf(`${opener} {`);
  expect(at, `tokens.css has no ${opener} block`).toBeGreaterThan(-1);
  return TOKENS_CSS.slice(at, TOKENS_CSS.indexOf("}", at));
}
const decls = (css: string) =>
  [...css.matchAll(/(--[a-z0-9-]+):\s*([^;]+);/g)].map(([, name, value]) => [name, value!.trim()] as const);

describe("the Clarity tokens", () => {
  const dark = decls(block(':root[data-theme="dark"]'));

  it("write the dark set identically for the OS query and for data-theme", () => {
    expect(decls(block(':root:not([data-theme="light"])'))).toEqual(dark);
  });

  it("define every themed name in the light set too", () => {
    const light = new Set(decls(block(":root")).map(([name]) => name));
    expect(dark.map(([name]) => name).filter((name) => !light.has(name))).toEqual([]);
  });

  it("carry the prototype's accent, the four hues and their grounds in both sets", () => {
    const names = dark.map(([name]) => name);
    for (const name of ["--brand", "--signal", "--signal-solid", "--here", "--sent", "--stop", "--stop-soft",
                        "--line-ctl", "--rail", "--shadow-3", "--scrim"]) expect(names).toContain(name);
  });

  it("re-step the type in compact density", () => {
    expect(block(':root[data-density="compact"]')).toMatch(/--fs-body:\s*0\.875rem/);
  });
});
