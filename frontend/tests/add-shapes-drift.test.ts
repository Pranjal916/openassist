/* What Add holds a typed value to is a copy of what the console holds it to (`addShapes.ts`). This reads the Python and fails when either moves, so the form never
 * accepts what the console refuses, or refuses what it takes. */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { MAX_URL, PACKAGE_URL_SOURCE } from "../src/surfaces/plugins/addShapes";

const python = (path: string) => readFileSync(join(process.cwd(), "..", path), "utf8");
/** `NAME = r"..."` or `NAME = <number>` at the top of a Python module, the way these two constants are written. */
const constant = (source: string, name: string): string => {
  const found = new RegExp(`^${name} = (?:r"(.*)"|(\\d+))\\s*$`, "m").exec(source);
  if (!found) throw new Error(`${name} is no longer a plain constant of its module`);
  return found[1] ?? found[2]!;
};

describe("the shapes Add holds a value to", () => {
  it("a package's address is `URL` and `MAX_URL` of the fetch the console makes", () => {
    const fetch = python("core/workload/fetch.py");
    expect(PACKAGE_URL_SOURCE).toBe(constant(fetch, "URL"));
    expect(MAX_URL).toBe(Number(constant(fetch, "MAX_URL")));
  });
});
