---
last_reviewed: 2026-11-16
---

# Discord

Talk to the assistant by DM to a private bot, or in one channel of your own private server: the same sessions as the
browser, the same Stop, and a message sent while it works steers the run. The bot runs in the channels service, which holds
its token and reaches only Discord. Only the compose deployment runs it: on the host lane, Settings says so.

## make the bot

Once, in the Discord developer portal (discord.com/developers/applications):

1. **New Application**, and give it a name.
2. **Installation**: set the install link to **None**. **Bot**: turn **Public Bot off**, so nobody else can add it anywhere.
3. **Bot → Privileged Gateway Intents**: turn **Message Content Intent on**; leave Presence and Server Members off.
   Without it the bot sees that a message arrived but not its words, and Check fails with `PrivilegedIntentsRequired`.
4. **Bot → Reset Token**, and copy the token. Paste it nowhere except the enrol card below.

## enrol it

In OpenAssist, **Settings → Notifications → Chat channels → Discord → Set up**. Paste the token, read the card, tick **I
understand**, then **Connect**. The token goes straight to the vault and is never shown again; Discord checks it at once, and says
plainly if it refuses it. The bot now obeys nobody.

1. **Add the bot to your server** (the card's link) asks for View Channels, Send Messages, Send Messages in Threads, Create Public
   Threads, Read Message History and Attach Files. Use a private server with only you in it; Discord lets you DM a bot only once you share a server.
2. **Pair** shows a one-time code: ten minutes, used once, dead after five other messages. From your own account send it to the bot
   in a DM, or in the one channel it should answer in.
3. The card names the account that sent it, and where. Tick **I understand** and press **Enrol**.

**Check** reconnects (it asks Discord nothing while the bot is live), **Pair again** moves it to another account or channel,
**Replace** takes a new token, **Remove** forgets it. The Vault lists it as `discord · chat bot`.

Enrolling is done only from the browser, signed in, on that page: an API token cannot do it, because the account you enrol is who
the bot obeys. The bot reconnects whenever the channels service restarts. If Discord ends the bot for good (a reset token, the content intent
off), the card stops saying Live and says why: **Replace** with the new token, or Check once the intent is back on.

## what it does

- **A DM** is one conversation. `/new` starts another; `/stop` is Stop; `/status` says which conversation the DM is filed under.
  Type them as plain messages.
- **In your channel**, each top-level message opens a thread, and the thread is its own conversation for its life.
- **Answers** stream into one message, edited about once a second; a long one arrives in pieces of up to 2,000 characters (code
  blocks whole), and past eight pieces as an `answer.md` file.
- **A run that stops for you** (an approval card, a plan) says so in the chat and waits for you in the browser.
- Conversations started from Discord show in Chat like any other, marked as come from Discord.

## what it does not do

- **Approvals.** A card is approved or denied in the browser only.
- **Files and quotes.** An attached file is named, not read. In a reply or a forward only the words you typed are read, and the bot
  says what it left out.
- **Backfill.** A message sent while the channels service was down is not answered. Send it again.
- **Anyone else.** It never answers another person, a bot or a webhook (see below).

## the security model

- **Only your user ID is obeyed**, only in your DM or your enrolled channel (or a thread under it) of your enrolled server. A copied
  display name, a bot or webhook carrying your ID, you elsewhere: each is dropped and counted (the card shows how many), never kept.
  With nothing enrolled, nobody is obeyed.
- **The check runs twice, outside the Discord code**: in the channels service on delivery, and in the console before your words reach a turn.
  Your words go from memory to the turn, never through a database row the agent could write.
- **The token** lives in hostd's vault, which lends it to the channels service alone; every read is in the vault's access log, and it is never in an answer, a log line, the
  agent's environment or the model's context.
- **What leaves the machine**: every answer in a Discord chat is sent to discord.com, and Discord keeps it.
- **Anyone who can see the enrolled channel reads the answers.** Only you are obeyed, but every member who can see that channel or a
  thread under it sees the answers. Use DMs only, or a private server with only you in it. A group DM is never answered: only your one
  DM with the bot counts. Answers ping nobody and Discord fetches no link in them. The channels service reaches Discord only through
  its own egress proxy, which allows `discord.com` and `*.discord.gg`.
- **Your Discord account is outside these walls.** Someone signed in as you in Discord can talk to the assistant as you, which is
  why approvals stay in the browser.
