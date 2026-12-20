# GrabMail Temporary Mail Discord Bot + Bluebox Web App

A private, interaction-driven temporary-mail bot built with Python 3.10+, `discord.py` 2.x, and `aiohttp`. It uses GrabMail's keyless API and has no background polling. **Commands work in servers, bot DMs, and (when enabled in the Developer Portal) user-install contexts; responses remain ephemeral/private.** The inbox uses a cleaner card-style embed, unread markers, relative timestamps, and quick action controls.

## Quick start on a VPS (one command)

Clone the repository, enter its directory, and run the installer/launcher:

```bash
git clone https://github.com/siddhantpashte123-hub/temp-mail-discord.git && cd temp-mail-discord && chmod +x start.sh && ./start.sh
```

On first run the script creates a Python virtual environment, installs dependencies, prompts for the bot token with hidden input, saves it to `.env` with restrictive file permissions, then starts the bot. Later runs reuse `.env` and start directly. For PM2 management and restart-on-crash, use the PM2 section below. Do not share `.env` or expose it in logs.

> The current repository URL is used above; if you fork or rename it, substitute your clone URL.

## Keep it running with PM2

PM2 can supervise this Python bot, restart it if the process exits, and retain logs. The ecosystem file uses the project virtual environment on both Linux/macOS and Windows.

### Linux VPS (recommended)

From the project directory:

```bash
chmod +x start-pm2.sh && ./start-pm2.sh
```

This installs Python dependencies, securely prompts for the bot token if `.env` is missing, installs PM2 through npm if needed, starts the bot, and saves the PM2 process list. Inspect/manage it with:

```bash
pm2 status
pm2 logs temp-mail-discord
pm2 restart temp-mail-discord
pm2 stop temp-mail-discord
```

For reboot persistence on Linux, run the `pm2 startup` command printed by the script (as root, it prints a systemd-specific command), then run `pm2 save`. This config deliberately uses **one** bot process; do not run multiple PM2 instances because they would duplicate polling/API usage.

### Windows

Install Node.js and Python 3.10+, open PowerShell in the bot directory, and run:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm install --global pm2
pm2 start ecosystem.config.cjs
pm2 save
pm2 status
pm2 logs temp-mail-discord
```

PM2's Windows behavior differs from its Linux systemd integration. For start-at-boot on Windows, create a Task Scheduler task at user logon that runs `pm2 resurrect` with the bot directory as the working directory. Keep `.env` in this folder.

The screenshot's `Privileged message content intent is missing` warning is expected for a slash-command-only bot; we intentionally avoid privileged intents, and slash commands do not require message-content intent. `Connection reset` is a gateway/network disconnect, not a PM2 configuration error; discord.py normally reconnects, while PM2 restarts only if the Python process exits. Check `pm2 logs temp-mail-discord` for the actual traceback if it keeps exiting.

## Bluebox website (port 1112)

The repository also includes a responsive white-and-blue web inbox, with mobile-specific layouts, larger touch controls, and a custom envelope/check illustration. It talks to GrabMail through the same-origin `web.py` backend, so it does not depend on browser CORS support or expose a GrabMail credential. It supports random/custom addresses, manual inbox refresh, message reading, OTP highlights, attachments, and delete. It does **not** auto-poll. Search/social metadata includes a canonical URL, Open Graph/Twitter preview, WebApplication structured data, `robots.txt`, and `sitemap.xml`; set `PUBLIC_SITE_URL=https://your-domain.example` in `.env` and use HTTPS/domain hosting for accurate indexing and share previews.

Run it directly after installing `requirements.txt` and configuring `ALLOWED_DOMAINS`:

```bash
WEB_PORT=1112 .venv/bin/python web.py
```

Then open `http://YOUR_SERVER_IP:1112` (allow TCP port 1112 in the VPS firewall/security group). Or run both the Discord bot and website under PM2:

```bash
pm2 startOrRestart ecosystem.config.cjs --update-env
pm2 save
pm2 status
```

PM2 manages them separately as `temp-mail-discord` and `temp-mail-web`; web logs are available with `pm2 logs temp-mail-web`. The website is unauthenticated, and GrabMail mailboxes are keyless: anyone who knows the exact address can read that inbox. Do not use it for sensitive accounts, and do not expose port 1112 publicly unless you accept that risk (use a firewall/reverse-proxy/access control for a private deployment). The web backend manually checks inboxes only and caps itself at 700 API requests per UTC day with global request pacing; this is a per-web-process guard, not a shared quota with the separate Discord bot.

## HTTP API for bots and automation

The web app exposes a small JSON API for server-side scripts and bots. No API key is required. Discover the available routes at `https://your-domain.example/api`, read the rendered Markdown guide at `/api/docs`, or import the OpenAPI 3.1 document from `/api/openapi.json`. Replace the example host with your `PUBLIC_SITE_URL`.

Core routes are `GET /api/config`, `GET /api/mailbox?address=...`, `GET /api/message/{message_id}?mailbox=...`, and `DELETE /api/message/{message_id}?mailbox=...`. See [API.md](API.md) for curl and Python examples. Browser scripts on another origin are not supported by default; server-side bots can call the HTTPS endpoints directly.

The API is keyless, just like the inbox: anyone who knows the exact mailbox address can read its messages. Keep addresses private and never use them for sensitive messages. The web process also applies a shared 700-upstream-request daily cap and request pacing; avoid polling loops.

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
