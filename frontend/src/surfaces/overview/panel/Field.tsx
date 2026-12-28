/* The pieces a panel is made of. A field is a label and a value, and, where the label does not say it, a note in small plain words under the value (the stretch the figure covers, what it is not): a
 * field with no value is not drawn, so the panel only ever says what the read held. A value given as a string is drawn through `Shown` here, so no word of the server's reaches the panel as anything but text with its acting characters written out. */
import type { ReactNode } from "react";

import { Shown } from "../../../kernel/ui/Shown";

type FieldSpec = { label: string; value: ReactNode; note?: string };

const empty = (v: ReactNode): boolean => v === null || v === undefined || v === false || v === "";

/** A row that stands for a field the read did not carry is `false`, `null`, `undefined` or `""`, so a row may be written as `held && { … }`. */
export type Row = FieldSpec | null | false | undefined | "";

export function Fields({ rows }: { rows: readonly Row[] }) {
  const shown = rows.filter((r): r is FieldSpec => !!r && !empty(r.value));
  if (!shown.length) return null;
  return (
    <dl className="m-0 mb-1.5 grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-3 gap-y-2">
      {shown.map((r) => (
        <div key={r.label} className="contents">
          <dt className="text-meta text-fg-dimmer">{r.label}</dt>
          <dd className="m-0 break-words font-mono text-[11.5px] text-fg">{typeof r.value === "string" ? <S>{r.value}</S> : r.value}{r.note ? <em data-note className="mt-px block text-[9.5px] not-italic text-fg-dimmer opacity-85">{r.note}</em> : null}</dd>
        </div>
      ))}
    </dl>
  );
}

const TONE = { ok: "bg-here-soft text-here", bad: "bg-stop-soft text-stop", held: "bg-signal-soft text-signal", neutral: "bg-surface-2 text-fg-dim" } as const;

export function Pill({ tone = "neutral", children }: { tone?: keyof typeof TONE; children: ReactNode }) {
  return <span data-pill className={`mb-3 inline-flex items-center gap-1.5 rounded-pill px-2.5 py-1 font-mono text-[11px] font-semibold ${TONE[tone]}`}>{children}</span>;
}

/** A server's words, drawn as text with every character that acts written out. */
export const S = ({ children }: { children: string }) => <Shown text={children} />;

export const Heading = ({ children }: { children: ReactNode }) => <h4 className="mb-1.5 mt-4 font-mono text-[10px] font-medium uppercase tracking-[0.08em] text-fg-dimmer">{children}</h4>;
export const Note = ({ children }: { children: ReactNode }) => <p className="m-0 mb-3 text-fg-dim">{children}</p>;
export const Env = ({ children }: { children: ReactNode }) => <div className="mb-3 rounded-in border border-dashed border-signal-solid bg-surface-2 px-3 py-2.5 leading-snug text-fg">{children}</div>;
export const Empty = ({ children }: { children: ReactNode }) => <div className="py-1 text-meta text-fg-dimmer">{children}</div>;

const DOT = { allowed: "bg-here", denied: "bg-stop", held: "bg-signal-solid", none: "bg-fg-dimmer" } as const;

/** One line of a list in the panel: a dot, a name, what it is, and when; pressing it opens that thing. */
export function Li({ dot = "none", name, tag, time, onPress }: { dot?: keyof typeof DOT; name: ReactNode; tag?: ReactNode; time?: ReactNode; onPress?: () => void }) {
  const inner = (
    <>
      <i className={`size-[7px] flex-none rounded-full ${DOT[dot]}`} />
      <span className="min-w-0 flex-1 truncate">{typeof name === "string" ? <S>{name}</S> : name}</span>
      {tag ? <span className="flex-none rounded-pill bg-surface-2 px-2 text-[10px] text-fg-dim">{typeof tag === "string" ? <S>{tag}</S> : tag}</span> : null}
      {time ? <span className="flex-none text-fg-dimmer">{typeof time === "string" ? <S>{time}</S> : time}</span> : null}
    </>
  );
  const cls = "flex w-full items-center gap-2 border-0 border-b border-line bg-transparent py-1.5 text-left font-mono text-[11.5px] text-fg";
  return onPress ? <button type="button" onClick={onPress} className={`${cls} cursor-pointer hover:underline`}>{inner}</button> : <div className={cls}>{inner}</div>;
}

export const Link = ({ onPress, children }: { onPress: () => void; children: ReactNode }) => (
  <button type="button" onClick={onPress} className="cursor-pointer border-0 bg-transparent p-0 font-[inherit] text-brand underline underline-offset-2">{children}</button>
);
