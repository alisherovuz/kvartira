"""Finds and measures rental channels: size, activity, real views, reposts.

It looks only at channel names and post statistics (date, views, forwarded or not). Post text is not read or saved.
"""
import asyncio
import csv
import random
import re
import statistics
from datetime import datetime, timedelta, timezone

from telethon import errors, functions, types

from parser import normalise

RENTAL = re.compile(r"kvartira|квартир|ijara|ижара|arenda|аренд|makler|маклер")
OTHER_CITY = re.compile(r"samar[qk]and|самар[кқ]анд|buxoro|бухар|namangan|наманган|andijon|андижан|farg'?ona|ферган"
                        r"|nukus|нукус|qarshi|карши|navoiy|навои|jizzax|джизак|termiz|термез|urganch|ургенч")
DAYS = 7


async def polite(client, request):
    """One Telegram request, repeated once if Telegram asks us to wait."""
    try:
        return await client(request)
    except errors.FloodWaitError as e:
        print(f"  Telegram asked us to wait {e.seconds}s, waiting")
        await asyncio.sleep(e.seconds + 5)
        return await client(request)


async def measure(client, name):
    entity = await client.get_entity(name)
    if not isinstance(entity, types.Channel):
        return None                                       # a person or a bot
    full = await polite(client, functions.channels.GetFullChannelRequest(entity))
    now = datetime.now(timezone.utc)
    posts = {}                                            # an album of 10 photos is one post, not ten
    oldest = now
    async for m in client.iter_messages(entity, limit=1000):
        if m.date < now - timedelta(days=DAYS):
            oldest = now - timedelta(days=DAYS)
            break
        oldest = m.date
        if m.action:
            continue
        posts.setdefault(m.grouped_id or m.id, m)
    span = max((now - oldest).total_seconds() / 86400, 1 / 24) if len(posts) else DAYS
    if len(posts) < 100:
        span = DAYS                                       # few posts in all: count the quiet days too
    settled = [m.views for m in posts.values() if m.views and m.date < now - timedelta(hours=24)]
    members = full.full_chat.participants_count or 0
    views = int(statistics.median(settled)) if settled else None
    return dict(id=entity.id, channel=entity.username or name, title=entity.title, kind="channel" if entity.broadcast else "group",
                members=members, per_day=len(posts) / span, views=views,
                views_share=views / members if views and members else None,
                reposts=sum(1 for m in posts.values() if m.fwd_from) / len(posts) if posts else 0)


def verdict(d, f):
    title = normalise(d["title"])
    if OTHER_CITY.search(title):
        return "other city"
    if d["members"] < f["min_members"]:
        return "too small"
    if d["per_day"] < f["min_posts_per_day"]:
        return "not active"
    if d["reposts"] > f["max_reposts"]:
        return "mostly reposts"
    if d["kind"] == "group":
        return "check by hand"                            # Telegram shows no views in groups
    if d["views_share"] is None or d["views_share"] < f["min_views_share"]:
        return "few real readers"
    return "PASS"


async def discover(client, names, f):
    """Adds channels from Telegram search and Telegram's own "similar channels"."""
    known = {n.lower(): n for n in names}

    def add(chats):
        for c in chats:
            if isinstance(c, types.Channel) and c.username and RENTAL.search(normalise(c.title)):
                known.setdefault(c.username.lower(), c.username)
    for words in f["search"]:
        try:
            add((await polite(client, functions.contacts.SearchRequest(q=words, limit=50))).chats)
        except errors.RPCError as e:
            print(f"  search {words!r} failed ({type(e).__name__})")
        await asyncio.sleep(random.uniform(2, 4))
    for name in list(names):
        try:
            entity = await client.get_input_entity(name)
            add((await polite(client, functions.channels.GetChannelRecommendationsRequest(channel=entity))).chats)
        except (ValueError, TypeError, errors.RPCError):
            pass                                          # groups and closed channels have none
        await asyncio.sleep(random.uniform(2, 4))
    return list(known.values())[:f["max_channels"]]


async def find(client, cfg, path):
    f = cfg["find"]
    start = list({n.lower(): n for n in f["candidates"] + cfg["scan"]["channels"]}.values())
    print("Searching for channels...")
    names = await discover(client, start, f)
    print(f"Measuring {len(names)} channels, a few seconds each...")
    table, seen = [], {}
    for name in names:
        try:
            d = await measure(client, name)
            if d is None:
                print(f"  {name}: not a channel or group")
            elif d["id"] in seen:
                print(f"  {name}: same channel as {seen[d['id']]}")
            else:
                seen[d["id"]] = name
                d["result"] = verdict(d, f)
                table.append(d)
        except (ValueError, ConnectionError, errors.RPCError) as e:
            print(f"  {name}: could not read ({type(e).__name__})")
        await asyncio.sleep(random.uniform(2, 4))
    order = {"PASS": 0, "check by hand": 1}
    table.sort(key=lambda d: (order.get(d["result"], 2), -(d["views"] or 0), -d["members"]))
    print(f"\n{'result':<16} {'members':>9} {'posts/day':>9} {'views':>7} {'views %':>7} {'reposts':>7}  channel")
    for d in table:
        views = f"{d['views']:>7} {d['views_share']:>7.1%}" if d["views_share"] is not None else f"{'-':>7} {'-':>7}"
        print(f"{d['result']:<16} {d['members']:>9} {d['per_day']:>9.1f} {views} {d['reposts']:>7.0%}  {d['channel']}")
    if table:
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(table[0]))
            w.writeheader()
            w.writerows(table)
    good = [d["channel"] for d in table if d["result"] == "PASS"]
    print(f"\n{len(good)} channels pass. For config.toml:\n" + "\n".join(f'  "{n}",' for n in good))
    print(f"Full table: {path.name}")
    return table
