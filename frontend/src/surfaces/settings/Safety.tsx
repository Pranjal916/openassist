/* Settings › Privacy and asking › "When should it ask me?" and "Things you've allowed".
 *
 * THE LEVERS (`settings.approvals`) are the `ask.*` levers, a row each with only the choices the lever offers (Ask or Deny; Spend is Allow or Deny; Read a web page is Allow, Ask or
 * Deny, and passes by default). A lever only narrows: nothing here lets a paused act through. The prototype's three, Send, Private data leaving and Changes while I'm away (`ask.unattended`), are the rows; Read, Write, Spend
 * and Commands that can't be undone are the same kind of lever and sit one tap behind "More situations". Changes while I'm away is the one row with words of its own: Hold for my OK (a
 * task's write waits for the morning, and still needs the owner's tap) or Deny.
 *
 * THINGS YOU'VE ALLOWED (`settings.grants`) are the gateway's run and task grants, through
 * `GET /approvals/grants`; Revoke drops one (`POST /approvals/grants/{id}/revoke`) and the next
 * call it covered asks again. Every grant has an end, so the page's review-date row never shows.
 * Each row also says who gave it (`given_by`, the decider as the approval recorded it) and when it
 * last covered a call (`last_used`, null for a grant nothing has repeated).
 */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Button, Fold, Seg } from "../../kernel/ui/kit";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Toast } from "../../kernel/ui/Toast";

import { Group, Item, type Save, type Setting } from "./parts";

/** One live grant, as the console lists it: times are unix milliseconds. */
export type Grant = {
  id: string; what: string; tool: string; target?: string;
  scope: "run" | "chat" | "task"; granted_at: number; until: number;
  given_by: string | null; last_used: number | null;
};

/** The levers the prototype draws, then the classes behind a fold: the lever each one is, and the page's plain line for it. */
type Class = { name: string; key: string; line: string; words?: Record<string, string> };
const MAIN: Class[] = [
  { name: "Send", key: "ask.send", line: "Email from tasks, posts, uploads" },
  { name: "Private data leaving", key: "ask.private", line: "When your private words (an ID number, a line from your notes, text this chat read) would be sent in a search or a web address. A card means the model pasted your words. The check sees only pasted words, so something can leave without a card." },
  { name: "Changes while I'm away", key: "ask.unattended", line: "When no one is watching", words: { park: "Hold for my OK", deny: "Deny" } },
];
const OTHER: Class[] = [
  { name: "Read a web page", key: "ask.read", line: "A page from a host this machine does not fetch from without asking" },
  { name: "Write", key: "ask.write", line: "A file write that cannot be undone" },
  { name: "Spend", key: "ask.spend", line: "Paid model calls and purchases" },
  { name: "Commands that can't be undone", key: "ask.shell", line: "Shell commands that change or delete things for good" },
];
export const REVOKED = "Revoked. The next call asks again.";

const pad = (n: number) => String(n).padStart(2, "0");

/** The end chip: the time when the grant ends today, the date when it ends on another day. */
export function endsChip(until: number, now: number = Date.now()): string {
  const at = new Date(until);
  if (at.toDateString() === new Date(now).toDateString()) {
    return `until ${pad(at.getHours())}:${pad(at.getMinutes())}`;
  }
  return `ends ${pad(at.getMonth() + 1)}-${pad(at.getDate())}`;
}

/** The last-use chip: the time when the grant last covered a call today, the date on another day. */
export function usedChip(lastUsed: number | null, now: number = Date.now()): string {
  if (lastUsed === null) return "never used";
  const at = new Date(lastUsed);
  if (at.toDateString() === new Date(now).toDateString()) {
    return `used ${pad(at.getHours())}:${pad(at.getMinutes())}`;
  }
  return `used ${pad(at.getMonth() + 1)}-${pad(at.getDate())}`;
}

/** The scope chip: the conversation's own run, a private mark allowed for a chat, or a background task's. */
export const scopeChip = (scope: Grant["scope"]) => (scope === "task" ? "task" : scope === "chat" ? "this chat" : "conversation");

/** What ends a chat's grant on a private mark: Start clean, or seven days, whichever comes first. The time it would lapse on its own is the longer story and not the one the owner acts on. */
export const CHAT_ENDS = "until Start clean, at most 7 days";

function ClassItem({ name, line, words, row, save }: { name: string; line: string; words?: Record<string, string>; row: Setting | undefined; save: Save }) {
  const [said, setSaid] = useState<string | null>(null);
  /* ONLY WHAT THE LEVER OFFERS, plus the value it holds if the policy file set one it does not offer, so the row never shows a choice nobody can make. */
  const keys = row ? [...new Set([...row.choices, String(row.value)])] : [];
  const options = keys.map((key) => ({ key, label: words?.[key] ?? key[0]!.toUpperCase() + key.slice(1), disabled: !row!.choices.includes(key) }));
  return (
    <Item title={name} desc={line} below={<Said text={said} bad />}>
      <span className="lever-seg">
        <Seg small label={`${name}: what happens first`} options={options} value={String(row?.value ?? "")}
          onChange={(key) => {
            if (!row || key === row.value) return;
            setSaid(null);
            save(row.key, key).catch((e: unknown) => setSaid(errorText(e)));
          }} />
      </span>
    </Item>
  );
}

function Grants({ onRevoked }: { onRevoked: (text: string) => void }) {
  const grants = useResource<{ grants: Grant[] }>(() => api<{ grants: Grant[] }>("/approvals/grants"), []);
  const [gone, setGone] = useState<Set<string>>(new Set());
  const [said, setSaid] = useState<string | null>(null);
  const revoke = (id: string) => {
    setSaid(null);
    api(`/approvals/grants/${encodeURIComponent(id)}/revoke`, { method: "POST" })
      .then(() => { setGone((was) => new Set(was).add(id)); onRevoked(REVOKED); grants.reload(); })
      .catch((e: unknown) => setSaid(errorText(e)));
  };
  if (!grants.data) return grants.error ? <Said text={grants.error} bad /> : null;
  const rows = grants.data.grants.filter((g) => !gone.has(g.id));
  return (
    <>
      <Group label="things you've allowed">
        {rows.length === 0 ? (
          <li className="p-5.5 text-center text-fg-dim">Nothing is allowed ahead of time.</li>
        ) : rows.map((g) => (
          <Item key={g.id} data-grant={g.id} title={g.what}
            desc={<span className="flex flex-wrap items-center gap-1.5">
              <span className="chip">{scopeChip(g.scope)}</span>
              <span className="chip chip-mono">{g.scope === "chat" ? CHAT_ENDS : endsChip(g.until)}</span>
              <span className="chip chip-mono" data-col="given-by">{`by ${g.given_by ?? "unknown"}`}</span>
              <span className="chip chip-mono" data-col="last-used">{usedChip(g.last_used)}</span>
            </span>}>
            <Button size="xs" onClick={() => revoke(g.id)}>Revoke</Button>
          </Item>
        ))}
      </Group>
      <Said text={said} bad />
    </>
  );
}

/** The two rows the prototype draws, and the other classes one tap behind. */
export function Levers({ byKey, save }: { byKey: Map<string, Setting>; save: Save }) {
  return (
    <div data-spec="settings.approvals">
      <Group label="when to ask me">
        {MAIN.map((c) => <ClassItem key={c.key} name={c.name} line={c.line} words={c.words} row={byKey.get(c.key)} save={save} />)}
      </Group>
      <Fold label="More situations" className="mt-3 text-ui text-fg-dim">
        <div className="mt-2">
          <Group label="more situations">
            {OTHER.map((c) => <ClassItem key={c.key} name={c.name} line={c.line} row={byKey.get(c.key)} save={save} />)}
          </Group>
        </div>
      </Fold>
    </div>
  );
}

/** What you allowed to go on, each with an end, revocable here. */
export function StandingGrants() {
  const [toast, setToast] = useState<string | null>(null);
  return (
    <div data-spec="settings.grants">
      <Grants onRevoked={setToast} />
      <p className="m-0 mt-2 text-body text-fg-dimmer">Each has an end; revoke any.</p>
      {toast ? <Toast message={toast} onGone={() => setToast(null)} /> : null}
    </div>
  );
}
