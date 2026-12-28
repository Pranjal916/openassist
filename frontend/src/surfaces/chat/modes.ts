/* The four permission modes, as the page words them (`chat.modes`): Manual, Accept edits (the default), Plan and Auto. The hover line on each segment
 * of the Mode control (`ModeSeg`), the chip's name, the toast that says what a switch means, the foot's scope line and the context `Chat.tsx` provides
 * so the plan card and the running line know the mode without a prop on the thread. The sentinel enforces each mode (`policy/modes.go`); these are the
 * surface's words for it, and a mode only waves through work that stays in the sandbox's workspace.
 */
import { createContext, useContext } from "react";

import type { IconName } from "../../contract/icons";
import { PERMISSION_MODES, type PermissionMode } from "../../contract/wire";

export { PERMISSION_MODES };
export type { PermissionMode };

/** The mode a chat is in until the server or the owner says another (`chat.mode`'s default). */
export const DEFAULT_MODE: PermissionMode = "accept_edits";

export const MODE_LABEL: Record<PermissionMode, string> = { manual: "Manual", accept_edits: "Accept edits", plan: "Plan", auto: "Auto" };

/** The glyph each segment wears. */
export const MODE_ICON: Record<PermissionMode, IconName> = { manual: "hand", accept_edits: "pen", plan: "plan", auto: "act" };

/** A mode's name as the wire or a stored row said it, or null for a word that is none. The retired `ask` and `act` read as Manual, as the server reads them. */
export function modeOf(word: unknown): PermissionMode | null {
  if (word === "ask" || word === "act") return "manual";
  return PERMISSION_MODES.includes(word as PermissionMode) ? word as PermissionMode : null;
}

/** The chip on the running line of a turn sent under another mode: "Plan mode". */
export const modeChip = (mode: PermissionMode): string => `${MODE_LABEL[mode]} mode`;

/** The hover line on each segment of the composer's Mode control. */
export const MODE_HINT: Record<PermissionMode, string> = {
  manual: "asks before every edit and command; read-only commands run",
  accept_edits: "edits in the sandbox run; anything else asks",
  plan: "a plan card first, then Accept edits inside it",
  auto: "also runs the sandbox's deletes and fetched code",
};

/** What the toast says right after a switch. */
export const MODE_TOAST: Record<PermissionMode, string> = {
  manual: "Manual: asks before every edit and command; read-only commands run. Anything that leaves still asks.",
  accept_edits: "Accept edits: edits in the sandbox run without asking. Anything that leaves still asks.",
  plan: "Plan: a plan card first, then Accept edits inside it.",
  auto: "Auto: the sandbox's deletes and fetched code run too. Anything that leaves still asks.",
};

/** The composer foot's scope line per mode: what this mode actually asks for, which `policy/manual_test.go` and `policy/modes_test.go` hold. */
export const MODE_SCOPE: Record<PermissionMode, string> = {
  manual: "Asks before every edit and command; read-only commands run. Asks before anything leaves.",
  accept_edits: "Edits and builds in its sandbox run without asking. Asks before deletes, downloaded scripts and anything that leaves.",
  plan: "Proposes a plan card first. Nothing runs until you accept.",
  auto: "Edits, deletes and fetched code in its sandbox run without asking. Asks before anything leaves.",
};

export type ChatModeValue = {
  /** The conversation's mode now. */
  mode: PermissionMode;
  /** "Change…" on the plan card: put the plan words in the composer and focus it. */
  onChangePlan?: () => void;
  /** "Reject" on the plan card: end the held run; nothing ran. */
  onRejectPlan?: () => Promise<boolean>;
};

export const ChatModeContext = createContext<ChatModeValue>({ mode: DEFAULT_MODE });

export const useChatMode = (): ChatModeValue => useContext(ChatModeContext);
