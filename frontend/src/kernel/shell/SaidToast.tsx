/* THE SHELL'S TOAST FOR A PRESS THAT LEFT ITS PAGE ("Chat deleted.", "Task deleted."): mounted once, so it outlives the page that made it (`lib/said.ts`). */
import { unsay, useSaid } from "../lib/said";
import { Toast } from "../ui/Toast";

export function SaidToast() {
  const said = useSaid();
  if (!said) return null;
  return <Toast key={said.n} message={said.words} onGone={() => unsay(said.n)} testId="said-toast" />;
}
