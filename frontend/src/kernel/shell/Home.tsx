/* `/`: where the app opens. A stack nobody has set up (the first-run state is still new, and there is no chat yet) opens the first-run steps; any other opens Today. A read that
 * fails opens Today: a failed read of whether to greet someone must not be what keeps them out. */
import { Navigate } from "react-router-dom";

import { api } from "../lib/api";
import { useResource } from "../lib/useResource";
import { Skeleton } from "../ui/State";

type Settings = { settings?: { key: string; value: unknown }[] };

/** New, and nothing said in any chat: both, so a stack that has been used and never finished its setup is not greeted as a stranger. */
async function isFresh(): Promise<boolean> {
  const [settings, chats] = await Promise.all([api<Settings>("/settings"), api<unknown[]>("/sessions?spoken_in=true&overhead=false&limit=1")]);
  const state = settings.settings?.find((s) => s.key === "setup.state")?.value;
  return state === "new" && Array.isArray(chats) && chats.length === 0;
}

export function Home() {
  const fresh = useResource<boolean>(isFresh, []);
  if (fresh.error) return <Navigate to="/today" replace />;
  if (fresh.data === null) return <div className="py-4"><Skeleton /></div>;
  return <Navigate to={fresh.data ? "/welcome" : "/today"} replace />;
}
