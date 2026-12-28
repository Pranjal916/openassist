/* Build, then STAMP WHAT IT WAS BUILT FROM.
 *
 * The bundle is gitignored: `make build` writes it for local runs and the image's `ui` stage
 * builds the one that ships. A local build can lag its source, so the build records a hash of
 * its inputs and tests/contract/test_frontend_bundle.py fails when frontend/ disagrees with it.
 */
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = dirname(fileURLToPath(import.meta.url));
const out = join(root, "..", "core", "ui", "static", "dist");

function walk(dir) {
  const found = [];
  for (const entry of readdirSync(dir, { withFileTypes: true }).sort((a, b) => a.name < b.name ? -1 : 1)) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) found.push(...walk(path));
    else found.push(path);
  }
  return found;
}

/** Must match core/surfaces/ui.py:source_hash() byte for byte, or the check is theatre. */
function sourceHash() {
  const digest = createHash("sha256");
  const files = ["package-lock.json", "vite.config.ts", "tsconfig.json", "index.html"]
    .map((n) => join(root, n))
    .concat(walk(join(root, "src")));
  for (const path of files) {
    let stat;
    try { stat = statSync(path); } catch { continue; }
    if (!stat.isFile()) continue;
    digest.update(relative(root, path));
    digest.update(readFileSync(path));
  }
  return digest.digest("hex");
}

execFileSync("npx", ["tsc", "-b", "--noEmit"], { cwd: root, stdio: "inherit" });
execFileSync("npx", ["vite", "build"], { cwd: root, stdio: "inherit" });

// ONLY the source hash. `process.version` stamped here would change `build_hash` (it fingerprints
// this directory) with the Node patch release, for a reason that has nothing to do with the UI.
writeFileSync(
  join(out, "buildinfo.json"),
  JSON.stringify({ source_hash: sourceHash() }, null, 2) + "\n",
);
console.log("  stamped buildinfo.json");
