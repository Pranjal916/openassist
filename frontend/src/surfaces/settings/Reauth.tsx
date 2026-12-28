/* Settings › Privacy › Advanced: when an approval card asks for your password (`approvals.reauth`, on the policy volume). Auto is the default: Risky over
 * plain HTTP from another device, Off over HTTPS or on this machine alone (`presence.resolve_reauth`). Off: no agent or room credential reaches a card's
 * decide, so a tap is the owner's. Risky asks on a card that can't be undone or grants more, the defence against a copied
 * sign-in; Always asks on every Allow. LOWERING IT ASKS FOR THE PASSWORD: the server refuses a loosening write with `presence_required`
 * (`presence.SETTING_RULES`), and `api()` asks for it and sends the write once more, so this control never asks on its own. The page's toast says
 * a save (with Undo); this row says only a refusal. */
import { useState } from "react";

import { Said, notSaved } from "../../kernel/ui/feedback";
import { Seg } from "../../kernel/ui/kit";

import { Group, Item, type Save, type Setting } from "./parts";

const LEVELS = [
  { key: "auto", label: "Auto", hint: "Asks on a risky card over plain HTTP from another device" },
  { key: "off", label: "Off", hint: "A card's Allow is one tap" },
  { key: "risky", label: "Risky", hint: "Asks on a card that can't be undone or grants more" },
  { key: "always", label: "Always", hint: "Asks on every Allow" },
] as const;
type Level = (typeof LEVELS)[number]["key"];
const SAID: Record<Level, string> = {
  auto: "Saved. A risky card asks for your password unless this link is private.",
  off: "Saved. A card's Allow is one tap.",
  risky: "Saved. A risky card asks for your password.",
  always: "Saved. Every Allow asks for your password.",
};

export function ReauthItem({ row, save }: { row: Setting | undefined; save: Save }) {
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  if (!row) return null;
  const value = (LEVELS.some((l) => l.key === row.value) ? row.value : "risky") as Level;
  const pick = (next: Level) => {
    if (next === value) return;
    setBusy(true);
    setSaid(null);
    save(row.key, next, SAID[next])
      .catch((e: unknown) => setSaid({ text: notSaved(e), bad: true }))
      .finally(() => setBusy(false));
  };
  return (
    <Group label="approvals">
      <Item id="set-reauth" data-spec="approvals.reauth" title="Ask for your password on a card"
        desc="Auto: Risky over plain HTTP from another device, Off over HTTPS or on this machine. Off: a card's Allow is one tap; the agent cannot reach it. Risky guards against a copied sign-in. Lowering this asks for your password."
        below={<Said text={said?.text ?? null} bad={said?.bad} plain />}>
        <span className="lever-seg">
          <Seg radio label="Ask for your password on a card" value={value} busy={busy} onChange={pick} options={LEVELS.map((l) => ({ ...l }))} />
        </span>
      </Item>
    </Group>
  );
}
