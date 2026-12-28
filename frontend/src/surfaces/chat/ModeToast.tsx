/* The mode toast: the kit's toast, named for what the chat's mode choice says in it. */
import { Toast } from "../../kernel/ui/Toast";

export function ModeToast({ message, onGone }: { message: string; onGone: () => void }) {
  return <Toast message={message} onGone={onGone} testId="mode-toast" />;
}
