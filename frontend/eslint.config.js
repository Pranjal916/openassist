/* The rules a linter can hold: what used to be greps over the source in Python. */
import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

/* Who may reach for the network. `api.ts` is the one file that decides the base URL, the
 * timeout, the 401 sign-out and the forced `credentials`, so a raw `fetch` or `EventSource`
 * anywhere else skips all four -- and is invisible to the route census in
 * tests/contract/test_ui_contract.py, which only reads `api|stream|download` calls.
 * A later `no-restricted-globals` REPLACES an earlier one in flat config rather than adding to
 * it, so the one exception below restates `setInterval`. */
const TIMER = {
  name: "setInterval",
  message: "The SSE stream drives refreshes (ADR-002 scar, kept by ADR-006). If you genuinely need a timer, say why where you write it.",
};
const NETWORK_MESSAGE =
  "Every request goes through kernel/lib/api.ts (api() for a document, stream() for a streaming POST, subscribe() for the event stream). Add a fourth there rather than a raw network call here: it would skip the timeout, the 401 sign-out and the forced credentials.";
const RESTRICTED_GLOBALS = [
  TIMER,
  { name: "fetch", message: NETWORK_MESSAGE },
  { name: "EventSource", message: NETWORK_MESSAGE },
];
const RESTRICTED_PROPERTIES = ["window", "globalThis", "self"].flatMap((object) =>
  ["fetch", "EventSource"].map((property) => ({ object, property, message: NETWORK_MESSAGE })));

/* THE THREE RINGS. `contract/` imports nothing, `kernel/` imports `contract/`, and a surface
 * imports both and never another surface. `import type` erases at build: it creates no chunk
 * edge, cannot cycle and cannot pull one surface's code into another's download, which is what
 * every argument for the rule is about -- so a kernel or a surface may share a SHAPE across the
 * line and may not share a component. A shared component belongs in `kernel/ui/`. */
const ringRule = (patterns) => ({
  "@typescript-eslint/no-restricted-imports": ["error", { patterns }],
});

export default tseslint.config(
  { ignores: ["dist", "node_modules"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    plugins: { "react-hooks": reactHooks },
    rules: {
      ...reactHooks.configs.recommended.rules,
      // A subscription that outlives its component is the leak the vanilla shell had to
      // hand-manage with unmount(). Now it is a lint error.
      "react-hooks/exhaustive-deps": "error",
      // varsIgnorePattern: destructuring-to-omit (`const { [id]: _dropped, ...rest }`)
      // is the idiomatic delete-without-mutation, and its underscore convention was
      // already honoured for args but not vars — Checklist.tsx sat red for days with
      // nothing running the linter to notice (the build script does not lint).
      "@typescript-eslint/no-unused-vars": ["error",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" }],
      "no-restricted-globals": ["error", ...RESTRICTED_GLOBALS],
      "no-restricted-properties": ["error", ...RESTRICTED_PROPERTIES],
      "no-restricted-syntax": ["error",
        { selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
          message: "Untrusted text reaches the DOM as text. Markdown goes through the renderer with its XSS suite." },
      ],
    },
  },
  {
    files: ["src/kernel/lib/api.ts"],
    rules: {
      "no-restricted-globals": ["error", TIMER],
      "no-restricted-properties": "off",
    },
  },
  {
    // Ring 0: whatever `contract/` imports becomes part of the published surface forever, so it
    // imports nothing -- not React, not the kernel. A relative import stays inside the folder.
    files: ["src/contract/**/*.{ts,tsx}"],
    rules: ringRule([{
      regex: "^(\\.\\./|[^.])",
      message: "contract/ imports nothing outside itself: it is the published surface (the wire a messaging gateway or a mobile app consumes), and whatever it reached for would become part of it.",
    }]),
  },
  {
    // Ring 1 may not reach a surface, except for a type. App.tsx is the one named debt: the
    // PaneKind -> component map, which `contract/manifest.ts` deliberately does not hold
    // (a manifest that named a component would pull every pane onto the first-paint path).
    files: ["src/kernel/**/*.{ts,tsx}"],
    ignores: ["src/kernel/shell/App.tsx"],
    rules: ringRule([{
      regex: "/surfaces/",
      allowTypeImports: true,
      message: "kernel/ does not import a surface. A shared component belongs in kernel/ui/; a shared shape may stay where it is and be imported as `import type`.",
    }]),
  },
  {
    // Ring 2 may not reach a sibling surface, except for a type.
    files: ["src/surfaces/*/**/*.{ts,tsx}"],
    rules: ringRule([{
      regex: "^\\.\\./(?!\\.\\./)[^/]+/",
      allowTypeImports: true,
      message: "a surface does not import another surface. A shared component belongs in kernel/ui/; a shared shape may stay where it is and be imported as `import type`.",
    }]),
  },
);
