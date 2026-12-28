/* `/settings/apps`, "Use from other apps": the address Raycast, Open WebUI or any OpenAI client is pointed at (`#endpoint`, with the URL to copy) and the client tokens those apps
 * sign in with (`#tokens`, `Tokens`). */
import { useState } from "react";

import { Icon } from "../../kernel/ui/Icon";
import { Button, Page } from "../../kernel/ui/kit";
import { Said, errorText } from "../../kernel/ui/feedback";
import { useAnchor } from "../../kernel/lib/anchor";
import { Section } from "./parts";
import { Tokens } from "./Tokens";

/** The address an OpenAI client is pointed at: this console's own `/v1`, where the door answers `/v1/models`, `/v1/chat/completions` and `/v1/embeddings`
 *  (`core/api/v1/openai_compat.py`). Not `/api/v1`, which is the console's own API and has none of the three. */
export const endpointOf = (origin: string) => `${origin}/v1`;

function Endpoint() {
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const url = endpointOf(window.location.origin);
  const copy = () => {
    setSaid(null);
    (navigator.clipboard?.writeText(url) ?? Promise.reject(new Error("this browser would not copy it")))
      .then(() => setSaid({ text: "Copied." }))
      .catch((e: unknown) => setSaid({ text: `Not copied: ${errorText(e)}`, bad: true }));
  };
  return (
    <div className="card p-4">
      <p className="m-0 text-ui text-fg-dim">Use OpenAssist from Raycast, Open WebUI or any OpenAI client. Calls go through the same safety check and switches.</p>
      <div className="mt-3 flex items-center gap-2 rounded-in bg-surface-2 px-3 py-2 font-mono text-meta text-fg">
        <Icon name="link" size={14} className="shrink-0 text-fg-dim" />
        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{url}</span>
        <Button size="xs" ghost label="Copy the endpoint address" onClick={copy}><Icon name="copy" size={12} />Copy</Button>
      </div>
      <Said text={said?.text ?? null} bad={said?.bad} />
    </div>
  );
}

export default function Apps() {
  useAnchor(true);
  return (
    <Page title="Use from other apps">
      <div className="flex max-w-[var(--measure)] flex-col gap-8">
        <Section id="endpoint" title="Address"><Endpoint /></Section>
        <Section id="tokens" title="Access tokens"><Tokens /></Section>
      </div>
    </Page>
  );
}
