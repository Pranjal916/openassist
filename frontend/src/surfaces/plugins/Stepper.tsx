/* The install's progress: its steps in a row, a check on each one done, the thinking mark on the one running, and the bar (`.bar-fill`, entry 4)
 * filling as they finish. A step that waits on the owner (the card) is current without dots: nothing is running. A job that `failed` marks the step it
 * stopped on with a cross and runs nothing. An update's last step is where it is measured against what the owner accepted, so it is named for that. A step
 * this page has no word for is shown alone. */
import { Icon } from "../../kernel/ui/Icon";
import { ProgressBar } from "../../kernel/ui/kit";
import { ThinkingMark } from "../../kernel/ui/Thinking";
import { STEP_WORDS } from "./words";

const WAITING_ON_YOU = "card";
const UPDATE_WORDS: Record<string, string> = { ...STEP_WORDS, card: "What changed" };

export function Stepper({ step, failed, update }: { step: string; failed?: boolean; update?: boolean }) {
  const words = update ? UPDATE_WORDS : STEP_WORDS;
  const known = Object.keys(words);
  const steps = known.includes(step) ? known : [step];
  const at = steps.indexOf(step);
  return (
    <div className="flex flex-col gap-2">
      <ol aria-label="install steps" className="m-0 flex list-none flex-wrap items-center gap-x-2 gap-y-1 p-0 text-meta">
        {steps.map((s, i) => (
          <li key={s} className="flex items-center gap-1.5">
            {i < at ? <Icon name="check" size={12} className="text-fg-dim" />
              : i === at && failed ? <Icon name="close" size={12} className="text-stop" />
              : i === at && s !== WAITING_ON_YOU ? <ThinkingMark /> : null}
            <span aria-current={s === step ? "step" : undefined}
              className={i === at ? `font-semibold ${failed ? "text-stop" : "text-fg"}` : i < at ? "text-fg-dim" : "text-fg-dimmer"}>
              {words[s] ?? s}
            </span>
            {i < steps.length - 1 ? <span aria-hidden="true" className="ml-1 h-px w-4 bg-line-hi" /> : null}
          </li>
        ))}
      </ol>
      <div className="max-w-[26rem]"><ProgressBar label="install progress" fraction={(at + (failed ? 0 : 1)) / steps.length} tone={failed ? "stop" : "neutral"} /></div>
    </div>
  );
}
