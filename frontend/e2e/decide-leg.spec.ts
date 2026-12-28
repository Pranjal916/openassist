/* D1: THE RUN'S STREAM CAN LAND BEFORE THE TAP'S DECISION, and then the second leg runs with nobody following it. The tap's POST and the GET on
 * `/runs/{trace}/stream` leave the browser together; the server reopens the run's topic when it handles the POST, so a GET that gets there first
 * replays the pause and ends. It was seen once on a phone: after "Allow for this task" there was no card for the page it found, for
 * as long as the spec waited. The thread's own reads do not mend it unless one happens to land while the leg is running: a local turn that is
 * paused owns its trace's rows, so the new pause's card is not drawn from them.
 *
 * Here the POST is held in the browser for 1.5 s (the stream always gets there first) and every read of the conversation after the tap answers
 * what it said before it (none can land in the leg), so the second card and then the answer can only come from the leg's own stream. A spec
 * of its own, so the chat journeys are not edited for it. D1 proves the follow alone, with the reads out of the way; D1b below proves what the
 * reads must not do beside it. */
import { expect, test, type Page } from "@playwright/test";
import { ask, expectOnScreen, openChat, shot } from "./helpers";

const ANSWERS = (page: Page) => page.getByText(/answering on the key ending/);

/** THE SHORT CARD'S FACE (the permission-modes design): what, the risk and the Guard's word in sight, the exact call in the one Details fold. A search is
 *  never mode-controlled, so it offers no "Allow for this chat". */
async function expectThreeLines(page: Page) {
  const card = page.getByTestId("approval-card").first();
  await expect(card.getByTestId("approval-what")).toBeVisible();
  await expect(card.getByTestId("approval-risk")).toBeVisible();
  await expect(card.getByTestId("approval-recommendation")).toHaveText(/^Guard: /);
  await expect(card.getByTestId("approval-details")).toBeVisible();
  await expect(card.getByTestId("approval-verbs").getByRole("button", { name: /^Allow for this chat/ })).toHaveCount(0);
}
const PROMPT = "search-then-fetch: journey weather in fernhollow";

test("D1 a tap that reaches the server after the run's stream was opened still brings the next card and the answer", async ({ page }, info) => {
  let tapped = false;
  let before: string | null = null;
  await page.route(/\/api\/v1\/approvals\/\d+\/decide$/, async (route) => {
    tapped = true;
    await new Promise((resolve) => setTimeout(resolve, 1500));
    await route.continue();
  });
  await page.route(/\/api\/v1\/sessions\/[^/?]+$/, async (route) => {
    if (tapped && before !== null && route.request().method() === "GET") {
      await route.fulfill({ status: 200, contentType: "application/json", body: before });
    } else {
      await route.continue();
    }
  });
  await openChat(page);
  await ask(page, PROMPT);
  await expect(page.getByTestId("approval-action").first()).toContainText("search finder for");
  await expectThreeLines(page);
  // What the conversation says while it waits on the first card: the thread's answer to every read from here on.
  const id = /\/chat\/([^/?#]+)/.exec(page.url())?.[1];
  before = await (await page.request.get(`/api/v1/sessions/${id}`)).text();
  await page.getByTestId("approval-verbs").getByRole("button", { name: "Allow for this task T", exact: true }).click();
  // The page it found is its own card, and its verbs are on screen.
  await expect(page.getByTestId("approval-action").first()).toContainText("_found");
  await expect(page.getByTestId("approval-card")).toHaveCount(1);
  await expectOnScreen(page, page.getByTestId("approval-verbs"), "the second card's verb row");
  await shot(page, info, "1-second-card");

  await page.getByTestId("approval-verbs").getByRole("button", { name: "Allow once Y", exact: true }).click();
  await expect(ANSWERS(page).first()).toBeVisible();
  await expect(page.getByTestId("approval-card")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "send" })).toBeVisible();
  await shot(page, info, "2-answered");
});

/* D1b: a read that says the run is running, while this tab waits on its own tap's answer, must not draw the run a second time. D1 freezes the
 * thread's reads on what they said before the tap, so it cannot see this: with the reads left alone the follow's second card has company
 * (the question twice, two "Used 3 tools" turns, two web_fetch cards,
 * "What is running 2"). `watch()` adds a follower for a run it is told is running, and it did not know `resume()` already follows this one.
 *
 * Here the POST is held for 1.5 s, and every read of the conversation while it is held answers `running` (the first of them is the one the tap
 * itself asks for); after the answer the reads are the server's. The turn must be drawn once, with its one card. */
test("D1b a read that says the run is running while the tap is being answered draws no second turn and no second card", async ({ page }, info) => {
  let before: string | null = null;
  let saying: "running" | "real" = "real";
  await page.route(/\/api\/v1\/approvals\/\d+\/decide$/, async (route) => {
    saying = "running";
    await new Promise((resolve) => setTimeout(resolve, 1500));
    const answered = await route.fetch();
    saying = "real";
    await route.fulfill({ response: answered });
  });
  await page.route(/\/api\/v1\/sessions\/[^/?]+$/, async (route) => {
    if (saying === "running" && before !== null && route.request().method() === "GET") {
      const read = JSON.parse(before) as { live?: { state?: string; trace_id?: string } };
      await route.fulfill({ status: 200, contentType: "application/json",
        body: JSON.stringify({ ...read, live: { ...read.live, state: "running" } }) });
    } else {
      await route.continue();
    }
  });
  await openChat(page);
  await ask(page, PROMPT);
  await expect(page.getByTestId("approval-action").first()).toContainText("search finder for");
  await expectThreeLines(page);
  const id = /\/chat\/([^/?#]+)/.exec(page.url())?.[1];
  before = await (await page.request.get(`/api/v1/sessions/${id}`)).text();
  const live = (JSON.parse(before) as { live?: { state?: string; trace_id?: string } }).live;
  expect(live?.state, "the conversation, read while it waits on its first card, says paused").toBe("paused");
  expect(live?.trace_id, "and names the run").toBeTruthy();
  await page.getByTestId("approval-verbs").getByRole("button", { name: "Allow for this task T", exact: true }).click();

  await expect(page.getByTestId("approval-action").first()).toContainText("_found");
  const thread = page.getByRole("log", { name: "conversation" });
  await expect(thread.getByText(PROMPT, { exact: true }), "the question is drawn once: one turn follows the run").toHaveCount(1);
  await expect(page.getByTestId("approval-card")).toHaveCount(1);
  await expectOnScreen(page, page.getByTestId("approval-verbs"), "the second card's verb row");
  await shot(page, info, "1-second-card");

  await page.getByTestId("approval-verbs").getByRole("button", { name: "Allow once Y", exact: true }).click();
  await expect(ANSWERS(page).first()).toBeVisible();
  await expect(page.getByTestId("approval-card")).toHaveCount(0);
  await expect(thread.getByText(PROMPT, { exact: true })).toHaveCount(1);
  await shot(page, info, "2-answered");
});
