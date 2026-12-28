/* Settings › Appearance: how it looks. Theme, text size and motion each swap the <html> dataset at once, then save; a failed save says the choice was applied here only. The
 * theme is this browser's own and is not saved to the server (`lib/theme.ts`), and it is read from the document, so the rail's sun-and-moon switch and this row never
 * disagree. What the assistant is called is the persona's, not this section's. */
import { useSyncExternalStore } from "react";

import { applyTheme } from "../../kernel/lib/theme";
import type { Resource } from "../../kernel/lib/useResource";
import { Seg, type SegOption } from "../../kernel/ui/kit";
import { Said } from "../../kernel/ui/feedback";
import { useLook, type LookKey } from "./look";
import { Group, Item } from "./parts";
import { useSaved } from "./saved";

const LOOKS: { key: LookKey; id: string; title: string; hint?: string; options: SegOption[] }[] = [
  { key: "density", id: "text-size", title: "Text size",
    options: [{ key: "comfortable", label: "Comfortable" }, { key: "compact", label: "Compact" }] },
  { key: "motion", id: "motion", title: "Motion", hint: "Reduced stops the mark and every slide.",
    options: [{ key: "normal", label: "Normal" }, { key: "reduced", label: "Reduced" }] },
];

/* A pick says "Saved." with Undo (`saved.tsx`), as every setting that saves without words of its own. */
function LookItem({ look, saved }: { look: (typeof LOOKS)[number]; saved: unknown }) {
  const { value, pick, said } = useLook(look.key, saved, look.options[0]!.key);
  const note = useSaved();
  const undo = (was: string) => pick(was, () => note.say("Put back."));
  return (
    <Item id={`set-${look.id}`} title={look.title} desc={look.hint} below={<Said text={said} bad />}>
      <Seg label={look.title} options={look.options} value={value} onChange={(next) => pick(next, (was) => { if (was !== next) note.say("Saved.", () => undo(was)); })} />
      {note.toast}
    </Item>
  );
}

const watchTheme = (tell: () => void) => {
  const watch = new MutationObserver(tell);
  watch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  return () => watch.disconnect();
};

function ThemeItem() {
  const theme = useSyncExternalStore(watchTheme, () => document.documentElement.dataset.theme ?? "system");
  const note = useSaved();
  const set = (next: string) => applyTheme(next === "system" ? null : next);
  const pick = (next: string) => {
    if (next === theme) return;
    const was = theme;
    set(next);
    note.say("Saved.", () => { set(was); note.say("Put back."); });
  };
  return (
    <Item id="set-theme" title="Theme" desc="Kept in this browser. Another browser follows its own system until you choose.">
      <Seg label="Theme" value={theme} onChange={pick}
        options={[{ key: "system", label: "System" }, { key: "light", label: "Light" }, { key: "dark", label: "Dark" }]} />
      {note.toast}
    </Item>
  );
}

export default function Appearance({ prefs }: { prefs: Resource<Record<string, unknown>> }) {
  if (!prefs.data && !prefs.error) return null;
  return (
    <>
      <Group label="appearance">
        <ThemeItem />
        {LOOKS.map((look) => <LookItem key={look.key} look={look} saved={prefs.data?.[look.key]} />)}
      </Group>
      <Said text={prefs.error} bad />
    </>
  );
}
