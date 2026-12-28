/* Where things sit on the map, in viewBox units. Five fixed columns, left to right: runs, the Sentinel wall, rooms, the Smokescreen wall, hosts. Keys sits on the model lane above the rooms.
 * Rows are the only thing that grows, and they grow down. */
export const W = 1120;
export const AX = 24, AW = 272, AR = AX + AW;
export const SX = 386, WL = SX - 12, WR = SX + 12;
export const RX1 = 446, RX2 = 686;
export const KX = 766;
export const HX = 810, HX2 = 1096;
const RISER = AR + 18;
/** The Keys box, and the lane the model calls ride (`LY`) from it to the provider. */
export const KB = { x: RX1, y: 38, w: RX2 - RX1, h: 62 } as const;
export const LY = 69;
/** Where the Sentinel wall starts, where the Smokescreen wall starts, the first room row and the space between rows. */
export const SW_TOP = 152, KW_TOP = 40, ROW0 = 180, PITCH = 40, AGT0 = 58;

/** A mark's place on its wall: slot 0 is the newest, nearest the wall. */
export const sentinelX = (slot: number): number => SX - 19 - slot * 10;
export const smokeX = (slot: number): number => KX - 19 - slot * 10;

/** A curve from a run to a door, as an SVG path. */
export const curve = (x1: number, y1: number, x2: number, y2: number): string => `M${x1} ${y1}C${x1 + 34} ${y1} ${x2 - 34} ${y2} ${x2} ${y2}`;
/** A run's way up to the Keys box when it sits below the model lane. */
export const riser = (y: number): string => `M${AR} ${y}C${AR + 10} ${y} ${RISER} ${y} ${RISER} ${y - 14}L${RISER} ${LY + 12}C${RISER} ${LY + 4} ${RISER + 4} ${LY} ${RISER + 12} ${LY}L${KB.x} ${LY}`;
