"""Offline bot tests with synthetic posts and a fake Telegram transport."""
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import tomllib
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import bot
import main

CFG = tomllib.loads(Path("config.toml").read_text())


class FakeAPI:
    def __init__(self):
        self.calls = []

    def call(self, method, **params):
        self.calls.append((method, params))
        return {"message_id": len(self.calls)}


class BotTests(unittest.TestCase):
    def setUp(self):
        sleeper = patch("bot.time.sleep")
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.cfg = copy.deepcopy(CFG)
        self.api = FakeAPI()
        self.db = main.open_db(self.path / "listings.db")
        self.addCleanup(self.db.close)
        self.index = bot.SearchIndex(self.path / "listings.db", self.cfg)
        self.app = bot.Bot(self.api, self.path / "bot.db", self.index, self.cfg)
        self.addCleanup(self.app.db.close)
        self.seed()

    def seed(self, count=5):
        now = datetime.now(timezone.utc).isoformat()
        for i in range(1, count + 1):
            # Different floors/prices/contacts: distinct flats, all synthetic.
            post = f"Shayxontohur kvartira ijaraga 2/{i}/9 {350+i}$ EGASI +998 90 111 22 {i:02d}"
            main.save(self.db, "example_channel", i, now, f"https://t.me/example_channel/{i}", post, self.cfg["scan"]["usd_rate"])
        self.db.commit()
        self.index.loaded = 0

    def send(self, uid=1, text=None, action=None, **kwargs):
        message = {"message_id": 42, "chat": {"id": uid, "type": kwargs.get("chat_type", "private")},
                   "from": {"id": uid, "language_code": kwargs.get("language", "uz"), **kwargs.get("person", {})}, "text": text or ""}
        update = {"update_id": 100, "message": message}
        if action:
            update = {"update_id": 100, "callback_query": {"id": "cb", "from": message["from"], "message": message, "data": action}}
        self.app.handle(update)

    def consent(self, uid=1):
        self.send(uid, action="language:uz")
        self.send(uid, action="agree2:uz")

    def messages(self):
        return [params for method, params in self.api.calls if method in ("sendMessage", "editMessageText")]

    def search(self, uid=1):
        self.send(uid, text="/search")
        self.send(uid, action="d:6")
        self.send(uid, action="r:2")
        self.send(uid, action="budget")
        self.send(uid, action="b:300:500")
        self.send(uid, action="go")

    def test_consent_before_search(self):
        self.send(text="/search")
        self.assertEqual(self.app.db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)
        self.assertIn("Tilni tanlang", json.dumps(self.messages(), ensure_ascii=False))
        self.consent()
        self.send(text="/search")
        self.assertEqual(self.app.db.execute("SELECT searches FROM users").fetchone()[0], 0)
        self.search()
        self.assertEqual(self.app.db.execute("SELECT searches FROM users").fetchone()[0], 1)

    def test_no_raw_contacts_or_text_in_public_payload_or_state(self):
        self.consent()
        self.search()
        payload = json.dumps(self.messages(), ensure_ascii=False)
        self.assertNotIn("+998", payload)
        self.assertNotIn("EGASI", payload)
        self.assertIn("https://t.me/example_channel/", payload)
        stored = " ".join(r[0] for r in self.app.db.execute("SELECT data FROM cards"))
        self.assertNotIn("+998", stored)
        self.assertNotIn("phones", stored)
        self.assertNotIn("text", stored)

    def test_each_user_has_own_filters(self):
        self.consent(1)
        self.consent(2)
        self.send(1, text="/budget 700 900")
        a, b = list(self.app.db.execute("SELECT filters FROM users ORDER BY id"))
        self.assertEqual(json.loads(a[0])["price_min_usd"], 700)
        self.assertEqual(json.loads(b[0])["price_min_usd"], 300)
        self.assertEqual(self.cfg["filter"]["price_min_usd"], 300)

    def test_invalid_budgets_do_not_change_filter(self):
        self.consent()
        for value in ["/budget", "/budget NaN 500", "/budget -1 500", "/budget 500 300", "/budget 1 999999", "/budget 300 300"]:
            self.send(text=value)
            f = json.loads(self.app.db.execute("SELECT filters FROM users").fetchone()[0])
            self.assertEqual(f["price_min_usd"], 300)

    def test_private_and_malicious_links_excluded(self):
        for url in ["https://t.me/c/123/4", "https://t.me/+invite", "https://evil.example/x", "https://t.me/example_channel/1?contact=123", "https://t.me/example_channel/1\n"]:
            self.db.execute("UPDATE listings SET link=?", (url,))
            self.db.commit()
            self.index.loaded = 0
            self.assertEqual(self.index.search(self.cfg["filter"]), [])

    def test_missing_price_shared_and_old_excluded(self):
        now = datetime.now(timezone.utc).isoformat()
        main.save(self.db, "example_channel", 91, now, "https://t.me/example_channel/91", "Shayxontohur 2 xona kvartira ijaraga narxi kelishiladi", 12071)
        self.db.execute("UPDATE listings SET shared=1 WHERE msg_id=1")
        old = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        self.db.execute("UPDATE listings SET posted=? WHERE msg_id=2", (old,))
        self.db.commit()
        items = self.index.search(self.cfg["filter"])
        self.assertEqual(len(items), 3)

    def test_reposts_deduplicated(self):
        row = self.db.execute("SELECT * FROM listings WHERE msg_id=1").fetchone()
        main.save(self.db, "second_channel", 88, row["posted"], "https://t.me/second_channel/88", row["text"], 12071)
        self.db.commit()
        self.assertEqual(len(self.index.search(self.cfg["filter"])), 5)

    def test_allowlist_and_id(self):
        self.app.allowed = {1}
        self.send(2, text="/start")
        self.assertIn("tanlangan", self.messages()[-1]["text"])
        self.send(2, text="/id")
        self.assertEqual(self.messages()[-1]["text"], "Telegram ID: 2")
        self.consent(2)
        self.assertEqual(self.app.db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)

    def test_group_messages_ignored(self):
        self.send(text="/start", chat_type="group")
        self.assertEqual(self.messages(), [])

    def test_language_persists(self):
        self.consent()
        self.send(action="lang")
        self.send(action="language:ru")
        self.assertEqual(self.app.db.execute("SELECT lang FROM users").fetchone()[0], "ru")
        self.send(text="/start")
        self.assertIn("Ищете квартиру", self.messages()[-1]["text"])

    def test_language_can_be_chosen_before_consent(self):
        self.send(action="language:ru")
        self.assertIn("Согласны", self.messages()[-1]["text"])
        self.send(action="language:uz")
        self.assertIn("rozimisiz", self.messages()[-1]["text"])

    def test_result_pages_are_paced(self):
        self.app.say(1, "first")
        self.app.say(1, "second")
        self.sleep.assert_called_once()
        self.assertGreater(self.sleep.call_args.args[0], 0)

    def test_pagination_and_cross_user_vote_protection(self):
        self.consent(1)
        self.consent(2)
        self.search(1)
        rows = self.app.db.execute("SELECT * FROM cards ORDER BY position").fetchall()
        self.assertEqual(len(rows), 5)
        self.assertEqual(sum(r["shown"] for r in rows), 1)
        self.assertIn("1/5", self.messages()[-1]["text"])
        self.assertEqual(self.messages()[-1]["message_id"], 42)
        self.send(2, action=f"vote:{rows[0]['id']}:good")
        self.assertIsNone(self.app.db.execute("SELECT vote FROM cards WHERE id=?", (rows[0]["id"],)).fetchone()[0])
        self.send(1, action=f"vote:{rows[4]['id']}:good")
        self.assertIsNone(self.app.db.execute("SELECT vote FROM cards WHERE id=?", (rows[4]["id"],)).fetchone()[0])
        self.send(2, action=f"page:{rows[0]['batch']}:1")
        self.assertEqual(self.app.db.execute("SELECT SUM(shown) FROM cards").fetchone()[0], 1)
        before = len([m for m,_ in self.api.calls if m == "sendMessage"])
        self.send(1, action=f"page:{rows[0]['batch']}:1")
        self.assertIn("2/5", self.messages()[-1]["text"])
        self.send(1, action=f"page:{rows[0]['batch']}:0")
        self.assertIn("1/5", self.messages()[-1]["text"])
        self.assertEqual(len([m for m,_ in self.api.calls if m == "sendMessage"]), before)
        self.assertEqual(self.app.db.execute("SELECT SUM(shown) FROM cards").fetchone()[0], 2)
        self.send(1, action=f"vote:{rows[0]['id']}:gone")
        self.assertIn("2/5", self.messages()[-1]["text"])
        self.search(1)
        batch = self.app.db.execute("SELECT batch FROM active_batch WHERE user_id=1").fetchone()[0]
        self.assertEqual(self.app.db.execute("SELECT COUNT(*) FROM cards WHERE batch=?", (batch,)).fetchone()[0], 4)

    def test_delete_removes_user_and_feedback(self):
        self.consent()
        self.search()
        self.send(text="/delete")
        self.assertEqual(self.app.db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)
        self.assertEqual(self.app.db.execute("SELECT COUNT(*) FROM cards").fetchone()[0], 0)

    def test_retention_cleanup(self):
        self.consent()
        self.search()
        self.app.db.execute("UPDATE users SET touched=?", (time.time() - 31*86400,))
        self.app.db.commit()
        self.app.last_cleanup = 0
        self.app.cleanup()
        self.assertEqual(self.app.db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)
        self.assertEqual(self.app.db.execute("SELECT COUNT(*) FROM cards").fetchone()[0], 0)

    def test_missing_database_recovers(self):
        self.consent()
        self.index.path = self.path / "missing.db"
        self.search()
        self.assertIn("hali tayyor emas", self.messages()[-1]["text"])
        self.assertFalse(self.index.path.exists())
        self.index.path = self.path / "listings.db"
        self.send(action="go")
        self.assertEqual(self.app.db.execute("SELECT COUNT(*) FROM cards").fetchone()[0], 5)

    def test_stats_admin_only(self):
        self.consent(1)
        self.app.admins = {2}
        self.send(1, text="/stats")
        self.assertNotIn("Participants:", self.messages()[-1]["text"])
        self.send(2, text="/stats")
        self.assertIn("Users (retained): 1", self.messages()[-1]["text"])

    def test_malformed_callbacks_do_not_crash(self):
        self.consent()
        for action in ["d:-1", "d:500", "r:100", "b:1", "b:NaN:300", "page:x:y", "vote:foo:whatever"]:
            self.send(action=action)

    def test_restart_retains_filters(self):
        self.consent()
        self.send(text="/budget 400 600")
        other = bot.Bot(self.api, self.path / "bot.db", self.index, self.cfg)
        self.addCleanup(other.db.close)
        row = other.db.execute("SELECT filters FROM users WHERE id=1").fetchone()
        self.assertEqual(json.loads(row[0])["price_max_usd"], 600)

    def test_poll_offset_after_success_and_permanent_failure(self):
        calls = []
        def api_call(method, **params):
            if method == "getUpdates":
                calls.append(params["offset"])
                if len(calls) == 1:
                    return [{"update_id": 10}, {"update_id": 11}]
                raise KeyboardInterrupt
        self.app.api.call = api_call
        with patch.object(self.app, "handle", side_effect=[None, bot.APIError(403)]):
            with self.assertRaises(KeyboardInterrupt):
                self.app.poll()
        self.assertEqual(calls, [0, 12])
        self.assertEqual(self.app.db.execute("SELECT value FROM state WHERE key='offset'").fetchone()[0], 12)

    def test_transient_failure_does_not_ack_update(self):
        offsets = []
        def api_call(method, **params):
            offsets.append(params["offset"])
            if len(offsets) > 2:
                raise KeyboardInterrupt
            return [{"update_id": 20}]
        self.app.api.call = api_call
        with patch.object(self.app, "handle", side_effect=[bot.APIError(429, 1), None]), patch("bot.time.sleep"):
            with self.assertRaises(KeyboardInterrupt):
                self.app.poll()
        self.assertEqual(offsets, [0, 0, 21])

    def test_wizard_multiple_selections_and_custom_budget(self):
        self.consent()
        self.send(action="new")
        self.send(action="district_multi")
        self.send(action="d:0")
        self.send(action="d:6")
        self.send(action="rooms")
        self.send(action="r:2")
        self.send(action="budget")
        self.send(text="300 – 500")
        filters = json.loads(self.app.db.execute("SELECT filters FROM users").fetchone()[0])
        self.assertEqual(filters["districts"], ["Bektemir", "Shayxontohur"])
        self.assertEqual(filters["rooms"], [2])
        self.assertEqual(filters["price_max_usd"], 500)
        self.assertIn("Hammasi to‘g‘rimi", self.messages()[-1]["text"])
        self.assertEqual(self.app.db.execute("SELECT searches FROM users").fetchone()[0], 0)
        self.send(action="go")
        self.assertIn("1/5", self.messages()[-1]["text"])

    def test_reader_marked_gone_excluded(self):
        self.db.execute("UPDATE listings SET unavailable=1 WHERE msg_id=1")
        self.db.commit()
        self.assertEqual(len(self.index.search(self.cfg["filter"])), 4)

    def test_custom_negative_budget_rejected(self):
        self.consent()
        self.send(action="d:6")
        self.send(action="r:2")
        self.send(action="budget")
        self.send(action="custom")
        self.send(text="-300 500")
        self.assertIn("300–500", self.messages()[-1]["text"])

    def test_single_tap_wizard_and_minimal_keys(self):
        self.consent()
        self.assertIn("Qaysi tumandan", self.messages()[-1]["text"])
        self.send(action="d:6")
        self.assertIn("Necha xona", self.messages()[-1]["text"])
        keyboard = self.messages()[-1]["reply_markup"]["inline_keyboard"]
        self.assertEqual([b["text"] for b in keyboard[0]], ["1","2","3","4+"])
        self.assertEqual(sum(len(r) for r in keyboard),5)
        self.send(action="r:2")
        self.send(action="budget")
        self.assertIn("Oylik budjet", self.messages()[-1]["text"])
        keyboard = self.messages()[-1]["reply_markup"]["inline_keyboard"]
        self.assertEqual(sum(len(r) for r in keyboard),5)
        self.send(action="b:300:500")
        self.assertIn("Hammasi to‘g‘rimi", self.messages()[-1]["text"])
        self.assertEqual(self.app.analytics.totals()["attempts"],0)
        self.send(action="go")
        self.assertIn("1/5", self.messages()[-1]["text"])
        self.assertNotIn("manbalar:", self.messages()[-1]["text"])
        self.assertEqual(self.app.analytics.totals()["matches"],1)
        self.send(action="go") # repeated click cannot execute again
        self.assertEqual(self.app.analytics.totals()["attempts"],1)

    def test_old_buttons_cannot_change_new_step(self):
        self.consent()
        self.send(action="d:6")
        self.send(action="d:0")
        self.send(action="r:2")
        self.send(action="budget")
        self.send(action="r:1")
        filters=json.loads(self.app.db.execute("SELECT filters FROM users").fetchone()[0])
        self.assertEqual(filters["districts"],["Shayxontohur"])
        self.assertEqual(filters["rooms"],[2])

    def test_a_search_always_has_a_district_and_rooms(self):
        def last():
            message = self.messages()[-1]
            return message["text"], [b.get("callback_data") for row in message["reply_markup"]["inline_keyboard"] for b in row]
        self.consent()
        self.assertNotIn("d:all", last()[1])
        self.send(action="district_multi")
        self.assertNotIn("rooms", last()[1])            # nothing ticked yet, so no Continue
        self.send(action="rooms")
        self.assertIn("d:0", last()[1])                 # an old Continue button does not get past it either
        self.send(action="d:all")                       # old keyboard
        self.send(action="d:6")
        self.assertNotIn("r:all", last()[1])
        self.send(action="r:all")                       # old keyboard
        self.send(text="/budget 300 500")
        self.assertIn("Necha xona", last()[0])
        # A search saved before this rule existed
        saved = json.loads(self.app.db.execute("SELECT filters FROM users").fetchone()[0])
        saved.update(districts=[], rooms=[])
        with self.app.db:
            self.app.db.execute("UPDATE users SET filters=?", (json.dumps(saved),))
        self.app.set_step(1, "confirm")
        self.send(action="go")
        self.assertIn("Qaysi tumandan", last()[0])
        self.assertEqual(self.app.analytics.totals()["attempts"], 0)

    def test_admin_hears_about_new_users_and_searches(self):
        notes = []
        self.app.notify = notes.append
        self.consent(777123456)
        self.assertEqual(notes, ["🆕 New user: …3456\nLanguage: UZ\nUsers now: 1"])
        self.consent(777123456)                          # not new any more
        self.assertEqual(len(notes), 1)
        self.search(777123456)
        self.assertEqual(notes[1], "🔎 Search by …3456\n📍 Shayxontohur\n🏠 2 rooms\n💵 $300–500\n✅ 5 options found")
        self.send(777123456, action="new")
        for action in ("d:0", "r:4plus", "budget", "b:0:300", "go"):
            self.send(777123456, action=action)
        self.assertEqual(notes[2], "🔎 Search by …3456\n📍 Bektemir\n🏠 4+ rooms\n💵 up to $300\n❌ Nothing found")
        self.assertEqual(len(notes), 3)
        self.assertNotIn("777123456", "".join(notes))

    def test_notifier_reaches_every_admin_and_survives_refusal(self):
        sent = []

        class API:
            def call(self, method, **params):
                if params["chat_id"] == 5:
                    raise bot.APIError(403)
                sent.append((params["chat_id"], params["text"]))
        notifier = bot.Notifier(API(), {5, 9})
        notifier.send("a")
        notifier.send("b")
        notifier.close(5)
        self.assertEqual(sent, [(9, "a"), (9, "b")])
        self.assertFalse(notifier.thread.is_alive())

    def live_reader(self, deleted):
        """The real reader code against a fake Telegram."""
        import asyncio
        from types import SimpleNamespace
        self.app.live = bot.LiveChecks(self.path / "live.db")
        calls, loop = [], asyncio.new_event_loop()

        class Client:
            async def get_entity(self, channel):
                return channel

            async def get_messages(self, entity, ids):
                calls.append(list(ids))
                return [None if i in deleted else SimpleNamespace(raw_text="Shayxontohur kvartira ijaraga 2 xona 350$") for i in ids]

        def run():
            db = main.open_db(self.path / "listings.db")
            try:
                loop.run_until_complete(main.answer_checks(Client(), db, self.app.live))
            except RuntimeError:
                pass
            db.close()
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (loop.call_soon_threadsafe(loop.stop), thread.join(3)))
        for _ in range(100):
            with bot.sqlite3.connect(self.path / "live.db") as db:
                if db.execute("SELECT 1 FROM reader").fetchone():
                    return calls
            threading.Event().wait(0.05)
        self.fail("reader did not start")

    def test_deleted_posts_are_not_shown(self):
        deleted = {5, 2}
        calls = self.live_reader(deleted)
        self.consent()
        self.search()
        self.assertIn("1/3", self.messages()[-1]["text"])
        links = {json.loads(r[0])["link"][-2:] for r in self.app.db.execute("SELECT data FROM cards")}
        self.assertEqual(links, {"/1", "/3", "/4"})
        self.assertEqual(len(calls), 1)                  # one request for the whole result, not one per card
        # Deleted after the search: found out when the person turns the page, and the next flat moves up.
        batch, second = self.app.db.execute("SELECT batch, data FROM cards WHERE position=1").fetchone()
        deleted.add(json.loads(second)["src"][1])
        with bot.sqlite3.connect(self.path / "live.db") as db:
            db.execute("UPDATE checks SET done=1")       # the first answer is old by now
        self.send(action=f"page:{batch}:1")
        self.assertIn("2/2", self.messages()[-1]["text"])
        shown = self.messages()[-1]["reply_markup"]["inline_keyboard"][0][0]["url"]
        self.assertNotEqual(shown, json.loads(second)["link"])

    def test_failed_check_shows_the_post_and_is_not_repeated(self):
        class Broken(set):
            def __contains__(self, item):
                raise ValueError
        calls = self.live_reader(Broken())
        self.consent()
        self.search()
        self.assertIn("1/5", self.messages()[-1]["text"])
        threading.Event().wait(1)
        self.assertLessEqual(len(calls), 2)              # the search and the first card, then quiet

    def test_search_does_not_wait_for_a_stopped_reader(self):
        self.app.live = bot.LiveChecks(self.path / "live.db")
        self.consent()
        started = time.monotonic()
        self.search()
        self.assertLess(time.monotonic() - started, 1)
        self.assertIn("1/5", self.messages()[-1]["text"])

    def test_names_only_after_the_new_consent_and_gone_after_delete(self):
        notes, person = [], {"first_name": "Ali ", "last_name": "Valiyev", "username": "ali_v"}
        self.app.notify = notes.append
        self.send(5551234, action="agree:uz", person=person)           # button under the old text
        self.assertEqual(notes, [])
        self.assertIn("username", self.messages()[-1]["text"])
        self.assertEqual(self.app.db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)
        self.send(5551234, action="agree2:uz", person=person)
        self.assertEqual(notes, ["🆕 New user: Ali Valiyev · @ali_v · …1234\nLanguage: UZ\nUsers now: 1"])
        self.search(5551234)
        self.assertTrue(notes[1].startswith("🔎 Search by Ali Valiyev · @ali_v · …1234\n"))
        self.send(5551234, text="/delete")
        self.assertNotIn(b"ali_v", b"".join(str(tuple(r)).encode() for r in self.app.db.execute("SELECT * FROM users")))
        # Joined before names were collected: stays anonymous
        with self.app.db:
            self.app.db.execute("INSERT INTO users(id,lang,filters,touched) VALUES(98765,'uz','{}',0)")
        self.assertEqual(self.app.who(98765), "…8765")

    def test_old_user_table_gets_the_new_columns(self):
        path = self.path / "old.db"
        db = bot.sqlite3.connect(path)
        db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, lang TEXT NOT NULL, filters TEXT NOT NULL,"
                   " touched REAL NOT NULL, searches INTEGER NOT NULL DEFAULT 0)")
        db.execute("INSERT INTO users(id,lang,filters,touched) VALUES(12345,'uz','{}',9e9)")
        db.commit(); db.close()
        for _ in range(2):
            self.assertEqual(bot.Bot(self.api, path, self.index, self.cfg).who(12345), "…2345")

    def test_several_room_counts(self):
        def buttons():
            return [b["text"] for row in self.messages()[-1]["reply_markup"]["inline_keyboard"] for b in row]
        notes = []
        self.consent()
        self.app.notify = notes.append
        self.send(action="d:6")
        self.assertEqual(buttons(), ["1", "2", "3", "4+", "← Orqaga"])       # nothing ticked: no Continue
        self.send(action="r:1")
        self.send(action="r:2")
        self.assertEqual(buttons(), ["✓ 1", "✓ 2", "3", "4+", "← Orqaga", "Davom etish →"])
        self.send(action="r:4plus")
        self.send(action="r:4plus")                                          # a second tap takes it off
        self.assertEqual(buttons()[:4], ["✓ 1", "✓ 2", "3", "4+"])
        self.send(action="budget")
        self.send(action="b:300:500")
        self.assertIn("1, 2", self.messages()[-1]["text"])
        self.send(action="go")
        self.assertIn("🏠 1, 2 rooms", notes[0])
        self.assertIn("1/5", self.messages()[-1]["text"])
        self.assertEqual(bot.room_names([1, 2, 4, 5, 6, 7, 8, 9]), ["1", "2", "4+"])

    def test_4_plus_and_high_budget(self):
        self.consent()
        self.send(action="d:0")
        self.send(action="r:4plus")
        self.send(action="budget")
        self.send(action="b:800:100000")
        f=json.loads(self.app.db.execute("SELECT filters FROM users").fetchone()[0])
        self.assertEqual(f["rooms"],list(range(4,10)))
        self.assertEqual(f["districts"],["Bektemir"])
        self.assertIn("4+",self.messages()[-1]["text"])
        self.assertIn("$800+",self.messages()[-1]["text"])

    def test_admin_dashboard_and_demand_authorized(self):
        self.consent(1)
        self.search(1)
        self.app.admins={2}
        before=len(self.messages())
        self.send(1, text="/admin")
        self.send(1, action="admin:30")
        self.send(1, action="admin-demand:7")
        self.assertEqual(len(self.messages()), before)
        self.send(2, text="/admin")
        output=self.messages()[-1]["text"]
        self.assertIn("Users (retained): 1",output)
        self.assertIn("Search attempts: 1",output)
        self.assertIn("With results: 1 (100%)",output)
        self.assertIn("Active today: 1",output)
        self.send(2, action="admin-demand:7")
        self.assertIn("Shayxontohur: 1",self.messages()[-1]["text"])
        self.assertIn("$300–500: 1",self.messages()[-1]["text"])
        self.send(2, action="admin:30")
        self.assertIn("Last 30 days",self.messages()[-1]["text"])

    def test_claude_diagnostic_admin_only(self):
        self.app.admins = {2}
        with patch.object(self.app.claude_audit, "start") as start:
            before = len(self.messages())
            self.send(1, text="/claude")
            self.send(1, action="admin-claude-run")
            start.assert_not_called()
            self.assertEqual(len(self.messages()), before)
            self.send(2, text="/claude")
            self.assertIn("synthetic language QA", self.messages()[-1]["text"])
            self.send(2, action="admin-claude-run")
            start.assert_called_once()
            self.consent(1)
            self.search(1)
            start.assert_called_once()

    def test_analytics_error_empty_and_delete(self):
        self.consent()
        self.index.path=self.path/"missing.db"
        self.search()
        self.assertEqual(self.app.analytics.totals()["errors"],1)
        self.index.path=self.path/"listings.db"
        self.send(text="/budget 900 1000")
        self.send(action="go")
        a=self.app.analytics.totals()
        self.assertEqual(a["attempts"],2)
        self.assertEqual(a["empty"],1)
        self.send(text="/delete")
        self.assertEqual(self.app.analytics.totals()["attempts"],0)
        self.assertEqual(self.app.analytics.totals()["dau"],0)

    def test_analytics_activity_retention(self):
        self.consent()
        self.search()
        self.app.db.execute("UPDATE users SET touched=?", (time.time()-31*86400,))
        self.app.db.commit()
        self.app.last_cleanup=0
        self.app.cleanup()
        self.assertEqual(self.app.db.execute("SELECT COUNT(*) FROM activity_daily").fetchone()[0],0)
        self.assertEqual(self.app.db.execute("SELECT COUNT(*) FROM search_events").fetchone()[0],0)

    def test_legacy_users_retained_without_fake_join_date(self):
        old_path = self.path / "old.db"
        with sqlite3.connect(old_path) as db:
            db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY,lang TEXT NOT NULL,filters TEXT NOT NULL,touched REAL NOT NULL,searches INTEGER NOT NULL DEFAULT 0)")
            db.execute("INSERT INTO users VALUES(?,?,?,?,?)",(99,"uz",json.dumps(self.cfg["filter"]),time.time(),13))
        migrated=bot.Bot(self.api,old_path,self.index,self.cfg,admins=[99])
        self.addCleanup(migrated.db.close)
        row=migrated.db.execute("SELECT joined,searches FROM users WHERE id=99").fetchone()
        self.assertIsNone(row["joined"])
        self.assertEqual(row["searches"],13)
        self.assertEqual(migrated.analytics.totals()["historical"],13)
        self.assertEqual(migrated.analytics.totals()["attempts"],0)

    def test_wrong_token_webhook_and_poll_conflict_fail_closed(self):
        with patch.dict("os.environ", {"BOT_TOKEN": "123:fake", "BOT_USERNAME": "kalitapp"}):
            with patch.object(bot.TelegramAPI, "call", return_value={"username": "another_bot"}):
                with self.assertRaisesRegex(SystemExit, "different bot"):
                    bot.main()
            with patch.object(bot.TelegramAPI, "call", side_effect=[{"username": "kalitapp"}, {"url": "https://example.com/hook"}]):
                with self.assertRaisesRegex(SystemExit, "active webhook"):
                    bot.main()
        self.app.api.call = lambda *a, **kw: (_ for _ in ()).throw(bot.APIError(409))
        with self.assertRaisesRegex(RuntimeError, "409"):
            self.app.poll()

    def test_transport_errors_do_not_expose_token(self):
        api = bot.TelegramAPI("123:secret_token")
        with patch("bot.http.client.HTTPSConnection.request", side_effect=OSError("/bot123:secret_token/test")):
            with self.assertRaises(bot.APIError) as caught:
                api.call("getMe")
        self.assertNotIn("secret_token", str(caught.exception))

    def test_idle_connection_is_reopened_once(self):
        api, answer = bot.TelegramAPI("1:x"), MagicMock(status=200)
        answer.read.return_value = b'{"ok": true, "result": 7}'
        old, new = MagicMock(), MagicMock()
        old.getresponse.side_effect = bot.http.client.RemoteDisconnected()
        new.getresponse.return_value = answer
        api.local.connection = old
        with patch("bot.http.client.HTTPSConnection", return_value=new):
            self.assertEqual(api.call("getMe"), 7)
        new.getresponse.side_effect = TimeoutError()          # may have been delivered: never send it twice
        with patch("bot.http.client.HTTPSConnection") as again, self.assertRaises(bot.APIError):
            api.call("sendMessage")
        again.assert_not_called()

    def test_broken_update_is_skipped_not_repeated_forever(self):
        offsets = []

        def api_call(method, **params):
            offsets.append(params["offset"])
            if len(offsets) > 1:
                raise KeyboardInterrupt
            return [{"update_id": 30}]
        self.app.api.call = api_call
        with patch.object(self.app, "handle", side_effect=KeyError("x")), self.assertRaises(KeyboardInterrupt):
            self.app.poll()
        self.assertEqual(offsets, [0, 31])

    def test_pool_keeps_order_per_person_and_slow_person_does_not_block(self):
        seen, gate = [], threading.Event()

        class Slow:
            def handle(self, update):
                uid = update["message"]["from"]["id"]
                if uid == 1:
                    gate.wait(5)
                seen.append((uid, update["update_id"]))
                if uid == 2 and update["update_id"] == 13:
                    gate.set()
        pool = bot.Pool(Slow, size=2)
        for n, uid in enumerate((1, 1, 2, 2), start=10):
            pool.submit({"update_id": n, "message": {"from": {"id": uid}}})
        pool.close()
        self.assertEqual(seen, [(2, 12), (2, 13), (1, 10), (1, 11)])

    def test_real_bots_share_the_state_database_between_threads(self):
        pool = bot.Pool(lambda: bot.Bot(self.api, self.path / "bot.db", self.index, self.cfg))
        for uid in range(1, 21):
            for action in ("agree2:uz", "d:6", "r:2", "budget", "b:300:500", "go"):
                sender = {"id": uid}
                pool.submit({"update_id": 1, "callback_query": {"id": "c", "from": sender, "data": action,
                             "message": {"message_id": 1, "chat": {"id": uid, "type": "private"}}}})
        pool.close(30)
        rows = self.app.db.execute("SELECT status, COUNT(*) FROM search_events GROUP BY status").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("ok", 20)])


if __name__ == "__main__":
    unittest.main()
