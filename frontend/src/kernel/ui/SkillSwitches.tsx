/* The owner's switch for each skill they added (`GET /skills?source=`, `PUT /skills/{sha}/enabled`): a learned skill on Today, where its draft was
 * accepted, and a plugin's skills on the plugin's page. A skill switched on that the registry's gate still refuses says why under its switch, so
 * an "on" never reads as a skill in force. Nothing is drawn while there is no skill of that source. */
import { useState } from "react";

import type { Skill } from "../../contract/wire";
import { api } from "../lib/api";
import { answered, useResource } from "../lib/useResource";
import { Said, errorText } from "./feedback";
import { Toggle } from "./Field";
import { Failed } from "./State";

export const SKILL_WORDS = {
  read: "your skills",
  /** What a switch is called for a listener: its skill's name and what it does. */
  aria: (name: string) => `Offer the skill ${name} to the assistant`,
  waiting: "Not in use yet.",
} as const;

export const skillsOf = (source: string): string => `/skills?source=${encodeURIComponent(source)}`;
export const skillSwitch = (sha: string): string => `/skills/${encodeURIComponent(sha)}/enabled`;

function Row({ skill, done }: { skill: Skill; done: () => void }) {
  const [busy, setBusy] = useState(false);
  const [bad, setBad] = useState<string | null>(null);
  const flip = (next: boolean) => {
    setBusy(true);
    setBad(null);
    api<object>(skillSwitch(skill.sha), { method: "PUT", body: { enabled: next } })
      .then(() => { setBusy(false); done(); })
      .catch((e: unknown) => { setBad(errorText(e)); setBusy(false); });
  };
  return (
    <li className="flex min-w-0 flex-col gap-0.5">
      <Toggle label={skill.name} ariaLabel={SKILL_WORDS.aria(skill.name)} labelClassName="min-w-0 text-left font-mono text-meta text-fg [overflow-wrap:anywhere]"
        checked={skill.enabled} busy={busy} onChange={flip}
        disabled={!skill.enabled && Boolean(skill.held)} disabledReason={skill.held ?? undefined} />
      {skill.enabled && skill.waiting.length ? (
        <p className="m-0 text-meta text-fg-dim [overflow-wrap:anywhere]">{`${SKILL_WORDS.waiting} ${skill.waiting.join(" ")}`}</p>
      ) : null}
      <Said text={bad} bad />
    </li>
  );
}

export function SkillSwitches({ source, title, blurb, id }: { source: string; title?: string; blurb?: string; id?: string }) {
  const got = useResource<{ skills: Skill[] }>(() => api<{ skills: Skill[] }>(skillsOf(source)), [source]);
  const skills = answered(got)?.skills ?? [];
  if (got.error) return <Failed error={got.error} retry={got.reload} read={SKILL_WORDS.read} />;
  if (!Array.isArray(skills) || skills.length === 0) return null;
  const list = (
    <ul aria-label={title ?? SKILL_WORDS.read} className="m-0 flex list-none flex-col gap-2 p-0">
      {skills.map((s) => <Row key={s.sha} skill={s} done={got.reload} />)}
    </ul>
  );
  if (!title) return list;
  return (
    <section aria-label={title} id={id} className="mt-6">
      <h2 className="m-0 mb-1 text-title font-semibold">{title}</h2>
      {blurb ? <p className="m-0 mb-3 text-body text-fg-dim">{blurb}</p> : null}
      <div className="card card-pad">{list}</div>
    </section>
  );
}
