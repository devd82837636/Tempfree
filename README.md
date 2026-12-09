# Free Temp Mail Telegram Bot

Free disposable email bot. 16 free providers, auto round-robin, daily limits, multi force-sub, one `/admin` panel.

## Features
- One button: **📧 New Mail** (provider picked automatically, one after another)
- Free limits: **4 mails/day**, **15 received messages/day** per user (admin can change in /admin)
- OTP + verification-link extraction, HTML mail -> text
- Multi force-sub: `request` (only join-request needed, NOT approved), `normal`, `auto` (auto-approve)
- Polling throttle in `bot/manager.py` (min 15s, slows to 30s/60s/120s, per-provider gaps, 429 pause, circuit breaker)
- User commands: /start /new /mail /inbox /read /delete /history /limit /providers /help /about /ping
- Admin: only `/admin` (buttons: stats, providers on/off + test, force-sub, limits, broadcast, ban/unban)

## Providers
mail.tm, mail.gw, GuerrillaMail, DropMail, Maildrop, CatchMail, Mailistry, Zeppost, GrabMail*, MailForSpam,
TempMail.plus (tmplus), HarakiriMail*, Inboxes*, Mail123*, DevMail*, Mailsac (needs free key).
`*` = experimental (API not fully verified): if it fails, the circuit breaker pauses it automatically.
Not included (need paid/trial accounts or no usable API): mailosaur, mailslurp, testmail.

## Deploy (Render free)
1. @BotFather -> /newbot -> copy token.
2. mongodb.com/atlas -> free M0 cluster -> Database Access (user+password) -> Network Access `0.0.0.0/0` -> Connect -> copy URI.
3. Your Telegram ID: @userinfobot.
4. Push this folder to a new GitHub repo.
5. render.com -> New -> Web Service -> connect repo. Runtime Python, plan Free,
   Build `pip install -r requirements.txt`, Start `python -m bot.main`.
6. Environment: `BOT_TOKEN`, `MONGO_URI`, `ADMIN_IDS`.
7. Deploy. Keep it awake: uptimerobot.com -> HTTP monitor on `https://<app>.onrender.com/health` every 5 min.
8. Force-sub: add bot as admin (Invite users permission) in each channel -> /admin -> Force-Sub -> Add.

## Notes
- Render free has no disk: all data lives in MongoDB. Mails auto-delete after 24h.
- Public-inbox providers (maildrop, tmplus, mailforspam...) can be read by anyone who guesses the address.
- Test logic: `python -m tests.test_core`
