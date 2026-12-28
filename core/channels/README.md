# core/channels

The owner writes to the assistant from a chat app (Discord first), in the same conversation as the browser. One
adapter per platform sits behind `ports.Channel` and runs in the channels service; the console runs the pump and does the thinking.
The design, the rules table, the flow and the tests are on [Channels](../../docs/specs/channels.md); adding a
platform is [`docs/extending.md`](../../docs/extending.md#chat-apps-the-channels-service).

Rules the page does not repeat:

- A card offers Approve only when its whole action fits on the message; the host fits it (`domain/card_fit.py`),
  the adapter shows what it is handed.
- Only a `channel_threads` row the console marked files a message, in the space the mark names; an agent-written
  `sessions.space` is put back, and an answer whose run or conversation left them is not sent (`adapters/threads.py`).
- Every platform call answers `Sent`; nothing sleeps past the 60 s rate-limit budget (`domain/ratelimit.py`).
- `registry.CHANNELS` is pure data over `domain/`: the service builds `ADAPTERS` from it and Settings draws its form from it.
