/* The last line of defence for a render throw. Without it a throw in any view blanks the
 * entire app: white page, no message, and the only trace in a browser console nobody is
 * watching. Nothing on the server knows it happened, because every surface built to report
 * failures reads the server's own records, and a throw in the browser leaves none. `report()`
 * below is what closes that gap.
 *
 * Two jobs, separable on purpose. Keeping the app usable is this component's; telling the
 * server is `report()`'s, a plain function so the global handlers installed by `main.tsx` can
 * also call it for the errors React never sees: an unhandled promise rejection, a listener
 * that throws.
 */
import { Component, type ErrorInfo, type ReactNode } from "react";

import { report } from "../lib/clientError";

type Props = { children: ReactNode; where?: string };
type State = { error: Error | null };

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    report({
      kind: "render",
      message: error.message,
      stack: error.stack || "",
      where: this.props.where || "app",
      componentStack: info.componentStack || "",
    });
  }

  render(): ReactNode {
    const { error } = this.state;
    if (!error) return this.props.children;

    /* Deliberately not a generic apology. Error copy says what went wrong and what to do, and
       here the most useful thing it can say is that the failure has already been reported,
       because otherwise the reasonable assumption is that nobody knows. Reload is offered
       rather than performed: a boundary that reloads itself can loop on a deterministic
       render error. */
    return (
      <div className="p-6 max-w-2xl">
        <h2 className="text-lg font-semibold mt-0">This screen stopped rendering</h2>
        <p>
          Nothing was interrupted — this is the browser, not the server.
        </p>
        <p className="text-sm opacity-80">
          Already reported — it is recorded in the server's <code>client_errors</code> table.
        </p>
        {/* Token classes only: `index.css` switches Tailwind's default palette off
            (`--color-*: initial`), so a default-palette class here compiles to nothing and the
            block holding the error text would be transparent. The app picks its theme with
            `data-theme` on <html>, not `prefers-color-scheme`, so a `dark:` variant would not
            follow it either. */}
        <pre className="text-xs overflow-x-auto p-3 rounded-sm bg-surface-2 border border-line">
          {error.message}
        </pre>
        <button type="button" className="mt-2 underline"
          onClick={() => { window.location.reload(); }}>
          Reload this page
        </button>
      </div>
    );
  }
}
