---
last_reviewed: 2026-11-19
---

# Telegram

Talk to the assistant by DM to your own Telegram bot, as [Discord](discord.md) works, but in DMs only (no groups, no threads)
and up to 4,096 characters a message. **Never connected live:** each step is proven against a fake Telegram, not a real token.

## make and enrol the bot

1. Message **@BotFather** in Telegram: send `/newbot`, name it, copy the token.
2. **Settings → Notifications → Chat channels → Telegram → Set up**: paste the token, tick **I understand**, **Connect**. The
   token goes to the vault; Telegram checks it at once, and a refused one is said plainly, never repeated.
3. **Pair**, open the link it shows and press **Start** (or DM the bot the code). Tick **I understand**, press **Enrol**. A code
   sent from a group is refused.

## the security model

[Discord's](discord.md#the-security-model), with `api.telegram.org`, which keeps every answer, in place of discord.com.
