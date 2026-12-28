/* Update: the owner's offer on a plugin the checked list has another pin for (`update: {to}` on its row). The tap opens a sheet that says what the update changes,
 * read before anything is fetched (`GET /plugins/{name}/update`, `UpdateSheet`), and only the sheet's Update starts it (`POST /plugins/{name}/update`), opening the
 * job's own page ("Updating <name>"), which follows it to the card the owner taps when the new pin can do more, or to the sentence that says what an update that grew
 * nothing wrote. Nothing updates but that tap. */
import { lazy, Suspense, useState } from "react";

import { Button } from "../../kernel/ui/kit";
import { Tag } from "../../kernel/ui/Tag";
import { OFFER_SAME, OFFER_WHY, updateTo } from "./words";

const UpdateSheet = lazy(() => import("./UpdateSheet"));

/** The offer on a plugin's page: a quiet chip that says a newer checked build is there, and the tap that opens what it changes. The button names a version only when it is
 *  another one than the plugin has. */
export function UpdateButton({ name, to, installed }: { name: string; to: string; installed?: string }) {
  const version = updateTo(installed, to);
  const [open, setOpen] = useState(false);
  return (
    <>
      <Tag title={version ? `A different checked build is available. ${OFFER_WHY}` : `The checked list has a different build of the version you have. ${OFFER_WHY}`}>{version ? "Update available" : OFFER_SAME}</Tag>
      <Button size="xs" label={`Update ${name}`} onClick={() => setOpen(true)}>{version ? `Update to ${version}` : "Update"}</Button>
      {open ? <Suspense fallback={null}><UpdateSheet name={name} onClose={() => setOpen(false)} /></Suspense> : null}
    </>
  );
}
