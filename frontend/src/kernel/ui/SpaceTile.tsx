/* A space's tile, as the prototype draws it: its icon on a ground tinted from the space's hue, in the hue's own ink. The hue is one of the series tokens
 * (`--c1` to `--c6`, the manifest's `hue`), so a tint is a colour with a name; a space with none is tinted in the brand's. The tile is decorative: the
 * space's name is beside it. */
import { Icon, type IconName } from "./Icon";

const SIZE = { xs: ["size-4.5 rounded-sm", 12], sm: ["size-9 rounded-m", 18], lg: ["size-12 rounded-l", 24] } as const;

export const hueOf = (hue: string | null | undefined): string => (hue && /^c[1-6]$/.test(hue) ? `var(--${hue})` : "var(--brand)");

export function SpaceTile({ icon, hue, size = "sm" }: { icon: IconName; hue?: string | null; size?: keyof typeof SIZE }) {
  const [box, glyph] = SIZE[size];
  const tint = hueOf(hue);
  return (
    <span aria-hidden="true" className={`grid shrink-0 place-items-center ${box}`}
      style={{ background: `color-mix(in srgb, ${tint} 14%, var(--surface))`, color: `color-mix(in srgb, ${tint} 80%, var(--fg))` }}>
      <Icon name={icon} size={glyph} />
    </span>
  );
}
