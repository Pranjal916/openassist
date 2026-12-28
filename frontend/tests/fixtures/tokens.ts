/* tokens.css is the one source of the palette and the measure (ADR-002, kept by ADR-006). A test
 * that pins a number or a preview to it reads it from here, the only place a frontend test
 * reaches past frontend/: `FS_ESCAPE_ALLOWLIST` in tests/contract/test_wire_contract.py names
 * this file, so a second test reading core/ off disk fails that wall instead of joining it. */
import { readFileSync } from "node:fs";
import { join } from "node:path";

export const TOKENS_CSS = readFileSync(join(process.cwd(), "..", "core/ui/static/tokens.css"), "utf8");
