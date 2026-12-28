/* THE MODEL MENU KEEPS THE KEYBOARD AND THE READER WHERE THEY ARE. Asked for from a card with no pill (a refusal's "Pick another model") it is the sheet, not a popover
 * pinned to the corner of the window, and Escape or a pick gives focus back to what asked. Drawn from its pill it is one listbox the pill says it opens (a dialog), Tab does not walk out
 * of it, and the pill is 44 px on a touch screen. */
import { fireEvent, render, screen, waitFor, within, act } from "@testing-library/react";
import { useState } from "react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { ModelPick, type Listed, AUTO_MODEL, answeredBy } from "../src/surfaces/chat/ModelPick";
import type { ChainHealth } from "../src/surfaces/chat/Composer";
import { Sheet } from "../src/kernel/ui/Sheet";

const LISTED: Listed[] = [
  { id: "ollama-local/qwen3.8", provider: "ollama-local", label: "qwen3.8", tags: ["local"], available: true, kind: "provider" },
  { id: "custom/gemini-3.6-flash", provider: "custom", label: "gemini-3.6-flash", tags: [], available: true, kind: "provider" },
];

function Asker({ onModel = () => {} }: { onModel?: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <MemoryRouter>
      <TurnProvider>
        <button type="button" onClick={() => setOpen(true)}>Pick another model</button>
        <textarea aria-label="message" />
        <ModelPick sheetOnly open={open} onOpenChange={setOpen} model="openassist-auto" onModel={onModel} models={LISTED} />
      </TurnProvider>
    </MemoryRouter>
  );
}

describe("a menu asked for with no pill", () => {
  it("is the sheet, with the models listed in it, and not a popover at the corner of the window", async () => {
    render(<Asker />);
    fireEvent.click(screen.getByRole("button", { name: "Pick another model" }));
    const sheet = await screen.findByRole("dialog", { name: "Model" });
    expect(within(sheet).getAllByRole("option").map((o) => o.getAttribute("aria-label"))).toEqual(["Auto", "ollama-local/qwen3.8", "custom/gemini-3.6-flash"]);
    expect(screen.queryByRole("dialog", { name: "Choose a model" })).toBeNull();
  });

  it("gives focus back to the button that asked after Escape", async () => {
    render(<Asker />);
    const asker = screen.getByRole("button", { name: "Pick another model" });
    asker.focus();
    fireEvent.click(asker);
    const sheet = await screen.findByRole("dialog", { name: "Model" });
    fireEvent.keyDown(sheet, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(asker));
  });

  it("gives focus back after a pick, to the button that asked", async () => {
    const picked = vi.fn();
    render(<Asker onModel={picked} />);
    const asker = screen.getByRole("button", { name: "Pick another model" });
    asker.focus();
    fireEvent.click(asker);
    fireEvent.click(await screen.findByRole("option", { name: "ollama-local/qwen3.8" }));
    expect(picked).toHaveBeenCalledWith("ollama-local/qwen3.8");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(asker));
  });

  it("gives focus to the box that sends when the button that asked is gone", async () => {
    function Gone() {
      const [open, setOpen] = useState(false);
      const [card, setCard] = useState(true);
      return (
        <MemoryRouter>
          <TurnProvider>
            {card ? <button type="button" onClick={() => setOpen(true)}>Pick another model</button> : null}
            <textarea aria-label="message" />
            <ModelPick sheetOnly open={open} onOpenChange={setOpen} model="openassist-auto" onModel={() => setCard(false)} models={LISTED} />
          </TurnProvider>
        </MemoryRouter>
      );
    }
    render(<Gone />);
    const asker = screen.getByRole("button", { name: "Pick another model" });
    asker.focus();
    fireEvent.click(asker);
    fireEvent.click(await screen.findByRole("option", { name: "custom/gemini-3.6-flash" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "message" })));
  });
});

describe("the popover from its pill", () => {
  function pill() {
    render(
      <MemoryRouter><TurnProvider><ModelPick model="openassist-auto" onModel={() => {}} models={LISTED} /></TurnProvider></MemoryRouter>);
    return screen.getByRole("combobox", { name: "model" });
  }

  it("says it opens a dialog, holds one listbox of options in groups, and puts the link and the pick beside it", async () => {
    const trigger = pill();
    expect(trigger.getAttribute("aria-haspopup")).toBe("dialog");
    fireEvent.click(trigger);
    const menu = within(await screen.findByRole("dialog", { name: "Choose a model" }));
    const listbox = menu.getByRole("listbox", { name: "Models" });
    expect(menu.getAllByRole("listbox")).toHaveLength(1);
    expect(within(listbox).getAllByRole("option")).toHaveLength(3);
    expect(within(listbox).getAllByRole("group").map((g) => g.getAttribute("aria-label"))).toEqual(["Local", "Your endpoints"]);
    expect(within(listbox).queryByRole("link")).toBeNull();
  });

  it("keeps Tab inside: past the last row it comes round to the first, and Shift+Tab goes back round", async () => {
    fireEvent.click(pill());
    const dialog = await screen.findByRole("dialog", { name: "Choose a model" });
    const reach = [...dialog.querySelectorAll<HTMLElement>("[role=option]:not(:disabled), a, input")];
    const last = reach[reach.length - 1]!;
    last.focus();
    fireEvent.keyDown(last, { key: "Tab" });
    expect(document.activeElement).toBe(reach[0]);
    fireEvent.keyDown(reach[0]!, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(last);
  });

  it("is 44 px high on a touch screen as well as under the phone line", () => {
    const trigger = pill();
    expect(trigger.className).toContain("pointer-coarse:h-11");
    expect(trigger.className).toContain("max-nav:h-11");
  });
});

describe("model pick", () => {
  const CHAIN: ChainHealth = { answers_now: "custom/gemini-3.6-flash", chain: [
    { model: "custom/gemini-3.6-flash", available: true, answers_now: true, last_ok_ms: 1_760_000_000_000 }] };
  /* The same head, which the gate admits and nobody has heard from: a turn asks it first and may be answered by the next member, so it is not a name to put on Auto. */
  const UNHEARD: ChainHealth = { answers_now: "claude/haiku", chain: [
    { model: "claude/haiku", available: true, answers_now: true, last_ok_ms: null },
    { model: "ollama-local/qwen2.5:7b-instruct", available: true, answers_now: false, last_ok_ms: 1_760_000_000_000 }] };

  describe("the conversation's model", () => {
    it("names the pick once a model is picked, not the chain head", () => {
      expect(answeredBy("custom/gemini-3-flash-preview", CHAIN))
        .toBe("custom/gemini-3-flash-preview");
    });

    it("names the chain head on Auto", () => {
      expect(answeredBy(AUTO_MODEL, CHAIN)).toBe("custom/gemini-3.6-flash");
    });

    it("names nothing on Auto for a head that has never answered (the instance runs another model: never a stale default like claude/haiku)", () => {
      expect(answeredBy(AUTO_MODEL, UNHEARD)).toBeNull();
      expect(answeredBy("ollama-local/qwen2.5:7b-instruct", UNHEARD)).toBe("ollama-local/qwen2.5:7b-instruct");
    });

    it("names nothing when Auto has no head", () => {
      expect(answeredBy(AUTO_MODEL, { answers_now: null, chain: [] })).toBeNull();
    });
  });
});

describe("sheet focus", () => {
  function Page({ remove = false }: { remove?: boolean }) {
    const [open, setOpen] = useState(false);
    const [gone, setGone] = useState(false);
    return (
      <>
        {gone ? null : <button type="button" onClick={() => setOpen(true)}>New task</button>}
        {open ? <Sheet title="New task" description="Say it." onClose={() => { setOpen(false); if (remove) setGone(true); }}><button type="button">Cancel</button></Sheet> : null}
      </>
    );
  }

  describe("a sheet opened by a press", () => {
    it("puts focus back on the button that opened it when Esc closes it", async () => {
      render(<Page />);
      const opener = screen.getByRole("button", { name: "New task" });
      opener.focus();
      fireEvent.click(opener);
      await screen.findByRole("dialog");
      expect(document.activeElement).not.toBe(opener);
      await act(async () => { fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" }); });
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      await waitFor(() => expect(document.activeElement).toBe(opener));
    });

    it("puts it back when a button inside closes the sheet", async () => {
      render(<Page />);
      const opener = screen.getByRole("button", { name: "New task" });
      opener.focus();
      fireEvent.click(opener);
      fireEvent.keyDown(await screen.findByRole("dialog"), { key: "Escape" });
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      await waitFor(() => expect(document.activeElement).toBe(opener));
    });

    it("leaves focus alone when what opened it is gone, rather than throwing", async () => {
      render(<Page remove />);
      const opener = screen.getByRole("button", { name: "New task" });
      opener.focus();
      fireEvent.click(opener);
      await screen.findByRole("dialog");
      await act(async () => { fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" }); });
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(screen.queryByRole("button", { name: "New task" })).toBeNull();
    });
  });
});
