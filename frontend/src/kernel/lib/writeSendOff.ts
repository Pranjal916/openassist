/* "TURN OFF <PLUGIN>'S WRITE AND SEND TOOLS", the refusal's second way out: the owner's group Off for the plugin whose tools fill the model's
 * window, in one tap. It reuses `PUT /plugins/{name}/tools` (which can only narrow) and keeps what each tool stood at, so its Undo puts them back one tool at
 * a time through `PUT /plugins/{name}/tools/{tool}`; an Allow that is not a read comes back at Ask, as the plugin page's own Undo does. It is offered only
 * while some write or send tool is not Off, so the tap always has something to do. */
import { useCallback, useEffect, useState } from "react";

import { api } from "./api";
import { errorText } from "../ui/feedback";
import { useResource } from "./useResource";

type Held = { name: string; direction: string; posture: string };
type Detail = { tools?: Held[] };
type Moved = { direction: string; tools: Record<string, string> };

/** The groups the way out turns Off: what a plugin writes or sends, never what it reads. */
const GROUPS = ["write", "send"] as const;

export type WriteSendOff = {
  /** True when some write or send tool of the plugin is not Off. Until the plugin has been read, and when it cannot be, false. */
  available: boolean;
  busy: boolean;
  failed: string | null;
  /** Turn both groups Off. Resolves with the way back, or null when nothing was written. */
  turnOff: () => Promise<{ putBack: () => Promise<void> } | null>;
};

/* EVERY CARD READING A PLUGIN'S TOOLS is told when an Undo has put them back, so a card drawn while they were Off (the re-ask replaced the one that was tapped) offers its Turn-off
   again without a reload. */
const readers = new Set<() => void>();

export function useWriteSendOff(plugin: string | null | undefined): WriteSendOff {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const base = plugin ? `/plugins/${encodeURIComponent(plugin)}` : null;
  const detail = useResource<Detail | null>(async () => {
    try {
      return base ? ((await api<Detail>(base)) ?? null) : null;
    } catch {
      return null;
    }
  }, [base]);
  useEffect(() => {
    readers.add(detail.reload);
    return () => { readers.delete(detail.reload); };
  }, [detail.reload]);
  const on = (detail.data?.tools ?? []).filter((t) => (GROUPS as readonly string[]).includes(t.direction) && t.posture !== "off");

  const turnOff = useCallback(async () => {
    if (!base || busy) return null;
    setBusy(true);
    setFailed(null);
    try {
      const was = Object.fromEntries(on.map((t) => [t.name, t.posture]));
      const moved: string[] = [];
      for (const direction of GROUPS) {
        if (!on.some((t) => t.direction === direction)) continue;
        const answer = await api<Moved>(`${base}/tools`, { method: "PUT", body: { direction, posture: "off" } });
        moved.push(...Object.keys(answer?.tools ?? {}));
      }
      detail.reload();
      if (!moved.length) return null;
      const direction = Object.fromEntries(on.map((t) => [t.name, t.direction]));
      const putBack = async () => {
        for (const name of moved) {
          const stood = was[name] ?? "ask";
          await api(`${base}/tools/${encodeURIComponent(name)}`, { method: "PUT", body: { posture: stood === "allow" && direction[name] !== "read" ? "ask" : stood } });
        }
        readers.forEach((reload) => reload());
      };
      return { putBack };
    } catch (error) {
      setFailed(`Not turned off: ${errorText(error)}`);
      return null;
    } finally {
      setBusy(false);
    }
  }, [base, busy, detail, on]);

  return { available: on.length > 0, busy, failed, turnOff };
}
