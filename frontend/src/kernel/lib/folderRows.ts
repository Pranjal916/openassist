/* A plugin's folders as `PUT /plugins/{name}/settings {files}` takes them: the Folders setting (`surfaces/plugins/Files.tsx`) and the chat's "Allow changes" notice
 * (`surfaces/chat/SystemNotice.tsx`) build the same list, so both go through the one route and whatever rule it holds. */
import type { Folder, Mode } from "../../surfaces/plugins/types";

/** A folder as the settings route takes it. A mode goes only where it tightens what the plugin declared: an absent one means the ceiling, so
 *  a folder whose mode is the ceiling is saved as the owner left it, and a store that judges a written mode never judges one the owner did not set. */
export const folderRow = (path: string, dir: string, mode: Mode, ceiling: Mode) => ({ path, host_dir: dir, ...(mode === ceiling ? {} : { mode }) });

/** The whole list: every folder the plugin holds, this one replaced, a path with no folder left out. */
export const folderPayload = (rows: Folder[], path: string, dir: string, mode: Mode) =>
  rows.flatMap((r) => r.path === path ? [folderRow(path, dir, mode, r.ceiling)] : r.host_dir ? [folderRow(r.path, r.host_dir, r.mode, r.ceiling)] : []);
