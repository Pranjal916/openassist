-- THE SPACE A CHANNEL CONVERSATION RUNS IN, UNDER THE CONSOLE'S MARK. A conversation's space decides which sealed memory areas its
-- turns may read (`core/memory/app/spacescope.py`), and `sessions.space` is a column the agent can write: a Discord conversation repointed at a
-- sealed space would read that space's notes into answers sent to discord.com. `space` is the space the console filed the chat's
-- conversation under, and the row's mark (v2, `core/channels/adapters/threads.py`: `mark`) covers it and `filed_ms`: the console puts that
-- space back before each message and stops relaying an answer once the conversation's space or the run's conversation is not the one it
-- marked. The owner's own change through the console (`PATCH /v1/sessions/{id}`) re-marks the row. A row marked under 161 does not verify
-- under v2: its chat opens a new conversation once (no bot is enrolled yet).
ALTER TABLE channel_threads ADD COLUMN space TEXT;
