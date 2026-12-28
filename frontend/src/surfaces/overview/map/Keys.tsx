/* The model lane, along the top: Keys (hostd's vault and gateway, the chain in order), through hostd's own slot in Smokescreen, to the provider. The provider box is drawn only once a model
 * call has run. A model call is lit on the lane while the bus says one is under way. */
import { same, type Sel } from "../sel";
import { MAP } from "../words";
import type { MapModel } from "./build";
import { HX, HX2, KB, KX, LY } from "./geometry";
import { Node } from "./Node";
import { fit } from "./textfit";

type Props = { model: MapModel; sel: Sel | null; select: (s: Sel) => void };

export function Keys({ model, sel, select }: Props) {
  const { keys, provider } = model;
  return (
    <g>
      <line x1={KB.x + KB.w} y1={LY} x2={provider.shown ? HX : KX} y2={LY} strokeWidth={1.2} strokeDasharray="2 3" className={keys.lit ? "stroke-brand" : "stroke-line"} />
      <Node id="keys" label={`Keys, hostd: vault and model gateway${keys.chain ? `. Chain: ${keys.chain}` : ""}`} selected={same(sel, { k: "keys" })} onPress={() => select({ k: "keys" })}>
        <rect x={KB.x} y={KB.y} width={KB.w} height={KB.h} rx={12} strokeWidth={1.4} className={`${keys.lit ? "fill-brand-soft" : "fill-surface"} stroke-fg group-data-[sel=true]:stroke-brand group-focus-visible:stroke-brand`} />
        <text x={KB.x + 14} y={KB.y + 19} className="fill-fg text-[13px] font-semibold">{MAP.keys}</text>
        <g className="fill-none stroke-fg" strokeWidth={1.5}><rect x={KB.x + KB.w - 24} y={KB.y + 10} width={12} height={10} rx={2} /><path d={`M${KB.x + KB.w - 21} ${KB.y + 10}v-2.6a3 3 0 0 1 6 0V${KB.y + 10}`} /></g>
        <text x={KB.x + 14} y={KB.y + KB.h - 11} className="fill-fg-dimmer font-mono text-[9.5px]">{fit(keys.chain, 44)}</text>
      </Node>
      {provider.shown ? (
        <Node id="provider" label={`Model provider: ${provider.text}`} selected={same(sel, { k: "provider" })} onPress={() => select({ k: "provider" })}>
          <rect x={HX} y={LY - 15} width={HX2 - HX} height={30} rx={9} strokeWidth={provider.lit ? 1.6 : 1} className={`${provider.lit ? "fill-brand-soft stroke-brand" : "fill-surface stroke-line"} group-data-[sel=true]:stroke-brand group-focus-visible:stroke-brand`} />
          <text x={HX + 12} y={LY + 4} className={`font-mono text-[10px] ${provider.lit ? "fill-fg" : "fill-fg-dim"}`}>{fit(provider.text, 40)}</text>
        </Node>
      ) : null}
    </g>
  );
}
