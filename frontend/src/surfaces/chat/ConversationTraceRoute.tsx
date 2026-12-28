/* THE ADDRESS OF ONE WHOLE CONVERSATION, `/chat/<id>/trace`: holds the lazy import and reads the
 * id off the path, so the page and the step rows it draws stay out of the entry chunk. */
import { lazy, Suspense } from "react";
import { useParams } from "react-router-dom";

import { Mono } from "../../kernel/ui/kit";

const ConversationTracePage = lazy(() => import("./ConversationTrace"));

export function ConversationTraceRoute() {
  const { sessionId = "" } = useParams<{ sessionId: string }>();
  return (
    <Suspense fallback={<Mono dim>loading the conversation…</Mono>}>
      <ConversationTracePage sessionId={sessionId} />
    </Suspense>
  );
}
