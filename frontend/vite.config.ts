/* Vite is a BUILD-TIME dependency. Production runs Python and a directory of static files:
 * the image's `ui` stage builds the bundle and no node reaches the final image.
 * `base` is absolute because the shell is served at /app but the assets are mounted under
 * /app/static/dist — a relative base would resolve against whatever route the browser
 * happens to be on, and the router has several. */
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

/* Where `vite dev` sends everything it does not serve itself. The dev profile's port by
 * default; point it at a worn instance instead, which is the walk that
 * matters — "a screen that renders two rows beautifully is not the screen anybody
 * has". That instance's own bearer goes in VITE_OPENASSIST_TOKEN (below). */
const TARGET = process.env.VITE_OPENASSIST_TARGET || "http://127.0.0.1:8000";

/* HOW `vite dev` AUTHENTICATES, and the credential never reaches the browser.
 *
 * Production signs in at `/app` and carries a session cookie; `vite dev` cannot, because
 * the page it serves is its own origin (`localhost:5173`) and a cookie the door set for
 * `127.0.0.1:8000` is not sent there. The plugin this replaces solved the old problem by
 * inlining the API token into the dev page — which is precisely what 6.2 took out of the
 * production page, so leaving it here would have meant the dev loop teaching the habit
 * the product just stopped.
 *
 * The bearer goes on the PROXY's request instead. It lives in this process and in no
 * file the browser can read, `api.ts` has no dev branch, and nothing in the production
 * bundle can reach any of it. Unset, the dev page does NOT meet the sign-in screen —
 * `/app` is not proxied, so this server's own fallback answers it with the same bundle —
 * it gets 401s, and `_signedOut` in `lib/api.ts` says so in the console rather than
 * navigating into a loop. The warning below is the same sentence, said once at startup,
 * where somebody is looking. */
const DEV_TOKEN = process.env.VITE_OPENASSIST_TOKEN || "";

function attachTheBearer(proxy: { on: (event: string, handler: (...a: never[]) => void) => void }) {
  if (!DEV_TOKEN) {
    console.warn(
      "\n  VITE_OPENASSIST_TOKEN is unset, so every proxied call will be refused.\n"
      + "  Against the dev instance:  export VITE_OPENASSIST_TOKEN=$(OPENASSIST_ENV=dev uv run "
      + "python -c 'from core import apiv1; print(apiv1.api_token())')\n",
    );
    return;
  }
  proxy.on("proxyReq", ((request: { setHeader: (k: string, v: string) => void }) => {
    request.setHeader("Authorization", `Bearer ${DEV_TOKEN}`);
  }) as never);
}

/* The door never lets itself be framed (core/api/door.py: SECURITY_HEADERS); the dev and preview servers' own pages say the same. Only frame-ancestors here: vite dev runs an inline refresh preamble the console's full CSP would refuse. */
const NEVER_FRAMED = { "Content-Security-Policy": "frame-ancestors 'none'", "X-Frame-Options": "DENY" };

export default defineConfig(({ command }) => ({
  /* TWO BASES, because one option was doing two jobs badly. `base` is top-level, so the
   * value production needs governed `vite dev` too: the app was served at
   * `localhost:5173/app/static/dist/`, where `BrowserRouter basename="/app"` (main.tsx)
   * matches nothing and the first <Link> click meets vite's own base-mismatch 404 — and
   * index.html's `/app/static/tokens.css` was rewritten to
   * `/app/static/dist/app/static/tokens.css`, so the page rendered with no palette and no type
   * scale. (`index.css` switches Tailwind's own palette off and maps every
   * colour onto the custom properties tokens.css defines, so a missing tokens.css is not a
   * cosmetic loss — it is every colour in the product.)
   *
   * In dev the base is `/`, which leaves that href alone: it resolves to `/app/static/...`
   * and the proxy below hands it to the real server. The SPA fallback then
   * serves the app itself at `/app/*`, which is where the router expects to live. Open
   * http://localhost:5173/app/.
   *
   * The build keeps the absolute base it has always had: the shell is served at /app but
   * the assets are mounted under /app/static/dist, and a relative base would resolve
   * against whatever route the browser happens to be on. */
  base: command === "build" ? "/app/static/dist/" : "/",
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "../core/ui/static/dist",
    emptyOutDir: true,
    // Named, not hashed. `version.build_hash()` fingerprints the whole static tree, so
    // cache-busting already happens at a layer that also detects a stale SERVER.
    rollupOptions: {
      output: {
        entryFileNames: "app.js",
        chunkFileNames: "[name].js",
        // The stylesheet is named after the entry, not after `index.html`. `[name][extname]`
        // gave `app.js` beside `index.css`, and the Python shell — which writes the <link>
        // tag from a different file in a different language — asked for `app.css`. The page
        // rendered, unstyled, with a 404 in a console nobody has open.
        assetFileNames: (asset) =>
          asset.names?.some((n) => n === "index.css") ? "app.css" : "[name][extname]",
        /* Two chunks are named. The lazy boundaries already do the splitting (recharts ends up inside the
         * console's lazy chunk), and naming a vendor chunk per library on top of that was measurably worse.
         *
         * What genuinely needs naming is what the entry shares WITH the lazy chunks:
         *   · react — left unnamed it is shared by the entry and the lazy chunks, and rollup folded it into
         *     a lazy vendor chunk, which made `app.js` statically import a library it had just been split
         *     away from. The pin reads the entry's static IMPORTS and not only its size.
         *   · d3 — recharts' dependency. Unnamed it lands in whichever chunk rollup reaches first and the
         *     other one drags it in whole; named, each pays for it once.
         */
        manualChunks: (id) => {
          if (/node_modules\/(react|react-dom|scheduler)\//.test(id)) return "vendor-react";
          if (id.includes("node_modules/d3-") || id.includes("node_modules/internmap")
              || id.includes("node_modules/victory-vendor")) return "vendor-d3";
          return undefined;
        },
      },
    },
    sourcemap: false,
    target: "es2022",
  },
  server: {
    port: 5173,
    headers: NEVER_FRAMED,
    // `vite dev` proxies to the real instance, so the dev loop talks to real data through
    // the real auth. A mock API is a second definition of the contract.
    //
    // `/app/static` joins `/api` because that mount is where tokens.css lives
    // (core/api/door.py mounts it, unauthenticated). It cannot be
    // reached as an absolute `http://127.0.0.1:8000/...` URL instead: core/api/door.py installs
    // the host gate and the never-framed headers, and no CORS, so anything cross-origin that
    // needs a header gets a preflight nobody answers. The proxy is the only route.
    //
    // `/app` itself is deliberately NOT proxied: everything under it that is not
    // `/app/static` is the single-page app, and vite's own fallback serves it.
    proxy: {
      "/api": { target: TARGET, changeOrigin: true, configure: attachTheBearer },
      "/app/static": { target: TARGET, changeOrigin: true },
    },
  },
  preview: { headers: NEVER_FRAMED },
}));
