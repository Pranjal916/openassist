import { describe, expect, it } from "vitest";

import { activeSession, headTime } from "../src/surfaces/chat/SessionRow";

describe("activeSession", () => {
  it("names the conversation open, and none on a run's trace page", () => {
    expect(activeSession("/chat/s1")).toBe("s1");
    expect(activeSession("/chat/run/abc")).toBeUndefined();
  });
});

describe("headTime", () => {
  const now = new Date(2026, 10, 6, 15, 30);
  const at = (y: number, m: number, d: number, h = 9, min = 40) => new Date(y, m, d, h, min).getTime();

  it("says Today with the clock, Yesterday alone, and the date after that", () => {
    expect(headTime(at(2026, 10, 6), now)).toMatch(/^Today, 0?9:40/);
    expect(headTime(at(2026, 10, 5, 23, 59), now)).toBe("Yesterday");
    expect(headTime(at(2026, 10, 4), now)).toBe("Nov 4");
  });

  it("adds the year only for another year, and says nothing for a conversation with no time", () => {
    expect(headTime(at(2025, 11, 30), now)).toBe("Dec 30, 2025");
    expect(headTime(undefined, now)).toBeNull();
    expect(headTime(0, now)).toBeNull();
  });
});
