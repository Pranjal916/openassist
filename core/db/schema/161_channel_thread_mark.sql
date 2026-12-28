-- WHICH CHANNEL ROWS THE CONSOLE WROTE. A `channel_threads` row says which conversation the owner's next message on a chat is filed
-- under, and the agent can write this table: a row it repointed at a sealed space's chat, or any chat of the owner's, would have the owner's next
-- Discord message answered from that chat's history, and the answer sent to discord.com. `mark` is a keyed hash of the row's key, platform
-- and conversation under the console's key (`core/channels/adapters/threads.py`: `mark`), which the agent does not hold, so only a row the
-- console wrote files a message. A row from before this column has no mark: its chat opens a new conversation.
ALTER TABLE channel_threads ADD COLUMN mark TEXT;
