/* THE RECEIPT under an answer: a turn that used Gmail and a local plugin names both, in both themes, at both viewports.
 * The conversation is the stored one the page reads (`GET /sessions/{id}` with the spans `work_by_trace` serves), because the stub model
 * cannot start a plugin's room; a proof with a real Gmail needs a real model. */
import { expect, test } from "@playwright/test";
import { expectOnScreen, shot, signedIn } from "./helpers";

const GMAIL = "mcp__google-workspace__search_gmail_messages";
const FILES = "mcp__filesystem__read_text_file";
const T0 = Date.now() - 60_000;

const span = (over: Record<string, unknown>) => ({
  parent_id: null, tokens_in: 0, tokens_out: 0, cache_read: 0, cost: 0, allowed: 1, status: "ok", latency_ms: 40, ...over,
});
const STORED = {
  id: "rcpt-1", title: "Morning triage",
  messages: [
    { id: 1, seq: 0, role: "user", content: "What came in overnight, and what is in my notes?", created_ms: T0, parent_id: null },
    { id: 2, seq: 1, role: "assistant", content: "Three mails need a reply, and your notes mention the booking.", created_ms: T0 + 4000,
      parent_id: 1, trace_id: "t-rcpt", status: "ok", took_ms: 4200,
      work: [
        span({ kind: "model_call", span_id: "m1", provider: "custom", model: "stub-large", tokens_in: 120, tokens_out: 40, cost: 0.004, ts: T0 + 500 }),
        span({ kind: "tool_call", span_id: "c1", tool: GMAIL, hosts: ["gmail.googleapis.com", "www.googleapis.com"], ts: T0 + 1500 }),
        span({ kind: "tool_call", span_id: "c2", tool: FILES, hosts: [], ts: T0 + 2500 }),
        span({ kind: "tool_call", span_id: "c3", tool: "memory_search", ts: T0 + 3000 }),
      ] },
  ],
};

test("the receipt names the hosts a turn left and the ones that stayed, in both themes", async ({ page }, info) => {
  await signedIn(page);
  await page.route(/\/api\/v1\/sessions\/rcpt-1$/, (route) => route.fulfill({ json: STORED }));
  await page.goto("/app/chat/rcpt-1");

  const receipt = page.getByTestId("receipt");
  await expectOnScreen(page, receipt, "the receipt");
  await expect(page.getByTestId("receipt-calls")).toHaveText("3 calls");
  await expect(page.getByTestId("receipt-left")).toContainText("gmail.googleapis.com, www.googleapis.com");
  await expect(page.getByTestId("receipt-stayed")).toHaveText("Stayed on this machine: filesystem");
  // A built-in tool is named nowhere: the line says only what the rows claim.
  await expect(receipt).not.toContainText("memory_search");

  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await expect(receipt).toBeVisible();
    await shot(page, info, `1-${theme}`);
  }

  // At 1280 as well as the project's own width.
  if (info.project.name === "desktop") {
    await page.setViewportSize({ width: 1280, height: 800 });
    await expectOnScreen(page, receipt, "the receipt at 1280");
    await shot(page, info, "2-1280-dark");
    await page.evaluate(() => { document.documentElement.dataset.theme = "light"; });
    await shot(page, info, "2-1280-light");
  }
});
