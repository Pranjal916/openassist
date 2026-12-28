/* The row of a card that Activity reads as what the call asks, held to the gateway's frame.
 *
 * The gateway puts rows of its own above a call's: the card runs past its box, a line was cut, a send's recipient block, and, where the call's
 * first row is not plain, the call's own `tool(keys)` line. The note on an Activity row is ONE row of the card, and it must be the call's.
 * The words are the gateway's (`gateway/testdata/card-frame.json`, read by its test and by `tests/security/test_card_frame.py`, which pin
 * the Python reader to the same cases); a frontend file may not read that tree, so the cases are spelled here.
 */
import { describe, expect, it } from "vitest";
import { CONTINUES as GATEWAY_CONTINUES, cardHeadline } from "../src/kernel/lib/cardframe";
import { MORNING } from "../src/kernel/lib/morning";
import { leftWords } from "../src/surfaces/chat/Endpoint";

const CONTINUES = "[CONTINUES BELOW: scroll, this card is longer than its box]";   // the gateway's words, spelled again so a change to either is a failure
const SHORTENED = "[SHORTENED CARD: lines marked \"[cut\" are in part]";

describe("the headline of a card is the call's own first row", () => {
  it("is the gateway's row that is lifted off the top", () => expect(GATEWAY_CONTINUES).toBe(CONTINUES));

  const cases: [string, string, string, string][] = [
    ["a command in another script, under the opener", "Bash", "Bash(command)\ncat café.txt", "cat café.txt"],
    ["a padded card: continues, cut and opener", "Bash", `${CONTINUES}\n${SHORTENED}\nBash(command)\n東京 天気\nmore`, "東京 天気"],
    ["a padded plain card", "Bash", `${CONTINUES}\nlist labels\n\n\n`, "list labels"],
    ["a plain command", "Bash", "ls -la", "ls -la"],
    ["a call whose arguments are all blank", "mcp__x__y", "mcp__x__y(x)", "mcp__x__y(x)"],
    ["a natural head over the arguments it names", "mcp__x__y", "mcp__x__y(a, b)\na: 1\nb: 2", "mcp__x__y(a, b)"],
    ["a natural head, padded", "mcp__x__y", `${CONTINUES}\nmcp__x__y(a, b)\na: 1\nb: 2`, "mcp__x__y(a, b)"],
    ["a natural head whose first argument is blank", "mcp__x__y", "mcp__x__y(a, b)\nb: 2", "mcp__x__y(a, b)"],
    ["a send", "send_email", "to sam@example.com\ncc: kim@example.com\nsubject: Hi", "to sam@example.com"],
    ["a send whose recipient block is long", "send_email", `${CONTINUES}\n[goes to: cc, bcc, to (234 rows)]\ncc: kim@example.com\nbcc: x@y.example\nto sam@example.com`, "cc: kim@example.com"],
    ["a command that is itself shaped like the tool line", "Bash", "Bash(command)\nBash(x)", "Bash(x)"],
    ["the words of no arguments", "mcp__x__y", "(no arguments)", "(no arguments)"],
  ];
  for (const [name, tool, card, headline] of cases) {
    it(name, () => expect(cardHeadline(card, tool)).toBe(headline));
  }

  it("skips the frame rows the gateway writes, and no others", () => {
    expect(cardHeadline(`${CONTINUES}\n${SHORTENED}\n[goes to: cc]\nls`, "Bash")).toBe("ls");
    expect(cardHeadline("[something else]\nls", "Bash")).toBe("[something else]");
    expect(cardHeadline(null, "Bash")).toBe("");
  });
});

describe("jargon", () => {
  describe("a card that changed since it was held", () => {
    it("says its words are not the step that was held for you, so it can only be denied", () => {
      expect(MORNING.changed).toBe("The words on this card are not the step that was held for you, so it can only be denied.");
      expect(MORNING.changed).not.toMatch(/safety check kept/);
    });
  });

  describe("a call that left through an endpoint the owner typed", () => {
    const custom = { slug: "custom", name: "Custom OpenAI-compatible endpoint", base_url: "http://host.docker.internal:4000/v1" };

    it("says it went through your own endpoint, with the vendor when the model names one", () => {
      expect(leftWords("custom", custom, "claude")).toBe("a cloud model, via your own endpoint");
      expect(leftWords("custom", custom, "poolside/laguna-xs-2.1")).toBe("poolside, via your own endpoint");
    });

    it("still names a router by its own name", () => {
      const router = { slug: "freellmapi", name: "FreeLLMAPI (free models, one endpoint)", base_url: "http://host.docker.internal:3001/v1" };
      expect(leftWords("freellmapi", router, "poolside/x")).toBe("poolside, via FreeLLMAPI");
    });
  });
});
