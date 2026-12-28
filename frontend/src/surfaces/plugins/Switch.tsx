/* The plugin's one On/Off switch (`PUT /plugins/{name}/switch {on}`), in the head of its page. Off writes every tool Off, stops the plugin's rooms and keeps where
 * each tool stood, so On puts them back (a tool that was Allow asks for the password again, as an Allow always does). The switch is the page's read of `on`, never a state
 * of its own: it moves when the page reads again, which it does as soon as the answer lands. A failed write says so beside the switch, and a sheet the owner cancels says
 * what was not done. What the server says of the rooms it stopped is drawn once, under the head, and goes with the next tap. */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { Said, errorText, notSaved, declined } from "../../kernel/ui/feedback";
import { Toggle } from "../../kernel/ui/Field";
import type { SwitchAnswer } from "./types";

export const SWITCH_WORDS = {
  /** What the switch is called for a listener: the plugin and what it holds, since the visible word is only its state. */
  aria: (title: string) => `${title}: its tools, on or off`,
  /* Not the bare words On and Off: the head's state tag already says Off for a plugin that is, and two of the same word are ambiguous to a reader and to a listener. */
  on: "Tools on",
  off: "Tools off",
  hint: "Off turns every tool of it Off and stops its room. On puts each tool back where it was.",
} as const;

/** The switch and what its last tap said, as the head and the body each draw it: `onSaid` hands the sentence to the page, which draws it under the head. */
export function PluginSwitch({ name, title, on, reload, onSaid }: {
  name: string; title: string; on: boolean; reload: () => void;
  onSaid: (said: { text: string; bad?: boolean } | null) => void;
}) {
  const [busy, setBusy] = useState(false);
  const flip = (next: boolean) => {
    setBusy(true);
    onSaid(null);
    api<SwitchAnswer>(`/plugins/${encodeURIComponent(name)}/switch`, { method: "PUT", body: { on: next } })
      .then((answer) => {
        setBusy(false);
        if (answer.says) onSaid({ text: answer.says });
        reload();
      })
      .catch((e: unknown) => {
        setBusy(false);
        onSaid({ text: declined(e) ? notSaved(e) : `${next ? "Not switched on" : "Not switched off"} — ${errorText(e)}`, bad: true });
        reload();
      });
  };
  return <Toggle label={on ? SWITCH_WORDS.on : SWITCH_WORDS.off} ariaLabel={SWITCH_WORDS.aria(title)} title={SWITCH_WORDS.hint} checked={on} busy={busy} onChange={flip} testId="plugin-switch" />;
}

/** What the switch's sentence is drawn as: one quiet line, or the failure. */
export function SwitchSaid({ said }: { said: { text: string; bad?: boolean } | null }) {
  return <Said text={said?.text ?? null} bad={said?.bad} plain />;
}
