# Publish @kalitapp on the existing LivOps service

This adds a Bot API worker alongside the existing Telethon reader. Telegram users
open https://t.me/kalitapp; no public HTTP port or website domain is needed.
The token must actually belong to @kalitapp (startup verifies it).

## Before the cutover

- Back up the existing `/data` disk using the host's snapshot/backup facility.
  It holds `listings.db` and the owner's login. Keep backups private.
- Keep the current disk mounted at `/data` and the existing `API_ID`, `API_HASH`,
  `TG_PHONE`/`TG_SESSION` settings. Do not replace or delete `/data/session.txt`.
- Add a current BotFather token as the **secret** `BOT_TOKEN` in LivOps.
  The old token appeared in a shared transcript; replace it in BotFather before
  public launch. Never put the token in GitHub, logs, or a support message.
- Set `BOT_USERNAME=kalitapp`.
- `BOT_ALLOWED_USER_IDS` empty means public access. For an invited study, set a
  comma-separated list of participant Telegram numeric IDs. `/id` works even
  before admission. `BOT_ADMIN_IDS` grants aggregate `/stats` access and also
  admits those IDs to the pilot. Both lists reject invalid values at startup.

## Start command

Use this on the **same service with the same disk**, replacing its old watch command:

```sh
DATA_DIR=/data .venv/bin/python -u worker.py
```

Keep the existing dependency-install/build step (`pip install -r requirements.txt`).
If LivOps detects the new Dockerfile, choose Docker deployment instead; its CMD
already runs `worker.py`. Mount the same persistent disk at `/data` and supply the
same secrets. Do not run a second instance against the same Telegram bot/session.

`worker.py` runs both processes and restarts each one on its own: a reader crash
never takes the public bot down. Waits grow from 2 to 60 s (bot) and 10 to 300 s (reader).

**Memory.** Telethon needs about 185 MB while Python compiles it, about 50 MB afterwards.
Install with precompiled files, or every start pays the large figure:

```sh
rm -rf .venv && python -m venv --copies .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/python -m compileall -q -f --invalidation-mode unchecked-hash .venv/lib
```

`bot.py` must never import `main.py` or telethon; shared rules live in `core.py`
(a test checks this). 512 MB is enough; `no_capacity` on deploy means the server has
no free slot of the chosen size, so do not pick 2 GB.
There is no inbound web server. Do not add an HTTP health check for this worker.

On the first start, parser version 4 reparses the recent search window in bounded batches with expanded multilingual rules and the updated CBU reference rate (25 Dec 2026). SQLite adds availability/check timestamps and source health without removing existing participant records.
This may briefly delay the first reader scan. Bot users see a temporary wait message
if the database is not ready or is locked; they can search again.

## Verify live

1. Logs should contain `@kalitapp ready; public access` (or selected participant
   access), and the reader should continue its ordinary scan messages.
2. Open https://t.me/kalitapp from a test account, send `/start`, choose a language,
   agree to participate, select districts, rooms, budget, confirm, then search.
3. Open a source link; check the parsed district, rooms, price and availability
   against that post. A listing's presence in the database does not prove it is
   still available. The displayed rate is the configured approximate USD rate.
4. Check Next/Previous edits the same message, report a gone result, then use a second account with different
   filters. The second account must not inherit the first account's settings.
5. Use `/id`, add your ID to `BOT_ADMIN_IDS`, restart, then check `/stats`.
6. Restart the service and confirm login, saved filters and feedback persist.
7. Try `/delete`; the participant's preferences, snapshots and feedback are removed.

Startup refuses a token for another username or an existing webhook. Stop another
bot runner before this one; Telegram status 409 indicates conflicting polling or
webhook configuration. Do not blindly clear another deployment's webhook.

## Roll back

Restore the previous start command:

```sh
DATA_DIR=/data .venv/bin/python -u main.py watch
```

This stops the public bot and leaves the reader running. Bot state is in a separate
`/data/bot.db`; new listing columns are additive. Restore your backup only if needed; never overwrite the live session. Keep `/data` intact.
The parser price correction is independent and can stay in place.

## Study behavior and limits

- New users choose language, district(s), room count(s), budget and confirm. There is no owner-specific district or room default. Whole flats only; maklers may be included or hidden.
- Public output uses typed listing fields and validated public source links.
  It does not include stored phone numbers, contact usernames or full post text.
  Private-channel links are excluded. This does not determine source permissions
  or guarantee platform approval; review source and platform requirements separately.
- Only complete matches from the configured recent window are shown. Search returns
  up to 100 recent deduplicated results in a single editable card, one option at a time. Explicit district, then date, then broker estimate determine order. Repeated phone use is an estimate within the recent window.
- Feedback is one current vote per displayed result card. Repeated searches can show
  the same listing again; `/stats` counts card votes, not unique flats or independently
  verified accuracy. A 'gone' vote hides that link from the reporting user on future searches, not a global deletion.
- With BOT_TOKEN configured, the hosted watch worker indexes sources without sending private Saved Messages by default. Set scan.notify_owner=true to restore personal notifications. Standalone watch without BOT_TOKEN retains its old behavior.
  No AI API or additional listing website is introduced by this change.
- Preferences and Telegram ID expire 30 days after last use; result snapshots and
  votes expire 30 days after creation. Hourly cleanup runs during polling. `/delete`
  removes the participant records immediately. Raw incoming user text is not stored.
  Listing storage and host backups have separate, pre-existing retention behavior.
- Only one polling bot process is supported. This is a small research pilot, not
  a benchmarked high-traffic system. Search queries filtered rows from SQLite, caching compact broker counts for five minutes. The reader rotates bounded rechecks of recent cached ads; cached results can still be out of date. Telegram rate-limit errors are retried.
- Delivery is at least once around crashes/network timeouts: a reply can repeat if
  sending succeeds but the response/offset commit is lost. Offsets persist on disk.

## Offline validation

```sh
python test_kvartira.py
python -m unittest -v test_bot test_worker
```

All fixtures are synthetic; the tests do not log into Telegram or use a bot token.
Live verification requires the hosting session and current secret token.

Bot API reference: https://core.telegram.org/bots/api

## Updating the running LivOps service

The existing deployed branch is `codex/kalit-public-research-bot`. Deploy its latest
commit with the same start command, mounted disk, and environment variables. If the
host is already using the two-process supervised shell command, it can remain in
place. Do not run the new version alongside the existing version.

There are currently 24 configured sources. The result card reports how many were
successfully read in the last 30 minutes; this is not a promise that every post is
still available. Review channel permission, quality, and data retention before
expanding or charging for access.

Local verification:
```sh
python test_kvartira.py
python -m unittest test_bot test_worker -q
```

## Kalit v3: private Telegram dashboard

Set the secret/environment variable `BOT_ADMIN_IDS` to the owner's numeric Telegram
ID (send `/id` to the bot). Comma-separated IDs are supported if you intentionally
grant access to additional admins. After the worker starts, send `/admin` in the
private bot chat. The dashboard shows retained participants and completed search
counts, active and new users, daily and 7/30-day search attempts, matches/empty/errors,
engine duration, distinct shown result cards, language usage and reader coverage.
The **Demand** screen shows aggregate requested districts, room groups and budgets.

Per-user usage rows, search status/duration and selected filter categories expire
after 30 days; `/delete` removes the participant's analytics as well as preferences
and cards. Existing search totals are preserved, but detailed daily history starts
with this release. No raw message text, usernames, contact numbers or external links
are added to the analytics tables. The dashboard does not estimate link clicks.

Public search is streamlined: select a district (optional multi-district choice),
tap one of four room choices, choose a budget range or type your own,
and confirm. Technical monitoring and advanced details are not on the result card.

### Deleted posts

At search time the bot asks the reader (through `/data/live.db`) whether every result still
exists on Telegram and hides deleted or rented ones; it waits at most 6 s and never waits when
the reader is down. A card is checked again when opened if the answer is over 10 minutes old.
Each scan also rechecks up to 200 saved posts per channel.

### Notifications

Every ID in `BOT_ADMIN_IDS` gets a private message for each new user and each search:
districts, rooms, budget and how many options were found. People who joined after the
welcome text started to say so appear with their Telegram name and username; earlier
users only as the last four digits of their ID. Names live in `users` and go with it:
on `/delete`, or 30 days after the last use. The admin must have pressed `/start` in the bot once.

## Optional Anthropic diagnostic

Set `ANTHROPIC_API_KEY` as a **secret**, and optionally `ANTHROPIC_MODEL`.
Restart/redeploy the same worker and disk. Open `/claude` as an authorized
administrator, select **Run API check**, and then **Refresh**. A connected response
and the synthetic scores establish API connectivity, not accuracy on actual
channel content. Public search remains fully local and continues if Anthropic
is unavailable. Do not send Telegram-origin data or derived fields to the API.
