/* the chat head (title, when it was last spoken in, Trace) and the answer with no author line, in the real
 * layout engine at both viewports. A spec of its own, so the chat journeys are not edited for every head row. */
import { expect, test, type Page } from "@playwright/test";
import { ask, expectClear, expectOnScreen, isPhone, listIsThePage, openChat, shot } from "./helpers";

const ANSWERS = (page: Page) => page.getByText(/answering on the key ending/);

test("the head says when the conversation was last spoken in and offers Trace, once something is said", async ({ page }, info) => {
  await openChat(page);
  const head = page.locator("section[aria-label='conversation'] > header");
  const title = head.getByRole("heading", { level: 1 });
  await expect(head.getByRole("link", { name: "Trace" }), "no Trace before anything is said").toHaveCount(0);

  await ask(page, "hello on the chain");
  await expect(ANSWERS(page)).toHaveCount(1);
  const trace = head.getByRole("link", { name: "Trace" });
  await expect(trace).toHaveAttribute("href", /\/app\/chat\/[^/?#]+\/trace$/);
  if (isPhone(page)) {
    // The prototype's Trace link is a desk's (`hide-m`); on a phone ⌘K opens the same page.
    await expect(trace, "Trace is not drawn on a phone").toBeHidden();
  } else {
    await expectOnScreen(page, trace, "Trace");
    await expectClear(page, title, trace, "the conversation's title and Trace");
    if (listIsThePage(page)) await expectClear(page, head.getByRole("link", { name: "All chats" }), trace, "the way back and Trace");
  }
  await expect(head.locator("p")).toContainText(/^Today, /);
  await expect(head.getByRole("link", { name: /watch/i }), "Watch is drawn only where a conversation-wide read exists").toHaveCount(0);
  await shot(page, info, "1-head");

  // The answer carries no author line: the receipt under it names the model.
  await expect(page.locator("b", { hasText: /^OpenAssist$/ })).toHaveCount(0);
  await expect(page.getByTestId("receipt").last()).toContainText("stub-large");

  // Trace opens the whole conversation's trace, and that page draws no Chats pane (the prototype's trace pages have none).
  if (!isPhone(page)) {
    await trace.click();
    await expect(page).toHaveURL(/\/app\/chat\/[^/?#]+\/trace$/);
    await expect(page.getByRole("complementary", { name: "Chats" })).toHaveCount(0);
  }
});
