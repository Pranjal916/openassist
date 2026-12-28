/* `/brand`: the Window mark, its four states and the five safety colours. It reads and writes nothing and has nothing to choose between (no switcher), so what is tested is what is said. */
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import BrandPage from "../src/surfaces/brand/Brand";

describe("the Brand page", () => {
  it("shows the mark in its four states, each by name, and the five colours by what each one means", () => {
    render(<MemoryRouter><BrandPage /></MemoryRouter>);
    const states = within(screen.getByRole("list", { name: "the four states" })).getAllByRole("listitem");
    expect(states.map((s) => s.querySelector("b")?.textContent)).toEqual(["At rest", "Thinking", "Waiting on you", "Refused or stopped"]);
    expect(states.map((s) => s.querySelector("svg")?.getAttribute("data-state"))).toEqual(["idle", "thinking", "waiting", "stopped"]);
    const colours = within(screen.getByRole("list", { name: "the five colours" })).getAllByRole("listitem");
    expect(colours.map((c) => c.querySelector("b")?.textContent)).toEqual(["Blue", "Green", "Amber", "Red", "Grey"]);
  });

  it("has no switcher: nothing to choose between, and no 'chosen' mark", () => {
    render(<MemoryRouter><BrandPage /></MemoryRouter>);
    expect(screen.queryByText("Chosen")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("radio")).toBeNull();
  });

  it("draws its wordmark as a picture and not as a second link home (the rail's brand is the one way to Today), in the system font", () => {
    render(<MemoryRouter><BrandPage /></MemoryRouter>);
    expect(screen.queryByRole("link", { name: "OpenAssist, Today" })).toBeNull();
    const word = screen.getByRole("img", { name: "OpenAssist" });
    expect(word.textContent).toBe("OpenAssist");
    expect(word.querySelector("svg path")).toBeNull();
  });
});
