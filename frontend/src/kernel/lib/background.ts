/* How a card or a call that belongs to a background task says so: "Background · <title>". One spelling for the thread's card, the Approvals list, Today's Needs you and
 * Activity, so two cards for one file are told apart wherever they are listed: the task's and the chat's own. The title is the model's (the spawn wrote it), so this is
 * a plain string for a text node, never markup. */
export const backgroundOf = (title: string | null | undefined): string => `Background · ${title || "a background task"}`;

/** The longest chat name a card's line says whole; a longer one is cut with an ellipsis, since the line also says how long it has waited. */
const CHAT_NAME = 40;

/** How a card in a chat says which chat: "In “<its name>”", so the card just raised is told from one a chat left hours ago; "In a chat" for one with
 *  no name yet. The name is made from what was said, so it is a plain string for a text node too. */
export const inChat = (title: string | null | undefined): string => {
  const name = (title ?? "").trim();
  if (!name) return "In a chat";
  if (name.length <= CHAT_NAME) return `In “${name}”`;
  const cut = name.slice(0, CHAT_NAME - 1);
  const word = cut.lastIndexOf(" ");
  return `In “${(word > CHAT_NAME / 2 ? cut.slice(0, word) : cut).replace(/[\s.,;:]+$/, "")}…”`;
};
