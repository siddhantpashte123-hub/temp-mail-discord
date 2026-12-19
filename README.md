# GrabMail Temporary Mail Discord Bot

A private, interaction-driven temporary-mail bot built with Python 3.10+, `discord.py` 2.x, and `aiohttp`. It uses GrabMail's keyless API and has no background polling. **Commands work in servers, bot DMs, and (when enabled in the Developer Portal) user-install contexts; responses remain ephemeral/private.** The inbox uses a cleaner card-style embed, unread markers, relative timestamps, and quick action controls.

## Quick start on a VPS (one command)

Clone the repository, enter its directory, and run the installer/launcher:

```bash
git clone https://github.com/siddhantpashte123-hub/temp-mail-discord.git && cd temp-mail-discord && chmod +x start.sh && ./start.sh
```

On first run the script creates a Python virtual environment, installs dependencies, prompts for the bot token with hidden input, saves it to `.env` with restrictive file permissions, then starts the bot. Later runs reuse `.env` and start directly. Keep the process in `tmux`/`screen` for a persistent VPS session, or configure a systemd service. Do not share `.env` or expose it in logs.

> The current repository URL is used above; if you fork or rename it, substitute your clone URL.

## Manual installation

1. Install Python 3.10 or newer and Git.
2. In the [Discord Developer Portal](https://discord.com/developers/applications), create an application and add a Bot.
3. Under **Bot**, enable no privileged gateway intents; this bot uses only `discord.Intents.default()`.
4. Under **Installation**, enable both **Guild Install** and **User Install** contexts, and allow `applications.commands` for both. Under **OAuth2 → URL Generator**, select `bot` and `applications.commands`; invite it with permissions to use application commands and send embeds. Once invited, use `/tempmail` in a server or open the bot's DM and use `/tempmail` there. If user-install commands are not needed, DM commands still work in a DM with the installed bot; user installation additionally exposes commands in other supported contexts.
5. Install and configure:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   ```

   Put your bot token in `.env` as `DISCORD_BOT_TOKEN=...`. Set `ALLOWED_DOMAINS=grabmail.io` or a comma-separated list of domains. Optionally set `SYNC_GUILD_ID` to your development server ID for immediate guild command sync; without it, commands sync globally and can take time to appear.
6. Run `python bot.py`.

## Commands

- `/tempmail [email_or_prefix] [domain]` — interactive dashboard, refresh, random address, switch mailbox, and read by message ID.
- `/newmail [custom_prefix] [domain]` — make an address and check its inbox or generate another.
- `/inbox <email>` — view and refresh the newest messages; select one to read.
- `/read <email> <message_id>` — show message contents, detect likely verification codes, and delete the message.

Domains entered in `ALLOWED_DOMAINS` are normalized, de-duplicated, and format-validated. Custom local parts are sanitized. The bot applies user cooldowns and per-address request pacing to help respect GrabMail rate limits. Inbox/dashboard responses are kept compact, with message cards and a small set of controls. Use **🔔 DM alerts** to opt into new-message notifications. While the bot process remains online, it checks watched mailboxes no more than once per 90 seconds globally and stops after 900 checks per UTC day, leaving headroom below the free-tier daily ceiling. Alerts are in-memory and reset when the bot restarts; they are sent only to the user who enabled them. Keep DMs open to receive them. This opt-in monitoring is the only background polling; without enabling alerts, the bot makes no automatic mailbox checks.

## Custom domain DNS

Configure the domain's DNS with an MX record pointing to `smtp.grabmail.io` at **priority 10**. Allow DNS to propagate, then add the domain to `ALLOWED_DOMAINS` in `.env` (comma-separated), restart the bot, and verify mail delivery. Domain ownership and DNS access are your responsibility.

## Security and privacy disclaimer

Discord responses are ephemeral, but GrabMail's public/keyless API does not provide mailbox authentication. **Anyone who knows the exact email address may be able to read its messages.** Do not use these addresses for sensitive accounts, password resets, financial services, or confidential communications. Do not publish or reuse a mailbox address you want to keep private. Ephemeral messages are not a substitute for API-level access control.

Messages are expected to expire after five days according to the service behavior shown by the bot. Use only domains you control or are authorized to use. Protect your Discord bot token and `.env` file; reset the token immediately if it is exposed.
