/* A model's deliberate `null` point must survive ChartFence's coercion as a gap,
 * not become a baseline zero (`Number(null) === 0`). The fence's own contract is
 * "Null on ANY doubt" — a chart that fabricates a zero data point is exactly the
 * wrong chart it promises never to draw. The boundary asserted here is what the
 * fence hands Plot: `at(j)` for a null point must be `null` (a gap), never `0`.
 */
import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

type Slice = { label: string; at: (j: number) => number | null };
const seen: { slices: Slice[] }[] = [];

vi.mock("../src/kernel/ui/Chart", () => ({
  HUES: ["#ffffff", "#000000", "#888888", "#444444", "#aaaaaa", "#cccccc"],
  Key: () => null,
  Plot: (props: { slices: Slice[] }) => {
    seen.push({ slices: props.slices });
    return null;
  },
}));

import ChartFence from "../src/kernel/ui/ChartFence";

function lastSlice(): Slice {
  return seen.at(-1)!.slices[0]!;
}

describe("ChartFence null gaps", () => {
  it("keeps a model's deliberate null as a gap, not a baseline zero", () => {
    render(
      <ChartFence
        body={JSON.stringify({
          title: "t", shape: "line", unit: "count",
          x: ["a", "b", "c"],
          series: [{ label: "s", points: [1, null, 3] }],
        })}
      />,
    );
    const at = lastSlice().at;
    expect(at(0)).toBe(1);
    expect(at(1)).toBeNull(); // fails before the fix: Number(null) === 0
    expect(at(2)).toBe(3);
  });

  it("nulls other non-numeric input on doubt but still coerces numeric strings", () => {
    // Hand-built JSON: stringify would turn NaN/undefined into null.
    render(
      <ChartFence
        body={`{"title":"t","shape":"bar","unit":"count","x":["a","b","c","d"],` +
              `"series":[{"label":"s","points":["4.5",""," ",true]}]}`}
      />,
    );
    const at = lastSlice().at;
    expect(at(0)).toBe(4.5); // a numeric string is a number the model intended
    expect(at(1)).toBeNull(); // "" is not a number: Number("") === 0 today
    expect(at(2)).toBeNull(); // whitespace is not a number either
    expect(at(3)).toBeNull(); // true is not a number: Number(true) === 1 today
  });
});
