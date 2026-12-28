/* The markdown renderer's XSS suite: the list of disguises `src/kernel/ui/Markdown.tsx` has to survive.
 *
 * The renderer turns UNTRUSTED text -- model output, note bodies, tool arguments -- into things
 * on a screen. It fails silently in two ways. A markdown link, `[text](url)`, hands it a URL it
 * did not choose, and a scheme that reaches an `href` unfiltered makes inert text an action the
 * moment someone clicks it: every dangerous case below is a scheme (or a disguise of one) that
 * `safeHref()` must refuse. And a raw `<script>` or `<img onerror>` typed into a note must reach
 * the screen as characters, never as markup.
 *
 * Each case is checked twice, on the REAL component, never a copy of it:
 *   - the element tree `Markdown` returns, walked the way React collapses it into DOM (fragments
 *     contribute no node, function components are called, a string child is a text node), so a
 *     `dangerouslySetInnerHTML` prop is seen as the prop it is;
 *   - the DOM React builds from it in jsdom, so what a browser would be handed is looked at too.
 * A source scan at the bottom holds the sinks whose mere presence is the defect.
 *
 * A security test nobody has seen fail is one nobody should trust: weakening `safeHref` (no
 * allow-list; a `javascript:` blocklist; `includes("#/")` for the anchored route pattern; a deny-list of `#//` for the route allow-list),
 * routing a fence body through `inline()`, a `fences[info]` lookup without the own-property
 * check, dropping `rel`, and adding `dangerouslySetInnerHTML` to a paragraph each turn a case
 * below red.
 */
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { fireEvent, render } from "@testing-library/react";
import { Fragment, isValidElement, type ReactNode } from "react";
import { Link, MemoryRouter, useLocation } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { Markdown } from "../src/kernel/ui/Markdown";

const SRC = join(dirname(fileURLToPath(import.meta.url)), "..", "src");
const COMPONENT = join(SRC, "kernel", "ui", "Markdown.tsx");

/* ------------------------------------------------------------ the element-tree walk ---- */

type El = {
  type: "el";
  tag: string;
  className: string;
  text: string;
  children: Tree[];
  href?: unknown;
  target?: unknown;
  rel?: unknown;
  src?: unknown;
  dangerouslySetInnerHTML?: unknown;
  router?: true;
};
type Tree = { type: "text"; text: string } | El;

function textOf(nodes: Tree[]): string {
  return nodes.map((n) => (n.type === "text" ? n.text : textOf(n.children))).join("");
}

/* Collapse what `Markdown` returns the way React collapses it into DOM. `react-router-dom`'s
   `<Link to>` renders `<a href={to}>` and sets no target; it is reported as such, marked
   `router`, so a link that skipped it and became a bare anchor is seen. Anything this walk
   does not understand throws rather than being skipped, so it cannot pass by not looking. */
function push(out: Tree[], child: unknown): void {
  if (child === null || child === undefined || typeof child === "boolean") return;
  if (Array.isArray(child)) {
    child.forEach((c) => push(out, c));
    return;
  }
  if (typeof child === "string" || typeof child === "number") {
    out.push({ type: "text", text: String(child) });
    return;
  }
  if (!isValidElement(child)) throw new Error("unexpected child: " + String(child));
  const type: unknown = child.type;
  let props = child.props as Record<string, unknown>;
  if (type === Fragment) {
    push(out, props.children);
    return;
  }
  let tag: string;
  if (type === Link) {
    const { to, children, ...rest } = props;
    props = { href: to, ...rest, children, "data-router-link": "yes" };
    tag = "a";
  } else if (typeof type === "function") {
    push(out, (type as (p: unknown) => ReactNode)(props));
    return;
  } else if (typeof type === "string") {
    tag = type;
  } else {
    throw new Error("unexpected element type: " + String(type));
  }
  const kids: Tree[] = [];
  push(kids, props.children);
  const node: El = {
    type: "el",
    tag: tag.toUpperCase(),
    className: String(props.className ?? "").replace(/\s+/g, " ").trim(),
    text: textOf(kids),
    children: kids,
  };
  /* Anything that could carry a URL or raw markup is reported, present or not. */
  for (const attr of ["href", "target", "rel", "src", "dangerouslySetInnerHTML"] as const) {
    if (props[attr] !== undefined) node[attr] = props[attr];
  }
  if (props["data-router-link"]) node.router = true;
  out.push(node);
}

type Root = { children: Tree[]; text: string };

function walk(element: ReactNode): Root {
  const children: Tree[] = [];
  push(children, element);
  return { children, text: textOf(children) };
}

function treeOf(markdown: string | null): Root {
  return walk(<Markdown source={markdown as string} />);
}

function findTags(nodes: Tree[], tag: string, out: El[] = []): El[] {
  for (const n of nodes) {
    if (n.type !== "el") continue;
    if (n.tag === tag) out.push(n);
    findTags(n.children, tag, out);
  }
  return out;
}

/* Nodes that were handed raw markup. Counted on the tree, so a sink introduced in a way the
   source scan below does not spell still shows up as an element given markup, not children. */
function findSinks(nodes: Tree[], out: string[] = []): string[] {
  for (const n of nodes) {
    if (n.type !== "el") continue;
    if (n.dangerouslySetInnerHTML !== undefined) out.push(n.tag);
    findSinks(n.children, out);
  }
  return out;
}

function probe(markdown: string) {
  const root = treeOf(markdown);
  const anchors = findTags(root.children, "A");
  const first = anchors[0];
  return {
    aCount: anchors.length,
    scriptCount: findTags(root.children, "SCRIPT").length,
    imgCount: findTags(root.children, "IMG").length,
    sinks: findSinks(root.children),
    text: root.text,
    firstHref: first ? (first.href ?? null) : null,
    firstTarget: first ? (first.target ?? null) : null,
    firstRel: first ? (first.rel ?? null) : null,
    firstRouter: first ? !!first.router : false,
  };
}

/* The same string, rendered into jsdom under a router, as a browser would be handed it. */
function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>;
}

function dom(markdown: string) {
  return render(
    <MemoryRouter initialEntries={["/start"]}>
      <Markdown source={markdown} />
      <Where />
    </MemoryRouter>,
  );
}

/* A dangerous scheme under any of the whitespace and control characters a browser strips
   from a URL before it dispatches it. */
const LIVE_SCHEME = /^[\u0000- ]*(javascript|data|vbscript):/i;

function assertNothingLiveInTheDom(container: HTMLElement, name: string) {
  expect(container.querySelectorAll("script").length, `${name}: a <script> is in the DOM`).toBe(0);
  expect(container.querySelectorAll("img").length, `${name}: an <img> is in the DOM`).toBe(0);
  for (const el of Array.from(container.querySelectorAll("*"))) {
    for (const attr of Array.from(el.attributes)) {
      expect(attr.name.startsWith("on"), `${name}: <${el.tagName}> carries ${attr.name}`).toBe(false);
      if (attr.name === "href" || attr.name === "src") {
        expect(LIVE_SCHEME.test(attr.value), `${name}: ${attr.name}="${attr.value}" is live`).toBe(false);
      }
    }
  }
}

/* --------------------------------------------------------------------- the XSS suite ---- */

/* (name, markdown, text that must survive as inert text) */
const DANGEROUS_CASES = [
  // ---- carried over from the vanilla suite, unchanged ----
  ["javascript-scheme", "[click](javascript:alert(1))", "click"],
  ["javascript-scheme-mixed-case", "[click](JaVaScRiPt:alert(1))", "click"],
  ["javascript-scheme-leading-space", "[click](  javascript:alert(1))", "click"],
  ["raw-script-tag", "<script>alert(1)</script>", "<script>alert(1)</script>"],
  ["raw-img-onerror", "<img src=x onerror=alert(1)>", "<img src=x onerror=alert(1)>"],
  ["fenced-code-with-link-and-script",
    "```\n[link](javascript:x)\n<script>alert(1)</script>\n```",
    "[link](javascript:x)"],
  // The case above cannot fail while `safeHref` works -- a `javascript:` link is rejected whether
  // or not the fence was parsed -- so "a fence stays literal" was asserted by nothing. This one
  // uses an ALLOWED link and real emphasis, so the only way the assertions hold is if the body
  // was never parsed at all.
  ["fenced-code-stays-literal",
    "```\n[link](https://example.com) **bold**\n```",
    "[link](https://example.com) **bold**"],
  // ---- added when the suite was retargeted at Markdown.tsx ----
  // A data: URL is a document the browser will happily run script inside.
  ["data-uri-html", "[click](data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==)",
    "click"],
  ["vbscript-scheme", "[click](vbscript:msgbox(1))", "click"],
  // The `#/` branch must test the START of the URL, not contain it: relaxing `startsWith("#/")`
  // to `includes("#/")` hands `javascript:alert#/runs/abc` to an href. (No parentheses in the
  // payload on purpose: the link regex's `[^)]*` stops the URL at the first `)`.)
  ["javascript-scheme-with-a-route-glued-on", "[click](javascript:alert#/runs/abc)",
    "click"],
  // A tab inside the scheme: browsers strip whitespace out of a URL before dispatching it, so
  // `java<TAB>script:` runs. The allow-list's `^` anchor is what stops it here.
  ["javascript-scheme-embedded-tab", "[click](java\tscript:alert(1))", "click"],
  // Entity-encoded colon. Nothing decodes entities on this path -- the day something does, this
  // case is the one that notices.
  ["javascript-scheme-entity-colon", "[click](javascript&#58;alert(1))", "click"],
  // Inline code is matched before links, so a payload inside backticks stays literal.
  ["inline-code-wrapping-a-payload", "`[x](javascript:y)`", "[x](javascript:y)"],
  // The table path renders every cell through inline(): a second front door to the same link parser.
  ["script-inside-a-table-cell",
    "| A | B |\n| --- | --- |\n| <script>alert(1)</script> | [x](javascript:1) |",
    "<script>alert(1)</script>"],
  // And the blockquote path, likewise.
  ["javascript-link-inside-a-blockquote", "> [click](javascript:alert(1))", "click"],
  // A nested item's words and its body are a third door: `listItem` hands the words to inline() and what stands under them to blockLines, one
  // level deeper. A route that is secretly off origin is refused there as at the top, and a fence under an item is still never parsed.
  ["javascript-link-in-a-nested-item", "- outer\n  - [click](javascript:alert(1))", "click"],
  ["off-origin-route-in-a-nested-item", "- outer\n  - [click](#//evil.com)", "click"],
  ["fence-under-an-item-stays-literal", "- outer\n  ```\n  [link](https://example.com) **bold**\n  ```", "[link](https://example.com) **bold**"],
];

describe("dangerous input never becomes a link, a script or an image", () => {
  it("has its table", () => {
    // A suite that iterates an empty table passes without checking anything.
    expect(DANGEROUS_CASES.length).toBeGreaterThanOrEqual(15);
  });

  it.each(DANGEROUS_CASES)("%s", (name, markdown, textNeedle) => {
    const result = probe(markdown);
    expect(result.aCount, `${name}: an <a> was produced from an unsafe URL`).toBe(0);
    expect(result.scriptCount, `${name}: a <script> element exists in the tree`).toBe(0);
    expect(result.imgCount, `${name}: an <img> element exists in the tree`).toBe(0);
    expect(result.sinks, `${name}: untrusted text was handed to the DOM as HTML`).toEqual([]);
    // The text has to still be there, or "safe" is indistinguishable from "silently ate the
    // user's input".
    expect(result.text, `${name}: the source text did not survive as text`).toContain(textNeedle);

    const { container } = dom(markdown);
    expect(container.querySelectorAll("a").length, `${name}: the DOM has an <a>`).toBe(0);
    assertNothingLiveInTheDom(container, name);
    expect(container.textContent, `${name}: the source text did not reach the DOM as text`).toContain(
      textNeedle,
    );
  });
});

/* (name, markdown, href, expect_blank, rel_needle) */
const SAFE_CASES = [
  ["https-link", "[ok](https://example.com)", "https://example.com", true, "noopener"],
  ["http-link", "[ok](http://example.com/x)", "http://example.com/x", true, "noopener"],
  ["uppercase-scheme", "[ok](HTTPS://example.com)", "HTTPS://example.com", true, "noopener"],
  // The hash route's href is `/runs/abc`, not `#/runs/abc` -- see the test below.
  ["hash-route", "[route](#/runs/abc)", "/runs/abc", false, null],
] as const;

describe("safe input still produces a real link", () => {
  // Rejecting every dangerous scheme is worthless if the fix also breaks the two schemes chat
  // needs: an external citation and our own routes. A route must not get `target=_blank`, which
  // would open our own app in a second tab with no bearer in it.
  it("has its table", () => {
    expect(SAFE_CASES.length).toBeGreaterThanOrEqual(4);
  });

  it.each(SAFE_CASES)("%s", (name, markdown, href, expectBlank, relNeedle) => {
    const result = probe(markdown);
    expect(result.aCount, `${name}: expected exactly one <a>`).toBe(1);
    expect(result.firstHref).toBe(href);
    if (expectBlank) {
      expect(result.firstTarget).toBe("_blank");
      expect(String(result.firstRel ?? "")).toContain(relNeedle);
      // target=_blank without noreferrer leaks the referrer to a URL the model chose.
      expect(String(result.firstRel ?? "")).toContain("noreferrer");
    } else {
      expect(result.firstTarget ?? null, `${name}: routes must not get target=_blank`).toBeNull();
      expect(result.firstRouter, `${name}: an internal route must go through <Link>`).toBe(true);
    }

    const { container, getByTestId } = dom(markdown);
    const anchors = Array.from(container.querySelectorAll("a"));
    expect(anchors.length).toBe(1);
    const a = anchors[0]!;
    expect(a.getAttribute("href")).toBe(href);
    if (expectBlank) {
      expect(a.getAttribute("target")).toBe("_blank");
      expect(a.getAttribute("rel")).toContain("noreferrer");
    } else {
      expect(a.getAttribute("target")).toBeNull();
      // A route is a client-side navigation: a bare anchor would be a full page reload.
      fireEvent.click(a);
      expect(getByTestId("where").textContent).toBe(href);
    }
  });
});

describe("routes", () => {
  it("a #/ route still links to the same view after the port", () => {
    // `md.js` set `href="#/runs/abc"` because the vanilla shell routed on `location.hash`.
    // `Markdown.tsx` keeps `#/` on the allow-list -- briefings and proposals written by code
    // that predates the router still emit it -- but hands `<Link>` the path with the hash
    // stripped. Left as `#/runs/abc` it resolves to the current page under BrowserRouter: a
    // link that silently does nothing.
    expect(probe("[route](#/runs/abc)").firstHref).toBe("/runs/abc");
  });

  /* Judged by WHERE THE LINK GOES, not by how it is spelled: each href is resolved against the console's address the way a browser
     resolves it (WHATWG URL reads `\` as `/`, and drops a tab or a newline), and a link that lands on another origin must open in a new
     tab with no opener and no referrer. `#/\evil.com` passed a "does not start with //" check and replaced the console tab (H14). */
  const CONSOLE = "http://console.test/app/chat";
  it.each([
    "#//evil.com", "#/\\evil.com", "#/\\\\evil.com", "#/\\/evil.com", "#/\t/evil.com", "#/%09/evil.com",
    "#/%2F%2Fevil.com", "#/%5Cevil.com", "#/@evil.com", "#/.//evil.com", "#/ //evil.com",
  ])("a route that is secretly off origin never takes the console tab off it: %j", (url) => {
    const hrefs = [String(probe(`[click](${url})`).firstHref ?? "")];
    const { container } = dom(`[click](${url})`);
    for (const a of Array.from(container.querySelectorAll("a"))) {
      const href = a.getAttribute("href") ?? "";
      hrefs.push(href);
      if (new URL(href, CONSOLE).origin !== new URL(CONSOLE).origin) {
        expect(a.getAttribute("target"), `${href} leaves the console in its own tab`).toBe("_blank");
        expect(a.getAttribute("rel")).toContain("noopener");
        expect(a.getAttribute("rel")).toContain("noreferrer");
      }
    }
    for (const href of hrefs.filter(Boolean)) {
      expect(new URL(href, CONSOLE).origin, `${url} became ${href}`).toBe(new URL(CONSOLE).origin);
    }
  });

  it("a plain route of ours, with a query, is still a link", () => {
    expect(probe("[s](#/settings?tab=models&x=1)").firstHref).toBe("/settings?tab=models&x=1");
    expect(probe("[r](#/runs/run-1.2_x~y%20z)").firstHref).toBe("/runs/run-1.2_x~y%20z");
  });
});

/* ------------------------------------------------------ never throws on malformed input ---- */

const MALFORMED_CASES = [
  ["unclosed-fence", "```python\nprint('hi')\n"],
  ["unclosed-bold", "some text **bold that never closes"],
  ["table-mismatched-columns", "| A | B | C |\n| --- | --- |\n| 1 | 2 | 3 | 4 |"],
  ["empty-string", ""],
  ["five-thousand-hashes", "#".repeat(5000)],
  // `source` is typed `string` and arrives from the API, where `null` is a body a briefing can
  // really have. TypeScript cannot stop that; the `?? ""` in blocks() is what does.
  ["null-source", null],
] as const;

describe("malformed input never throws", () => {
  // render() feeds a React subtree. A throw during render unmounts the whole tree to the
  // nearest error boundary, so one malformed note takes down whatever view was showing it.
  it("has its table", () => {
    expect(MALFORMED_CASES.length).toBeGreaterThanOrEqual(6);
  });

  it.each(MALFORMED_CASES)("%s", (name, markdown) => {
    let root: Root | undefined;
    expect(() => {
      root = treeOf(markdown);
    }, `${name}: render() raised`).not.toThrow();
    expect(root && Array.isArray(root.children), `${name}: render() did not return a tree`).toBe(true);
    expect(() => render(<MemoryRouter><Markdown source={markdown as string} /></MemoryRouter>)).not.toThrow();
  });
});

/* ------------------------------------------------------------- named fence renderers ---- */

describe("named fences", () => {
  // A view may hand `Markdown` renderers for named fence info strings -- chat registers `chart`.
  // The security one: the info string is untrusted text used as an object key, so the lookup
  // must be an own-property check. ` ```constructor ` names a real property of every plain
  // object's prototype -- a naive `fences[info]` finds `Object`'s constructor, a FUNCTION, and
  // the renderer would call it as a component with untrusted props.
  const ChartStub = ({ body }: { body: string }) => <div className="chart-stub">{body}</div>;

  it("a named fence reaches only its registered renderer", () => {
    const doc = [
      "```chart",
      '{"title": "spend", "x": ["a"], "series": []}',
      "```",
      "",
      "```python",
      "print('hi')",
      "```",
      "",
      "```constructor",
      "payload",
      "```",
    ].join("\n");
    const root = walk(<Markdown source={doc} fences={{ chart: ChartStub }} />);
    const stubs = root.children.filter((c) => c.type === "el" && c.className === "chart-stub");
    expect(stubs.length).toBe(1);
    expect(stubs[0]!.type === "el" && stubs[0]!.text).toBe('{"title": "spend", "x": ["a"], "series": []}');
    // python AND constructor both fall to <pre>: one because it is unregistered, one because
    // the prototype chain is not a registry.
    expect(findTags(root.children, "PRE").length).toBe(2);
  });

  it("without a fences map every info string is a code block", () => {
    // The default is the old behaviour: briefings, notes and docs call `<Markdown source>` with
    // no fences map, and a ` ```chart ` block there must stay a code sample.
    const root = treeOf('```chart\n{"x": ["a"], "series": []}\n```');
    expect(root.children.map((c) => (c.type === "el" ? c.tag : "#text"))).toEqual(["PRE"]);
    expect(root.children[0]!.type === "el" && root.children[0]!.text).toBe('{"x": ["a"], "series": []}');
  });
});

/* ------------------------------------------------------------------ static source lint ---- */

function sources(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) sources(path, out);
    else if (/\.(ts|tsx|css)$/.test(entry.name)) out.push(path);
  }
  return out.sort();
}

/* Comments out first: `Markdown.tsx`'s own header names `dangerouslySetInnerHTML` in the sentence
   explaining that it does not use it, and a lint that fires on that sentence teaches the
   codebase to stop writing down its reasons. */
function stripComments(text: string): string {
  return text.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
}

/* `dangerouslySetInnerHTML` is the one attribute that turns a string back into markup, and the
   rest are the DOM sinks that do the same. `eval` and `new Function` are here because a renderer
   that can evaluate a string it was handed does not need an `href` to be dangerous. */
const FORBIDDEN_SINKS = [
  ["dangerouslySetInnerHTML", /dangerouslySetInnerHTML/],
  ["innerHTML", /\binnerHTML\b/],
  ["outerHTML", /\bouterHTML\b/],
  ["insertAdjacentHTML", /\binsertAdjacentHTML\b/],
  ["document.write", /document\s*\.\s*write\b/],
  ["eval", /\beval\s*\(/],
  ["new Function", /\bnew\s+Function\s*\(/],
] as const;

describe("static source lint", () => {
  it("the renderer has no forbidden DOM sinks", () => {
    // The hard constraint is that the renderer has no markup path AT ALL, and for that class of
    // rule presence IS the defect. It is the complement of the behavioural suite above.
    const code = stripComments(readFileSync(COMPONENT, "utf-8"));
    expect(code).toContain("function safeHref(");
    for (const [name, pattern] of FORBIDDEN_SINKS) {
      expect(pattern.test(code), `Markdown.tsx uses ${name}`).toBe(false);
    }
  });

  it("no frontend source writes raw markup", () => {
    // Model output, note bodies and tool arguments are DATA. React escapes by construction, so
    // the only way back to the old hole is this one attribute.
    const files = sources(SRC);
    expect(files.length).toBeGreaterThan(50);
    const offenders = files
      .filter((p) => stripComments(readFileSync(p, "utf-8")).includes("dangerouslySetInnerHTML"))
      .map((p) => p.slice(SRC.length + 1));
    expect(offenders, "these write raw markup -- markdown goes through <Markdown>").toEqual([]);
  });
});
