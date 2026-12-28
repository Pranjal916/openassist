/* The folder browse sheet: the owner walks the folders of this machine from where the console starts them (the home, or `/home`), one level at
 * a time, and takes the one it is in (`GET /folders?path=`). The walk is the shared folder tree (`kernel/ui/FolderTree`), which draws only what the
 * rooms broker offers, so what this draws is what the card can accept. The typed path stays beside it: a list that cannot be read is said in the
 * broker's words and the field still works.
 *
 * Reached only through `lazy()` (the Sheet's Radix rule). A sheet is static: it takes no motion of its own. */
import { Button } from "../../kernel/ui/kit";
import { FolderTree, useFolderWalk } from "../../kernel/ui/FolderTree";
import { Sheet } from "../../kernel/ui/Sheet";

export default function FolderSheet({ who, from, onPick, onClose }: {
  /** Whose folder it is, as the sheet says it. */
  who: string;
  /** Where to open: the path already typed, or none for the start. */
  from: string;
  onPick: (path: string) => void;
  onClose: () => void;
}) {
  const walk = useFolderWalk(from);
  const { list } = walk;
  return (
    <Sheet title="Pick a folder" onClose={onClose} width="w-[min(38rem,92vw)]"
      description={`${who} sees this folder and nothing above it.`}>
      <div className="px-4 pb-4 pt-3">
        <FolderTree walk={walk} />
        <div className="mt-4 flex flex-wrap justify-end gap-2">
          <Button ghost onClick={onClose}>Cancel</Button>
          <Button primary disabled={!list || !list.pickable} title="Open a folder inside this one first."
            onClick={() => { if (list) onPick(list.path); }}>Use this folder</Button>
        </div>
      </div>
    </Sheet>
  );
}
