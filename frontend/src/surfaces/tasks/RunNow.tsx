/* Run now: the press that starts a task without waiting for its clock. One
 * button, on a row and on a task's page. While the request is on its way or the task has a run
 * going, it is busy and starts nothing more.
 */
import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";

/** Said where a task that is off is asked to run: the sentinel mints a task no capability while it is off, so the run could only fail. */
export const OFF_WORDS = "It is off, so it will not run. Switch it on first.";

export function RunNow({ busy, onPress, off = false, big = false }: {
  busy: boolean; onPress: () => void;
  /** The task is off: the press is not offered, and says why. */
  off?: boolean;
  /** The primary one on a task's page. */
  big?: boolean;
}) {
  const props = {
    busy, onClick: onPress, disabled: off, title: off ? OFF_WORDS : undefined, busyLabel: <><Icon name="play" size={big ? 14 : 12} />Running…</>,
    ...(big ? { primary: true } : { size: "xs" as const }),
  };
  return <Button {...props}><Icon name="play" size={big ? 14 : 12} />Run now</Button>;
}
