"""Run: python test_kvartira.py   (no Telegram account needed; posts below are made up)"""
import asyncio
import json
import tempfile
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS

import main
from parser import parse

CASES = [
    ("Shayxontohur kvartira ijaraga 2/1/9 351$ EGASI +998 90 111 22 01",
     dict(rooms=2, floor="1/9", price_uzs=4_457_700)),
    ("Chilonzor 2 xona kvartira ijaraga 5/9 400$", dict(rooms=2, floor="5/9", price_uzs=5_080_000)),
    ("🏠 Manzil: Olmazor tumani\nXonalar: 3\nNarxi: 450$\nTel: +998 90 111 22 33 EGASI",
     dict(district="Olmazor", rooms=3, price_uzs=5_715_000, phones=["+998901112233"], claims_owner=True, shared=False)),
    ("Mirzo Ulugbek tumani Geofizika 3/3/4 Oila zaks Narxi 250$ 971112233",
     dict(district="Mirzo Ulug'bek", rooms=3, floor="3/4", price_uzs=3_175_000, phones=["+998971112233"])),
    ("Сдаётся 2-комнатная квартира, Чиланзарский район, 5/9 этаж\nЦена: 5 500 000 сум\nДепозит 3 000 000\n"
     "Комиссия 50%\n+998(99)111-22-33",
     dict(district="Chilonzor", rooms=2, floor="5/9", price_uzs=5_500_000, fee_mentioned=True)),
    ("Аренда 3|3|4 Юнусабад, 600 у.е. без комиссии, собственник 93 111 22 33",
     dict(district="Yunusobod", rooms=3, price_uzs=7_620_000, fee_mentioned=False, claims_owner=True)),
    ("Ijaraga kvartira. Sergeli, 2 xonali, narxi 4,5 mln so'm. Makler haqi yo'q. 901112233",
     dict(district="Sergeli", rooms=2, price_uzs=4_500_000, fee_mentioned=False)),
    ("Чилонзор туманида 2 хонали квартира ижарага берилади. Нархи 900 минг киши бошига. 90 111 22 33",
     dict(district="Chilonzor", rooms=2, price_uzs=900_000, per_person=True)),
    ("Kvartira ijarasi. Yunusobod. 2 ta qiz kerak sheriklikka. 700 000 so'm 901112233",
     dict(district="Yunusobod", shared=True, price_uzs=700_000)),
    ("𝗠𝗮𝗻𝘇𝗶𝗹: 𝗬𝗮𝘀𝗵𝗻𝗼𝗯𝗼𝗱\n2️⃣ xonali kvartira ijaraga\nNarxi: 4 000 000\nXizmat haqi 50%\n📞 88 111 22 33",
     dict(district="Yashnobod", rooms=2, price_uzs=4_000_000, fee_mentioned=True, phones=["+998881112233"])),
    ("Shayxontohur tumani, kvartira ijaraga, 1 xona, $300, depozit $300, 95 111-22-33",
     dict(district="Shayxontohur", rooms=1, price_uzs=3_810_000)),
    ("Kvartira kerak bo'lsa yozing! Uchtepa 2 xona 400$ ijaraga 901112233", dict(skip=None, district="Uchtepa")),
    ("Oila uchun kvartira kerak, Chilonzor, 5 mln gacha", dict(skip="wanted")),
    ("Kvartira sotiladi 2/3/4 Yunusobod 55 000$", dict(skip="sale")),
    ("Kunlik kvartira 300 000 so'm", dict(skip="daily")),
    ("Reklama! Kanalimizga a'zo bo'ling", dict(skip="not_rental")),
    ("Ijaraga kvartira, narxi kelishiladi, 90 111 22 33", dict(price_uzs=None, district=None, rooms=None)),
    # added 22 December 2026
    ("Ijaraga uy: Chilonzor, 3 xona, 5 mln, makler xizmati 50 foiz, 901112233", dict(fee_mentioned=True, price_uzs=5_000_000)),
    ("Kvartira ijaraga Chilonzor 2 xona 5mln, komissiya bor 901112233", dict(fee_mentioned=True)),
    ("Kvartira ijaraga Chilonzor 2 xona 5mln, komissiya yo'q, joy bor 901112233", dict(fee_mentioned=False)),
    ("Kvartira ijaraga Chilonzor 2 xona 5mln, maklersiz, konditsioner bor 901112233", dict(fee_mentioned=False)),
    ("Kvartira ijaraga Yunusobod 2 xona narxi 4.5 mln. Kunlik emas! 901112233", dict(skip=None, rooms=2)),
    ("Сдаю 2х комнатную, Мирабад, 450$, не продается, 901112233", dict(skip=None, district="Mirobod")),
    ("Kvartira ijaraga Chilonzor 2 xona 5mln, makler emasman, lift bor 901112233", dict(fee_mentioned=False)),
    ("Kvartira ijaraga berildi, rahmat. Chilonzor 2 xona", dict(skip="rented")),
    ("Kvartira ijaraga beriladi. Chilonzor 2 xona", dict(skip=None)),
    ("Kvartira kunlik ijaraga, sotilmaydi, 300 000", dict(skip="daily")),
    ("Ikki xonali kvartira ijaraga Chilonzor 400$ 901112233", dict(rooms=2)),
    ("Сдаётся двухкомнатная квартира, Чиланзар, 3 этаж из 9, 300 уе", dict(rooms=2, floor="3/9")),
    ("Ijaraga 2 xona, 9 qavatli uyning 4-qavati, Sergeli, 3 mln", dict(rooms=2, floor="4/9")),
    ("Kvartira ijaraga Chilonzor 2 xona 400$ oilaga, 1 kishiga ham 901112233", dict(per_person=False)),
    ("Kvartira ijaraga Chilonzor 2 xona, 1 kishiga 900 ming 901112233", dict(per_person=True)),
    # December 26: mixed orthography, English, price qualifiers, ambiguous prices.
    ("Чилoнзор 2х комнатная квартира 350$", dict(district="Chilonzor", rooms=2, price_uzs=4_445_000)),
    ("Yunusobod 2 bedroom apartment for rent $450", dict(district="Yunusobod", rooms=2, price_uzs=5_715_000)),
    ("Сдаю 2х комнатную, Юнусабад. Цeна: $400", dict(district="Yunusobod", rooms=2, price_uzs=5_080_000)),
    ("Yangi-xayot, 3 xonali uy ijara, narh 5 mln", dict(district="Yangihayot", rooms=3, price_uzs=5_000_000)),
    ("Sergeli 2x xona ijaraga narxi 400$ depozit 100$", dict(district="Sergeli", rooms=2, price_uzs=5_080_000)),
    ("Mirabad 2 rooms for rent deposit $200 price $450", dict(price_uzs=5_715_000, rooms=2, district="Mirobod")),
    ("Olmazor 2 xona ijara 900 ming odam boshiga", dict(per_person=True)),
    ("Юнусабад, 2-комн квартира, 100$ с чел.", dict(per_person=True)),
    ("Toshkent, Chilonzor 2 bedroom shared flat 300$", dict(shared=True)),
    ("Looking for 2 bedroom apartment in Mirabad", dict(skip="wanted")),
    ("Mirabad apartment for sale 50 000$", dict(skip="sale")),
    ("Chilonzor, apartment 20$ per day", dict(skip="daily")),
    ("Shayxontohur apartment already rented", dict(skip="rented")),
    ("Mirobod 2 xonali ijara narxi 300–500$", dict(price_uzs=None)),
    ("Sergeli квартира, rooms: 2, price: negotiable", dict(rooms=2, price_uzs=None)),
    ("Yunusbad ijara 2 xona $400", dict(district="Yunusobod", rooms=2)),
    ("Yakasaray kvartira 3 xona 600$", dict(district="Yakkasaroy", rooms=3)),
    ("Чилонзор туман 2 хона 4 000 000 сўм ижара", dict(district="Chilonzor", rooms=2, price_uzs=4_000_000)),

]


SPELLINGS = {
    "Bektemir": "Bektemir|Бектемирский район", "Chilonzor": "Chilonzor|Chilanzar|Чилонзор|Чиланзарский",
    "Mirobod": "Mirobod|Mirabad|Миробод|Мирабадский",
    "Mirzo Ulug'bek": "Mirzo Ulug‘bek|Mirzo Ulugbek|M.Ulug'bek|Мирзо-Улугбекский|Мирзо Улуғбек|М.Улугбек",
    "Olmazor": "Olmazor|Almazar|Олмазор|Алмазарский", "Sergeli": "Sergeli|Sirg‘ali|Сергели|Сергелийский|Сирғали",
    "Shayxontohur": "Shayxontohur|Shayhontohur|Shayxantaur|Shayxontaxur|Шайхантохир|Шайхантаурский|Шайхонтохур|Shayxontoxur|Шайхантахурский|Шайхонтоҳур",
    "Uchtepa": "Uchtepa|Учтепинский|Учтепа", "Yakkasaroy": "Yakkasaroy|Yakkasaray|Яккасарайский|Яккасарой",
    "Yangihayot": "Yangihayot|Yangi hayot|Янги ҳаёт|Янгихаёт", "Yashnobod": "Yashnobod|Yashnabad|Яшнабадский|Яшнобод",
    "Yunusobod": "Yunusobod|Yunusabad|Юнусабадский|Юнусобод",
}


def test_parser():
    bad = 0
    for name, words in SPELLINGS.items():
        for word in words.split("|"):
            got = parse(f"Kvartira ijaraga, {word}, 2 xona").district
            if got != name:
                bad += 1
                print(f"FAIL district {word!r}: got {got}")
    for text, want in CASES:
        got = parse(text)
        for key, value in want.items():
            if getattr(got, key) != value:
                bad += 1
                print(f"FAIL {key}: wanted {value!r}, got {getattr(got, key)!r}\n     in: {text[:70]!r}")
    print(f"parser: {len(CASES)} posts, {bad} wrong fields")
    return bad


class FakeClient:
    """Stands in for Telegram so the whole flow can be checked offline."""
    def __init__(self, posts):
        self.posts, self.sent = posts, []

    async def get_entity(self, name):
        if name == "missing":
            raise ValueError("no such channel")
        return NS(username=name, id=1)

    async def iter_messages(self, entity, min_id=0, limit=None, reverse=False):
        rows = sorted((m for m in self.posts.get(entity.username, []) if m.id > min_id), key=lambda m: m.id, reverse=not reverse)
        for m in rows[:limit]:
            yield m

    async def get_messages(self, name, ids):
        name = getattr(name, "username", name)
        if isinstance(ids, list):
            return [next((m for m in self.posts[name] if m.id == n), None) for n in ids]
        return next((m for m in self.posts[name] if m.id == ids), None)

    async def send_message(self, to, text, link_preview=False):
        assert to == "me"
        self.sent.append(text)


async def test_flow():
    async def no_wait(*_):
        return None
    main.asyncio = NS(sleep=no_wait)
    now = datetime.now(timezone.utc)

    def post(i, text, days=1):
        return NS(id=i, date=now - timedelta(days=days), raw_text=text)
    owner = "Ijaraga kvartira maklersiz\nManzil: Chilonzor\n2 xona 3/9\nNarxi: 5 000 000 so'm\nTel 901110001"
    posts = {
        "a": [post(5, owner),
              post(2, "Maklersiz kvartira ijaraga, Chilonzor, 2/1/4, 400$, 90 222 00 02"),
              post(3, "Maklersiz kvartira ijaraga, Yunusobod, 2/5/9, 420$, 90 222 00 02"),
              post(1, owner.replace("901110001", "901110009"), days=30)],
        "b": [post(7, "🔥 " + owner), post(8, "Maklersiz ijaraga kvartira, Sergeli 1/2/5, 390$ 90 222 00 02"),
              post(9, "Kvartira ijaraga, 2 xona, 430$, 90 333 00 03")],
    }
    cfg = tomllib.loads((main.HERE / "config.toml").read_text(encoding="utf-8"))
    cfg["scan"]["channels"] = ["a", "missing", "b"]
    cfg["filter"].update(districts=["Chilonzor", "Yunusobod"], rooms=[2], price_min_usd=300, price_max_usd=500,
                         skip_unknown_district=False, hide_maklers=True)
    with tempfile.TemporaryDirectory() as tmp:
        db, client = main.open_db(Path(tmp) / "t.db"), FakeClient(posts)
        await main.read_all(client, db, cfg, quiet=True)
        found = main.results(db, cfg, only_new=True)
        # owner flat once (repost merged), 3-flat number hidden, unknown district kept but last
        assert [(f[2], f[1]) for f in found] == [("owner", True), ("unclear", None)], [(f[2], f[1]) for f in found]
        found, gone = await main.still_there(client, db, found, 30)
        assert (len(found), gone) == (2, 0)
        await main.deliver(client, db, found, 30, 12_071)
        assert len(client.sent) == 2
        assert db.execute("SELECT count(*) FROM listings").fetchone()[0] == 6      # 30-day-old post not read
        # a second round must not send the same flat again, even as a repost
        posts["b"].append(post(10, "Yana bor! " + owner, days=0))
        await main.read_all(client, db, cfg, quiet=True)
        again = main.results(db, cfg, only_new=True)
        assert again == [], f"sent again: {[a[0]['link'] for a in again]}"
        # a new search looks at saved posts again; a deleted post is not sent
        cfg["filter"].update(districts=["Shayxontohur"], skip_unknown_district=True)
        posts["b"] += [post(20, "Ijaraga kvartira 2 xona, Chorsu metro yonida, 400$, 93 555 00 05", days=0),
                       post(21, "Ijaraga kvartira Shayxantaur 2 xona 450$ egasidan 93 666 00 06", days=0),
                       post(22, "Ijaraga kvartira Shayxontohur 2 xona 350$ 93 777 00 07", days=0),
                       post(23, "Ijaraga kvartira Shayxontohur 2 xona 900$ 93 888 00 08", days=0)]
        await main.read_all(client, db, cfg, quiet=True)
        assert main.changed(db, "filter", cfg["filter"]) and not main.changed(db, "filter", cfg["filter"])
        main.explain(db, cfg)
        posts["b"] = [m for m in posts["b"] if m.id != 22]
        found, gone = await main.still_there(client, db, main.results(db, cfg, only_new=True), 30)
        assert ({f[0]["msg_id"] for f in found}, gone) == ({20, 21}, 1), ([f[0]["msg_id"] for f in found], gone)
        assert found[0][0]["msg_id"] == 21                                             # the likely owner first
        print(main.card(*found[1], 12_071, db.execute("SELECT * FROM listings").fetchall()))
        before = db.execute("SELECT count(*), sum(sent) FROM listings").fetchone()
        main.read_again(db, 12_071)
        assert tuple(before) == tuple(db.execute("SELECT count(*), sum(sent) FROM listings").fetchone())
        main.export(db, cfg, mask=True, path=Path(tmp) / "m.csv")
        masked = (Path(tmp) / "m.csv").read_text(encoding="utf-8-sig")
        assert "901110001" not in masked and "902220002" not in masked
        print("\n" + client.sent[0])
    print("\nflow: ok")


def test_ranking():
    now = datetime.now(timezone.utc)
    cfg = {"scan": dict(days=10, makler_from=3, channels=["bad", "good", "tiny", "empty"])}
    with tempfile.TemporaryDirectory() as tmp:
        db = main.open_db(Path(tmp) / "r.db")
        for i in range(12):
            old = (now - timedelta(days=2, minutes=-i)).isoformat()
            new = (now - timedelta(days=1, minutes=-i)).isoformat()
            good = f"Ijaraga kvartira egasidan, Chilonzor, 2/{i + 1}/16, 400$, 90 111 00 {i + 10}"
            main.save(db, "good", i + 1, old, "l", good, 12700)
            # half copied from "good", half one makler number on many flats
            bad = good if i % 2 else f"Ijaraga kvartira Sergeli {i % 4 + 1}/{i + 1}/16, 90 222 00 02"
            main.save(db, "bad", i + 1, new, "l", bad, 12700)
        main.save(db, "tiny", 1, old, "l", "Ijaraga kvartira egasidan Uchtepa 1/1/4 300$ 93 111 00 01", 12700)
        table = main.rank_channels(db, cfg)
        assert [d["channel"] for d in table] == ["good", "bad", "tiny", "empty"], table
        assert table[0]["original"] == 1 and table[1]["original"] == 0.5 and table[1]["makler"] == 0.5, table
        main.show_channels(db, cfg)
        db.close()
    print("ranking: ok")


async def test_refresh():
    with tempfile.TemporaryDirectory() as tmp:
        db = main.open_db(Path(tmp)/"test.db")
        cfg = tomllib.loads(Path("config.toml").read_text())
        now = datetime.now(timezone.utc)
        for i in (1,2,3):
            main.save(db,"example",i,now.isoformat(),f"https://t.me/example/{i}","Chilonzor 2 xona ijara 400$",12071)
        db.commit()
        client = FakeClient({"example":[NS(id=1,raw_text="Chilonzor 2 xona ijara 450$"), NS(id=3,raw_text="Kvartira ijaraga berildi")]})
        await main.refresh_channel(client,db,"example",cfg)
        rows = db.execute("SELECT * FROM listings ORDER BY msg_id").fetchall()
        assert rows[0]["price_uzs"] == int(450*cfg["scan"]["usd_rate"]) and rows[0]["checked_at"]
        assert rows[1]["unavailable"] and rows[2]["unavailable"]
        db.close()
    print("edited/deleted source refresh: ok")


async def test_flood():
    calls, real, refresh = [], main.read_channel, main.refresh_channel

    async def flaky(client, db, channel, cfg):
        calls.append(channel)
        if len(calls) == 1:
            raise main.errors.FloodWaitError(request=None, capture=1)
        return main.Counter(rental=1)
    async def no_refresh(*args):
        return None
    main.read_channel = flaky
    main.refresh_channel = no_refresh
    try:
        total = await main.read_all(None, None, {"scan": {"channels": ["x"]}}, quiet=True)
    finally:
        main.read_channel = real
        main.refresh_channel = refresh
    assert calls == ["x", "x"] and total["rental"] == 1
    print("flood wait: ok")


async def test_find():
    import finder
    from telethon.tl import types as T

    async def no_wait(*_):
        return None
    finder.asyncio = NS(sleep=no_wait)
    now = datetime.now(timezone.utc)

    def chan(name, title, broadcast=True):
        return T.Channel(id=ids.get(name, abs(hash(name))), title=title, photo=None, date=now, username=name, broadcast=broadcast, access_hash=1)

    def posts(per_day, views, fwd=False, album=1):
        return [NS(id=d * 1000 + i * 10 + a, date=now - timedelta(days=d, hours=2), action=None, views=views,
                   grouped_id=(d * 1000 + i * 10 + 1 if album > 1 else None), fwd_from=fwd or None)
                for d in range(8) for i in range(per_day) for a in range(album)]
    ids = {"good": 7, "good2": 7}                         # one channel with two names
    world = {  # name: (title, members, posts, is a channel)
        "good": ("Kvartira Toshkent", 80_000, posts(5, 3000), True),
        "good2": ("Kvartira Toshkent", 80_000, posts(5, 3000), True),
        "fake": ("Kvartira ijara", 300_000, posts(5, 150), True),
        "copy": ("Kvartira arenda", 90_000, posts(5, 3000, fwd=True), True),
        "small": ("Kvartira", 10_000, posts(5, 3000), True),
        "sleepy": ("Ijara", 90_000, posts(1, 3000, album=9), True),
        "sam": ("Samarqand kvartira", 90_000, posts(5, 3000), True),
        "group": ("Kvartira guruh", 90_000, posts(5, None), False),
        "similar": ("Arenda Toshkent", 60_000, posts(3, 2000), True)}

    class Client:
        async def get_entity(self, name):
            return chan(name, world[name][0], world[name][3])
        get_input_entity = get_entity

        async def iter_messages(self, entity, limit):
            for m in sorted(world[entity.username][2], key=lambda m: m.date, reverse=True)[:limit]:
                yield m

        async def __call__(self, request):
            kind = type(request).__name__
            if kind == "GetFullChannelRequest":
                return NS(full_chat=NS(participants_count=world[request.channel.username][1]))
            if kind == "SearchRequest":
                return NS(chats=[chan("sam", "Samarqand kvartira"), chan("news", "Yangiliklar")])
            return NS(chats=[chan("similar", "Arenda Toshkent")])
    cfg = tomllib.loads((main.HERE / "config.toml").read_text(encoding="utf-8"))
    cfg["find"].update(min_members=50_000, min_posts_per_day=2, min_views_share=0.01, max_reposts=0.5)
    cfg["find"]["candidates"], cfg["scan"]["channels"] = ["good", "good2", "fake", "copy"], ["small", "sleepy", "group", "GOOD".lower()]
    with tempfile.TemporaryDirectory() as tmp:
        table = await finder.find(Client(), cfg, Path(tmp) / "c.csv")
    got = {d["channel"]: d["result"] for d in table}
    assert got == {"good": "PASS", "similar": "PASS", "fake": "few real readers", "copy": "mostly reposts",
                   "small": "too small", "sleepy": "not active", "sam": "other city", "group": "check by hand"}, got
    assert 4.5 <= table[0]["per_day"] <= 5.5, table[0]
    print("find: ok")


async def test_server_login():
    import os
    import server_login as sl
    from telethon.tl.types import auth as sl_types
    E = main.errors
    world = {"code": "11111", "sent": 0, "password": None, "valid": set()}

    class Client:
        def __init__(self, session):
            self.key = session or "key"
            self.session = NS(save=lambda: self.key)

        async def connect(self): ...
        async def disconnect(self): ...

        async def is_user_authorized(self):
            return self.key in world["valid"]

        async def send_code_request(self, phone):
            world["sent"] += 1
            return NS(phone_code_hash=f"h{world['sent']}", type=sl_types.SentCodeTypeApp(5))

        async def __call__(self, request):                 # "send it another way"
            if world["sent"] > 2:
                raise E.SendCodeUnavailableError(None)
            world["sent"] += 1
            return NS(phone_code_hash=f"h{world['sent']}", type=sl_types.SentCodeTypeSms(5))

        async def sign_in(self, phone=None, code=None, password=None, phone_code_hash=None):
            if password is not None:
                if password != world["password"]:
                    raise E.PasswordHashInvalidError(None)
            else:
                assert phone_code_hash == f"h{world['sent']}"
                if code == "99999":
                    raise E.PhoneCodeExpiredError(None)
                if code != world["code"]:
                    raise E.PhoneCodeInvalidError(None)
                if world["password"]:
                    raise E.SessionPasswordNeededError(None)
            self.key = "in"
            world["valid"].add("in")

    names = ("API_ID", "API_HASH", "TG_PHONE", "TG_CODE", "TG_PASSWORD", "TG_SESSION")
    old = {n: os.environ.pop(n, None) for n in names}

    async def step(tmp, want, **env):                     # one restart of the service with changed variables
        os.environ.update(env)
        client, message = await sl.server_client(Path(tmp), Client)
        assert (client is not None) if want is None else want in (message or ""), (want, message)
    try:
        for two_step in (False, True):
            for n in names:
                os.environ.pop(n, None)
            world.update(sent=0, password="pw" if two_step else None, valid=set())
            with tempfile.TemporaryDirectory() as tmp:
                await step(tmp, "API_ID, API_HASH, TG_PHONE")
                await step(tmp, "only digits", API_ID="abc", API_HASH="h", TG_PHONE="+998")
                await step(tmp, "inside Telegram", API_ID="1")
                await step(tmp, "Waiting for the login code")            # a restart must not ask for another code
                assert world["sent"] == 1
                await step(tmp, "wrong", TG_CODE="22222")
                await step(tmp, "too old", TG_CODE="99999")
                await step(tmp, "Waiting for the login code")
                assert world["sent"] == 2
                await step(tmp, "by SMS", TG_CODE="new")
                await step(tmp, "inside Telegram")                      # SMS not possible again: falls back
                assert world["sent"] == 4
                if two_step:
                    await step(tmp, "two-step", TG_CODE="1 1 1 1 1")
                    await step(tmp, "was wrong", TG_PASSWORD="no")
                    await step(tmp, None, TG_PASSWORD="pw")
                else:
                    await step(tmp, None, TG_CODE="11111")
                assert not (Path(tmp) / "login.json").exists()
                assert (Path(tmp) / "session.txt").stat().st_mode & 0o077 == 0
                del os.environ["TG_CODE"]
                await step(tmp, None)                                    # later restarts stay logged in
                assert world["sent"] == 4
                world["valid"].clear()                                   # cancelled in Telegram > Devices
                await step(tmp, "sent a login code")
    finally:
        for n in names:
            os.environ.pop(n, None)
            if old[n] is not None:
                os.environ[n] = old[n]
    print("server login: ok")


if __name__ == "__main__":
    wrong = test_parser()
    asyncio.run(test_flow())
    asyncio.run(test_flood())
    asyncio.run(test_refresh())
    asyncio.run(test_find())
    asyncio.run(test_server_login())
    test_ranking()
    raise SystemExit(bool(wrong))

