/* A plugin whose latest call found its key refused (a 401 or a 403 from its service): "Key rejected · Replace" on its row of the list, and a banner on its
 * page that says when and which tool, with the one tap that fixes it. Both read `key_refused` off the plugin (`core/plugins/adapters/keys.py`), the same
 * field the Vault's row reads, so no two pages can disagree. Replace leads to the plugin's row in the Vault, opened to take a new key; storing one clears
 * the mark, and so does the next call that answers. */
import { Link } from "react-router-dom";

import { agoWords } from "../../kernel/lib/morning";
import { visible } from "../../kernel/lib/visible";
import { Icon } from "../../kernel/ui/Icon";
import { Button, TAP } from "../../kernel/ui/kit";
import { Tag } from "../../kernel/ui/Tag";
import { KEY_REFUSED, replaceKeyPath, type KeyRefused } from "../../kernel/lib/keyRefused";

type Of = { name: string; title: string; key_refused?: KeyRefused };

/** The tag and its link on a row of the list. Nothing for a plugin whose key works, as far as its latest call knows. */
export function KeyRefusedTag({ plugin }: { plugin: Of }) {
  const refused = plugin.key_refused;
  if (!refused) return null;
  return (
    <span data-testid="key-refused" className="relative inline-flex items-center gap-2">
      <Tag tone="stop">{refused.sign_in ? KEY_REFUSED.signInTag : KEY_REFUSED.tag}</Tag>
      <Link to={replaceKeyPath(plugin.name)} aria-label={`${refused.sign_in ? KEY_REFUSED.signIn : KEY_REFUSED.replace}: ${visible(plugin.title)}`}
        className={`text-meta text-brand no-underline hover:underline ${TAP}`}>{refused.sign_in ? KEY_REFUSED.signIn : KEY_REFUSED.replace}</Link>
    </span>
  );
}

/** The banner above a plugin's page: what was refused, when, and the way to a new key. */
export function KeyRefusedBanner({ plugin }: { plugin: Of }) {
  const refused = plugin.key_refused;
  if (!refused) return null;
  return (
    <div role="status" data-testid="key-refused-banner" id={refused.sign_in ? "plugin-sign-in" : undefined} className="flex flex-wrap items-center gap-3 rounded-m bg-stop-soft px-4 py-3 text-ui text-fg">
      <Icon name="key" size={16} className="shrink-0 text-stop" />
      <p className="m-0 min-w-0 flex-1">
        <b>{refused.sign_in ? KEY_REFUSED.signInTag : KEY_REFUSED.tag}.</b>{" "}
        {KEY_REFUSED.says(visible(plugin.title), refused, agoWords(refused.at, Date.now()))}
      </p>
      <Button primary to={replaceKeyPath(plugin.name)}>{refused.sign_in ? KEY_REFUSED.signIn : `${KEY_REFUSED.replace} key`}</Button>
    </div>
  );
}
