/* The Data section's "Export everything" row (`settings.export`): the memory
 * folder, conversations, tasks and the audit chain as one zip, from `POST /export`. Five states and
 * only five: idle, building, ready to download, failed with a reason, and refused over the
 * policy's size bound (`export_too_large`), whose sentence carries the figure and the bound. */
import { useEffect, useState } from "react";

import { ApiError, download } from "../../kernel/lib/api";
import { bytes as size } from "../../kernel/lib/format";
import { Button } from "../../kernel/ui/kit";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Item } from "./parts";

type State =
  | { kind: "idle" }
  | { kind: "building" }
  | { kind: "ready"; url: string; filename: string; bytes: number }
  | { kind: "failed"; reason: string }
  | { kind: "over"; reason: string };

const pad = (n: number): string => String(n).padStart(2, "0");

/** The file's name with its stamp in THIS machine's time. The server stamps in UTC (`openassist-export-20250101-023000.zip`), so an evening export in the Americas was dated the
 *  next day; the same moment, read in local time, is the day it was made. A name that is not in that shape is kept as the server gave it. */
export function localName(filename: string): string {
  const m = /^(.*-)(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})(\.[a-z]+)$/.exec(filename);
  if (!m) return filename;
  const [, head, y, mo, d, h, mi, sec, ext] = m;
  const at = new Date(Date.UTC(+y!, +mo! - 1, +d!, +h!, +mi!, +sec!));
  return `${head}${at.getFullYear()}${pad(at.getMonth() + 1)}${pad(at.getDate())}-${pad(at.getHours())}${pad(at.getMinutes())}${pad(at.getSeconds())}${ext}`;
}

export function ExportRow() {
  const [state, setState] = useState<State>({ kind: "idle" });
  /* The object URL holds the archive in memory until it is revoked. */
  useEffect(() => () => {
    if (state.kind === "ready") URL.revokeObjectURL(state.url);
  }, [state]);

  const build = () => {
    setState({ kind: "building" });
    download("/export").then(
      ({ blob, filename }) =>
        setState({ kind: "ready", url: URL.createObjectURL(blob), filename: localName(filename), bytes: blob.size }),
      (error: unknown) => setState(
        error instanceof ApiError && error.code === "export_too_large"
          ? { kind: "over", reason: error.message }
          : { kind: "failed", reason: errorText(error) }),
    );
  };
  const save = (ready: { url: string; filename: string }) => {
    const link = document.createElement("a");
    link.href = ready.url;
    link.download = ready.filename;
    link.click();
  };

  return (
    <Item id="set-export" data-spec="settings.export" title="Export everything"
      desc="Memory folders, conversations, tasks and the audit chain, as one archive."
      below={<>
        {state.kind === "building" ? (
          <Said text="Building the archive: memory, conversations, tasks, then the audit chain." />
        ) : null}
        {state.kind === "ready" ? (
          <Said text={`Ready · ${size(state.bytes)} · ${state.filename}. No vault entries, tokens or sign-in cookies are in it.`} />
        ) : null}
        {state.kind === "failed" ? <Said bad text={`Export failed: ${state.reason}`} /> : null}
        {state.kind === "over" ? <Said bad text={`Too big to export. ${state.reason}`} /> : null}
      </>}>
      {state.kind === "ready" ? (
        <Button primary onClick={() => save(state)}>Download</Button>
      ) : (
        <Button onClick={build} busy={state.kind === "building"} busyLabel="Building…">
          {state.kind === "failed" || state.kind === "over" ? "Try again" : "Export"}
        </Button>
      )}
    </Item>
  );
}
