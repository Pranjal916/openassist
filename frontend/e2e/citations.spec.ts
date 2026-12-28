/* CITATIONS AND THE THREAD'S SCROLL, in a real browser at both viewports, against the journey stub's `cite-three:` turn (three read tools in one
 * reply, then an answer citing `[1]` to `[3]` and a `[9]` no result carries): the marks become chips bound to the run's sources, the Sources
 * row and the receipt are on screen as the answer lands, each chip and button opens its own source, a reader pinned to the bottom is not
 * moved by a disclosure they opened, and a reader who scrolled up is not moved by content growing above them. In its own file so the
 * numbered journeys in `journeys.spec.ts` stay contiguous. */
import { expect, test, type Page } from "@playwright/test";
import { ask, chooseMode, expectOnScreen, openChat, shot } from "./helpers";

const ANSWERS = (page: Page) => page.getByText(/answering on the key ending/);

test("C1 the triage turn cites three sources, each chip and each Sources button opens its source, and a number nobody listed stays text", async ({ page }, info) => {
  await openChat(page);
  await ask(page, "cite-three: triage my mail");
  await expect(ANSWERS(page).first()).toBeVisible();

  // Three marks became chips and three sources are listed once each; the [9] no result carried is still the words the model wrote.
  const chips = page.getByTestId("cite");
  await expect(chips).toHaveCount(3);
  // The row and the receipt under it are on screen as the answer lands, with no scroll of ours: the sources arrive after the thread has
  // laid itself out, and a pinned thread has to follow the column as it grows (`scrollAnchor.ts`).
  const row = page.getByTestId("sources");
  await expectOnScreen(page, row, "the Sources row, before any scroll");
  await expectOnScreen(page, page.getByTestId("timeline-toggle").last(), "the answer bar under the Sources row, before any scroll");
  await expect(page.getByTestId("source")).toHaveCount(3);
  // On a coarse pointer the look is the same and the hit area is a thumb's: the row's buttons are 44 px, and the pad above a chip is the chip.
  // The phone project is the coarse one; asserting that, not branching on it, keeps the check from skipping silently.
  const phone = info.project.name === "phone";
  expect(await page.evaluate(() => matchMedia("(pointer: coarse)").matches), "only the phone project is a coarse pointer").toBe(phone);
  if (phone) {
    expect((await page.getByTestId("source").first().boundingBox())!.height).toBeGreaterThanOrEqual(44);
    const chip = (await chips.first().boundingBox())!;
    const hit = await page.evaluate(({ x, y }) => document.elementFromPoint(x, y)?.closest("[data-testid=cite]")?.textContent,
      { x: chip.x + chip.width / 2, y: chip.y - 6 });
    expect(hit).toBe("1");
  }
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-chips-${theme}`);
  }

  // Each chip opens the source bound to its own number: the call it was, what it was asked, what it gave back.
  for (const [i, subject] of ["kim", "marco", "dana"].entries()) {
    await chips.nth(i).scrollIntoViewIfNeeded();
    await chips.nth(i).click();
    const sheet = page.getByTestId("sheet");
    await expect(sheet).toContainText(`Source ${i + 1}`);
    await expect(sheet).toContainText("memory_search");
    await expect(page.getByTestId("source-about")).toHaveText(subject);
    await expectOnScreen(page, sheet.getByRole("button", { name: "Close" }), "the sheet's Close");
    if (i === 1) {
      for (const theme of ["light", "dark"]) {
        await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
        await shot(page, info, `2-source-${theme}`);
      }
    }
    await page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
  }

  // The row's buttons open the same sources.
  await page.getByTestId("source").nth(2).click();
  await expect(page.getByTestId("sheet")).toContainText("Source 3");
  await page.getByTestId("sheet").getByRole("button", { name: "Close" }).click();
  await expect(page.getByTestId("sheet")).toHaveCount(0);

  // A reload draws the same chips from the stored run.
  await page.reload();
  await expect(page.getByTestId("cite")).toHaveCount(3);
  await expect(page.getByTestId("source")).toHaveCount(3);
});

/** Two frames, so a layout the page just changed has been through the thread's observer. */
const settle = (page: Page) => page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));

test("C2 opening the last turn's receipt while pinned to the bottom keeps its control on screen, and a Steps block opened there does too", async ({ page }, info) => {
  await openChat(page);
  await ask(page, "cite-three: triage my mail");
  await expect(ANSWERS(page).first()).toBeVisible();
  await expect(page.getByTestId("source")).toHaveCount(3);

  // The bar's Details button sits at the very bottom of the last turn, so it is tapped while pinned. Growth the reader caused must not
  // carry them to the end of what they opened: the control stays where it was, and the trace's own read landing later does not move it.
  const toggle = page.getByTestId("timeline-toggle").last();
  await expectOnScreen(page, toggle, "Details before it opens");
  await toggle.click();
  await expect(page.getByTestId("trace-inline").last()).toBeVisible();
  await page.waitForTimeout(1500);
  await settle(page);
  await expectOnScreen(page, toggle, "Details after its trace opened and loaded");
  // And a re-render of the chat that brings no new content (a refetch, a clock in the head: here the mode pick, which sets the page's own
  // state) must not follow the column the reader just made taller. The thread follows new content, not commits.
  await chooseMode(page, "Plan");
  await settle(page);
  await page.waitForTimeout(500);
  await expectOnScreen(page, toggle, "Details after the chat re-rendered with nothing new in it");
  await shot(page, info, "1-receipt-open");
  await toggle.click();
  await expect(page.getByTestId("trace-inline")).toHaveCount(0);

  const steps = page.getByTestId("steps").last().getByRole("button").first();
  await steps.scrollIntoViewIfNeeded();
  await steps.click();
  await settle(page);
  await expectOnScreen(page, steps, "the Steps control after it opened");
});

test("C3 content that grows above a reader who scrolled up does not move what they are reading", async ({ page }) => {
  await openChat(page);
  await ask(page, "cite-three: triage my mail");
  await expect(ANSWERS(page).first()).toBeVisible();
  await expect(page.getByTestId("source")).toHaveCount(3);

  // Make the thread tall and take the reader off the bottom (a scroll event is what unpins them), then put 600 px above them.
  const box = page.getByRole("log");
  await box.evaluate((el) => {
    const tall = document.createElement("div");
    tall.style.height = "1500px";
    el.firstElementChild!.appendChild(tall);
    el.scrollTop = 5;
  });
  await page.waitForTimeout(300);
  await box.evaluate((el) => {
    const above = document.createElement("div");
    above.style.height = "600px";
    el.firstElementChild!.insertBefore(above, el.firstElementChild!.firstElementChild);
  });
  await settle(page);

  // The row at the top of the view stays at the top of the view when 90 px more arrive above it: one writer, not two.
  const rowTop = () => page.locator(".turn-row").first().evaluate((el) => el.getBoundingClientRect().top);
  const before = await rowTop();
  await box.evaluate((el) => {
    const row = el.querySelector(".turn-row")!;
    const more = document.createElement("div");
    more.style.height = "90px";
    row.parentElement!.insertBefore(more, row);
  });
  await settle(page);
  const after = await rowTop();
  expect(Math.abs(after - before), `the row moved from ${before} to ${after}`).toBeLessThanOrEqual(1);
});
