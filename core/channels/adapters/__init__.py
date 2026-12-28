"""One adapter per platform, mapping only: `discord` and `telegram`, each over a transport (`discord_sdk`, `telegram_sdk`: the one module
that imports its SDK); `loopback` (in memory, over `loopback_platform`) is a test double never registered. All pass the contract suite.
The channels service (`core/channels/service.py`) runs them with tokens from hostd through `lender`; the console's side is `client` (the
`ChannelHost` and a platform as the console sends to it), `door` (the chat door), `threads` (the `channel_threads` table) and `clock`."""

__all__ = ["client", "clock", "discord", "discord_sdk", "door", "lender", "loopback", "loopback_platform", "telegram", "telegram_sdk",
           "threads"]
