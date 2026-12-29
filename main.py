"""Tashkent apartment finder: reads Telegram channels with your own account.

  python main.py scan            read the last N days, send matches to Saved Messages
  python main.py watch           keep running, send new matches as they appear
  python main.py find            search for channels and measure size, activity and real views
  python main.py channels        rank your channels by quality, to choose which to keep
  python main.py login           make the login key for a server (run on your own computer)
  python main.py export          save everything to listings.csv
  python main.py export --mask   same, with phone numbers hidden (for a report)
"""
import asyncio
import csv
import hashlib
import json
import os
import random
import re
import sqlite3
import statistics
import sys
import time
import tomllib
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from getpass import getpass
from pathlib import Path

from dotenv import load_dotenv
from telethon import TelegramClient, errors
from telethon.sessions import StringSession

from core import PARSER_VERSION, flats_per_phone, judge, matches, same_flat
from finder import find
from live import LiveChecks
from parser import contact, landmark, normalise, parse
from server_login import server_client

HERE = Path(__file__).parent
DATA = Path(os.getenv("DATA_DIR") or HERE)               # on a server: the disk, so nothing is lost on restart
DB_FILE = DATA / "listings.db"
FIELDS = ["channel", "msg_id", "posted", "link", "text", "fingerprint", "district", "rooms", "floor",
          "price_uzs", "price_text", "per_person", "shared", "phones", "audience", "fee_mentioned", "claims_owner"]


# ---------- storage ----------
def open_db(path=DB_FILE):
    db = sqlite3.connect(path, timeout=15)
    db.execute("PRAGMA journal_mode=WAL")
    db.row_factory = sqlite3.Row
    db.execute(f"CREATE TABLE IF NOT EXISTS listings ({', '.join(FIELDS)}, sent INTEGER DEFAULT 0,"
               " PRIMARY KEY (channel, msg_id))")
    db.execute("CREATE TABLE IF NOT EXISTS settings (key PRIMARY KEY, value)")
    db.execute("CREATE TABLE IF NOT EXISTS tally (channel PRIMARY KEY, posts INTEGER, rentals INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS progress (channel PRIMARY KEY, last_id INTEGER)")
    columns = {r[1] for r in db.execute("PRAGMA table_info(listings)")}
    if "unavailable" not in columns:
        db.execute("ALTER TABLE listings ADD COLUMN unavailable INTEGER NOT NULL DEFAULT 0")
    if "checked_at" not in columns:
        db.execute("ALTER TABLE listings ADD COLUMN checked_at TEXT NOT NULL DEFAULT ''")
    db.execute("CREATE INDEX IF NOT EXISTS listings_posted ON listings(posted)")
    db.execute("CREATE TABLE IF NOT EXISTS source_health (channel PRIMARY KEY, last_success TEXT)")
    db.commit()
    return db


def changed(db, key, value):
    """True when a setting is different from the last run. Remembers the new one."""
    value = json.dumps(value, sort_keys=True, ensure_ascii=False)
    old = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, value))
    db.commit()
    return not old or old["value"] != value


def read_again(db, usd_rate, days=None):
    """Reparse in bounded batches; preserve raw data and restart safely.
    Hosted search only needs its recent search window on startup.
    """
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat() if days else ""
    last, count = 0, 0
    while True:
        rows = db.execute("SELECT rowid AS rid, * FROM listings WHERE rowid>? AND posted>=? ORDER BY rowid LIMIT 250",
                          (last, since)).fetchall()
        if not rows:
            break
        with db:
            for r in rows:
                item = parse(r["text"], usd_rate)
                if item.skip:
                    db.execute("UPDATE listings SET unavailable=1 WHERE rowid=?", (r["rid"],))
                    continue
                words = "".join(ch for ch in normalise(r["text"]) if ch.isalnum())
                db.execute("""UPDATE listings SET fingerprint=?, district=?, rooms=?, floor=?, price_uzs=?, price_text=?,
                           per_person=?, shared=?, phones=?, audience=?, fee_mentioned=?, claims_owner=? WHERE rowid=?""",
                           (hashlib.sha1(words.encode()).hexdigest(),item.district,item.rooms,item.floor,item.price_uzs,item.price_text,
                            item.per_person,item.shared,json.dumps(item.phones),json.dumps(item.audience),
                            item.fee_mentioned,item.claims_owner,r["rid"]))
            last = rows[-1]["rid"]
            count += len(rows)
        if count % 5000 == 0:
            print(f"Reparsed {count} recent listings", flush=True)
    return count


def save(db, channel, msg_id, posted, link, text, usd_rate):
    """Stores one post. Returns the reason if it is not a rental offer."""
    p = parse(text, usd_rate)
    if p.skip:
        return p.skip
    words = "".join(ch for ch in normalise(text) if ch.isalnum())
    db.execute(f"INSERT OR IGNORE INTO listings ({', '.join(FIELDS)}) VALUES ({', '.join('?' * len(FIELDS))})",
               (channel, msg_id, posted, link, text, hashlib.sha1(words.encode()).hexdigest(), p.district, p.rooms,
                p.floor, p.price_uzs, p.price_text, p.per_person, p.shared, json.dumps(p.phones),
                json.dumps(p.audience), p.fee_mentioned, p.claims_owner))
    return None


def results(db, cfg, only_new=False):
    since = (datetime.now(timezone.utc) - timedelta(days=cfg["scan"]["days"])).isoformat()
    everything = db.execute("SELECT * FROM listings ORDER BY posted DESC").fetchall()
    counts = flats_per_phone(everything)
    chosen = []
    already = [r for r in everything if only_new and r["sent"]]

    def repeats(a, b):
        return a["fingerprint"] == b["fingerprint"] or (
            set(json.loads(a["phones"])) & set(json.loads(b["phones"])) and same_flat(a, b))

    for row in everything:
        if row["posted"] < since or (only_new and row["sent"]):
            continue
        fit = matches(row, cfg["filter"], cfg["scan"]["usd_rate"])
        if fit is False:
            continue
        label, why = judge(row, counts, cfg["scan"]["makler_from"])
        if label == "makler" and cfg["filter"]["hide_maklers"]:
            continue
        if any(repeats(row, other) for other in already + [c[0] for c in chosen]):
            continue
        chosen.append((row, fit, label, why))
    order = {"owner": 0, "unclear": 1, "makler": 2}
    return sorted(chosen, key=lambda c: (c[1] is None, order[c[2]]))


def background(row, everything):
    """What the other saved posts say about this flat: how old it is, how often posted, is the price normal."""
    phones = set(json.loads(row["phones"]))
    same = [r for r in everything if r["fingerprint"] == row["fingerprint"]
            or (phones & set(json.loads(r["phones"])) and same_flat(r, row))]
    notes = []
    first = min((r["posted"] for r in same), default=row["posted"])
    if first[:10] < row["posted"][:10]:
        notes.append(f"🕒 first seen {first[:10]}: ask if it is still free")
    if len(same) > 1:
        notes.append(f"🔁 posted {len(same)} times in {len({r['channel'] for r in same})} channels")
    prices = [r["price_uzs"] for r in everything if r["price_uzs"] and r["rooms"] and r["rooms"] == row["rooms"]
              and r["district"] and r["district"] == row["district"] and not r["per_person"] and not r["shared"]]
    if len(prices) >= 8 and row["price_uzs"]:
        usual = statistics.median(prices)
        if row["price_uzs"] < 0.6 * usual:
            notes.append("⚠️ much cheaper than similar flats: never pay before you see it")
    return notes


def card(row, fit, label, why, usd_rate, everything=()):
    price = "price not found"
    if row["price_uzs"]:
        price = f"{row['price_uzs']:,}".replace(",", " ") + f" so'm (about ${row['price_uzs'] / usd_rate:.0f})"
    place = row["district"] or (f"{landmark(row['text'])}, from a landmark" if landmark(row["text"]) else "district not found")
    audience = json.loads(row["audience"])
    if row["per_person"]:
        price += " (per person)"
    badge = {"owner": "🟢 likely owner", "unclear": "🟡 unclear", "makler": "🔴 likely makler"}[label]
    return "\n".join([
        f"🏠 {place} · {row['rooms'] or '?'} rooms · floor {row['floor'] or '?'}",
        f"💵 {price}",
        f"{badge} ({why})",
        f"📞 {', '.join(json.loads(row['phones'])) or contact(row['text']) or 'see post'}",
        *([f"👥 mentions: {', '.join(audience)}"] if audience else []),
        *background(row, everything),
        *(["⚠️ some details are missing, open the post"] if fit is None else []),
        f"{row['posted'][:10]} · {row['link']}"])


# ---------- Telegram ----------
ENTITY_HOURS = 6


async def channel_entity(client, channel):
    """Looking a username up is one of the calls Telegram limits hardest, so do it every few hours, not every scan."""
    cache = client.__dict__.setdefault("kvartira_entities", {})
    entity, stamp = cache.get(channel, (None, 0))
    if entity is None or time.monotonic() - stamp > ENTITY_HOURS * 3600:
        entity = await client.get_entity(int(channel) if channel.lstrip("-").isdigit() else channel)
        cache[channel] = (entity, time.monotonic())
    return entity


async def read_channel(client, db, channel, cfg):
    row = db.execute("SELECT last_id FROM progress WHERE channel = ?", (channel,)).fetchone()
    last_id = row["last_id"] if row else 0
    since = datetime.now(timezone.utc) - timedelta(days=cfg["scan"]["days"])
    entity = await channel_entity(client, channel)
    username = getattr(entity, "username", None)
    tally, newest = Counter(), last_id
    # Backfill newest first. Once a checkpoint exists, catch up oldest-first so
    # a channel burst cannot silently skip posts above the bounded scan limit.
    async for m in client.iter_messages(entity, min_id=last_id, limit=cfg["scan"]["max_posts_per_channel"], reverse=bool(last_id)):
        newest = max(newest, m.id)
        if m.date < since:
            if not last_id:
                break
            continue
        if not m.raw_text:
            continue
        link = f"https://t.me/{username}/{m.id}" if username else f"https://t.me/c/{entity.id}/{m.id}"
        tally[save(db, channel, m.id, m.date.isoformat(), link, m.raw_text, cfg["scan"]["usd_rate"]) or "rental"] += 1
        db.execute("UPDATE listings SET checked_at=? WHERE channel=? AND msg_id=?",
                   (datetime.now(timezone.utc).isoformat(), channel, m.id))
        if sum(tally.values()) % 100 == 0:
            db.commit()            # do not hold the database while waiting for the next page from Telegram
    db.execute("INSERT OR REPLACE INTO progress VALUES (?, ?)", (channel, newest))
    db.execute("INSERT OR REPLACE INTO source_health VALUES (?, ?)", (channel, datetime.now(timezone.utc).isoformat()))
    db.execute("INSERT OR IGNORE INTO tally VALUES (?, 0, 0)", (channel,))
    db.execute("UPDATE tally SET posts = posts + ?, rentals = rentals + ? WHERE channel = ?",
               (sum(tally.values()), tally["rental"], channel))
    db.commit()
    return tally


async def refresh_channel(client, db, channel, cfg, limit=200):
    """One bounded batch of old cached ads; refresh edited prices, hide removed ads.
    No availability claim is made even when a Telegram message still exists.
    """
    since = (datetime.now(timezone.utc) - timedelta(days=cfg["scan"]["days"])).isoformat()
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    rows = db.execute("""SELECT * FROM listings WHERE channel=? AND posted>=?
        AND unavailable=0 AND checked_at<? ORDER BY checked_at, posted DESC LIMIT ?""", (channel, since, cutoff, limit)).fetchall()
    if not rows:
        return
    try:
        entity = await channel_entity(client, channel)
        messages = await client.get_messages(entity, ids=[r["msg_id"] for r in rows])
    except (ValueError, ConnectionError, errors.RPCError):
        return
    if len(messages) != len(rows):
        return  # do not mark unavailable on incomplete API responses
    checked = datetime.now(timezone.utc).isoformat()
    with db:
        for row, msg in zip(rows, messages):
            body = getattr(msg, "raw_text", None)
            if body == row["text"]:
                db.execute("UPDATE listings SET checked_at=? WHERE channel=? AND msg_id=?",
                           (checked,channel,row["msg_id"]))
            elif not body or parse(body, cfg["scan"]["usd_rate"]).skip:
                db.execute("UPDATE listings SET unavailable=1, checked_at=? WHERE channel=? AND msg_id=?",
                           (checked, channel, row["msg_id"]))
            else:
                db.execute("DELETE FROM listings WHERE channel=? AND msg_id=?", (channel,row["msg_id"]))
                save(db, channel,row["msg_id"],row["posted"],row["link"],body,cfg["scan"]["usd_rate"])
                db.execute("UPDATE listings SET sent=?, checked_at=? WHERE channel=? AND msg_id=?",
                           (row["sent"],checked,channel,row["msg_id"]))


async def check_posts(client, db, live, channel, ids):
    """Answers the bot: which of these posts were deleted, or edited to say the flat is taken."""
    try:
        entity = await channel_entity(client, channel)
        messages = await asyncio.wait_for(client.get_messages(entity, ids=ids), 8)
    except (ValueError, OSError, errors.RPCError):
        messages = []
    if len(messages) != len(ids):
        live.give_up(channel, ids)      # the bot then shows the post rather than hiding a good one
        return
    results = {}
    for msg_id, message in zip(ids, messages):
        body = getattr(message, "raw_text", None)
        results[msg_id] = not body or bool(parse(body).skip)
    live.answer(channel, results)
    inside = db.in_transaction     # the scan may be in the middle of a write on this connection
    db.executemany("UPDATE listings SET unavailable=1 WHERE channel=? AND msg_id=?",
                   [(channel, i) for i, gone in results.items() if gone])
    if not inside:
        db.commit()


async def answer_checks(client, db, live):
    """Runs next to the scan, so a person never waits for the scan to finish."""
    beat = 0
    while True:
        try:
            if time.monotonic() - beat > 5:
                live.heartbeat()
                beat = time.monotonic()
            questions = live.pending()
            if questions:
                await asyncio.gather(*(check_posts(client, db, live, c, ids) for c, ids in questions.items()))
        except Exception as e:
            print(f"  live check failed ({type(e).__name__})", flush=True)
            await asyncio.sleep(2)
        await asyncio.sleep(0.3)


def undo(db):
    """A failed channel must not leave a half-finished write that locks the database."""
    if db is not None and db.in_transaction:
        db.rollback()


async def read_all(client, db, cfg, quiet=False):
    total = Counter()
    for channel in cfg["scan"]["channels"]:
        try:
            try:
                tally = await read_channel(client, db, channel, cfg)
            except errors.FloodWaitError as e:
                print(f"  Telegram asked us to wait {e.seconds}s, waiting")
                await asyncio.sleep(e.seconds + 5)
                tally = await read_channel(client, db, channel, cfg)     # one more try, then skip it
            total += tally
            await refresh_channel(client, db, channel, cfg)
            if not quiet:
                print(f"  {channel}: {tally['rental']} rentals, {sum(tally.values()) - tally['rental']} other posts")
        except errors.FloodWaitError as e:
            undo(db)
            print(f"  {channel}: skipped this round, Telegram asked for another {e.seconds}s")
            await asyncio.sleep(e.seconds + 5)
        except (ValueError, OSError, sqlite3.OperationalError, errors.RPCError) as e:
            undo(db)
            if client:
                client.__dict__.get("kvartira_entities", {}).pop(channel, None)      # renamed or closed: look it up again
            print(f"  {channel}: could not read ({type(e).__name__}). Check the name, or join it first.")
        await asyncio.sleep(random.uniform(1.5, 3.5))      # stay gentle on the account
    return total


async def still_there(client, db, found, limit):
    """Drops posts that were deleted, or edited to say the flat is taken. Checks only as many as will be sent."""
    good, gone = [], 0
    for item in found:
        if len(good) == limit:
            good.append(item)                             # over the limit: kept in the list, not checked
            continue
        if len(good) > limit:
            good.append(item)
            continue
        row = item[0]
        try:
            m = await client.get_messages(int(row["channel"]) if row["channel"].lstrip("-").isdigit()
                                          else row["channel"], ids=row["msg_id"])
        except (ValueError, ConnectionError, errors.RPCError):
            good.append(item)                             # could not check: better to show it
            continue
        if m is None or parse(m.raw_text or row["text"]).skip:
            db.execute("UPDATE listings SET sent = 1, unavailable = 1 WHERE channel = ? AND msg_id = ?", (row["channel"], row["msg_id"]))
            gone += 1
        else:
            good.append(item)
        await asyncio.sleep(0.5)
    db.commit()
    return good, gone


async def deliver(client, db, found, limit, usd_rate):
    everything = db.execute("SELECT * FROM listings").fetchall()
    for item in found[:limit]:
        await client.send_message("me", card(*item, usd_rate, everything), link_preview=False)
        db.execute("UPDATE listings SET sent = 1 WHERE channel = ? AND msg_id = ?", (item[0]["channel"], item[0]["msg_id"]))
        db.commit()
        await asyncio.sleep(1)


def explain(db, cfg):
    """Counts only: why posts did or did not fit the search."""
    f, rate = cfg["filter"], cfg["scan"]["usd_rate"]
    rows = db.execute("SELECT * FROM listings").fetchall()
    counts = flats_per_phone(rows)
    here = [r for r in rows if not f["districts"] or (r["district"] or landmark(r["text"])) in f["districts"]]
    size = [r for r in here if not f["rooms"] or r["rooms"] in f["rooms"]]
    whole = [r for r in size if not r["per_person"] and not r["shared"]]
    fits = [r for r in rows if matches(r, f, rate) is not False]
    prices = sorted(r["price_uzs"] / rate for r in whole if r["price_uzs"])
    print(f"In the district: {len(here)} posts, {sum(1 for r in here if not r['district'])} of them only from a landmark")
    print(f"With the right rooms: {len(size)}, whole flat: {len(whole)}")
    if prices:
        q = statistics.quantiles(prices, n=4) if len(prices) > 1 else prices * 3
        print(f"Their price: quarter below ${q[0]:.0f}, middle ${q[1]:.0f}, quarter above ${q[2]:.0f} ({len(prices)} posts)")
    labels = Counter(judge(r, counts, cfg["scan"]["makler_from"])[0] for r in fits)
    print(f"Posts that fit, with reposts: owner {labels['owner']}, unclear {labels['unclear']},"
          f" makler {labels['makler']} (maklers hidden: {f['hide_maklers']})")


def summary(db, cfg):
    rows = db.execute("SELECT * FROM listings").fetchall()
    counts = flats_per_phone(rows)
    labels = Counter(judge(r, counts, cfg["scan"]["makler_from"])[0] for r in rows)
    print(f"\nSaved rentals: {len(rows)}  owner {labels['owner']} · unclear {labels['unclear']} · makler {labels['makler']}")
    prices = defaultdict(list)
    for r in rows:
        if r["district"] and r["price_uzs"] and not r["per_person"] and not r["shared"]:
            prices[r["district"]].append(r["price_uzs"])
    for district, values in sorted(prices.items()):
        if len(values) >= 5:
            print(f"  {district}: median {statistics.median(values):,.0f} so'm ({len(values)} posts)")


def rank_channels(db, cfg):
    """One dict per channel, best first. Channels with under 10 rentals are listed last: too few to judge."""
    since = (datetime.now(timezone.utc) - timedelta(days=cfg["scan"]["days"])).isoformat()
    everything = db.execute("SELECT * FROM listings ORDER BY posted").fetchall()
    counts = flats_per_phone(everything)
    first = {}                                             # which channel had each text first
    for r in everything:
        first.setdefault(r["fingerprint"], (r["channel"], r["msg_id"]))
    posts = {t["channel"]: t for t in db.execute("SELECT * FROM tally")}
    table = []
    for channel in cfg["scan"]["channels"]:
        rows = [r for r in everything if r["channel"] == channel and r["posted"] >= since]
        n, t = len(rows), posts.get(channel)
        if not n:
            table.append(dict(channel=channel, rentals=0, score=0))
            continue

        def share(test):
            return sum(1 for r in rows if test(r)) / n
        d = dict(channel=channel, rentals=n, per_day=n / cfg["scan"]["days"],
                 on_topic=t["rentals"] / t["posts"] if t and t["posts"] else 1,
                 complete=share(lambda r: r["district"] and r["rooms"] and r["price_uzs"] and r["phones"] != "[]"),
                 original=share(lambda r: first[r["fingerprint"]] == (r["channel"], r["msg_id"])),
                 makler=share(lambda r: judge(r, counts, cfg["scan"]["makler_from"])[0] == "makler"))
        d["score"] = round(100 * (0.3 * d["complete"] + 0.25 * d["original"] + 0.35 * (1 - d["makler"])
                                  + 0.1 * d["on_topic"]))
        table.append(d)
    return sorted(table, key=lambda d: (d["rentals"] < 10, -d["score"], -d["rentals"]))


def show_channels(db, cfg):
    print(f"{'score':>5} {'rentals':>7} {'per day':>7} {'complete':>8} {'original':>8} {'makler':>6}  channel")
    for d in rank_channels(db, cfg):
        if not d["rentals"]:
            print(f"{'-':>5} {0:>7} {'':>32}  {d['channel']}  (nothing read)")
            continue
        few = "  (too few posts to judge)" if d["rentals"] < 10 else ""
        print(f"{d['score']:>5} {d['rentals']:>7} {d['per_day']:>7.1f} {d['complete']:>8.0%} {d['original']:>8.0%}"
              f" {d['makler']:>6.0%}  {d['channel']}{few}")


def export(db, cfg, mask=False, path=HERE / "listings.csv"):
    rows = db.execute("SELECT * FROM listings ORDER BY posted DESC").fetchall()
    counts = flats_per_phone(rows)
    columns = [c for c in FIELDS if c != "fingerprint" and not (mask and c in ("text", "link", "msg_id"))]
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(columns + ["label", "reason"])
        for r in rows:
            values = {c: r[c] for c in columns}
            phones = json.loads(r["phones"])
            values["phones"] = ", ".join(p[:6] + "*****" + p[-2:] if mask else p for p in phones)
            values["audience"] = ", ".join(json.loads(r["audience"]))
            w.writerow([values[c] for c in columns] + list(judge(r, counts, cfg["scan"]["makler_from"])))
    print(f"Saved {len(rows)} rows to {path}")


def ask_keys(path):
    """First run: asks for the two Telegram API values and keeps them in .env on this computer."""
    print("First time setup. Get both values at https://my.telegram.org (API development tools).")
    api_id = input("API ID (numbers only): ").strip()
    api_hash = getpass("API hash (nothing shows while you paste): ").strip()
    if not api_id.isdigit() or not re.fullmatch(r"[0-9a-fA-F]{32}", api_hash):
        sys.exit("That does not look right: the ID is only digits, the hash is 32 letters and digits. Run it again.")
    path.write_text(f"API_ID={api_id}\nAPI_HASH={api_hash}\n", encoding="utf-8")
    path.chmod(0o600)
    os.environ.update(API_ID=api_id, API_HASH=api_hash)


async def login():
    """Logs in once on your own computer and prints a key that a server can use instead of a login code."""
    load_dotenv(HERE / ".env")
    if not os.getenv("API_ID") or not os.getenv("API_HASH"):
        ask_keys(HERE / ".env")
    client = TelegramClient(StringSession(), int(os.environ["API_ID"]), os.environ["API_HASH"],
                            device_model="Kvartira server")
    await client.start()
    print("\nPut this in LivOps as the secret variable TG_SESSION. It opens your whole Telegram account:"
          "\nnever send it to anyone or paste it in a chat. To cancel it: Telegram > Settings > Devices >"
          " Kvartira server.\n")
    print(client.session.save())
    await client.disconnect()


async def wait_for_person(message):
    """Say what is needed and stay quiet, instead of crashing again and again."""
    print("WAITING: " + message, flush=True)
    while True:
        await asyncio.sleep(3600)


async def run(mode, cfg, db):
    load_dotenv(HERE / ".env")
    if os.getenv("DATA_DIR"):     # on a server
        client, needed = await server_client(DATA)
        if needed:
            await wait_for_person(needed)
    else:
        if not os.getenv("API_ID") or not os.getenv("API_HASH"):
            ask_keys(HERE / ".env")
        client = TelegramClient(str(HERE / "account"), int(os.environ["API_ID"]), os.environ["API_HASH"],
                                flood_sleep_threshold=120)
        await client.start()      # first run: asks for your phone and the login code here in the terminal
    try:
        if mode == "find":
            await find(client, cfg, HERE / "channels_found.csv")
            return
        rate = cfg["scan"]["usd_rate"]
        marker = json.dumps([PARSER_VERSION, rate], sort_keys=True, ensure_ascii=False)
        stored = db.execute("SELECT value FROM settings WHERE key='parser'").fetchone()
        if not stored or stored["value"] != marker:
            print(f"New rules or dollar rate: read {read_again(db, rate, cfg['scan']['days'] if os.getenv('BOT_TOKEN') else None)} saved posts again")
            # Commit the marker only after reprocessing succeeds.
            changed(db, "parser", [PARSER_VERSION, rate])
        if mode == "watch" and os.getenv("BOT_TOKEN") and not cfg["scan"].get("notify_owner", False):
            print("Kalit index-only reader; no personal Saved Messages", flush=True)
            checks = asyncio.create_task(answer_checks(client, db, LiveChecks(DATA / "live.db")))  # noqa: F841 keeps it alive
            while True:
                started = time.monotonic()
                await read_all(client, db, cfg, quiet=True)
                if not client.is_connected():       # telethon gave up reconnecting: a fresh process fixes it
                    raise SystemExit("Telegram connection lost, restarting the reader")
                print(f"Source scan completed in {time.monotonic() - started:.0f}s", flush=True)
                await asyncio.sleep(cfg["scan"]["check_every_minutes"] * 60)
        new_search = changed(db, "filter", cfg["filter"])
        if new_search:
            db.execute("UPDATE listings SET sent = 0")      # a flat skipped by the old search may fit the new one
            db.commit()
        print("Reading channels...")
        await read_all(client, db, cfg)
        found = results(db, cfg, only_new=True)
        print(f"\n{len(found)} matching flats")
        if new_search:
            explain(db, cfg)
        found, gone = await still_there(client, db, found, cfg["scan"]["send_limit"])
        print(f"{gone} of them were deleted or already rented")
        if new_search:
            f = cfg["filter"]
            count = Counter(c[2] for c in found)
            await client.send_message("me", "🔎 New search: " + ", ".join(f["districts"] or ["all districts"])
                                      + f" · {'/'.join(map(str, f['rooms'])) or 'any'} rooms"
                                      + f" · ${f['price_min_usd']}-{f['price_max_usd']}\nFound {len(found)} flats: 🟢 "
                                      + f"{count['owner']} · 🟡 {count['unclear']} · 🔴 {count['makler']}", link_preview=False)
        await deliver(client, db, found, cfg["scan"]["send_limit"], rate)
        print(f"Sent {min(len(found), cfg['scan']['send_limit'])} to your Saved Messages")
        summary(db, cfg)
        if mode == "watch":       # from now on only new posts: do not send the rest of the first batch bit by bit
            for item in found[cfg["scan"]["send_limit"]:]:
                db.execute("UPDATE listings SET sent = 1 WHERE channel = ? AND msg_id = ?",
                           (item[0]["channel"], item[0]["msg_id"]))
            db.commit()
        while mode == "watch":
            await asyncio.sleep(cfg["scan"]["check_every_minutes"] * 60)
            await read_all(client, db, cfg, quiet=True)
            found = results(db, cfg, only_new=True)
            print(f"{datetime.now():%H:%M} {len(found)} new matches")
            await deliver(client, db, found, cfg["scan"]["send_limit"], rate)
    finally:
        await client.disconnect()


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode not in ("scan", "watch", "find", "channels", "login", "export"):
        sys.exit(__doc__)
    cfg = tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8"))
    if mode == "login":
        asyncio.run(login())
        return
    db = open_db()
    if mode == "export":
        export(db, cfg, mask="--mask" in sys.argv)
    elif mode == "channels":
        show_channels(db, cfg)
    else:
        try:
            asyncio.run(run(mode, cfg, db))
        except KeyboardInterrupt:
            print("\nStopped.")


if __name__ == "__main__":
    main()

