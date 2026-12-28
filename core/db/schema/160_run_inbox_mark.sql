-- WHICH INBOX ROWS THE CONSOLE WROTE. A retry of a message follows the row its `client_msg_id` names (`core/chat.py`: `seen`, `sent`), and the agent
-- can write this table: a row it planted, or one it rewrote, would hand the owner's retry to a run of its choosing. `mark` is a keyed hash of the row's
-- conversation, client id, run and thread row under the console's key (`core/runs/inbox.py`: `mark`), which the agent does not hold, so only a row the console
-- wrote answers a retry. A row from before this column has no mark: a retry of it is a new message.
ALTER TABLE run_inbox ADD COLUMN mark TEXT;
