/* The model menu's panel: where it lands, what it lists and how it goes away. Lazy (`ModelMenu.tsx`), because nobody needs the measuring, the portal or the Radix sheet until they open it.
 *
 * Desktop: a popover anchored to the pill, opening upward from the composer and downward from a box at the top, closing on the next click anywhere and on Escape, with Tab kept inside it.
 * A phone, and a menu opened with no pill to anchor to (a refusal's "Pick another model"): the same list in a sheet. The list is Auto (with its reason in a line), then the groups, each row a model with a hint of where it runs and how fast it usually answers, a check on the current one,
 * and "Manage models…" last. A provider can list hundreds of models, so a group shows its first few and a search appears to narrow the rest; nothing is a flat list of hundreds. */
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";

import { useNarrow } from "../lib/useNarrow";
import { AUTO_MODEL, autoWords, groupModels, healthWords, hintWords, type ChainHealth, type Listed } from "../lib/modelchoice";
import { memberSlug } from "../lib/words";
import { visible } from "../lib/visible";
import { Icon } from "./Icon";
import { Sheet } from "./Sheet";
import { Shown } from "./Shown";

/** How many models of one group show before the search is asked to narrow the rest; a search is drawn only when some group has more than that. */
const SHOWN = 6;
const WIDTH = 340;
const GAP = 6;
const EDGE = 8;

const ROW = "flex min-h-11 w-full cursor-pointer items-start gap-2 rounded-in border-0 bg-transparent px-2.5 py-2 text-left text-ui text-fg hover:enabled:bg-surface-2 disabled:cursor-default disabled:opacity-50 aria-selected:bg-surface-2";

function Check({ on }: { on: boolean }) {
  return on ? <Icon name="check" size={14} className="mt-1 shrink-0 text-brand" /> : <span className="mt-1 w-3.5 shrink-0" />;
}

/** The list itself, the same in the popover and the sheet. */
function Body({ value, models, chain, pick, close, noAuto }: {
  value: string; models: Listed[]; chain?: ChainHealth | null; pick: (id: string) => void; close: () => void; noAuto?: boolean;
}) {
  const [q, setQ] = useState("");
  const needle = q.trim().toLowerCase();
  const members = new Map((chain?.chain ?? []).map((m) => [m.model, m]));
  const groups = groupModels(models, chain, value === AUTO_MODEL || value === "" ? undefined : value);
  const longer = groups.some((g) => g.rows.length > SHOWN);
  const listed = models.some((r) => r.id === value);
  /* `[&>*]:shrink-0`: a row has a min height of its own, and a column that scrolls would otherwise squeeze it below its words. THE LISTBOX IS ONE: Auto, the current pick and each group's
     rows are its options (a group is `role=group` under its heading), and the search and "Manage models…" sit beside it, since an input and a link are no option. */
  return (
    <div className="flex max-h-[min(30rem,70vh)] flex-col gap-1 overflow-y-auto p-1.5 [&>*]:shrink-0">
      {longer ? (
        <input type="search" aria-label="Search models" placeholder="Search models" value={q} onChange={(e) => setQ(e.target.value)}
          className="mb-1 h-9 w-full rounded-in border border-line-hi bg-surface px-2.5 text-ui text-fg placeholder:text-fg-dimmer max-nav:h-11" />
      ) : null}
      <div role="listbox" aria-label="Models" className="flex flex-col gap-1">
        {!needle && !noAuto ? (
          <button type="button" role="option" aria-selected={value === AUTO_MODEL} aria-label="Auto" onClick={() => pick(AUTO_MODEL)} className={`${ROW} flex-col gap-0.5 pr-8 ${value === AUTO_MODEL ? "bg-surface-2" : ""}`}>
            <span className="flex w-full items-center gap-2">
              <b className="font-semibold">Auto</b><span className="text-meta font-semibold text-here">recommended</span>
              <span className="ml-auto">{value === AUTO_MODEL ? <Icon name="check" size={14} className="text-brand" /> : null}</span>
            </span>
            <span className="text-meta text-fg-dim">{autoWords(chain)}</span>
          </button>
        ) : null}
        {value !== AUTO_MODEL && value !== "" && !listed && !needle ? (
          <button type="button" role="option" aria-selected disabled className={ROW}>
            <Check on /><span className="min-w-0 flex-1 [overflow-wrap:anywhere]"><Shown text={`${memberSlug(value)[1]} · not listed now`} /></span>
          </button>
        ) : null}
        {groups.map((group) => {
          const rows = needle ? group.rows.filter((r) => r.id.toLowerCase().includes(needle)) : group.rows;
          if (!rows.length) return null;
          const shown = needle ? rows : rows.slice(0, SHOWN);
          return (
            <div key={group.name} role="group" aria-label={group.name}>
              <h3 className="m-0 px-2.5 pb-0.5 pt-2.5 text-eyebrow font-semibold uppercase tracking-wide text-fg-dimmer">{group.name}</h3>
              {shown.map((row) => {
                const status = members.get(row.id) ?? row.health;
                /* Only cooling gets here (a model that cannot be used is not listed): it is shown with when it is back, and not offered. */
                const cooling = status && !status.available ? healthWords(status) : null;
                return (
                  <button key={row.id} type="button" role="option" aria-selected={row.id === value} aria-label={visible(row.id)} disabled={cooling !== null} onClick={() => pick(row.id)} className={ROW}>
                    <Check on={row.id === value} />
                    <span className="min-w-0 flex-1">
                      <span className="block font-semibold [overflow-wrap:anywhere]"><Shown text={memberSlug(row.id)[1]} /></span>
                      <span className="block text-meta text-fg-dim"><Shown text={cooling ?? hintWords(row)} /></span>
                    </span>
                  </button>
                );
              })}
              {shown.length < rows.length ? <p className="m-0 px-2.5 pb-1 text-meta text-fg-dimmer">{`${rows.length - shown.length} more: type to search them.`}</p> : null}
            </div>
          );
        })}
      </div>
      {needle && !groups.some((g) => g.rows.some((r) => r.id.toLowerCase().includes(needle))) ? <p className="m-0 px-2.5 py-2 text-body text-fg-dim">No model matches that.</p> : null}
      {!groups.length && !needle ? <p className="m-0 px-2.5 py-2 text-body text-fg-dim">No model is connected yet.</p> : null}
      <div className="mt-1 border-t border-line pt-1">
        <Link to="/models" onClick={close} className="flex min-h-11 items-center gap-2 rounded-in px-2.5 text-ui font-semibold text-brand no-underline hover:bg-surface-2">
          <Icon name="sliders" size={14} />Manage models…
        </Link>
      </div>
    </div>
  );
}

export default function ModelMenuPanel({ anchor, value, models, chain, onPick, onClose, noAuto }: {
  /** The pill the popover hangs from. `null` is a menu asked for with no pill (a refusal's "Pick another model"): it has nothing to hang from, so it is the sheet, on a desk too. */
  anchor: RefObject<HTMLElement | null> | null;
  value: string; models: Listed[]; chain?: ChainHealth | null;
  onPick: (id: string) => void; onClose: (restoreFocus: boolean) => void; noAuto?: boolean;
}) {
  const phone = useNarrow();
  const sheet = phone || anchor === null;
  const panel = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState<{ left: number; top?: number; bottom?: number } | null>(null);
  const pick = (id: string) => { onPick(id); onClose(true); };

  /* Measured from the pill's own box in viewport coordinates (`position: fixed`), opened upward when the pill is in the lower half of the window (the composer) and downward otherwise,
     right edge to the pill's right edge, and kept inside the window. Before paint, so it is never drawn at the corner for a frame. */
  useLayoutEffect(() => {
    if (sheet) return;
    const box = anchor?.current?.getBoundingClientRect();
    if (!box) { setAt({ left: EDGE, top: EDGE }); return; }
    const left = Math.max(EDGE, Math.min(box.right - WIDTH, window.innerWidth - WIDTH - EDGE));
    const up = box.top > window.innerHeight / 2;
    setAt(up ? { left, bottom: window.innerHeight - box.top + GAP } : { left, top: box.bottom + GAP });
  }, [anchor, sheet]);

  /* Focus lands on the current model, so the keyboard starts where the eye does. Once the panel is placed, and not again. */
  const placed = at !== null;
  useEffect(() => {
    if (!placed) return;
    const options = Array.from(panel.current?.querySelectorAll<HTMLButtonElement>("[role=option]:not(:disabled)") ?? []);
    (options.find((o) => o.getAttribute("aria-selected") === "true") ?? options[0])?.focus();
  }, [placed]);

  /* A click elsewhere closes it before the thing underneath reacts (`pointerdown`), a resize closes it (its position is keyed to the window), and a scroll that moved the pill does. */
  useEffect(() => {
    if (sheet) return undefined;
    const open = anchor?.current?.getBoundingClientRect() ?? null;
    const away = (event: PointerEvent) => {
      const target = event.target as Node;
      if (panel.current?.contains(target) || anchor?.current?.contains(target)) return;
      onClose(false);
    };
    const gone = (event: Event) => {
      if (event.target instanceof Node && panel.current?.contains(event.target)) return;
      if (event.type === "scroll") {
        const now = anchor?.current?.getBoundingClientRect();
        if (now && open && Math.abs(now.top - open.top) < 1 && Math.abs(now.left - open.left) < 1) return;
      }
      onClose(false);
    };
    document.addEventListener("pointerdown", away);
    window.addEventListener("scroll", gone, true);
    window.addEventListener("resize", gone);
    return () => { document.removeEventListener("pointerdown", away); window.removeEventListener("scroll", gone, true); window.removeEventListener("resize", gone); };
  }, [anchor, onClose, sheet]);

  if (sheet) {
    return (
      <Sheet title="Model" onClose={() => onClose(true)} description="Auto, or one model for this conversation." width="w-[min(26rem,94vw)]">
        <Body value={value} models={models} chain={chain} pick={pick} close={() => onClose(false)} noAuto={noAuto} />
      </Sheet>
    );
  }
  /* What Tab and the arrows walk: the options that can be taken, the link and the search. The popover is portaled to the end of <body>, so without a wrap Tab would walk out of it and leave it open. */
  const reach = () => Array.from(panel.current?.querySelectorAll<HTMLElement>("[role=option]:not(:disabled), a, input") ?? []);
  const step = (delta: number) => {
    const options = reach();
    const here = options.findIndex((one) => one === document.activeElement);
    options[(here + delta + options.length) % options.length]?.focus();
  };
  return createPortal(
    <div ref={panel} role="dialog" aria-label="Choose a model"
      style={{ position: "fixed", left: at?.left ?? 0, top: at?.top, bottom: at?.bottom, width: WIDTH, maxWidth: `calc(100vw - ${EDGE * 2}px)`, visibility: at ? "visible" : "hidden" }}
      onKeyDown={(event) => {
        if (event.key === "Escape") { event.stopPropagation(); onClose(true); }
        else if (event.key === "ArrowDown") { event.preventDefault(); step(1); }
        else if (event.key === "ArrowUp") { event.preventDefault(); step(-1); }
        else if (event.key === "Tab") { event.preventDefault(); step(event.shiftKey ? -1 : 1); }
      }}
      className="card z-50 overflow-hidden shadow-lg">
      <Body value={value} models={models} chain={chain} pick={pick} close={() => onClose(false)} noAuto={noAuto} />
    </div>,
    document.body);
}
