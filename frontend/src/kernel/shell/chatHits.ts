/* THE CHATS ⌘K FINDS: what the owner typed, asked of the conversation list (`GET /sessions?q=`, which matches a title or the words of any
 * message), as rows that open the conversation. Asked a moment after the last key, for two letters or more, and only the newest few
 * come back, so typing never floods the list. The empty box lists the most recent few. A search that fails draws no rows and says so in the palette's own words, never as "nothing".
 */
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../lib/api";
import { clockOrDate } from "../ui/clock";
import type { SessionRow } from "../lib/turntypes";
import type { Command } from "./commands";
import { chatName } from "../lib/chatName";

/** The most chats the palette offers for one query. */
export const CHAT_HITS = 6;
const WAIT_MS = 180;

export function useChatHits(query: string): { rows: Command[]; failed: boolean } {
  const navigate = useNavigate();
  const [found, setFound] = useState<{ query: string; rows: SessionRow[] } | null>(null);
  const [failed, setFailed] = useState(false);
  const q = query.trim();
  useEffect(() => {
    if (q.length === 1) { setFound(null); setFailed(false); return undefined; }
    let alive = true;
    const timer = setTimeout(() => {
      api<SessionRow[]>(`/sessions?spoken_in=true&overhead=false&limit=${CHAT_HITS}${q ? `&q=${encodeURIComponent(q)}` : ""}`)
        .then((rows) => { if (alive) { setFound({ query: q, rows: Array.isArray(rows) ? rows : [] }); setFailed(false); } })
        .catch(() => { if (alive) { setFound(null); setFailed(true); } });
    }, WAIT_MS);
    return () => { alive = false; clearTimeout(timer); };
  }, [q]);
  // A result is shown only for the words it answered: the previous query's chats never sit under the next one's.
  const rows = found && found.query === q ? found.rows : [];
  return {
    failed: failed && q.length !== 1,
    rows: rows.map((row) => ({
      id: `chat:${row.id}`, title: chatName(row.title), group: q ? "chats" : "recent chats",
      hint: [row.match ?? row.snippet, clockOrDate(row.updated_ms)].filter(Boolean).join(" · "),
      run: () => navigate(`/chat/${encodeURIComponent(row.id)}`),
    })),
  };
}
