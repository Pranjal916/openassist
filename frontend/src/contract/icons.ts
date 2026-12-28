/* The glyph vocabulary, as names only.
 *
 * HERE RATHER THAN IN `ui/Icon.tsx` because `contract/manifest.ts` needs the type and may
 * not import a component — the union sat in the same file as the 40-entry path table and a
 * `<svg>`, so a manifest that referenced `IconName` would have dragged both into the
 * published surface. `ui/Icon.tsx` imports the union back and remains the only place a
 * glyph is DRAWN; this is the only place one is NAMED.
 *
 * THE SIX DOOR NAMES WERE ALIASES ONCE, AND THIS NOTE IS THE TOMBSTONE. `memory`, `tasks`,
 * `activity`, `security`, `library` and `settings` each pointed at a glyph that already
 * existed and already meant roughly the right thing, because the pass that added them
 * moved the contract and changed nothing visual. They are DRAWN now, on the design's
 * 24-unit grid, and the alias table is deleted rather than emptied — an alias spread into
 * an object literal WINS over the same key in the spread, so a table left standing beside
 * a real drawing would have kept the borrowed glyph on screen with nothing to say so.
 *
 * A name here still has to have a drawing there or it will not compile.
 */

export type IconName =
  // the rail: the doors in `RAIL_SECTIONS`, and the theme switch
  | "chat" | "memory" | "tasks" | "activity" | "security" | "library" | "settings"
  | "sun" | "moon" | "more" | "plugins" | "homelab" | "spaces"
  // rail + sections (pre-existing; several are now only used inside surfaces)
  | "home" | "approvals" | "runs" | "automation" | "data" | "control"
  | "logs" | "manual" | "bench" | "audit" | "setup" | "theme" | "roadmap"
  // affordances
  | "search" | "filter" | "refresh" | "copy" | "external" | "chevron-right" | "chevron-left"
  | "chevron-down" | "arrow-right"
  | "back"
  | "check" | "close" | "alert" | "info" | "play" | "stop" | "clock" | "graph"
  // domains: the toned tiles speak in these
  | "cpu" | "spark" | "folders" | "mic" | "models"
  // A credential is a domain of its own — the Security room's fourth reading is about
  // where a secret is kept, and every existing glyph here would have been a near-miss
  // standing in for it. Added rather than borrowed, per the set's own rule: extend the
  // union, never fork a second set.
  | "key"
  // The box and the three things it can reach, as the page draws them: a box is where a
  // turn's tools run, and its network, files and door are the glyphs on every box chip.
  // `lock` is the small padlock of "stays on this machine" footers.
  | "box" | "globe" | "folder" | "door" | "lock"
  // What the inline trace draws, as the page draws it: its dial, its header and its rows.
  | "chevron-up" | "minus" | "pause" | "doc"
  // The Agents screen: the owner, the roster and the reviewer's scale. `upload` is the arrow of an import, an export and a mail's send.
  | "user" | "users" | "scale" | "upload"
  // The Tasks screen: the pen on a schedule that edits in place, the arrow on "Run again".
  | "pen" | "rewind"
  // The chat composer: the send arrow and New chat's plus.
  | "arrow-up" | "plus"
  // The chat modes, as the composer's segmented control draws them.
  | "ask" | "plan" | "act"
  // The head's Trace link: the stack of layers the prototype draws for the whole conversation's trace.
  | "layers"
  // The prototype's remaining glyphs, so a screen built from it finds every name here.
  | "fork" | "bot" | "eye" | "pin" | "undo" | "book" | "cal" | "bell" | "link" | "bulb" | "target" | "chart" | "room" | "net"
  | "hand" | "reader" | "trash" | "mail" | "gh" | "branch" | "finger" | "ban" | "attach" | "list" | "tag" | "laptop"
  | "briefcase" | "vault" | "sliders" | "pulse" | "sparkle"
  // The Grounds, as seen from above: the plate, the wall across it and the one way through.
  | "grounds";
