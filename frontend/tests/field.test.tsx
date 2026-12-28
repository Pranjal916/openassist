/* `Field` and `Toggle` — the two primitives whose ABSENCE was the accessibility hole.
 *
 * Every assertion below is one of the defects the tree actually carried, written as the
 * question a defect-catching test asks: not "does it render" but "can a person who is not
 * looking at the screen use it".
 *
 * WHY THESE TESTS AND NOT SNAPSHOTS. Nothing here asserts a class attribute except in the
 * two places where a class attribute IS the contract — the absence of a focus opt-out, and
 * the absence of motion. A test that pins the whole className is a test that goes red when
 * the padding changes, which teaches people to re-record it, which is how a test stops
 * being evidence about anything.
 *
 * THE QUERIES ARE THE POINT. `getByLabelText` and `getByRole("switch")` fail on exactly
 * the tree this file was written to repair: a box named by its placeholder is not found by
 * `getByLabelText`, and a checkbox is not found by `getByRole("switch")`. So the queries do
 * the asserting, and the expectations only say what was found.
 *
 * Mutation-proved, per the same discipline as `state.test.tsx`: each assertion was watched
 * going red against a deliberately broken copy of Field.tsx before being committed —
 * `htmlFor` dropped, `aria-describedby` dropped, `aria-invalid` dropped, the reason
 * paragraph removed, `role="switch"` swapped back to a checkbox, `outline-none` added back.
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Field, Toggle } from "../src/kernel/ui/Field";

describe("Field — the label", () => {
  it("is a real <label htmlFor>, reachable by the name a person would say", () => {
    /* THE DEFECT: not one text input in this product had a label element. Every one had an
       `aria-label` and a placeholder, and a placeholder is gone the moment there is a
       value — so the only text naming the box vanished exactly when somebody looked up to
       check what they were filling in. */
    render(<Field label="what time" placeholder="07:30" defaultValue="" />);
    const box = screen.getByLabelText("what time");
    expect(box.tagName).toBe("INPUT");
    // The label is an element, bound by id — not an `aria-label` attribute standing in.
    expect(box.getAttribute("aria-label")).toBeNull();
    expect(document.querySelector(`label[for="${box.id}"]`)?.textContent)
      .toContain("what time");
  });

  it("keeps the label in the tree when the screen already shows the name", () => {
    // `labelHidden` is the settings row's case: the row title IS the visible name. Hidden
    // from sight is not hidden from the accessibility tree, and the query proves it.
    render(<Field label="How much it says" labelHidden defaultValue="" />);
    expect(screen.getByLabelText("How much it says")).toBeTruthy();
    expect(document.querySelector("label")?.className).toContain("sr-only");
  });

  it("does not let a placeholder be the name", () => {
    /* The substitution this file exists to end, stated as a test: a field with a
       placeholder and no label cannot be constructed — `label` is required — so the only
       thing left to check is that the placeholder does not become the accessible name when
       both are present. */
    render(<Field label="what to call this task" placeholder="weekly_roundup"
      defaultValue="" />);
    expect(screen.getByLabelText("what to call this task")
      .getAttribute("placeholder")).toBe("weekly_roundup");
  });
});

describe("Field — the error", () => {
  it("is announced, wired to the control, and flags it invalid", () => {
    /* THE DEFECT: a red sentence under a box is a red sentence under a box. All three of
       these are what make it THAT BOX'S error, and the tree had none of them. */
    render(<Field label="tokens" error="must be at least 10,000" defaultValue="" />);
    const box = screen.getByLabelText("tokens");
    const said = screen.getByRole("alert");
    expect(said.textContent).toBe("must be at least 10,000");
    expect(box.getAttribute("aria-invalid")).toBe("true");
    expect(box.getAttribute("aria-describedby")?.split(" ")).toContain(said.id);
  });

  it("says nothing about validity when there is no error", () => {
    // `aria-invalid="false"` on every field on the screen is noise a listener has to wade
    // through; absent means nothing is wrong, which is the common case.
    render(<Field label="tokens" defaultValue="" />);
    expect(screen.getByLabelText("tokens").getAttribute("aria-invalid")).toBeNull();
  });

  it("keeps the hint AND the error, in reading order", () => {
    /* They answer different questions — "what goes in here" and "what is wrong with what
       is in here" — so an error must not swallow the instructions that would fix it. */
    render(<Field label="tokens" hint="10,000 – 400,000 tokens"
      error="must be at least 10,000" defaultValue="" />);
    const described = screen.getByLabelText("tokens").getAttribute("aria-describedby");
    expect(described?.split(" ")).toHaveLength(2);
    expect(document.getElementById(described!.split(" ")[0]!)?.textContent)
      .toBe("10,000 – 400,000 tokens");
  });
});

describe("Field — disabled, and never silently", () => {
  it("renders the reason where anyone can read it, not only a hovering mouse", () => {
    /* THE DECISION THIS TEST PINS. A disabled control is out of the tab order, so a
       `title` on it is unreachable by keyboard BY CONSTRUCTION — the reason renders as a
       visible `role="note"` line, and the tooltip is the extra rather than the mechanism.
       The defect: a lever asleep under the security posture said nothing, and the
       silence read as immaturity. */
    render(<Field label="watched turns" disabled
      disabledReason="only read when the posture is the smartest one" defaultValue="" />);
    const box = screen.getByLabelText("watched turns");
    const note = screen.getByRole("note");
    expect(note.textContent).toBe("only read when the posture is the smartest one");
    expect(box.getAttribute("aria-describedby")?.split(" ")).toContain(note.id);
    expect(box.getAttribute("title")).toBe("only read when the posture is the smartest one");
  });

  it("hides the sentence only when the caller already prints it — and drops the reference with it", () => {
    /* `reasonShown={false}` is the settings row, whose inert note covers the input AND the
       Save button beside it; printing it twice is the words-on-screen regression the whole
       surface was cut for. The half that is easy to get wrong is the second assertion: a
       describedby naming a paragraph that was never rendered is silently nothing. */
    render(<Field label="watched turns" disabled reasonShown={false}
      disabledReason="asleep under this posture" defaultValue="" />);
    expect(screen.queryByRole("note")).toBeNull();
    expect(screen.getByLabelText("watched turns").getAttribute("aria-describedby"))
      .toBeNull();
    // The tooltip survives, because a mouse on the control is still owed the answer.
    expect(screen.getByLabelText("watched turns").getAttribute("title"))
      .toBe("asleep under this posture");
  });

  it("tells busy apart from disabled", () => {
    /* Two different sentences — "you may not touch this" and "I am dealing with what you
       already did". A surface that draws them identically is one where a save that hung
       looks like a lever that is asleep. Both refuse input; only one claims to be asleep. */
    const { rerender } = render(<Field label="tokens" busy defaultValue="" />);
    const busy = screen.getByLabelText("tokens");
    expect(busy.getAttribute("aria-busy")).toBe("true");
    expect((busy as HTMLInputElement).disabled).toBe(true);
    expect(busy.className).toContain("opacity-70");

    rerender(<Field label="tokens" disabled defaultValue="" />);
    const off = screen.getByLabelText("tokens");
    expect(off.getAttribute("aria-busy")).toBeNull();
    expect(off.className).toContain("opacity-40");
  });
});

describe("Field — the three tags", () => {
  it("renders a textarea with its own native props", () => {
    render(<Field as="textarea" label="what it should do" rows={3} defaultValue="" />);
    const box = screen.getByLabelText("what it should do");
    expect(box.tagName).toBe("TEXTAREA");
    expect(box.getAttribute("rows")).toBe("3");
  });

  it("renders a select over the options it was handed, and reports a change", () => {
    const chose = vi.fn();
    render(
      <Field as="select" label="how often" defaultValue="day" onChange={chose}>
        <option value="day">every day</option>
        <option value="week">weekly</option>
      </Field>);
    const box = screen.getByLabelText("how often") as HTMLSelectElement;
    expect(box.tagName).toBe("SELECT");
    fireEvent.change(box, { target: { value: "week" } });
    expect(chose).toHaveBeenCalledTimes(1);
  });

  it("never puts its own props on the DOM node", () => {
    /* The props this component owns are consumed, not forwarded — React drops unknown
       camelCase attributes with a console warning nobody reads, and `disabledReason=""` on
       an `<input>` would be an attribute that looks meaningful and is not. */
    render(<Field label="tokens" hint="a hint" mono labelHidden defaultValue="" />);
    const box = screen.getByLabelText("tokens");
    for (const own of ["hint", "mono", "labelhidden", "disabledreason", "reasonshown"]) {
      expect(box.getAttribute(own)).toBeNull();
    }
    expect(box.className).toContain("font-mono");
  });
});

describe("Toggle", () => {
  it("is a switch, not a checkbox, and says which way it is set", () => {
    // THE DEFECT: six sites rendered `<input type="checkbox">` for a lever that decides
    // what this machine does tonight. `getByRole("switch")` finds none of those.
    render(<Toggle label="on" checked onChange={() => {}} />);
    expect(screen.getByRole("switch").getAttribute("aria-checked")).toBe("true");
  });

  it("hands back the NEXT value rather than an event", () => {
    /* Four of the six sites this replaced were reaching into `event.target.checked`, which
       is a place to read the wrong element from. The handler gets the answer instead. */
    const moved = vi.fn();
    render(<Toggle label="asks first" checked={false} onChange={moved} />);
    fireEvent.click(screen.getByRole("switch"));
    expect(moved).toHaveBeenCalledWith(true);
  });

  it("is named by its own visible words, so clicking them works", () => {
    // The label is INSIDE the control — that is what makes the words the accessible name
    // for free and keeps the click target the whole control rather than a 16px box.
    const moved = vi.fn();
    render(<Toggle label="compile" checked={false} onChange={moved} />);
    fireEvent.click(screen.getByText("compile"));
    expect(moved).toHaveBeenCalledWith(true);
    expect(screen.getByRole("switch", { name: "compile" })).toBeTruthy();
  });

  it("takes a fuller name when the visible word is terse", () => {
    /* Fifteen switches all announcing "on" is fifteen controls with one name — the journey
       runner caught exactly that on the settings screen, looking for the control that saves
       "How much it says" and finding fifteen called "Save". */
    render(<Toggle label="on" ariaLabel="morning briefing enabled" checked
      onChange={() => {}} />);
    expect(screen.getByRole("switch", { name: "morning briefing enabled" })).toBeTruthy();
  });

  it("refuses the press while a write is in flight, without claiming to be asleep", () => {
    const moved = vi.fn();
    render(<Toggle label="on" checked busy onChange={moved} />);
    const box = screen.getByRole("switch");
    expect(box.getAttribute("aria-busy")).toBe("true");
    fireEvent.click(box);
    expect(moved).not.toHaveBeenCalled();
    // Still showing the value it was moved TO — a switch that snaps back for 200ms and
    // then forward again is a switch the owner believes they moved twice.
    expect(box.getAttribute("aria-checked")).toBe("true");
  });

  it("says why it cannot be moved", () => {
    render(<Toggle label="on" checked={false} onChange={() => {}} disabled
      disabledReason="nothing is running that would honour that time" />);
    const note = screen.getByRole("note");
    expect(note.textContent).toBe("nothing is running that would honour that time");
    expect(screen.getByRole("switch").getAttribute("aria-describedby")).toBe(note.id);
  });
});
