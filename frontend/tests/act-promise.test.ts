/* the wizard said "It asks before anything writes" while a shell write in the assistant's own workspace ran with no card. The words
 * now come from one fixture whose every clause the sentinel test runs against the shipped policy; this holds the drawn strings to it. */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import { ACT_ASKS, ACT_FREE } from "../src/kernel/lib/words";

const promise = JSON.parse(readFileSync(join(process.cwd(), "..", "gateway", "testdata", "act-promise.json"), "utf8")) as Record<string, string>;

describe("the Act sentences are the ones the sentinel test proves", () => {
  it("draws the fixture's words, unchanged", () => {
    expect(ACT_FREE).toBe(promise.free);
    expect(ACT_ASKS).toBe(promise.asks);
  });

  it("never again promises a card for every write", () => {
    for (const s of [ACT_FREE, ACT_ASKS]) expect(s).not.toMatch(/anything writes|before it writes or sends/);
  });
});
