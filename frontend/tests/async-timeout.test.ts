import { getConfig } from "@testing-library/react";
import { describe, expect, it } from "vitest";

/* `tests/setup.ts` raises testing-library's async deadline from its 1000 ms default, and the
 * only way it reaches a test is `setupFiles` in `vitest.config.ts`. Take either away and every
 * `findBy*` quietly goes back to a second. */
describe("async query deadline", () => {
  it("is five seconds, not testing-library's one", () => {
    expect(getConfig().asyncUtilTimeout).toBe(5000);
  });
});
