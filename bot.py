"""Kalit research bot. Uses Bot API; never opens the owner's Telegram session."""
import copy
import json
import logging
import os
import re
import sqlite3
import time
import tomllib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from dotenv import load_dotenv
from main import flats_per_phone, judge, matches, same_flat
from parser import DISTRICTS, landmark

HERE = Path(__file__).parent
LOG = logging.getLogger("kalit")
PAGE_SIZE = 3
RETENTION_DAYS = 30
PUBLIC_LINK = re.compile(r"https://t\.me/([A-Za-z][A-Za-z0-9_]{3,31})/([1-9][0-9]*)\Z")
TEXT = {
    "uz": {
        "welcome": "🔑 Kalit — Toshkentdan kvartira topamiz.\n\nBu tadqiqot sinovi. Qidiruv sozlamalaringiz, Telegram ID va tugmalar orqali bergan baholaringiz saqlanadi: sozlamalar va ID oxirgi foydalanishdan keyin 30 kun, baholar esa berilganidan keyin 30 kun. Xabarlaringiz matnini saqlamaymiz. /delete — ma’lumotlaringizni o‘chirish.\n\nDavom etishga rozimisiz?",
        "agree": "Roziman, boshladik", "menu": "Qidiruvni o‘zingizga moslang, keyin «Qidirish»ni bosing.",
        "district": "📍 Tuman", "rooms": "🏠 Xonalar", "budget": "💵 Budjet", "search": "🔎 Qidirish", "any": "Barchasi",
        "maklers": "Maklerlarni yashirish", "yes": "ha", "no": "yo‘q", "choose": "Tanlang:",
        "budget_help": "Oylik budjetni tanlang yoki yozing: /budget 300 500 (AQSH dollari).",
        "invalid_budget": "Masalan: /budget 300 500. 0 ≤ eng kam < eng ko‘p ≤ 100000 bo‘lsin.",
        "empty": "Mos e’lon topilmadi. Tuman, xona yoki budjetni o‘zgartirib ko‘ring.",
        "waiting": "E’lonlar bazasi hali tayyor emas. Birozdan keyin qayta urinib ko‘ring.",
        "results": "Mos natijalar: {n}. E’lon hali bo‘shligini manbada tekshiring. Makler/egasi belgisi — taxmin.",
        "owner": "🟢 Egasi bo‘lishi mumkin", "unclear": "🟡 Egasi yoki makler — noma’lum", "makler": "🔴 Makler bo‘lishi mumkin",
        "landmark": "tuman mo‘ljaldan taxmin qilingan", "unknown": "noma’lum", "floor": "Qavat", "room_word": "xona", "month": "oy",
        "open": "E’lonni ochish", "good": "👍 Mos", "bad": "👎 Mos emas", "gone": "Band / o‘chirilgan", "next": "Keyingi natijalar",
        "thanks": "Rahmat, bahongiz saqlandi.", "expired": "Bu natijalar eskirgan. Qaytadan qidiring.",
        "deleted": "Ma’lumotlaringiz o‘chirildi. Qayta boshlash: /start", "restricted": "Hozir bot tanlangan sinov ishtirokchilari uchun ochiq.",
        "help": "/start — boshlash\n/search — qidirish\n/budget 300 500 — oylik budjet ($)\n/lang — til\n/privacy — ma’lumotlar haqida\n/delete — ma’lumotlarni o‘chirish\n/id — Telegram ID",
    },
    "ru": {
        "welcome": "🔑 Kalit — поиск квартиры в Ташкенте.\n\nЭто исследовательский тест. Настройки поиска, Telegram ID и оценки кнопками хранятся: настройки и ID — 30 дней после последнего использования, оценки — 30 дней после отправки. Текст ваших сообщений не сохраняется. /delete — удалить свои данные.\n\nСогласны продолжить?",
        "agree": "Согласен, начать", "menu": "Настройте фильтры и нажмите «Найти».",
        "district": "📍 Район", "rooms": "🏠 Комнаты", "budget": "💵 Бюджет", "search": "🔎 Найти", "any": "Любой",
        "maklers": "Скрывать маклеров", "yes": "да", "no": "нет", "choose": "Выберите:",
        "budget_help": "Выберите месячный бюджет или напишите: /budget 300 500 (доллары США).",
        "invalid_budget": "Пример: /budget 300 500. Нужно 0 ≤ минимум < максимум ≤ 100000.",
        "empty": "Подходящих объявлений нет. Попробуйте другой район, число комнат или бюджет.",
        "waiting": "База объявлений ещё не готова. Попробуйте немного позже.",
        "results": "Найдено: {n}. Проверьте доступность квартиры в источнике. Метка владельца/маклера — предположение.",
        "owner": "🟢 Вероятно владелец", "unclear": "🟡 Владелец или маклер — неизвестно", "makler": "🔴 Вероятно маклер",
        "landmark": "район определён по ориентиру", "unknown": "неизвестно", "floor": "Этаж", "room_word": "комн.", "month": "месяц",
        "open": "Открыть объявление", "good": "👍 Подходит", "bad": "👎 Не подходит", "gone": "Сдано / удалено", "next": "Следующие варианты",
        "thanks": "Спасибо, оценка сохранена.", "expired": "Результаты устарели. Запустите поиск заново.",
        "deleted": "Ваши данные удалены. Начать снова: /start", "restricted": "Сейчас бот доступен выбранным участникам теста.",
        "help": "/start — начать\n/search — поиск\n/budget 300 500 — месячный бюджет ($)\n/lang — язык\n/privacy — о данных\n/delete — удалить данные\n/id — Telegram ID",
    },
}


def button(text, data):
    return {"text": text, "callback_data": data}


class APIError(Exception):
    def __init__(self, code, retry_after=3):
        self.code = code
        self.retry_after = min(max(int(retry_after), 1), 3600)
        super().__init__(f"Telegram API status {code}")  # no token/URL or message body in logs


class TelegramAPI:
    def __init__(self, token):
        self.token = token

    def call(self, method, **params):
        request = Request(f"https://api.telegram.org/bot{self.token}/{method}",
                          data=json.dumps(params).encode(), headers={"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=40) as response:
                data = json.load(response)
        except HTTPError as error:
            try:
                data = json.loads(error.read())
            except (ValueError, OSError):
                data = {}
            raise APIError(error.code, data.get("parameters", {}).get("retry_after", 3)) from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise APIError(503) from None
        if not data.get("ok"):
            raise APIError(data.get("error_code", 503), data.get("parameters", {}).get("retry_after", 3))
        return data["result"]


def public_listing(item, rate):
    """Explicit allowlist of public fields: no raw post, contact, phone or private link."""
    row, label = item
    link = row["link"] or ""
    match = PUBLIC_LINK.fullmatch(link)
    if not match or match[1].lower() in {"c", "s", "joinchat", "addlist", "share", "proxy", "socks"}:
        return None
    district = row["district"] or landmark(row["text"])
    if district not in DISTRICTS or not row["rooms"] or not row["price_uzs"]:
        return None
    # All displayed fields must come from typed parser values, never arbitrary text.
    floor = str(row["floor"] or "")
    return dict(link=link, district=district, inferred=not bool(row["district"]),
                rooms=int(row["rooms"]), floor=floor if re.fullmatch(r"\d{1,2}/\d{1,2}", floor) else "",
                usd=round(float(row["price_uzs"]) / rate), label=label, date=row["posted"][:10])


class SearchIndex:
    def __init__(self, path, cfg):
        self.path, self.cfg = Path(path), cfg
        self.loaded = 0
        self.rows, self.counts = [], {}

    def search(self, filters):
        if time.monotonic() - self.loaded > 30:
            since = (datetime.now(timezone.utc) - timedelta(days=self.cfg["scan"]["days"])).isoformat()
            with sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5) as db:
                db.row_factory = sqlite3.Row
                self.rows = db.execute("SELECT * FROM listings WHERE posted >= ? ORDER BY posted DESC", (since,)).fetchall()
            self.counts = flats_per_phone(self.rows)
            self.loaded = time.monotonic()
        selected, prior = [], []
        for row in self.rows:
            if matches(row, filters, self.cfg["scan"]["usd_rate"]) is not True:
                continue
            label, _ = judge(row, self.counts, self.cfg["scan"]["makler_from"])
            if filters["hide_maklers"] and label == "makler":
                continue
            item = public_listing((row, label), self.cfg["scan"]["usd_rate"])
            if not item:
                continue
            phones = set(json.loads(row["phones"]))
            if any(row["fingerprint"] == other["fingerprint"] or
                   (phones & set(json.loads(other["phones"])) and same_flat(row, other)) for other in prior):
                continue
            selected.append(item)
            prior.append(row)
            if len(selected) == 100:
                break
        return selected


class Bot:
    def __init__(self, api, state_path, index, cfg, allowed=(), admins=()):
        self.api, self.index, self.cfg = api, index, cfg
        self.allowed, self.admins = set(allowed), set(admins)
        self.db = sqlite3.connect(state_path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, lang TEXT NOT NULL,
                filters TEXT NOT NULL, touched REAL NOT NULL, searches INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS cards (id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
                batch TEXT NOT NULL, position INTEGER NOT NULL, data TEXT NOT NULL, shown INTEGER NOT NULL DEFAULT 0,
                vote TEXT, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS cards_user_batch ON cards(user_id, batch, position);
            CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
        ''')
        self.last_cleanup = 0
        self.recent = {}
        self.next_send = {}
        self.cleanup()

    def cleanup(self):
        now = time.time()
        if now - self.last_cleanup < 3600:
            return
        with self.db:
            self.db.execute("DELETE FROM cards WHERE created < ?", (now - RETENTION_DAYS * 86400,))
            self.db.execute("DELETE FROM users WHERE touched < ?", (now - RETENTION_DAYS * 86400,))
            self.db.execute("DELETE FROM cards WHERE user_id NOT IN (SELECT id FROM users)")
        self.recent = {uid: stamp for uid, stamp in self.recent.items() if time.monotonic() - stamp < 60}
        self.next_send = {uid: stamp for uid, stamp in self.next_send.items() if stamp > time.monotonic()}
        self.last_cleanup = now

    def say(self, uid, text, keyboard=None):
        # Pace result pages per chat instead of repeatedly hitting Telegram's limits.
        delay = self.next_send.get(uid, 0) - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        params = dict(chat_id=uid, text=text, link_preview_options={"is_disabled": True})
        if keyboard is not None:
            params["reply_markup"] = {"inline_keyboard": keyboard}
        response = self.api.call("sendMessage", **params)
        self.next_send[uid] = time.monotonic() + 1.1
        return response

    def menu(self, uid, lang, filters):
        t = TEXT[lang]
        self.say(uid, t["menu"] + "\n\n" + ", ".join(filters["districts"] or [t["any"]]) +
                 f" · {','.join(map(str, filters['rooms'])) or t['any']} {t['room_word']}" +
                 f" · ${filters['price_min_usd']}–{filters['price_max_usd']}", [
                     [button(t["district"], "district"), button(t["rooms"], "rooms")],
                     [button(t["budget"], "budget")],
                     [button(t["maklers"] + ": " + t["yes" if filters["hide_maklers"] else "no"], "maklers")],
                     [button(t["search"], "search")], [button("O‘zbekcha / Русский", "lang")]])

    def page(self, uid, lang, batch, position):
        t = TEXT[lang]
        rows = self.db.execute("SELECT * FROM cards WHERE user_id=? AND batch=? AND position>=? ORDER BY position LIMIT ?",
                               (uid, batch, position, PAGE_SIZE + 1)).fetchall()
        if not rows:
            self.say(uid, t["expired"])
            return
        for row in rows[:PAGE_SIZE]:
            c = json.loads(row["data"])
            text = (f"🏠 {c['district']} · {c['rooms']} {t['room_word']}\n"
                    f"💵 ≈ ${c['usd']} / {t['month']}\n{t['floor']}: {c['floor'] or t['unknown']}\n"
                    f"{t[c['label']]}\n{c['date']}")
            if c["inferred"]:
                text += "\n⚠️ " + t["landmark"]
            self.say(uid, text, [[{"text": t["open"], "url": c["link"]}],
                     [button(t["good"], f"vote:{row['id']}:good"), button(t["bad"], f"vote:{row['id']}:bad")],
                     [button(t["gone"], f"vote:{row['id']}:gone")]])
            with self.db:
                self.db.execute("UPDATE cards SET shown=1 WHERE id=?", (row["id"],))
        if len(rows) > PAGE_SIZE:
            self.say(uid, t["next"], [[button(t["next"], f"page:{batch}:{position + PAGE_SIZE}")]])

    def handle(self, update):
        self.cleanup()
        callback = update.get("callback_query")
        message = (callback or {}).get("message") if callback else update.get("message")
        if not message or message.get("chat", {}).get("type") != "private":
            if callback:
                self.api.call("answerCallbackQuery", callback_query_id=callback["id"])
            return
        sender = (callback or message).get("from", {})
        uid = sender.get("id")
        if not isinstance(uid, int) or uid != message["chat"]["id"] or sender.get("is_bot"):
            return
        if callback:
            try:
                self.api.call("answerCallbackQuery", callback_query_id=callback["id"])
            except APIError as error:
                if error.code != 400:
                    raise
        # Bound expensive work per user. /delete remains available even during throttling.
        text = message.get("text", "") if not callback else ""
        command = text.split(maxsplit=1)[0].split("@")[0] if text else ""
        if command != "/delete" and time.monotonic() - self.recent.get(uid, -10) < 1:
            return
        self.recent[uid] = time.monotonic()
        user = self.db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        lang = user["lang"] if user else ("ru" if sender.get("language_code", "").startswith("ru") else "uz")
        t = TEXT[lang]
        action = callback.get("data", "") if callback else {"/search": "search", "/lang": "lang"}.get(command, "")
        if command == "/id":
            self.say(uid, f"Telegram ID: {uid}")
            return
        if command == "/delete":
            with self.db:
                self.db.execute("DELETE FROM cards WHERE user_id=?", (uid,))
                self.db.execute("DELETE FROM users WHERE id=?", (uid,))
            self.recent.pop(uid, None)
            self.say(uid, t["deleted"])
            return
        if self.allowed and uid not in self.allowed and uid not in self.admins:
            self.say(uid, t["restricted"])
            return
        if command == "/stats" and uid in self.admins:
            users = self.db.execute("SELECT COUNT(*), COALESCE(SUM(searches),0) FROM users").fetchone()
            votes = dict(self.db.execute("SELECT vote, COUNT(*) FROM cards WHERE vote IS NOT NULL GROUP BY vote"))
            self.say(uid, f"Participants: {users[0]}\nSearches: {users[1]}\nFeedback: {json.dumps(votes)}\nRetention: 30 days; /delete removes a participant's records.")
            return
        if not user:
            if action.startswith("agree:") and action[6:] in TEXT:
                lang = action[6:]
                filters = copy.deepcopy(self.cfg["filter"])
                filters.update(whole_flat_only=True, skip_unknown_district=True)
                with self.db:
                    self.db.execute("INSERT INTO users(id,lang,filters,touched) VALUES(?,?,?,?)",
                                    (uid, lang, json.dumps(filters), time.time()))
                self.menu(uid, lang, filters)
                return
            if action in ("language:uz", "language:ru"):
                lang = action.split(":")[1]
            t = TEXT[lang]
            self.say(uid, t["welcome"], [[button(t["agree"], "agree:" + lang)], [button("O‘zbekcha", "language:uz"), button("Русский", "language:ru")]])
            return
        filters = json.loads(user["filters"])
        with self.db:
            self.db.execute("UPDATE users SET touched=? WHERE id=?", (time.time(), uid))
        if command == "/privacy":
            self.say(uid, t["welcome"])
            return
        if action == "lang":
            lang = "uz" if lang == "ru" else "ru"
        elif action == "district":
            choices = [button(name, f"d:{i}") for i, name in enumerate(DISTRICTS)]
            self.say(uid, t["choose"], [choices[i:i+2] for i in range(0, len(choices), 2)] + [[button(t["any"], "d:all")]])
            return
        elif action == "rooms":
            self.say(uid, t["choose"], [[button(str(n), f"r:{n}") for n in range(1, 6)], [button(t["any"], "r:all")]])
            return
        elif action == "budget":
            self.say(uid, t["budget_help"], [[button(f"${low}–{high}", f"b:{low}:{high}")]
                                          for low, high in [(200, 400), (300, 500), (500, 700), (700, 1000)]])
            return
        elif action.startswith("d:"):
            value = action[2:]
            if value != "all" and (not value.isdigit() or int(value) >= len(DISTRICTS)):
                return
            filters["districts"] = [] if value == "all" else [list(DISTRICTS)[int(value)]]
        elif action.startswith("r:"):
            if action[2:] not in {"all", "1", "2", "3", "4", "5"}:
                return
            filters["rooms"] = [] if action[2:] == "all" else [int(action[2:])]
        elif action.startswith("b:") or command == "/budget":
            values = action.split(":")[1:] if action else text.split()[1:]
            if len(values) != 2 or not all(re.fullmatch(r"\d{1,6}", v) for v in values) or not 0 <= int(values[0]) < int(values[1]) <= 100000:
                self.say(uid, t["invalid_budget"])
                return
            filters.update(price_min_usd=int(values[0]), price_max_usd=int(values[1]))
        elif action == "maklers":
            filters["hide_maklers"] = not filters["hide_maklers"]
        elif action == "search":
            try:
                found = self.index.search(filters)
            except sqlite3.Error:
                self.say(uid, t["waiting"])
                return
            batch = uuid.uuid4().hex[:12]
            with self.db:
                self.db.execute("UPDATE users SET searches=searches+1 WHERE id=?", (uid,))
                # Keep feedback but discard unshown snapshots from previous searches.
                self.db.execute("DELETE FROM cards WHERE user_id=? AND shown=0", (uid,))
                for position, item in enumerate(found):
                    self.db.execute("INSERT INTO cards(id,user_id,batch,position,data,created) VALUES(?,?,?,?,?,?)",
                                    (uuid.uuid4().hex[:16], uid, batch, position, json.dumps(item), time.time()))
            self.say(uid, t["results"].format(n="100+" if len(found) == 100 else len(found)) if found else t["empty"])
            if found:
                self.page(uid, lang, batch, 0)
            return
        elif action.startswith("page:"):
            parts = action.split(":")
            if len(parts) == 3 and re.fullmatch(r"[a-f0-9]{12}", parts[1]) and re.fullmatch(r"\d{1,3}", parts[2]):
                self.page(uid, lang, parts[1], int(parts[2]))
            return
        elif action.startswith("vote:"):
            parts = action.split(":")
            if len(parts) == 3 and parts[2] in {"good", "bad", "gone"}:
                with self.db:
                    result = self.db.execute("UPDATE cards SET vote=? WHERE id=? AND user_id=? AND shown=1",
                                             (parts[2], parts[1], uid))
                self.say(uid, t["thanks"] if result.rowcount else t["expired"])
            return
        elif command == "/help":
            self.say(uid, t["help"])
            return
        with self.db:
            self.db.execute("UPDATE users SET lang=?, filters=? WHERE id=?", (lang, json.dumps(filters), uid))
        self.menu(uid, lang, filters)

    def poll(self):
        row = self.db.execute("SELECT value FROM state WHERE key='offset'").fetchone()
        offset = row[0] if row else 0
        while True:
            try:
                self.cleanup()
                updates = self.api.call("getUpdates", offset=offset, timeout=25, allowed_updates=["message", "callback_query"])
                for update in updates:
                    try:
                        self.handle(update)
                    except APIError as error:
                        if error.code not in (400, 403):
                            raise
                        LOG.warning("Cannot reply to update: status %s", error.code)
                    offset = update["update_id"] + 1
                    with self.db:
                        self.db.execute("INSERT OR REPLACE INTO state VALUES('offset',?)", (offset,))
            except APIError as error:
                if error.code in (401, 404, 409):
                    raise RuntimeError(f"Bot stopped: Telegram status {error.code}; check token, webhook or another poller.") from None
                LOG.warning("Telegram temporarily unavailable: status %s", error.code)
                time.sleep(error.retry_after)
            except sqlite3.OperationalError:
                LOG.warning("Database busy/unavailable; retrying")
                time.sleep(3)


def ids(value):
    if not value.strip():
        return set()
    try:
        parsed = {int(item.strip()) for item in value.split(",")}
        if any(uid <= 0 for uid in parsed):
            raise ValueError
        return parsed
    except ValueError:
        raise SystemExit("BOT_ALLOWED_USER_IDS / BOT_ADMIN_IDS must be comma-separated positive numeric IDs.") from None


def main():
    load_dotenv(HERE / ".env")
    os.umask(0o077)
    data = Path(os.getenv("DATA_DIR") or HERE)
    data.mkdir(parents=True, exist_ok=True)
    token = os.getenv("BOT_TOKEN", "").strip()
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token):
        raise SystemExit("Set BOT_TOKEN as a secret environment variable.")
    cfg = tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8"))
    if cfg["scan"]["usd_rate"] <= 0:
        raise SystemExit("scan.usd_rate must be positive.")
    api = TelegramAPI(token)
    try:
        identity = api.call("getMe")
        expected = os.getenv("BOT_USERNAME", "kalitapp").lstrip("@").lower()
        if identity.get("username", "").lower() != expected:
            raise SystemExit("BOT_TOKEN belongs to a different bot. Check BOT_USERNAME and the token.")
        if api.call("getWebhookInfo").get("url"):
            raise SystemExit("This bot has an active webhook. Remove it deliberately before using polling.")
        app = Bot(api, data / "bot.db", SearchIndex(data / "listings.db", cfg), cfg,
                  ids(os.getenv("BOT_ALLOWED_USER_IDS", "")), ids(os.getenv("BOT_ADMIN_IDS", "")))
        LOG.info("@%s ready; %s access", expected, "selected participant" if app.allowed else "public")
        app.poll()
    except APIError as error:
        raise SystemExit(f"Bot startup failed: Telegram status {error.code}.") from None
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    main()
