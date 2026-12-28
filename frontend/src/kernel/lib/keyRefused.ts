/* A plugin whose latest call found its key refused (a 401 or a 403 from its service), in the words every page that draws it shares: the Plugins list and the
 * plugin's page, the Vault's row for the key, and a chat's tool row. The fact is the plugin's `key_refused` (`core/plugins/adapters/keys.py`), gone once a call
 * answers or a new key is stored. */
import { toolWords } from "./morning";

/** When, which tool, and `sign_in` for a plugin that signs in rather than holding a typed key. */
export type KeyRefused = { at: number; tool: string; sign_in?: true };

/** Where Replace leads for a plugin whose key was refused: its row in the Vault, opened to take a new key (a sign-in's row offers Reconnect there). The chat's
 *  notice for the same failure leads here too (`core/runs/notices.py`, `CREDENTIAL_REFUSED`), so a chat never offers two different taps for it. */
export const replaceKeyPath = (plugin: string) => `/vault?replace=${encodeURIComponent(plugin)}`;

/** A plugin whose latest call found its key refused, in the words the list, its page, the Vault and a chat's tool row share. */
export const KEY_REFUSED = {
  tag: "Key rejected",
  replace: "Replace",
  signInTag: "Sign-in rejected",
  signIn: "Sign in again",
  /** "GitHub rejected its key when Get me ran, 12m ago. Calls that need it fail until you replace it." */
  says: (title: string, refused: KeyRefused, ago: string) =>
    `${title} rejected its ${refused.sign_in ? "sign-in" : "key"}${refused.tool ? ` when ${toolWords(refused.tool)} ran` : ""}, ${ago}. `
    + `Calls that need it fail until you ${refused.sign_in ? "sign in again" : "replace it"}.`,
};
