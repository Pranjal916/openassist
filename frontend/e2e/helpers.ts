/* What every journey shares: a signed-in page, a way to ask, and the check jsdom cannot make. */
import { expect, type Locator, type Page, type TestInfo } from "@playwright/test";

import { AUTO_CLOSE_UNDER, RAIL_IS_A_BAR_UNDER } from "../src/kernel/shell/columns";

const SHOTS = process.env.UI_JOURNEYS_OUT || "../ui-journeys";

/** The cookie `deploy/ui_journeys.py` signed in with, as the browser would hold it. */
export async function signedIn(page: Page): Promise<void> {
  const [name, ...rest] = (process.env.UI_JOURNEYS_COOKIE || "").split("=");
  await page.context().addCookies([{ name: name!, value: rest.join("="),
    url: process.env.UI_JOURNEYS_URL! }]);
  await typesItsPassword(page);
}

/** A request the journey makes itself, carrying the owner's password as the page would after the owner typed it: for a route that loosens,
 *  which answers `presence_required` to the cookie alone. In the JSON body's `presence_password`, as `api()` sends it. */
export function withOwnersPassword<T extends object>(data: T): T & { presence_password: string } {
  return { ...data, presence_password: process.env.UI_JOURNEYS_PASSWORD ?? "" };
}

const answering = new WeakSet<Page>();
const typedOn = new WeakMap<Page, number>();

/** How many times the password field has shown on this page and been answered. The answer is silent, so a journey that says whether a
 *  step asks reads this before and after it: a labelled plugin read or write is one tap (no field); an install card and a tool set to
 *  Allow show the field. */
export const passwordsTyped = (page: Page): number => typedOn.get(page) ?? 0;

/** THE OWNER TYPES THE PASSWORD WHEN ASKED: a card for a destructive call, an install, a tool set to Allow. Whenever the password field
 *  shows (on a card or in the sheet a page asks through), the journey's own account password is typed and sent, as the owner would. Nothing is
 *  skipped: the server still checks it. `UI_JOURNEYS_PASSWORD` is the password `deploy/ui_journeys.py` made the account with. */
async function typesItsPassword(page: Page): Promise<void> {
  const password = process.env.UI_JOURNEYS_PASSWORD;
  if (!password || answering.has(page)) return;
  answering.add(page);
  const form = page.getByTestId("approval-password").first();
  await page.addLocatorHandler(form, async () => {
    typedOn.set(page, passwordsTyped(page) + 1);
    await form.locator("input[type=password]").fill(password);
    await form.locator("button[type=submit]").click();
  }, { noWaitAfter: true });
}

/** Under this width the Chats pane has closed: `/chat` is the list. */
export const listIsThePage = (page: Page): boolean => page.viewportSize()!.width < AUTO_CLOSE_UNDER;

/** Under the product's phone line (`nav`): the rail is a bar, the prototype hides the model pill and the head's Trace link. Wider than that, up to the Chats pane's line, is a tablet. */
export const isPhone = (page: Page): boolean => page.viewportSize()!.width < RAIL_IS_A_BAR_UNDER;

/** New chat, from wherever the owner stands: the pane's button, or on a phone the list's, one tap back from a thread. */
export async function newChat(page: Page): Promise<void> {
  if (listIsThePage(page) && !(await page.getByRole("button", { name: "New chat" }).isVisible())) {
    await page.getByRole("link", { name: "All chats" }).click();
  }
  await page.getByRole("button", { name: "New chat" }).click();
}

/** A new conversation: `/app/chat` is a fresh chat on a desktop and the list on a phone; New chat heads the Chats list on both, so pressing it
 *  opens a conversation of this journey's own either way. */
export async function openChat(page: Page): Promise<void> {
  await signedIn(page);
  await page.goto("/app/chat");
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page.getByRole("textbox", { name: "message" })).toBeVisible();
}

export async function ask(page: Page, text: string): Promise<void> {
  await page.getByRole("textbox", { name: "message" }).fill(text);
  await page.getByRole("button", { name: "send" }).click();
}

/** The chat's mode, chosen as the owner chooses it (`ModeSeg`): a desk presses its segment under the text; a phone presses the one button that names
 *  the mode, then the choice in the sheet it opens, whose buttons begin with the mode's name and go on with what it asks for. */
export async function chooseMode(page: Page, mode: "Ask" | "Plan" | "Act"): Promise<void> {
  if (isPhone(page)) {
    await page.getByRole("button", { name: /^Mode: / }).click();
    const sheet = page.getByRole("dialog", { name: "Mode" });
    await sheet.getByRole("group", { name: "Mode" }).getByRole("button", { name: new RegExp(`^${mode}`) }).click();
    await expect(sheet).toHaveCount(0);
    await expect(page.getByRole("button", { name: `Mode: ${mode}` })).toBeVisible();
    return;
  }
  const segment = page.getByRole("group", { name: "Mode" }).getByRole("button", { name: mode, exact: true });
  await segment.click();
  await expect(segment).toHaveAttribute("aria-pressed", "true");
}

/** The box once it has stopped moving: a panel that slides in is measured at its resting place, not mid-slide. */
async function settledBox(target: Locator) {
  let last = await target.boundingBox();
  for (let i = 0; i < 30; i++) {
    await target.page().waitForTimeout(100);
    const now = await target.boundingBox();
    if (JSON.stringify(now) === JSON.stringify(last)) return now;
    last = now;
  }
  return last;
}

/** THE CHECK THIS HARNESS EXISTS FOR. The control's box lies inside the viewport, and the pixel at its
 *  centre belongs to it: a box can sit "inside" while a clipping parent or an overlay hides it, and
 *  a box past the clipped edge is exactly what the owner met. */
export async function expectOnScreen(page: Page, target: Locator, what: string): Promise<void> {
  await expect(target, `${what} is rendered`).toBeVisible();
  const box = await settledBox(target);
  const view = page.viewportSize()!;
  expect(box, `${what} has a box`).not.toBeNull();
  const b = box!;
  const inside = b.x >= -0.5 && b.y >= -0.5 && b.x + b.width <= view.width + 0.5
    && b.y + b.height <= view.height + 0.5;
  expect(inside, `${what} is inside ${view.width}x${view.height}: ${JSON.stringify(b)}`).toBe(true);
  const reachable = await target.evaluate((el) => {
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    return !!hit && (el === hit || el.contains(hit));
  });
  expect(reachable, `${what} is not covered or clipped at its centre`).toBe(true);
}

/** Two controls share no pixel. jsdom has no layout, and at 1280 a header once ran its token count
 *  over the model select; the boxes are compared in the browser that draws them. */
export async function expectClear(page: Page, a: Locator, b: Locator, what: string): Promise<void> {
  await expect(a, `${what}: the first is drawn`).toBeVisible();
  await expect(b, `${what}: the second is drawn`).toBeVisible();
  const [x, y] = [await settledBox(a), await settledBox(b)];
  expect(x && y, `${what}: both have a box`).toBeTruthy();
  const apart = x!.x + x!.width <= y!.x + 0.5 || y!.x + y!.width <= x!.x + 0.5
    || x!.y + x!.height <= y!.y + 0.5 || y!.y + y!.height <= x!.y + 0.5;
  expect(apart, `${what} overlap: ${JSON.stringify([x, y])}`).toBe(true);
}

/** `<viewport>-<journey>-<step>.png` under the gitignored screenshots directory. */
export async function shot(page: Page, info: TestInfo, step: string): Promise<void> {
  const journey = info.title.split(" ")[0]!.replace(/\W/g, "");
  await page.screenshot({ path: `${SHOTS}/${info.project.name}-${journey}-${step}.png` });
}

/** The newest answer's receipt: the model the turn names, its calls and where they went. */
export function receipt(page: Page): Locator {
  return page.getByTestId("receipt").last();
}

/** The newest answer's Details button, which opens its trace. */
export function details(page: Page): Locator {
  return page.getByTestId("timeline-toggle").last();
}

/** The door the URL is inside, as this viewport draws it: the rail's link on a desktop, the tab on
 *  a phone, and the More button for a door the tab bar has no room for. `door` is a name prefix,
 *  because Today carries the count of waiting cards in its name. Scoped to the two navs, so a link in the page
 *  that happens to start with the same word is never mistaken for the door. */
export async function expectLit(page: Page, door: string): Promise<void> {
  const nav = page.getByRole("navigation", { name: /^(mission control views|tabs)$/ });
  const link = nav.getByRole("link", { name: new RegExp(`^${door}`) });
  if (await link.count()) await expect(link).toHaveAttribute("aria-current", "page");
  else await expect(nav.getByRole("button", { name: "More" })).toHaveAttribute("aria-current", "page");
}
