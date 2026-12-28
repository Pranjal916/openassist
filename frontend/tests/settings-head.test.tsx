/* Settings wears the prototype's large page head: the title at `text-greeting` over the page, not the small sticky band the dense rooms
 * keep. The prototype's Settings head has no sentence under it, so none is drawn. */
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: vi.fn((path: string) => Promise.resolve(quiet(path))),
}));

import { quiet } from "./fixtures/settingsWorld";
import Settings from "../src/surfaces/settings/Settings";

describe("the Settings head", () => {
  it("is the large title and not the band", () => {
    const { container } = render(<MemoryRouter><Settings /></MemoryRouter>);
    expect(screen.getByRole("heading", { level: 1, name: "Settings" }).className.split(/\s+/)).toContain("text-greeting");
    expect(container.querySelector(".room-bleed")).toBeNull();
    expect(screen.queryByText(/for ordinary people/)).toBeNull();
  });
});
