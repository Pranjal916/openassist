/* Settings › Assistant: the mode a new chat starts in (`chat.mode`) and how many background tasks run at once (`subagents.slots`).
 *
 * MODE says Manual, Accept edits, Plan and Auto, the composer's own words (`surfaces/chat/modes.ts`, kept the same by hand: a surface does not import
 * another's). Each chat still picks its own from the composer.
 * BACKGROUND TASKS is a stepper from 1 to the machine's cap, the policy's `max_subagent_slots` (`GET /policy`), shown beside it. A value
 * stored above the cap is run as the cap, and the row says so (the lever's `inert`). */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Button, Seg } from "../../kernel/ui/kit";
import { Said, notSaved } from "../../kernel/ui/feedback";

import { Item, type Save, type Setting } from "./parts";

const MODES = [
  { key: "manual", label: "Manual", hint: "Asks before every edit and command; read-only commands run" },
  { key: "accept_edits", label: "Accept edits", hint: "Edits in the sandbox run; anything else asks" },
  { key: "plan", label: "Plan", hint: "Shows a plan first" },
  { key: "auto", label: "Auto", hint: "Also runs the sandbox's deletes and fetched code" },
] as const;
type Mode = (typeof MODES)[number]["key"];
const NAME: Record<Mode, string> = { manual: "Manual", accept_edits: "Accept edits", plan: "Plan", auto: "Auto" };

type Note = { text: string; bad?: boolean } | null;

export function DefaultModeItem({ row, save }: { row: Setting; save: Save }) {
  const [said, setSaid] = useState<Note>(null);
  const [busy, setBusy] = useState(false);
  const value = (row.value === "ask" || row.value === "act" ? "manual" : MODES.some((m) => m.key === row.value) ? row.value : "accept_edits") as Mode;
  const pick = (next: Mode) => {
    if (next === value) return;
    setBusy(true);
    setSaid(null);
    save(row.key, next).then(() => setSaid({ text: `Saved. New chats start in ${NAME[next]}.` }))
      .catch((e: unknown) => setSaid({ text: notSaved(e), bad: true }))
      .finally(() => setBusy(false));
  };
  return (
    <Item id="set-mode" data-spec="chat.mode" title="New chats start in" desc="Manual asks before every edit and command (read-only commands run), Accept edits lets edits in the sandbox run, Plan shows a plan first, Auto also runs the sandbox's deletes and fetched code. Anything that leaves still asks. Each chat can still switch."
      below={<Said text={said?.text ?? null} bad={said?.bad} plain />}>
      <Seg radio label="New chats start in" value={value} busy={busy} onChange={pick} options={MODES.map((m) => ({ ...m }))} />
    </Item>
  );
}

type Bound = { key: string; value: unknown };

export function SlotsItem({ row, save }: { row: Setting; save: Save }) {
  const policy = useResource<{ bounds: Bound[] }>(() => api("/policy"), []);
  const capRaw = policy.data?.bounds.find((b) => b.key === "max_subagent_slots")?.value;
  const cap = typeof capRaw === "number" && capRaw >= 1 ? capRaw : null;
  const stored = Number(row.value) || 1;
  const shown = cap !== null ? Math.min(stored, cap) : stored;
  const [said, setSaid] = useState<Note>(null);
  const [busy, setBusy] = useState(false);
  const put = (next: number) => {
    setBusy(true);
    setSaid(null);
    save(row.key, next).then(() => setSaid({ text: `Saved. Up to ${next} at once.` }))
      .catch((e: unknown) => setSaid({ text: notSaved(e), bad: true }))
      .finally(() => setBusy(false));
  };
  return (
    <Item id="set-background-tasks" data-spec="subagents.slots" title="Background tasks at once"
      desc={`How many background tasks may run together; more wait their turn.${cap !== null ? ` This machine allows up to ${cap}.` : ""}`}
      below={<Said text={said?.text ?? row.inert ?? null} bad={said?.bad} plain />}>
      <span role="group" aria-label="Background tasks at once" className="inline-flex items-center gap-2">
        <Button size="xs" label="One fewer" disabled={busy || shown <= 1} title="One is the fewest" onClick={() => put(shown - 1)}>−</Button>
        <output aria-live="polite" className="min-w-6 text-center text-lead font-semibold tnum">{shown}</output>
        <Button size="xs" label="One more" disabled={busy || cap === null || shown >= cap}
          title={cap === null ? "The machine's cap could not be read" : `This machine allows up to ${cap}`} onClick={() => put(shown + 1)}>+</Button>
      </span>
    </Item>
  );
}
