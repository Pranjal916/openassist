/* The Source and Used in cards at the side of a plugin's page. Source says, in ONE trust phrase, whether anyone checked the plugin (`trustOf`), and keeps its
 * technical details one fold down: the image, version and pin the install card said (`sourceLine`) and the certificate each host of your network must present.
 * Used in names the spaces whose manifests list the plugin's source (`GET /spaces`), each a link to its page, and is not drawn for a plugin no space uses.
 * A plugin whose files are not whole has no source to read, and Source says nothing for it. */
import { useSpaces } from "../../kernel/lib/spaces";
import { Said } from "../../kernel/ui/feedback";
import { Fold } from "../../kernel/ui/kit";
import { SpaceTag } from "../../kernel/ui/SpaceTag";
import { Shown } from "../../kernel/ui/Shown";
import { LanPins } from "./Lan";
import { Side } from "./Side";
import { sourceLine } from "./words";
import type { PluginDetail } from "./types";

/** HOW FAR THE PLUGIN IS TRUSTED, ONCE, with no second word on the page to contradict it: Checked while the checked list vouches for the build installed;
 *  checked WHEN INSTALLED when the list now offers a different build (it no longer vouches for this one, and "different", not "newer": the list may as well
 *  have gone back, as `UPDATE_ON_OFFER` in core/plugins/app/pages.py says); no longer checked when the list dropped it; not checked for a registry server or a package,
 *  whose code nobody here reviewed. */
export function trustOf(plugin: Pick<PluginDetail, "source" | "publisher" | "update">): string {
  const [kind, ...rest] = (plugin.source ?? "").split(":");
  if (kind === "checked") {
    if (plugin.publisher === "checked") return "Checked · on the checked list";
    return plugin.update ? "Checked when installed · the checked list now has a different build (update ready)" : "No longer checked · the checked list dropped this build";
  }
  if (kind === "registry") return `Not checked · from the MCP registry (${rest.join(":")})`;
  if (kind === "package") return "Not checked · a package you added by its address";
  return "Not checked";
}

export function SourceCard({ plugin }: { plugin: PluginDetail }) {
  const image = plugin.servers?.[0]?.image;
  if (!plugin.source || !plugin.version || !image) return null;
  const line = sourceLine({ source: plugin.source, version: plugin.version, publisher: plugin.publisher ?? "other", image }, { trust: false });
  const pinned = (plugin.lan ?? []).filter((entry) => entry.tls?.pin || entry.tls?.ca);
  return (
    <Side title="Source">
      <p data-testid="plugin-trust" className="m-0 text-ui text-fg-dim"><Shown text={trustOf(plugin)} /></p>
      <Fold label="Technical details" testId="technical-details" className="mt-2">
        <p className="m-0 mt-1.5 font-mono text-meta text-fg-dimmer [overflow-wrap:anywhere]"><Shown text={line} /></p>
        {pinned.length ? <div className="mt-2"><LanPins entries={pinned} /></div> : null}
      </Fold>
    </Side>
  );
}

/** A space lists the sources of its plugins (`checked:github`, `registry:io.github.owner/server`, `package:<url>#sha256=<pin>`), never the name a plugin is installed under, so the plugin is looked up by its own `source`. */
export function UsedIn({ source }: { source: string | undefined }) {
  const spaces = useSpaces();
  if (spaces.error) return <Side title="Used in"><Said text={`Could not read your spaces: ${spaces.error}`} bad /></Side>;
  const used = source ? (spaces.rows ?? []).filter((space) => space.plugins.includes(source)) : [];
  if (!used.length) return null;
  return (
    <Side title="Used in">
      <ul aria-label="spaces that use it" className="m-0 flex list-none flex-wrap gap-2 p-0">
        {used.map((space) => (
          <li key={space.name}><SpaceTag name={space.name} title={space.title} hue={space.hue} /></li>
        ))}
      </ul>
    </Side>
  );
}
