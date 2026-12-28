/* A block's byline, as the prototype draws it: the plugin that provides the widget, a small tile of its first letter (no hue, as `PluginAvatar`) and its name. */
export function Byline({ name }: { name: string }) {
  return (
    <>
      <span aria-hidden="true" className="grid size-[1.125rem] shrink-0 place-items-center rounded-[0.3125rem] bg-surface-3 text-[0.5625rem] font-bold text-fg-dim">
        {name.slice(0, 1).toUpperCase()}
      </span>
      <span className="truncate">{name}</span>
    </>
  );
}
