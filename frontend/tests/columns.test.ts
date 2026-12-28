/* The layout solver, without a browser.
 *
 * The property worth testing here is not "the numbers add up" — it is the CONCESSION ORDER.
 * When there is not enough room exactly one thing gives, and which thing it is decides
 * whether a panel arriving on screen can take away a preference somebody set.
 */
import { describe, expect, it } from "vitest";

import { TOKENS_CSS } from "./fixtures/tokens";

import { CONTENT_MAX, CONTENT_MIN, INSPECTOR_FROM, INSPECTOR_MAX, INSPECTOR_W, LIST_MAX, LIST_MIN,
         RAIL_IS_A_BAR_UNDER, RAIL_MAX, RAIL_MIN, RAIL_W, STUB_W, computeColumns } from "../src/kernel/shell/columns";

const room = { width: 280, open: true };

describe("the rail's width is the rail's, in both files", () => {
  it("matches the class the rail actually renders", () => {
    /* THIS IS WHY THE TEST EXISTS. `RAIL_W` said 80 for as long as the rail rendered a
       168px row, so eighty-eight pixels the rail was occupying were handed to the
       concession chain a second time: the list conceded later than it should and the
       content column's floor was short of the floor it claims. Nothing looked wrong,
       because the columns still added up on screen — the arithmetic simply believed a
       different screen. A number that must equal a class is a number that has to be read
       from the class. */
    const rem = /--rail-w:\s*([\d.]+)rem/.exec(TOKENS_CSS);
    expect(rem, "tokens.css no longer declares --rail-w in rem").not.toBeNull();
    expect(Number(rem![1]) * 16).toBe(RAIL_W);
  });
});

describe("the inspector is spent out of the surplus, never out of the list", () => {
  it("stands at the reference width, which is what the reference width means", () => {
    /* The design names 1280 as the layout everything in it fits into — rail, content,
       inspector. At the old 280px list default it did not: the content column landed under
       its own floor and the inspector folded on the exact screen the design draws it as a
       column. */
    const reference = computeColumns(INSPECTOR_FROM, { width: 236, open: true,
                                                       inspector: true });
    expect(reference.inspector).toBe(INSPECTOR_W);
    expect(reference.content).toBeGreaterThanOrEqual(CONTENT_MIN);
  });

  it("gives the phone back the width the rail is not using", () => {
    /* Under the `nav` breakpoint the rail is gone. The solver subtracted its width anyway —
       over half of a 390px screen, spent on arithmetic about a column that is not there. */
    const phone = computeColumns(390, { width: 236, open: true, stub: true,
                                        inspector: true });
    expect(phone.rail).toBe(0);
    expect(phone.stub + phone.content).toBe(390);
    expect(390).toBeLessThan(RAIL_IS_A_BAR_UNDER);
  });

  it("appears when the room can afford it beside the list and the content floor", () => {
    /* 1440 rather than 2560: above the content column's measure ceiling
       the inspector grows into the surplus, which is a rule of its own and is pinned in
       its own block below. This one is about the inspector APPEARING, so it asks at a
       width where the answer is still the design's drawn 290. */
    const wide = computeColumns(1440, { ...room, inspector: true });
    expect(wide.inspector).toBe(INSPECTOR_W);
    expect(wide.list).toBe(280);
    expect(wide.rail + wide.list + wide.inspector + wide.content).toBe(1440);
  });

  it("folds rather than closing a conversation list somebody opened", () => {
    /* The order is the policy. Solving the inspector first would let a column nobody asked
       to open take away a preference somebody set — a panel arriving and shutting a list,
       which is what every layout that has ever annoyed a reader has in common. */
    const tight = computeColumns(RAIL_W + 280 + CONTENT_MIN + 100,
                                 { width: 280, open: true, inspector: true });
    expect(tight.list).toBe(280);
    expect(tight.inspector).toBe(0);
  });

  it("is a column only at the reference width and above", () => {
    const below = computeColumns(INSPECTOR_FROM - 1,
                                 { width: 280, open: false, inspector: true });
    expect(below.inspector).toBe(0);
  });

  it("reserves nothing on a screen that claimed none", () => {
    const unclaimed = computeColumns(2560, { ...room, inspector: false });
    expect(unclaimed.inspector).toBe(0);
    expect(unclaimed.content).toBe(2560 - RAIL_W - 280);
  });

  it("leaves the closed pane's stub alone", () => {
    /* The stub is what is left of the list when the list is shut, and it is reserved before
       anything negotiates. An inspector that ate it would drop the one fact a collapsed
       chat pane exists to carry: whether anything is running. */
    const shut = computeColumns(1440, { width: 280, open: false, stub: true,
                                        inspector: true });
    expect(shut.stub).toBe(STUB_W);
    expect(shut.list).toBe(0);
    expect(shut.inspector).toBe(INSPECTOR_W);
  });

  it("never takes the content column below its floor", () => {
    for (let viewport = 900; viewport <= 3840; viewport += 7) {
      for (const open of [true, false]) {
        const out = computeColumns(viewport, { width: 460, open, stub: true,
                                               inspector: true });
        if (out.inspector > 0) expect(out.content).toBeGreaterThanOrEqual(CONTENT_MIN);
        if (out.list > 0) expect(out.list).toBeGreaterThanOrEqual(LIST_MIN);
        expect(out.rail + out.list + out.stub + out.inspector + out.content)
          .toBe(viewport);
      }
    }
  });
});

describe("above the measure ceiling the inspector takes the surplus, then the gutters do", () => {
  const wide = (viewport: number) =>
    computeColumns(viewport, { width: 236, open: true, inspector: true });

  it("holds the number the stylesheet holds", () => {
    /* `CONTENT_MAX` and `--measure-max` are one number in two files, which is the shape
       `RAIL_W` got wrong for a whole era. Read from the stylesheet rather than restated,
       so a change to the token that forgets the solver fails here instead of on screen. */
    const rem = /--measure-max:\s*([\d.]+)rem/.exec(TOKENS_CSS);
    expect(rem, "tokens.css no longer declares --measure-max in rem").not.toBeNull();
    expect(Number(rem![1]) * 16).toBe(CONTENT_MAX);
  });

  it("leaves every width below the ceiling exactly as it was", () => {
    // The reference layout and the widths around it are what the whole solver was tuned
    // against; a rule about very wide screens that moved them would be a regression
    // wearing a fix. 1440 is the width every board in the pack was drawn at.
    expect(wide(INSPECTOR_FROM).inspector).toBe(INSPECTOR_W);
    expect(wide(1440).inspector).toBe(INSPECTOR_W);
  });

  it("grows the inspector before it makes a gutter", () => {
    /* #51, #75, #89 and #99 are one defect recorded four times: at 2560 the extra width
       became gutters while the inspector stayed at 290, which is the design's own sentence
       applied in the wrong order. */
    expect(wide(2560).inspector).toBeGreaterThan(INSPECTOR_W);
    expect(wide(2560).inspector).toBeLessThanOrEqual(INSPECTOR_MAX);
  });

  it("stops at the ceiling rather than growing forever", () => {
    // Past this the design's answer is a SECOND panel, not a wider one. An inspector that
    // grew without bound would be a 900px column of facts nobody asked to read.
    expect(wide(3840).inspector).toBe(INSPECTOR_MAX);
  });

  it("never spends the growth out of the content column's floor", () => {
    // The concession order is the property this file exists to protect: the inspector is
    // spent out of a SURPLUS, so a rule that lets it grow must not create a case where it
    // takes the content column below the floor it claims.
    for (const viewport of [1280, 1440, 1600, 1800, 2000, 2560, 3840]) {
      expect(wide(viewport).content).toBeGreaterThanOrEqual(CONTENT_MIN);
    }
  });
});

describe("the dragged widths: wishes the solver still decides", () => {
  it("takes the rail's dragged width, clamped to 200–320, and never on a phone", () => {
    expect(computeColumns(1440, { ...room, rail: 300 }).rail).toBe(300);
    expect(computeColumns(1440, { ...room, rail: 90 }).rail).toBe(RAIL_MIN);
    expect(computeColumns(1440, { ...room, rail: 900 }).rail).toBe(RAIL_MAX);
    expect(computeColumns(1440, room).rail, "no wish is the token's width").toBe(RAIL_W);
    expect(computeColumns(700, { ...room, rail: 300 }).rail).toBe(0);
  });

  it("clamps the list's wish to 220–460 and gives the content column what a wider rail takes", () => {
    expect(computeColumns(1600, { ...room, width: 999 }).list).toBe(LIST_MAX);
    expect(computeColumns(1600, { ...room, width: 10 }).list).toBe(LIST_MIN);
    const wide = computeColumns(1600, { ...room, rail: 320 });
    const plain = computeColumns(1600, room);
    expect(wide.content).toBe(plain.content - (320 - RAIL_W));
  });

  it("returns exactly the saved layout after the window narrows and widens again", () => {
    const prefs = { width: 420, open: true, rail: 300 };
    const before = computeColumns(1600, prefs);
    expect(computeColumns(900, prefs).list, "the pane closes on a narrow window").toBe(0);
    expect(computeColumns(1600, prefs)).toEqual(before);
    expect(before.list).toBe(420);
  });
});
