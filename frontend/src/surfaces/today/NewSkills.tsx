/* Today's "Drafts to review": what the system drafted overnight, a skill from a task the owner keeps repeating or a working preference they stated, each a card with why it was
 * noticed, what it would do and what it would use, the whole skill as it would be added, and two verbs, Add it and Not now. Nothing is added until Add it is tapped, and Add it sends back the digest of the text the card drew, so what is added is what was read; an added skill is switched on, and the answer's sentence says what it still waits for. The
 * section is drawn only when a draft waits (`GET /proposals`), and a read that failed says so. */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { say } from "../../kernel/lib/said";
import { useRevision } from "../../kernel/lib/stream";
import { answered, useResource } from "../../kernel/lib/useResource";
import type { Proposal } from "../../contract/wire";
import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Shown } from "../../kernel/ui/Shown";
import { Failed } from "../../kernel/ui/State";
import { Tag } from "../../kernel/ui/Tag";
import { NEW_SKILLS, READ, READS, REV, draftTag, saidOf } from "./words";

function Card({ p, done }: { p: Proposal; done: () => void }) {
  const [busy, setBusy] = useState<keyof typeof NEW_SKILLS.verbs | null>(null);
  const [bad, setBad] = useState<string | null>(null);
  const act = (verb: keyof typeof NEW_SKILLS.verbs) => {
    setBusy(verb);
    setBad(null);
    api<object>(READ.proposalVerb(p.id, verb), { method: NEW_SKILLS.method, body: verb === NEW_SKILLS.verbs.accept ? { sha256: p.sha256 } : {} })
      .then((answer) => { const said = saidOf(answer); if (said) say(said); done(); })
      .catch((e: unknown) => { setBad(errorText(e)); setBusy(null); });
  };
  return (
    <article aria-label={p.title} className="card card-pad flex min-w-0 flex-col gap-2.5">
      <div className="flex items-center gap-2.5">
        <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-m bg-brand-soft text-brand"><Icon name={NEW_SKILLS.icon} size={NEW_SKILLS.iconSize} /></span>
        <div className="min-w-0 flex-1">
          <b className="block text-ui font-semibold text-fg [overflow-wrap:anywhere]"><Shown text={p.title} /></b>
          <span className="block text-body text-fg-dim">{p.why}</span>
        </div>
        <Tag>{draftTag(p.kind)}</Tag>
      </div>
      {p.said ? <p className="m-0 text-body text-fg-dim">{p.said}</p> : null}
      {p.body ? (
        <pre aria-label={NEW_SKILLS.body} className="m-0 max-h-80 overflow-auto whitespace-pre-wrap rounded-in border border-line bg-surface-2 px-3 py-2.5 font-mono text-meta text-fg [overflow-wrap:anywhere]">
          <Shown text={p.body} lines />
        </pre>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button primary busy={busy === NEW_SKILLS.verbs.accept} busyLabel={NEW_SKILLS.adding} disabled={busy !== null} onClick={() => act(NEW_SKILLS.verbs.accept)}>{NEW_SKILLS.add}</Button>
        <Button ghost busy={busy === NEW_SKILLS.verbs.dismiss} busyLabel={NEW_SKILLS.closing} disabled={busy !== null} onClick={() => act(NEW_SKILLS.verbs.dismiss)}>{NEW_SKILLS.dismiss}</Button>
      </div>
      <Said text={bad} bad />
    </article>
  );
}

export function NewSkills() {
  const rev = useRevision(REV.proposals);
  const got = useResource<{ proposals: Proposal[] }>(() => api<{ proposals: Proposal[] }>(READ.proposals), [rev]);
  const list = answered(got)?.proposals ?? [];
  if (got.error) return <section aria-label={NEW_SKILLS.title} id={NEW_SKILLS.anchor} className="mt-6"><Failed error={got.error} retry={got.reload} read={READS.skills} /></section>;
  if (list.length === 0) return null;
  return (
    <section aria-label={NEW_SKILLS.title} id={NEW_SKILLS.anchor} className="mt-6">
      <h2 className="m-0 mb-1 flex items-center gap-2 text-title font-semibold">{NEW_SKILLS.title}<Tag tone={NEW_SKILLS.tone}>{list.length}</Tag></h2>
      <p className="m-0 mb-3 text-body text-fg-dim">{NEW_SKILLS.blurb}</p>
      <div className="flex flex-col gap-3">{list.map((p) => <Card key={p.id} p={p} done={got.reload} />)}</div>
    </section>
  );
}
