/* ONE PLAIN BANNER FOR A PART OF THE PRODUCT THAT IS NOT ANSWERING (`lib/services`): drawn on Today and above a conversation, and nowhere when everything answers. One part away is a headline
 * and the sentence for what waits; several are a headline over a short list. It has no button: there is nothing here to tap that would fix it, and it goes by itself on the next read. */
import { useAway } from "../lib/services";
import { Icon } from "./Icon";

export function ServiceBanner() {
  const away = useAway();
  if (!away.length) return null;
  const only = away.length === 1 ? away[0] : undefined;
  return (
    <div role="status" data-testid="service-banner" className="mb-4 flex max-w-[62ch] items-start gap-3 rounded-m bg-signal-soft px-4 py-3 text-ui text-fg">
      <Icon name="alert" size={16} className="mt-0.5 shrink-0 text-signal" />
      <div className="min-w-0 flex-1">
        {only ? (
          <>
            <p className="m-0 font-medium">{only.title}</p>
            <p className="m-0 mt-0.5 text-body text-fg-dim">{only.effect}</p>
          </>
        ) : (
          <>
            <p className="m-0 font-medium">Some parts of OpenAssist are not answering</p>
            <ul className="m-0 mt-1 flex list-none flex-col gap-1 p-0 text-body text-fg-dim">
              {away.map((part) => <li key={part.key}><span className="text-fg">{part.title}.</span> {part.effect}</li>)}
            </ul>
          </>
        )}
        <p className="m-0 mt-1.5 text-meta text-fg-dimmer">This checks again by itself.</p>
      </div>
    </div>
  );
}
