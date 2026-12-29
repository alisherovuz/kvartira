# Kvartira finder

Reads Tashkent rental channels with your own Telegram account, picks the flats that fit your filter,
marks likely maklers, and sends the results to your Saved Messages. It never posts or messages anyone else.

## Start (Python 3.11 or newer)

1. `pip install -r requirements.txt`
2. Get `API_ID` and `API_HASH` from https://my.telegram.org. The first run asks for them and saves them in `.env`
3. Open `config.toml` and set districts, rooms, price and channels
4. `python main.py scan`

The first run asks for your phone number and Telegram login code in the terminal. Type them only there.

| Command | What it does |
|---|---|
| `python main.py scan` | Reads the last 10 days, sends matches. Later runs read only new posts |
| `python main.py watch` | Keeps running and sends new matches |
| `python main.py find` | Searches Telegram for channels, measures them, saves `channels_found.csv` |
| `python main.py channels` | Ranks the channels already scanned, best first |
| `python main.py export` | Saves everything to `listings.csv` |
| `python main.py export --mask` | Same, with phones, post text and links hidden, for a report |
| `python test_kvartira.py` | Checks the rules on made-up posts, no Telegram needed |

To read everything again (new channels excepted, those are read in full anyway), delete `listings.db`.

## Choosing channels

1. `find` checks size, posts per day, views and reposts (limits are under `[find]` in `config.toml`).
2. Copy the channels that pass into `[scan]`, run `scan`, then `channels` to see how good their posts are.

A big member count with few views means the members are not real readers, so `find` rejects it.
Score = 35% few likely maklers, 30% complete posts (district, rooms, price, phone), 25% original
(this channel had the text first, among the channels you read), 10% on topic (rentals, not ads).
The weights are a judgement call: change them in `rank_channels`. The score is about the last `days` only.

## Keep private

`.env` and `account.session` give full access to your Telegram. Never send, upload or commit them.
If one leaks: Telegram > Settings > Devices, end that session.

## How a makler is recognised

- red: the post mentions a fee, or the same phone number advertised 3 or more different flats in any channel
- green: the number appears on 1 flat and the post says it is from the owner
- yellow: everything else

"Maklersiz" alone never makes a post green if the number is on several flats. The more channels and days you
read, the better this works. It is a signal, not proof: ask before you go or pay.

## Measuring accuracy (for a paper)

Take 100 random rows from `listings.csv`, label them by hand (owner / makler) without looking at the
`label` column, then compare. Report precision and recall for "makler". Do the same for district, rooms and price.

## Running on LivOps

Start command: `DATA_DIR=/data .venv/bin/python -u main.py watch`, with a disk at `/data`. No terminal needed:

1. Add the secret variables `API_ID`, `API_HASH` (from https://my.telegram.org) and `TG_PHONE`.
2. Telegram sends a login code. Add it as `TG_CODE`. No code? Set `TG_CODE` to `new`. With two-step verification, add `TG_PASSWORD` too.
3. When the log says "Logged in", delete `TG_CODE` and `TG_PASSWORD`.

The log always says what it is waiting for. To cancel the login: Telegram > Settings > Devices > Kvartira server.


## Public research bot: @kalitapp

The optional `bot.py` worker adds Uzbek/Russian onboarding, consent, per-user
a guided filter wizard, one editable result card with Next/Previous and original public-post links, and research
feedback buttons. Contacts and full post text stay out of bot replies. The reader's
Saved Messages flow remains available independently.

See [DEPLOY.md](DEPLOY.md) for the existing LivOps service cutover, required secrets,
participant restrictions, live checks, limits and rollback. Run `worker.py` to start
both the reader and bot against the same persistent disk. `bot.py` uses the Bot API
and does not open your personal Telegram session.

Bot commands: `/start`, `/search`, `/budget 300 500`, `/lang`, `/privacy`, `/delete`,
`/id`; `/stats` is restricted to `BOT_ADMIN_IDS`. Public access is enabled when
`BOT_ALLOWED_USER_IDS` is empty. A participant must agree before using the search.

### Kalit v2 (December 26, 2026)

Language → apartment search → district(s) → room count(s) → budget → confirmation
→ one editable result card. The reader maintains a rolling index instead of scanning
all sources again for each user. The currency reference is configured in `config.toml`.
See [LANGUAGE.md](LANGUAGE.md) for the language test matrix, limitations, and rollout
quality gates. No external AI API is called.

### Kalit v3 — simpler flow and admin analytics

One tap advances district and room choices; 4+ covers larger flats, a short set of
budget presets includes the popular $300–500 range, and users can type another
range directly. After confirmation, one result message is edited in place. Existing
users and the current Telegram session are retained. Admins listed in
`BOT_ADMIN_IDS` see the private `/admin` overview and search-demand breakdown.
Analytics are local and retained for 30 days, with deletion support.

Run `python -m unittest test_bot test_worker -q` plus `python test_kvartira.py`.

### Claude API — private multilingual QA

Set `ANTHROPIC_API_KEY` as a hosting secret; optional `ANTHROPIC_MODEL` defaults
to `claude-sonnet-5-6`. Authorized admins can open `/claude` or the **Claude API**
button in `/admin` and run a real Messages API request against eight invented
Uzbek Latin, Cyrillic, Russian and English rental examples, comparing exact
expected fields with the existing local parser. The public search never sends
Telegram data or user messages to Claude; this is synthetic QA, not a claim of
Claude-powered live results. The diagnostic runs in the background and fails
safely if the key, model, API or JSON response is invalid.

Terminal alternative: `python claude_api.py`. Offline test:
`python -m unittest test_claude_api -q` (no network or key required).
