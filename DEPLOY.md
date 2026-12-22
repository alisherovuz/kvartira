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

`worker.py` runs both processes and stops the other if either exits, allowing the
hosting restart policy to recover the pair. Configure the host to restart on failure.
There is no inbound web server. Do not add an HTTP health check for this worker.

On the first start, parser version 3 reparses saved posts and fixes prices where a
floor notation touched the amount (`2/1/9 351$` was incorrectly read as `$9,351`).
This may briefly delay the first reader scan. Bot users see a temporary wait message
if the database is not ready or is locked; they can search again.

## Verify live

1. Logs should contain `@kalitapp ready; public access` (or selected participant
   access), and the reader should continue its ordinary scan messages.
2. Open https://t.me/kalitapp from a test account, send `/start`, choose a language,
   agree to participate, set district/rooms/budget, and search.
3. Open a source link; check the parsed district, rooms, price and availability
   against that post. A listing's presence in the database does not prove it is
   still available. The displayed rate is the configured approximate USD rate.
4. Rate a result, check pagination, then use a second account with different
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
`/data/bot.db`; the source listings schema is unchanged. Keep `/data` intact.
The parser price correction is independent and can stay in place.

## Study behavior and limits

- Default search is inherited from config.toml: Shayxontohur, two rooms, $300–500,
  whole flats, likely maklers hidden. Each participant can change these filters.
- Public output uses typed listing fields and validated public source links.
  It does not include stored phone numbers, contact usernames or full post text.
  Private-channel links are excluded. This does not determine source permissions
  or guarantee platform approval; review source and platform requirements separately.
- Only complete matches from the configured recent window are shown. Search returns
  up to 100 recent deduplicated results, three at a time. Classification is a rule-based
  estimate, and repeated phone use is measured within that recent window.
- Feedback is one current vote per displayed result card. Repeated searches can show
  the same listing again; `/stats` counts card votes, not unique flats or independently
  verified accuracy. A 'gone' vote records an observation, not a global deletion.
- The existing reader still collects data and sends private Saved Messages as before.
  No AI API or additional listing website is introduced by this change.
- Preferences and Telegram ID expire 30 days after last use; result snapshots and
  votes expire 30 days after creation. Hourly cleanup runs during polling. `/delete`
  removes the participant records immediately. Raw incoming user text is not stored.
  Listing storage and host backups have separate, pre-existing retention behavior.
- Only one polling bot process is supported. This is a small research pilot, not
  a benchmarked high-traffic system. Search caches the recent listing window for
  30 seconds. Outgoing pages are small, and Telegram rate-limit errors are retried.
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
