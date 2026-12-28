/* A reload owed while a turn runs (`useBuildChange`) is one line in the link banner's place, so the reload that follows is no surprise. */
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const owed = vi.hoisted(() => ({ build: false, state: "live" as string }));
vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useBuildChange: () => owed.build,
  useShownLink: () => ({ state: owed.state, shown: owed.state, reason: null, heardAt: null, changedAt: 0, troubleSince: null }),
}));

import { LinkBanner } from "../src/kernel/shell/LinkBanner";

describe("a new build while a turn runs", () => {
  it("says the tab reloads when the turn ends, in one status line, and nothing when no reload is owed", () => {
    const { rerender } = render(<LinkBanner />);
    expect(screen.queryByTestId("build-change")).toBeNull();
    owed.build = true;
    rerender(<LinkBanner />);
    const line = screen.getByTestId("build-change");
    expect(line.getAttribute("role")).toBe("status");
    expect(line.textContent).toMatch(/new version.*reloads when/i);
  });

  it("stands beside a connection notice, which keeps its own words", () => {
    owed.build = true;
    owed.state = "down";
    render(<LinkBanner />);
    expect(screen.getByTestId("link-banner")).toBeTruthy();
    expect(screen.getByTestId("build-change")).toBeTruthy();
  });
});
