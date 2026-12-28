/* A group of buttons with `aria-pressed`: every choice is reachable by Tab, and the raised segment is the pressed one. That is right for a filter or a view (Organize by,
 * Show as). A group that is ONE SETTING with n values (Allow / Ask / Off) is `radio`: a radio group, one tab stop that sits on the chosen value, and the arrow keys (Home and
 * End too) move between the values. An arrow moves the focus and does not choose: a choice here is a write, and a key held down across Ask would otherwise write Allow on the
 * way to Off, so Space or Enter chooses, as on any button.
 * `small` is the size it wears inside a card header. `busy` is a write in flight: the group says so and ignores a press, and its buttons stay enabled, since a button that
 * disables itself under the finger that pressed it drops that finger's focus.
 */
import { useRef, type KeyboardEvent, type ReactNode } from "react";

export type SegOption<K extends string = string> = {
  key: K; label: ReactNode; hint?: string; disabled?: boolean;
};

export function Seg<K extends string>({ options, value, onChange, label, small, busy, radio }: {
  options: SegOption<K>[];
  value: K;
  onChange: (key: K) => void;
  /** The accessible name of the group: what is being chosen. */
  label: string;
  small?: boolean;
  busy?: boolean;
  /** One setting with n values: a radio group with arrow keys and one tab stop. */
  radio?: boolean;
}) {
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  const open = options.map((o, i) => (o.disabled ? -1 : i)).filter((i) => i >= 0);
  /* The one tab stop: the chosen value, or the first that can be chosen when none is. */
  const stop = options.findIndex((o) => o.key === value && !o.disabled) >= 0 ? options.findIndex((o) => o.key === value) : open[0];
  const move = (event: KeyboardEvent<HTMLButtonElement>, from: number) => {
    const at = open.indexOf(from);
    const to = event.key === "ArrowRight" || event.key === "ArrowDown" ? open[(at + 1) % open.length]
      : event.key === "ArrowLeft" || event.key === "ArrowUp" ? open[(at - 1 + open.length) % open.length]
      : event.key === "Home" ? open[0] : event.key === "End" ? open[open.length - 1] : undefined;
    if (to === undefined) return;
    event.preventDefault();
    buttons.current[to]?.focus();
  };
  return (
    <span role={radio ? "radiogroup" : "group"} aria-label={label} aria-busy={busy || undefined} className={`seg ${small ? "seg-sm" : ""}`}>
      {options.map((option, i) => (
        <button key={option.key} ref={(el) => { buttons.current[i] = el; }} type="button" title={option.hint} disabled={option.disabled}
          {...(radio ? { role: "radio", "aria-checked": option.key === value, tabIndex: i === stop ? 0 : -1, onKeyDown: (e: KeyboardEvent<HTMLButtonElement>) => move(e, i) }
            : { "aria-pressed": option.key === value })}
          onClick={() => { if (!busy) onChange(option.key); }}>
          {option.label}
        </button>
      ))}
    </span>
  );
}
