import { describe, expect, it } from "vitest";

import { compact } from "../src/kernel/ui/metrics";

describe("compact", () => {
  it("is the one count formatter", () => {
    expect(compact(1_500_000)).toBe("1.5M");
    expect(compact(9_300)).toBe("9.3k");
    expect(compact(42)).toBe("42");
  });
});
