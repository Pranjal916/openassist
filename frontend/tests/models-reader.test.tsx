/* `ReaderRow` — the Models page's `models.reader_class` picker (`core/tools/rolelevers.py` builds the row). The model that reads each web page is the owner's pick: the three kinds the
 * registry names are a switch (Auto, on this machine, the chat model), a specific model is the model menu the composer uses (grouped, searchable, only what can be used), a pick is saved
 * as itself, a refusal is said, and the default is shown as the default rather than as a pick. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => "" }));

import { ReaderRow } from "../src/surfaces/models/ReaderRow";
import type { Setting } from "../src/surfaces/settings/parts";

function row(overrides: Partial<Setting> = {}): Setting {
  return {
    key: "models.reader_class", label: "Model that reads web pages",
    help: "Reads each page the assistant fetches. Auto reads with anthropic/claude-haiku-4-5, the cheapest cloud model enrolled, here.",
    kind: "enum", unit: "", choices: ["auto", "local", "chat", "ollama-local/alpha", "anthropic/claude-x"],
    minimum: null, maximum: null, value: "auto", source: "default",
    ...overrides,
  };
}
const MODELS = [
  { id: "ollama-local/alpha", kind: "provider", provider: "ollama-local", label: "alpha", tags: ["local"], available: true },
  { id: "anthropic/claude-x", kind: "provider", provider: "anthropic", label: "claude-x", tags: [], available: false, unavailable_why: "the router holds no key for it" },
  { id: "anthropic/claude-y", kind: "provider", provider: "anthropic", label: "claude-y", tags: [], available: true },
];

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/models" ? { data: MODELS } : path === "/models/chain" ? { chain: [], answers_now: null } : {}));
});

const draw = (props: Partial<Setting> = {}, save = vi.fn().mockResolvedValue(undefined)) => {
  render(<MemoryRouter><ul><ReaderRow row={row(props)} save={save} /></ul></MemoryRouter>);
  return save;
};
const kinds = () => within(screen.getByRole("group", { name: "page reader" }));
const pressed = () => kinds().getAllByRole("button").filter((b) => b.getAttribute("aria-pressed") === "true").map((b) => b.textContent);

describe("the page reader row", () => {
  it("says the three kinds as a switch with Auto lit, a model as the model menu, and the default as the default", () => {
    draw();
    expect(kinds().getAllByRole("button").map((b) => b.textContent)).toEqual(["Auto", "On this machine", "The chat model"]);
    expect(pressed()).toEqual(["Auto"]);
    expect(screen.getByRole("combobox", { name: "model" }).textContent).toContain("A specific model");
    expect(screen.queryByRole("combobox", { name: "page reader" }), "no dropdown of ids").toBeNull();
    expect(screen.getByText("the default")).toBeTruthy();
    expect(screen.getByText(/Auto reads with anthropic\/claude-haiku-4-5, the cheapest cloud model enrolled/)).toBeTruthy();
  });

  it("lists in the menu only the models that can be used: the one the router cannot serve is not there, and nothing says Show unavailable", async () => {
    draw();
    fireEvent.click(screen.getByRole("combobox", { name: "model" }));
    const menu = within(await screen.findByRole("dialog", { name: "Choose a model" }));
    await waitFor(() => expect(menu.getAllByRole("option").map((o) => o.getAttribute("aria-label"))).toEqual(["Auto", "ollama-local/alpha", "anthropic/claude-y"]));
    expect(screen.queryByRole("button", { name: /Show unavailable/ })).toBeNull();
  });

  it("never hides the owner's own pick, whether or not the router can serve it now", async () => {
    draw({ value: "anthropic/claude-x", source: "set" });
    const pill = screen.getByRole("combobox", { name: "model" });
    expect(pill.textContent).toContain("claude-x");
    expect(pressed(), "a specific model lights none of the three kinds").toEqual([]);
    fireEvent.click(pill);
    const menu = within(await screen.findByRole("dialog", { name: "Choose a model" }));
    expect(menu.getAllByRole("option").some((o) => o.getAttribute("aria-label") === "anthropic/claude-x" && o.getAttribute("aria-selected") === "true")).toBe(true);
  });

  it("saves a pick as itself, a model from the menu, a kind from the switch and Auto as auto, and a pick is not called the default", async () => {
    const save = draw({ value: "chat", source: "set" });
    expect(screen.queryByText("the default")).toBeNull();
    expect(pressed()).toEqual(["The chat model"]);
    fireEvent.click(screen.getByRole("combobox", { name: "model" }));
    fireEvent.click(await screen.findByRole("option", { name: "ollama-local/alpha" }));
    expect(save).toHaveBeenCalledWith("models.reader_class", "ollama-local/alpha");
    fireEvent.click(kinds().getByRole("button", { name: "On this machine" }));
    expect(save).toHaveBeenCalledWith("models.reader_class", "local");
    fireEvent.click(kinds().getByRole("button", { name: "Auto" }));
    expect(save).toHaveBeenLastCalledWith("models.reader_class", "auto");
  });

  it("says why a pick was refused", async () => {
    const save = vi.fn().mockRejectedValue(new Error("models.reader_class must be one of auto, local, chat"));
    draw({}, save);
    fireEvent.click(kinds().getByRole("button", { name: "On this machine" }));
    await waitFor(() => expect(screen.getByText(/must be one of auto, local, chat/)).toBeTruthy());
  });
});
