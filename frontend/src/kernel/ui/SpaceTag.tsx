/* A space's name as the prototype draws it wherever something says where it is used: a filled tag, a link to the space's page, with a dot in the space's
 * hue before the name when the space carries one. */
import { Link } from "react-router-dom";

import { Shown } from "./Shown";
import { hueOf } from "./SpaceTile";

export function SpaceTag({ name, title, hue }: { name: string; title: string; hue?: string | null }) {
  return (
    <Link to={`/spaces/${encodeURIComponent(name)}`} className="spc">
      {hue ? <span aria-hidden="true" className="inline-block size-2 shrink-0 rounded-pill" style={{ background: hueOf(hue) }} /> : null}
      <Shown text={title} />
    </Link>
  );
}
