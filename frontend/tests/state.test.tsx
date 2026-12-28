/* `<Loaded>` — the component that makes "every fetch has three states" unforgettable.
 *
 * It is the first thing this loop tests because it is the only component in the tree whose
 * whole job is a branch: you hand it a Resource and a render function, and there is no way
 * to reach the render function without the other states having been decided. The
 * UI's first rule ("a silent stale view is the worst failure mode
 * an instrument has: it looks like data") is enforced entirely by this one switch, and
 * until now nothing executed it — the browser suite drives whole screens, so a state that
 * only appears on a 404 or a mid-stream refetch was never once rendered by a check.
 *
 * SIX BRANCHES, SIX TESTS, and that is deliberate: the rule "every dispatch
 * arm needs a test that executes it" names map-shaped dispatch as where this hides, and a
 * chain of six early returns is the same shape wearing an `if`. The ordering matters as
 * much as the branches — `notFound` is checked BEFORE `error` on purpose, because a 404 is
 * the instrument working and a red box with a retry button that can only ever fail is a
 * lie — so there is a test for the precedence, not only for the arms.
 *
 * Mutation-proved, per the same skill: each of the six was watched going red against a
 * deliberately broken copy of State.tsx before being committed.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Loaded, Empty, Failed, Skeleton } from "../src/kernel/ui/State";
import type { Resource } from "../src/kernel/lib/useResource";


/** A Resource is six fields; every test below varies one of them. Spelled as a helper
 *  rather than repeated, because a test that constructs the shape by hand six times is a
 *  test that stops agreeing with the type after the first field is added. */
function resource<T>(over: Partial<Resource<T>> = {}): Resource<T> {
  return {
    data: null, error: null, notFound: false, loading: false, first: false,
    reload: () => {}, ...over,
  };
}

const show = (data: string[]) => <p>{data.join(", ")}</p>;

describe("Loaded", () => {
  it("blanks the screen only on the FIRST load", () => {
    render(<Loaded resource={resource<string[]>({ first: true, loading: true })}>
      {show}
    </Loaded>);
    // The skeleton is aria-hidden — it is decoration standing in for content — so it is
    // found by its class rather than by role, which is also what the a11y rule wants.
    expect(document.querySelector(".skeleton")).not.toBeNull();
  });

  it("keeps the current render up during a refetch, so the stream cannot flash the screen", () => {
    // The scar this encodes: an unrelated event landing on the live stream used to blank a
    // screen the owner was reading. `first` false + `loading` true is exactly that moment.
    render(<Loaded resource={resource({ data: ["one"], loading: true, first: false })}>
      {show}
    </Loaded>);
    expect(screen.getByText("one")).toBeTruthy();
    expect(document.querySelector(".skeleton")).toBeNull();
  });

  it("answers a 404 with the calm sentence, never the red box", () => {
    render(<Loaded resource={resource<string[]>({ notFound: true })}
      missing={{ title: "no such run" }}>{show}</Loaded>);
    expect(screen.getByText("no such run")).toBeTruthy();
    expect(screen.queryByTestId("failed-to-load")).toBeNull();
  });

  it("prefers `missing` over `empty` for a 404, and falls back to `empty` when it has none", () => {
    const { unmount } = render(<Loaded resource={resource<string[]>({ notFound: true })}
      empty={{ title: "nothing yet" }} missing={{ title: "gone" }}>{show}</Loaded>);
    expect(screen.getByText("gone")).toBeTruthy();
    unmount();
    render(<Loaded resource={resource<string[]>({ notFound: true })}
      empty={{ title: "nothing yet" }}>{show}</Loaded>);
    expect(screen.getByText("nothing yet")).toBeTruthy();
  });

  it("checks notFound BEFORE error, because a 404 is not a failure", () => {
    // Both set at once is not a state the loader produces today, and that is the point:
    // this test pins the ORDER, so a future reorder of the early returns cannot silently
    // turn every missing id into a red alert with an unusable retry.
    render(<Loaded resource={resource<string[]>({ notFound: true, error: "boom" })}>
      {show}
    </Loaded>);
    expect(screen.queryByTestId("failed-to-load")).toBeNull();
  });

  it("shows the server's own sentence on a failure, and a retry that calls reload", () => {
    const reload = vi.fn();
    render(<Loaded resource={resource<string[]>({ error: "the pool is saturated", reload })}>
      {show}
    </Loaded>);
    // The server's hint, not "HTTP 500" — somebody wrote that sentence for this moment.
    expect(screen.getByText("the pool is saturated")).toBeTruthy();
    screen.getByRole("button", { name: "try again" }).click();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("treats an empty array as empty, and lets a caller define emptiness itself", () => {
    const { unmount } = render(<Loaded resource={resource<string[]>({ data: [] })}
      empty={{ title: "nothing here yet" }}>{show}</Loaded>);
    expect(screen.getByText("nothing here yet")).toBeTruthy();
    unmount();
    // `isEmpty` exists because most responses are objects with a list inside, and
    // `Array.isArray` is false for every one of them.
    render(<Loaded resource={resource({ data: { items: [] as string[] } })}
      isEmpty={(d) => d.items.length === 0} empty={{ title: "no rows" }}>
      {(d) => show(d.items)}
    </Loaded>);
    expect(screen.getByText("no rows")).toBeTruthy();
  });

  it("renders the children when, and only when, there is data", () => {
    render(<Loaded resource={resource({ data: ["alpha", "beta"] })}>{show}</Loaded>);
    expect(screen.getByText("alpha, beta")).toBeTruthy();
  });

  it("holds the grid row in every state, not just the successful one", () => {
    // Found by photographing the Brains screen: a `Loaded` inside a Grid replaced a
    // full-width card with "No categories yet…" rendered one word per line in a sliver.
    // The states have to stand on the same ground the content would.
    //
    // It used to say `span={6}` and look for `span 6`. Cards stopped counting twelfths —
    // a state cannot hold ground measured in a column count it has no way to read — so
    // the one width a child may state is now "the whole row", and `1 / -1` is how a grid
    // spells that without knowing how many tracks it has.
    render(<Loaded resource={resource<string[]>({ data: [] })} full
      empty={{ title: "nothing here yet" }}>{show}</Loaded>);
    const held = document.querySelector<HTMLElement>("[style*='1 / -1']");
    expect(held).not.toBeNull();
  });

  it("takes one track when it is not told to take the row", () => {
    // The other half, and the reason the assertion above is not vacuous: without this a
    // `held` wrapper that ALWAYS spanned would pass it. A Loaded with no width claim must
    // add no wrapper at all, so the empty state sits in the track the grid gave it.
    render(<Loaded resource={resource<string[]>({ data: [] })}
      empty={{ title: "nothing here yet" }}>{show}</Loaded>);
    expect(document.querySelector("[style*='grid-column']")).toBeNull();
  });
});

describe("states", () => {
  describe("nothing to show", () => {
    it("says which kind of nothing it is, before it says anything else", () => {
      // The eyebrow is the classification. Without it a reader has to infer from the
      // wording whether they are looking at a dead end or a first visit, and the author has
      // to remember to write the difference into every title.
      render(<Empty kind="first-run" title="Nothing has run yet." />);
      expect(screen.getByText("nothing here yet")).toBeTruthy();
    });

    it("draws no stray label over a plain empty list: its title says it", () => {
      render(<Empty kind="empty" title="Nothing here." />);
      expect(screen.queryByText(/^empty$/i)).toBeNull();
      expect(screen.getByText("Nothing here.")).toBeTruthy();
    });

    it("offers to lift a filter, because a filter that hid everything is one click from not", () => {
      // The confusion this closes: "your filter matched nothing" rendered as "there is
      // nothing here", which is the difference between a dead end and one click. Two
      // screens hand-rolled the filtered state before this existed and NEITHER offered the
      // way out.
      const clear = vi.fn();
      render(<Empty kind="filtered" title="Nothing matches that." onClear={clear} />);
      const button = screen.getByRole("button", { name: "clear the filter" });
      button.click();
      expect(clear).toHaveBeenCalled();
    });

    it("says how stale in words, so nobody does date arithmetic to decide whether to trust it", () => {
      render(<Empty kind="stale" title="Last sync found nothing."
        lastReadMs={Date.now() - 5 * 24 * 60 * 60 * 1000} />);
      expect(screen.getByText(/last read/)).toBeTruthy();
    });

    it("spends the amber only on the state that is actually waiting on a person", () => {
      // Amber means one thing and nothing else may wear it. An empty list is not waiting on
      // you; an approval is.
      const { container: waiting } = render(<Empty kind="waiting" title="Two need you." />);
      expect(waiting.querySelector(".text-signal")).not.toBeNull();
      const { container: empty } = render(<Empty kind="empty" title="Nothing here." />);
      expect(empty.querySelector(".text-signal")).toBeNull();
    });
  });

  describe("faults", () => {
    it("announces a failure and does NOT announce a refusal", () => {
      // The most expensive confusion this file used to carry. A rule that stopped something
      // did its job; a fetch that broke did not. Rendering both as the same red alert
      // teaches a reader to discount the red box, and the red box is the one thing that has
      // to keep its meaning.
      const { unmount } = render(<Failed error="the gateway timed out" />);
      expect(screen.getByRole("alert")).toBeTruthy();
      unmount();
      render(<Failed kind="refused" error="that path is outside the sandbox"
        rule="egress_allowlist" />);
      expect(screen.queryByRole("alert")).toBeNull();
      expect(screen.getByText("egress_allowlist")).toBeTruthy();
    });

    it("offers no retry on a refusal, because retrying is not the answer", () => {
      render(<Failed kind="refused" error="denied by policy" retry={() => {}} />);
      expect(screen.queryByRole("button", { name: "try again" })).toBeNull();
    });

    it("names what broke downstream, which is the half that says whether to care now", () => {
      // "The calendar sync failed" and "the calendar sync failed, so tomorrow's briefing has
      // no meetings in it" are different messages, and only one of them is actionable.
      render(<Failed error="calendar sync failed"
        downstream={{ name: "Tomorrow's briefing", detail: "has no meetings in it" }} />);
      expect(screen.getByText(/has no meetings in it/)).toBeTruthy();
    });
  });

  describe("loading", () => {
    it("holds the shape of what is coming, not five canned bars", () => {
      // A skeleton says "this is loading" rather than "this is broken" only if it is the
      // SIZE of what is coming. One height for every shape relaid the whole screen when the
      // rows arrived — the layout shift a skeleton exists to prevent.
      //
      // THE HEIGHT IS ASSERTED ON THE INLINE STYLE, and the reason is the bug this nearly
      // shipped as: `.skeleton` declares its own `height` in hand-authored CSS that sits
      // after Tailwind's utility layer, so an `h-8` class on the same element loses the
      // cascade silently. The class attribute would have said "row" and every shape would
      // have rendered at the default height.
      const { container: rows } = render(<Skeleton shape="row" lines={4} />);
      const rowBars = [...rows.querySelectorAll<HTMLElement>(".skeleton")];
      expect(rowBars).toHaveLength(4);
      expect(rowBars.every((b) => b.style.height === "2rem")).toBe(true);
      const { container: text } = render(<Skeleton lines={4} />);
      expect([...text.querySelectorAll<HTMLElement>(".skeleton")]
        .every((b) => b.style.height === "0.9rem")).toBe(true);
    });

    it("is hidden from the accessibility tree — it carries no information", () => {
      const { container } = render(<Skeleton />);
      expect(container.firstElementChild!.getAttribute("aria-hidden")).toBe("true");
    });
  });
});
