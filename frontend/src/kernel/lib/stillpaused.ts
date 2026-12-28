/* The words for a card the owner DENIED whose run is still paused (`GET /approvals?state=paused`): the process that runs turns could not be reached, so the deny stands and the held
 * call will never run, but the run waits for a second Deny to close it. One set of words, said where the owner is: the Approvals page's Still paused list, the thread's record under
 * the answer and the composer's foot. A surface that said "waiting for you to approve" over such a run would send the owner to approve what they refused. */
export const PAUSED = {
  title: "Still paused",
  line: "You denied this, so it will not run. The run is still paused: the process that runs turns could not be reached.",
  deny: "Deny again", trying: "Trying again…", open: "Open the turn",
  stillStuck: "Still paused. Nothing will run.",
  notCarried: (why: string): string => `Not carried on: ${why}`,
} as const;

/** What the chat says under the box while its run is in that state. */
export const STUCK = {
  foot: "You denied the card, so it will not run. The run is still paused: deny again to close it, or send a message to close it.",
} as const;
