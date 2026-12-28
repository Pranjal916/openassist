/* The run bar's Stop is a neutral button: `--stop` says refused, failed or expired, and ending a run is none of those (the prototype draws every Stop as a line button). */
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("../src/kernel/lib/TurnStore", () => ({
  useTurnStore: () => ({ running: ["s1"], stopAll: () => {}, stoppingIn: () => false, composers: 0 }),
}));

import { StopBar } from "../src/kernel/shell/StopBar";

describe("the always-visible Stop", () => {
  it("is a neutral button", () => {
    render(<StopBar />);
    const stop = screen.getByRole("button", { name: "stop" });
    expect(stop.className).not.toMatch(/stop/);
    expect(stop.className).toMatch(/border-line/);
  });
});
