import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { installGlobalHandlers } from "./kernel/lib/clientError";
import { guardRestoredPages } from "./kernel/lib/signout";
import { applyStoredTheme, followOtherTabs } from "./kernel/lib/theme";
import { StreamProvider } from "./kernel/lib/stream";
import { App } from "./kernel/shell/App";
import { ErrorBoundary } from "./kernel/ui/ErrorBoundary";
import "./index.css";

const root = document.getElementById("root");
if (!root) throw new Error("no #root — the shell in core/surfaces/ui.py did not render");

/* Installed before the first render, so an error thrown while mounting is still reported.
   An error boundary only sees the render tree; these catch the rest — a throwing event
   listener, a rejected promise nobody awaited — which on a streaming client is most of what
   actually goes wrong. Until this shipped none of it reached the server at all. */
installGlobalHandlers();
/* This browser's own theme, on <html> before the first render (the served pages already did it before the first paint; the dev server does not serve them), and kept in step with
   another tab of this browser. */
applyStoredTheme();
followOtherTabs();
/* A page Back brings out of the back-forward cache is asked again, so a signed-out session never shows its last screen (`signout.ts`). */
guardRestoredPages();

createRoot(root).render(
  <StrictMode>
    {/* basename, because FastAPI serves this at /app and the router must not think the
        application lives at the origin. Every <Link to="/runs"> becomes /app/runs. */}
    <BrowserRouter basename="/app">
      {/* OUTSIDE StreamProvider, deliberately. The provider opens the live stream and holds
          the reconnect policy; if it throws, a boundary nested inside it never mounts and the
          page blanks exactly as it did before. The boundary has to be able to survive the
          failure of the thing it is protecting. */}
      <ErrorBoundary where="app">
        <StreamProvider>
          <App />
        </StreamProvider>
      </ErrorBoundary>
    </BrowserRouter>
  </StrictMode>,
);
