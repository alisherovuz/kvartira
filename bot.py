"""Kalit research bot. Uses Bot API; never opens the owner's Telegram session."""
import copy
import http.client
import json
import logging
import os
import queue
import re
import signal
import sqlite3
import threading
import time
import tomllib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from analytics import FOUR_PLUS, Analytics, room_names
from claude_api import ClaudeAudit, format_audit
from core import PARSER_VERSION, flats_per_phone, judge, matches, same_flat
from live import LiveChecks
from parser import DISTRICTS, landmark, normalise

HERE = Path(__file__).parent
LOG = logging.getLogger("kalit")
RESULT_LIMIT = 100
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

DISTRICT_LABELS = {
    "uz": list(DISTRICTS),
    "ru": ["Бектемир", "Чиланзар", "Мирабад", "Мирзо-Улугбек", "Алмазар", "Сергели", "Шайхантахур",
           "Учтепа", "Яккасарай", "Янгихаёт", "Яшнабад", "Юнусабад"],
}
FLOW = {
    "uz": {
        "home":"🔑 Toshkentda kvartira qidiryapsizmi?", "find":"🏠 Kvartira izlash", "saved":"Avvalgi qidiruv",
        "district":"📍 Qaysi tumandan kvartira izlaymiz?",
        "rooms":"🏠 Necha xona kerak? Bir nechtasini tanlash mumkin.",
        "budget":"💵 Oylik budjetingiz qancha?\n\nBoshqa summa bo‘lsa, yozing: 300–500",
        "custom":"Boshqa budjet", "custom_prompt":"Oylik budjetingizni dollarda yozing. Masalan: 300–500",
        "continue":"Davom etish →", "back":"← Orqaga", "confirm":"Hammasi to‘g‘rimi?",
        "whole":"Faqat butun kvartiralar, oylik ijara.", "go":"🔎 Qidirish",
        "edit":"O‘zgartirish", "home_button":"Bosh sahifa",
        "searching":"🔎 Mos kvartiralarni izlayapmiz…", "result":"Variant", "prev":"← Oldingi", "next":"Keyingi →",
        "verify":"Mavjudligini asl e’londan tekshiring.",
        "coverage":"So‘nggi 30 daqiqada o‘qilgan manbalar: {n}/{total}",
        "upto":"$300 gacha",
        "high":"$800 dan yuqori", "new_search":"🔎 Yangi qidiruv", "report":"Band",
        "language":"Til", "no_results":"Bu filtrlarga mos kvartira yo‘q. Budjet yoki tumanni o‘zgartirib ko‘ring.",
        "retry":"Qayta urinish", "no_more":"Boshqa variant qolmadi.",
        "multi":"Bir nechta tuman", "multi_prompt":"Tumanlarni tanlang, so‘ng davom eting.",
    },
    "ru": {
        "home":"🔑 Ищете квартиру в Ташкенте?", "find":"🏠 Найти квартиру", "saved":"Последний поиск",
        "district":"📍 В каком районе ищем квартиру?",
        "rooms":"🏠 Сколько комнат нужно? Можно выбрать несколько.",
        "budget":"💵 Какой бюджет на месяц?\n\nИли напишите свой: 300–500",
        "custom":"Другой бюджет", "custom_prompt":"Напишите бюджет в долларах за месяц. Например: 300–500",
        "continue":"Далее →", "back":"← Назад", "confirm":"Всё верно?",
        "whole":"Только целые квартиры, помесячная аренда.", "go":"🔎 Найти",
        "edit":"Изменить", "home_button":"Главная",
        "searching":"🔎 Ищем подходящие квартиры…", "result":"Вариант", "prev":"← Назад", "next":"Далее →",
        "verify":"Проверьте актуальность в исходном объявлении.",
        "coverage":"Источников обновлено за 30 мин: {n}/{total}",
        "upto":"До $300",
        "high":"От $800", "new_search":"🔎 Новый поиск", "report":"Сдано",
        "language":"Язык", "no_results":"По этим фильтрам квартир нет. Попробуйте изменить бюджет или район.",
        "retry":"Повторить", "no_more":"Других вариантов нет.",
        "multi":"Несколько районов", "multi_prompt":"Выберите районы, затем нажмите «Далее».",
    },
}
TEXT["uz"]["open"] = "Asl e’lonni ochish"
TEXT["ru"]["open"] = "Открыть объявление"
TEXT["uz"]["welcome"] = "🔑 Kalit — Toshkentda kvartira topamiz.\n\nIsmingiz, username, Telegram ID, qidiruv sozlamalari va foydalanish statistikasi oxirgi foydalanishdan keyin 30 kun saqlanadi. Bot jamoasi ismingiz, username va qidiruvlaringizni (tuman, xona, budjet) ko‘radi. Ma’lumotlaringizni /delete orqali o‘chirishingiz mumkin. Davom etishga rozimisiz?"
TEXT["ru"]["welcome"] = "🔑 Kalit — поиск квартиры в Ташкенте.\n\nИмя, username, Telegram ID, настройки и статистика использования хранятся 30 дней после последнего использования. Команда бота видит ваше имя, username и запросы (район, комнаты, бюджет). Удалить свои данные можно через /delete. Согласны продолжить?"
TEXT["uz"]["invalid_budget"] = "Budjetni to‘g‘ri yozing, masalan: 300–500."
TEXT["ru"]["invalid_budget"] = "Введите бюджет, например: 300–500."


def button(text, data):
    return {"text": text, "callback_data": data}


class APIError(Exception):
    def __init__(self, code, retry_after=3):
        self.code = code
        self.retry_after = min(max(int(retry_after), 1), 3600)
        super().__init__(f"Telegram API status {code}")  # no token/URL or message body in logs


class TelegramAPI:
    """Keeps one open connection per thread: a new TLS handshake for every call made each tap slow."""
    HOST = "api.telegram.org"

    def __init__(self, token):
        self.token = token
        self.local = threading.local()

    def request(self, method, body):
        for last_try in (False, True):
            connection = getattr(self.local, "connection", None)
            reused = connection is not None
            if not reused:
                connection = self.local.connection = http.client.HTTPSConnection(self.HOST, timeout=40)
            try:
                connection.request("POST", f"/bot{self.token}/{method}", body, {"Content-Type": "application/json"})
                response = connection.getresponse()
                return response.status, response.read()
            except (http.client.HTTPException, OSError) as error:
                connection.close()
                self.local.connection = None
                # Telegram closes idle connections. Only then is it safe to send the same call again.
                idle_closed = isinstance(error, (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError))
                if last_try or not (reused and idle_closed):
                    raise APIError(503) from None

    def call(self, method, **params):
        status, raw = self.request(method, json.dumps(params).encode())
        try:
            data = json.loads(raw)
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if status != 200 or not data.get("ok"):
            code = status if status != 200 else data.get("error_code", 503)
            failure = APIError(code, (data.get("parameters") or {}).get("retry_after", 3))
            failure.not_modified = "message is not modified" in data.get("description", "").lower()
            raise failure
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
    areas = {int(m) for m in re.findall(r"(?<!\d)([1-9]\d{1,2})\s*(?:m²|m2|м²|м2|кв\.?\s*м|kv\.?\s*m|kvadrat)", normalise(row["text"])) if 10 <= int(m) <= 500}
    # A single unambiguous area only; no dimensions or raw description copied.
    area = next(iter(areas)) if len(areas) == 1 else None
    return dict(link=link, src=[row["channel"], row["msg_id"]], district=district, inferred=not bool(row["district"]), area=area,
                rooms=int(row["rooms"]), floor=floor if re.fullmatch(r"\d{1,2}/\d{1,2}", floor) else "",
                usd=round(float(row["price_uzs"]) / rate), label=label, date=row["posted"][:10])


class SearchIndex:
    def __init__(self, path, cfg):
        self.path, self.cfg = Path(path), cfg
        self.loaded = -1000
        self.rows, self.counts = [], {}
        self.sources = None
        self.lock = threading.Lock()

    def search(self, filters):
        since = (datetime.now(timezone.utc) - timedelta(days=self.cfg["scan"]["days"])).isoformat()
        rate = self.cfg["scan"]["usd_rate"]
        with sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5) as db:
            db.row_factory = sqlite3.Row
            marker = db.execute("SELECT value FROM settings WHERE key='parser'").fetchone()
            if marker and json.loads(marker[0]) != [PARSER_VERSION, rate]:
                raise sqlite3.OperationalError("listing index is upgrading")
            columns = {r[1] for r in db.execute("PRAGMA table_info(listings)")}
            available = " AND unavailable=0" if "unavailable" in columns else ""
            with self.lock:              # one worker counts, the others wait for it instead of repeating it
                if not self.loaded or time.monotonic() - self.loaded > 300:
                    # Broker estimation needs contact frequencies, not full raw post text.
                    self.counts = flats_per_phone(db.execute(
                        "SELECT phones, fingerprint, district, rooms, floor, price_uzs FROM listings WHERE posted>=?" + available, (since,)),
                        cap=self.cfg["scan"]["makler_from"])
                    self.loaded = time.monotonic()
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='source_health'").fetchone():
                cutoff = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
                self.sources = sum(r["channel"] in self.cfg["scan"]["channels"] for r in db.execute(
                    "SELECT channel FROM source_health WHERE last_success>=?", (cutoff,)))
            self.rows = bool(db.execute("SELECT 1 FROM listings WHERE posted>=?" + available + " LIMIT 1", (since,)).fetchone())
            query = "SELECT * FROM listings WHERE posted>=?" + available + " AND price_uzs BETWEEN ? AND ? AND rooms IS NOT NULL"
            args = [since, int(filters["price_min_usd"]*rate), int(filters["price_max_usd"]*rate)]
            if filters["whole_flat_only"]:
                query += " AND per_person=0 AND shared=0"
            if filters["rooms"]:
                query += " AND rooms IN (" + ",".join("?" for _ in filters["rooms"]) + ")"
                args.extend(filters["rooms"])
            if filters["districts"]:
                query += " AND (district IS NULL OR district IN (" + ",".join("?" for _ in filters["districts"]) + "))"
                args.extend(filters["districts"])
            query += " ORDER BY district IS NULL, posted DESC"
            selected, prior, fingerprints = [], [], set()
            for row in db.execute(query, args):
                if row["fingerprint"] in fingerprints or matches(row, filters, rate) is not True:
                    continue
                label, _ = judge(row, self.counts, self.cfg["scan"]["makler_from"])
                if filters["hide_maklers"] and label == "makler":
                    continue
                item = public_listing((row, label), rate)
                if not item:
                    continue
                phones = set(json.loads(row["phones"]))
                if row["fingerprint"] in fingerprints or any(
                        phones & other_phones and same_flat(row, other) for other, other_phones in prior):
                    continue
                selected.append(item)
                fingerprints.add(row["fingerprint"])
                prior.append((row, phones))
                if len(selected) >= RESULT_LIMIT:
                    break
        # Reorder within the selected recent day, preference for likely direct owners.
        selected.sort(key=lambda c: (c["label"] == "makler", c["label"] != "owner"))
        selected.sort(key=lambda c: c["date"], reverse=True)
        selected.sort(key=lambda c: c["inferred"])
        return selected



class Bot:
    def __init__(self, api, state_path, index, cfg, allowed=(), admins=()):
        self.api, self.index, self.cfg = api, index, cfg
        self.allowed, self.admins = set(allowed), set(admins)
        self.db = sqlite3.connect(state_path, timeout=15)
        self.db.execute("PRAGMA journal_mode=WAL")      # several workers share this file
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, lang TEXT NOT NULL,
                filters TEXT NOT NULL, touched REAL NOT NULL, searches INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS cards (id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
                batch TEXT NOT NULL, position INTEGER NOT NULL, data TEXT NOT NULL, shown INTEGER NOT NULL DEFAULT 0,
                vote TEXT, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS cards_user_batch ON cards(user_id, batch, position);
            CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS wizard (user_id INTEGER PRIMARY KEY, step TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS active_batch (user_id INTEGER PRIMARY KEY, batch TEXT NOT NULL);
        ''')
        self.analytics = Analytics(self.db)
        self.claude_audit = ClaudeAudit()
        self.live = None                                # main() sets it: asks Telegram if a post still exists
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(users)")}
        for field in ("name", "username"):
            if field not in columns:
                self.db.execute(f"ALTER TABLE users ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
        self.db.commit()
        self.notify = lambda text: None                 # main() connects it to the admins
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
            self.db.execute("DELETE FROM wizard WHERE user_id NOT IN (SELECT id FROM users)")
            self.db.execute("DELETE FROM active_batch WHERE user_id NOT IN (SELECT id FROM users)")
            self.analytics.cleanup(now)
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

    def render(self, uid, text, keyboard=None, message_id=None):
        """A callback edits its own message. Fall back to a new one if no longer editable."""
        if message_id:
            try:
                return self.api.call("editMessageText", chat_id=uid, message_id=message_id,
                                     text=text, reply_markup={"inline_keyboard": keyboard or []},
                                     link_preview_options={"is_disabled": True})
            except APIError as error:
                if error.code != 400:
                    raise
                # A duplicate callback can produce "message is not modified".
                # Avoid sending a separate chat message for that benign case.
                if getattr(error, "not_modified", False):
                    return None
        return self.say(uid, text, keyboard)

    def set_step(self, uid, step):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO wizard VALUES (?,?)", (uid, step))

    def show_step(self, uid, lang, filters, step, mid=None):
        t, w = TEXT[lang], FLOW[lang]
        self.set_step(uid, step)
        back = button(w["back"], "back")
        if step == "home":
            keyboard = [[button(w["find"], "new")]]
            searches = self.db.execute("SELECT searches FROM users WHERE id=?", (uid,)).fetchone()
            if searches and searches[0]:
                keyboard.append([button(w["saved"], "confirm")])
            keyboard.append([button(w["language"], "lang")])
            if uid in self.admins:
                keyboard.append([button("Admin", "admin:7")])
            self.render(uid, w["home"], keyboard, mid)
        elif step in ("district", "district_multi"):
            labels = DISTRICT_LABELS[lang]
            selected = filters["districts"]
            multi = step == "district_multi"
            choices = [button(("✓ " if multi and name in selected else "") + labels[i], f"d:{i}") for i, name in enumerate(DISTRICTS)]
            keyboard = [choices[i:i+2] for i in range(0, len(choices), 2)]
            if multi:
                keyboard.append([back] + ([button(w["continue"], "rooms")] if selected else []))
            else:
                keyboard.append([button(w["multi"], "district_multi"), back])
            self.render(uid, w["multi_prompt"] if multi else w["district"], keyboard, mid)
        elif step == "rooms":
            picked = room_names(filters["rooms"])
            self.render(uid, w["rooms"], [
                [button(("✓ " if name in picked else "") + name, "r:" + name.replace("+", "plus")) for name in ("1", "2", "3", "4+")],
                [back] + ([button(w["continue"], "budget")] if picked else [])], mid)
        elif step in ("budget", "custom"):
            self.render(uid, w["budget"], [[button(w["upto"], "b:0:300"), button("$300–500", "b:300:500")],
                        [button("$500–800", "b:500:800"), button(w["high"], "b:800:100000")], [back]], mid)
        elif step == "confirm":
            districts = [DISTRICT_LABELS[lang][list(DISTRICTS).index(d)] for d in filters["districts"] if d in DISTRICTS]
            room_text = ", ".join(room_names(filters["rooms"]))
            budget = self.budget_text(lang, filters)
            summary = (w["confirm"] + "\n\n📍 " + ", ".join(districts) +
                       "\n🏠 " + room_text + " " + t["room_word"] + "\n💵 " + budget)
            self.render(uid, summary, [[button(w["go"], "go")], [button(w["edit"], "district")]], mid)

    def who(self, uid):
        """Name and username for people who agreed to share them; only the end of the ID for those who joined before."""
        row = self.db.execute("SELECT name, username FROM users WHERE id=?", (uid,)).fetchone()
        known = [row["name"], "@" + row["username"] if row["username"] else ""] if row else []
        return " · ".join([k for k in known if k] + [f"…{str(uid)[-4:]}"])

    def notify_search(self, uid, filters, outcome):
        rooms = ", ".join(room_names(filters["rooms"]))
        self.notify(f"🔎 Search by {self.who(uid)}\n📍 {', '.join(filters['districts'])}\n🏠 {rooms} rooms\n"
                    f"💵 {self.budget_text('en', filters)}\n{outcome}")

    @staticmethod
    def budget_text(lang, filters):
        lo, hi = filters["price_min_usd"], filters["price_max_usd"]
        if hi == 100000:
            return f"${lo}+" 
        if lo == 0 and lang == "en":
            return f"up to ${hi}"
        if lo == 0:
            return f"До ${hi}" if lang == "ru" else f"${hi} gacha"
        return f"${lo}–{hi}"

    def still_there(self, items, wait):
        """Without the posts that were deleted or rented. An unanswered question counts as still there."""
        if not self.live or not items:
            return items
        gone = self.live.gone([tuple(i["src"]) for i in items if "src" in i], wait)
        return [i for i in items if tuple(i.get("src", ())) not in gone]

    def drop_deleted(self, uid, batch, position):
        """Before a card is shown: if its post is gone, take it out so the next one moves into its place."""
        while True:
            row = self.db.execute("SELECT id, data FROM cards WHERE user_id=? AND batch=? AND position=?",
                                  (uid, batch, position)).fetchone()
            if not row or self.still_there([json.loads(row["data"])], 2):
                return
            with self.db:
                self.db.execute("DELETE FROM cards WHERE id=?", (row["id"],))
                self.db.execute("UPDATE cards SET position=position-1 WHERE user_id=? AND batch=? AND position>?",
                                (uid, batch, position))

    def page(self, uid, lang, batch, position, mid=None):
        self.drop_deleted(uid, batch, position)
        t, w = TEXT[lang], FLOW[lang]
        active = self.db.execute("SELECT batch FROM active_batch WHERE user_id=?", (uid,)).fetchone()
        row = self.db.execute("SELECT * FROM cards WHERE user_id=? AND batch=? AND position=?", (uid,batch,position)).fetchone()
        if active and active[0] == batch and not row and position:      # the last ones were deleted
            self.render(uid, w["no_more"], [[button(w["prev"], f"page:{batch}:{position-1}")],
                                            [button(w["new_search"], "new")]], mid)
            return
        if not active or active[0] != batch or not row:
            self.render(uid, t["expired"], [[button(w["find"], "new")]], mid)
            return
        count = self.db.execute("SELECT COUNT(*) FROM cards WHERE user_id=? AND batch=?", (uid,batch)).fetchone()[0]
        c = json.loads(row["data"])
        district = DISTRICT_LABELS[lang][list(DISTRICTS).index(c["district"])]
        text = (f"{w['result']} {position+1}/{count}{'+' if count == RESULT_LIMIT else ''}\n\n"
                f"💵 ${c['usd']} / {t['month']}\n📍 {district} · {c['rooms']} {t['room_word']}")
        if c.get("floor"):
            text += f"\n🏢 {t['floor']}: {c['floor']}"
        if c.get("area"):
            text += f"\n📐 {c['area']} m²"
        text += f"\n📅 {c['date']} · {t[c['label']]}"
        if c["inferred"]:
            text += "\n⚠️ " + t["landmark"]
        text += "\n\n" + w["verify"]
        nav = []
        if position:
            nav.append(button(w["prev"], f"page:{batch}:{position-1}"))
        if position + 1 < count:
            nav.append(button(w["next"], f"page:{batch}:{position+1}"))
        keyboard = [[{"text": t["open"], "url": c["link"]}]]
        if nav:
            keyboard.append(nav)
        keyboard.append([button(w["new_search"], "new"), button(w["report"], f"vote:{row['id']}:gone")])
        self.render(uid, text, keyboard, mid)
        with self.db:
            self.db.execute("UPDATE cards SET shown=1 WHERE id=?", (row["id"],))

    def admin(self, uid, dayrange=7, mid=None):
        # Fail closed for every command and every callback, including old buttons.
        if uid not in self.admins:
            return
        a = self.analytics.totals(dayrange)
        ratio = (f"{100*a['matches']/a['attempts']:.0f}%" if a["attempts"] else "—")
        latency = (f"{a['avg']/1000:.1f}s" if a["matches"]+a["empty"] else "—")
        biggest = max((n for _,n in a["trend"]), default=1) or 1
        trend = "\n".join(f"{d[5:]}  {'▰' * round(8*n/biggest)}{'▱' * (8-round(8*n/biggest))}  {n}" for d,n in a["trend"])
        sources = "—"
        total = len(self.cfg["scan"]["channels"])
        try:
            with sqlite3.connect(self.index.path.resolve().as_uri()+"?mode=ro", uri=True, timeout=2) as live:
                cutoff=(datetime.now(timezone.utc)-timedelta(minutes=30)).isoformat()
                sources = str(sum(c in self.cfg["scan"]["channels"] for (c,) in live.execute(
                    "SELECT channel FROM source_health WHERE last_success>=?", (cutoff,))))
        except (sqlite3.Error, AttributeError):
            pass
        text = (f"📊 Kalit · Admin\n\nUsers (retained): {a['participants']}\n"
                f"Active today: {a['dau']}\nSearches today: {a['today_searches']}\n"
                f"Completed searches (retained): {a['historical']}\n\n"
                f"Last {dayrange} days\nActive users: {a['active']} · New: {a['new']}\n"
                f"Search attempts: {a['attempts']} · Searchers: {a['searchers']}\n"
                f"With results: {a['matches']} ({ratio})\nNo matches: {a['empty']} · Errors: {a['errors']}\n"
                f"Avg engine time: {latency}\nDistinct result cards seen: {a['views']}\n\n"
                f"Searches · last 7 days\n{trend}\n\n"
                f"Sources checked (30 min): {sources}/{total}\n"
                f"Languages: UZ {a['langs'].get('uz',0)} · RU {a['langs'].get('ru',0)}\n"
                f"Detailed tracking since {a['started']} · Tashkent time")
        self.render(uid,text,[[button(("✓ " if dayrange==7 else "")+"7 days","admin:7"),
                             button(("✓ " if dayrange==30 else "")+"30 days","admin:30")],
                              [button("Demand",f"admin-demand:{dayrange}"),button("↻ Refresh",f"admin:{dayrange}")],
                              [button("Claude API", "admin-claude"), button("Home","home")]],mid)

    def admin_demand(self, uid, days, mid=None):
        if uid not in self.admins:
            return
        districts, rooms, budgets = self.analytics.demand(days)
        def section(label, rows):
            return label+"\n"+("\n".join(f"{k}: {v}" for k,v in rows) or "No data yet")
        text=f"📊 Search demand · {days} days\n\n"+ "\n\n".join(
            [section("Most requested districts",districts),section("Rooms",rooms),section("Budget",budgets)])
        self.render(uid,text,[[button("← Overview",f"admin:{days}"),button("↻ Refresh",f"admin-demand:{days}")]],mid)

    def handle(self, update):
        self.cleanup()
        cb = update.get("callback_query")
        message = cb.get("message") if cb else update.get("message")
        if not message or message.get("chat", {}).get("type") != "private":
            if cb:
                self.api.call("answerCallbackQuery", callback_query_id=cb["id"])
            return
        sender = (cb or message).get("from", {})
        uid = sender.get("id")
        if not isinstance(uid, int) or uid != message["chat"]["id"] or sender.get("is_bot"):
            return
        mid = message.get("message_id") if cb else None
        if cb:
            try:
                self.api.call("answerCallbackQuery", callback_query_id=cb["id"])
            except APIError as error:
                if error.code != 400:
                    raise
        text = message.get("text", "") if not cb else ""
        command = text.split(maxsplit=1)[0].split("@")[0] if text else ""
        action = cb.get("data", "") if cb else {"/search": "new", "/lang": "lang", "/start": "home"}.get(command,"")
        user = self.db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        lang = user["lang"] if user else ("ru" if sender.get("language_code","").startswith("ru") else "uz")
        t, w = TEXT[lang], FLOW[lang]
        if command == "/id":
            self.say(uid, f"Telegram ID: {uid}")
            return
        if command == "/delete":
            with self.db:
                for table in ("cards","wizard","active_batch"):
                    self.db.execute(f"DELETE FROM {table} WHERE user_id=?", (uid,))
                self.analytics.forget(uid)
                self.db.execute("DELETE FROM users WHERE id=?", (uid,))
            self.say(uid,t["deleted"])
            return
        if self.allowed and uid not in self.allowed and uid not in self.admins:
            self.render(uid,t["restricted"],message_id=mid)
            return
        if command in ("/stats","/admin") or action in ("admin:7","admin:30","admin-demand:7","admin-demand:30"):
            if uid in self.admins:
                days = 30 if action.endswith(":30") else 7
                if action.startswith("admin-demand:"):
                    self.admin_demand(uid,days,mid)
                else:
                    self.admin(uid,days,mid)
            return
        if command == "/claude" or action in ("admin-claude", "admin-claude-run"):
            if uid in self.admins:
                if action == "admin-claude-run":
                    self.claude_audit.start()
                status = self.claude_audit.snapshot()
                keyboard = [[button("↻ Refresh", "admin-claude"), button("← Admin", "admin:7")]]
                if status["state"] != "running":
                    keyboard.insert(0, [button("Run API check", "admin-claude-run")])
                self.render(uid, format_audit(status), keyboard, mid)
            return
        if action in ("language:uz","language:ru"):
            lang = action.split(":")[1]
            t, w = TEXT[lang], FLOW[lang]
            if user:
                with self.db:
                    self.db.execute("UPDATE users SET lang=?, touched=? WHERE id=?", (lang,time.time(),uid))
                    self.analytics.touch(uid)
                self.show_step(uid,lang,json.loads(user["filters"]),"home",mid)
            else:
                self.render(uid,t["welcome"],[[button(t["agree"], "agree2:"+lang)], [button("O‘zbekcha","language:uz"),button("Русский","language:ru")]],mid)
            return
        if not user:
            if action.startswith("agree:") and action[6:] in TEXT:
                # A button under the older text, which promised no names: show the current text first.
                lang = action[6:]
                t = TEXT[lang]
                self.render(uid,t["welcome"],[[button(t["agree"], "agree2:"+lang)], [button("O‘zbekcha","language:uz"),button("Русский","language:ru")]],mid)
            elif action.startswith("agree2:") and action[7:] in TEXT:
                lang = action[7:]
                name = " ".join(f"{sender.get('first_name') or ''} {sender.get('last_name') or ''}".split())[:80]
                filters = copy.deepcopy(self.cfg["filter"])
                filters.update(districts=[],rooms=[],whole_flat_only=True,skip_unknown_district=True,for_whom="",hide_maklers=False)
                with self.db:
                    now = time.time()
                    self.db.execute("INSERT INTO users(id,lang,filters,touched,joined,name,username) VALUES(?,?,?,?,?,?,?)",
                                    (uid,lang,json.dumps(filters),now,now,name,sender.get("username") or ""))
                    self.analytics.touch(uid,now)
                total = self.db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                self.notify(f"🆕 New user: {self.who(uid)}\nLanguage: {lang.upper()}\nUsers now: {total}")
                self.show_step(uid,lang,filters,"district",mid)
            else:
                self.render(uid,"🔑 Kalit\nTilni tanlang / Выберите язык",[[button("O‘zbekcha","language:uz"),button("Русский","language:ru")]],mid)
            return
        filters = json.loads(user["filters"])
        stage = self.db.execute("SELECT step FROM wizard WHERE user_id=?", (uid,)).fetchone()
        step = stage[0] if stage else "home"
        with self.db:
            self.db.execute("UPDATE users SET touched=? WHERE id=?",(time.time(),uid))
            self.analytics.touch(uid)
        if command == "/privacy":
            self.say(uid,t["welcome"]); return
        if command == "/help":
            self.say(uid,t["help"]); return
        if action == "lang":
            self.render(uid,"Tilni tanlang / Выберите язык",[[button("O‘zbekcha","language:uz"),button("Русский","language:ru")]],mid); return
        if action == "new":
            filters.update(districts=[],rooms=[],whole_flat_only=True,for_whom="",hide_maklers=False)
            step = "district"
        elif action == "district_multi":
            step = "district_multi"
        elif action in ("home","district","rooms","budget","confirm","custom"):
            step = action
        elif action == "back":
            step = {"district":"home","district_multi":"district","rooms":"district","budget":"rooms","custom":"budget","confirm":"budget"}.get(step,"home")
        elif action.startswith("d:"):
            if step not in ("district","district_multi"):
                return
            v=action[2:]
            if v.isdigit() and int(v)<len(DISTRICTS):
                name=list(DISTRICTS)[int(v)]
                if step == "district_multi":
                    if name in filters["districts"]:
                        filters["districts"].remove(name)
                    else:
                        filters["districts"].append(name)
                else:
                    filters["districts"]=[name]
                    step="rooms"
            else: return
        elif action.startswith("r:"):
            if step != "rooms":
                return
            v=action[2:]
            if v not in ("1","2","3","4plus"): return
            tapped=set(FOUR_PLUS if v=="4plus" else [int(v)])
            chosen=set(filters["rooms"])
            filters["rooms"]=sorted(chosen-tapped if tapped<=chosen else chosen|tapped)
        elif action.startswith("b:") or command=="/budget" or (step in ("budget","custom") and not cb and text and not command.startswith("/")):
            if action.startswith("b:") and step not in ("budget","custom"):
                return
            values=action.split(":")[1:] if action else (text.split()[1:] if command=="/budget" else re.split(r"\s*[–—]\s*|(?<=\d)\s*-\s*(?=\d)|\s+",text.strip().replace("$","")))
            if len(values)!=2 or not all(re.fullmatch(r"\d{1,6}",v) for v in values) or not 0<=int(values[0])<int(values[1])<=100000:
                self.render(uid,t["invalid_budget"],[[button(w["back"],"budget")]],mid); return
            filters.update(price_min_usd=int(values[0]),price_max_usd=int(values[1]))
            step="confirm"
        elif action=="maklers":  # legacy saved keyboard, no longer shown
            filters["hide_maklers"]=not filters["hide_maklers"]
            step="confirm"
        elif action=="go" and step=="confirm" and filters["districts"] and filters["rooms"]:
            progress = self.render(uid,w["searching"],message_id=mid)
            if not mid and isinstance(progress, dict):
                mid = progress.get("message_id")
            started = time.monotonic()
            event_id = uuid.uuid4().hex
            try:
                found=self.index.search(filters)
                if getattr(self.index, "sources", None) == 0 and not getattr(self.index, "rows", []):
                    with self.db:
                        self.analytics.search(uid,event_id,"error",0,round((time.monotonic()-started)*1000),filters)
                    self.notify_search(uid,filters,"⚠️ Search failed: no listings loaded yet")
                    self.render(uid,t["waiting"],[[button(w["retry"],"go"),button(w["edit"],"district")]],mid)
                    return
                hidden = {json.loads(r[0])["link"] for r in self.db.execute(
                    "SELECT data FROM cards WHERE user_id=? AND vote='gone'",(uid,))}
                found = [item for item in found if item["link"] not in hidden]
                found = self.still_there(found, 6)
            except sqlite3.Error:
                with self.db:
                    self.analytics.search(uid,event_id,"error",0,round((time.monotonic()-started)*1000),filters)
                self.notify_search(uid,filters,"⚠️ Search failed: listings database not ready")
                self.render(uid,t["waiting"],[[button(w["retry"],"go"),button(w["edit"],"district")]],mid); return
            batch=uuid.uuid4().hex[:12]
            with self.db:
                self.analytics.search(uid,event_id,"ok" if found else "empty",len(found),round((time.monotonic()-started)*1000),filters)
                self.db.execute("UPDATE users SET searches=searches+1 WHERE id=?",(uid,))
                self.db.execute("DELETE FROM cards WHERE user_id=? AND shown=0",(uid,))
                self.db.execute("INSERT OR REPLACE INTO active_batch VALUES (?,?)",(uid,batch))
                for position,item in enumerate(found):
                    self.db.execute("INSERT INTO cards(id,user_id,batch,position,data,created) VALUES(?,?,?,?,?,?)",
                                    (uuid.uuid4().hex[:16],uid,batch,position,json.dumps(item),time.time()))
            if found:
                self.set_step(uid,"results")
                self.page(uid,lang,batch,0,mid)
            else:
                self.render(uid,w["no_results"],[[button(w["edit"],"district"),button(w["retry"],"go")]],mid)
            count = f"{len(found)}{'+' if len(found) >= RESULT_LIMIT else ''}"
            self.notify_search(uid,filters,f"✅ {count} options found" if found else "❌ Nothing found")
            return
        elif action.startswith("page:"):
            parts=action.split(":")
            if len(parts)==3 and re.fullmatch(r"[a-f0-9]{12}",parts[1]) and re.fullmatch(r"\d{1,3}",parts[2]):
                self.page(uid,lang,parts[1],int(parts[2]),mid)
            return
        elif action.startswith("vote:"):
            parts=action.split(":")
            if len(parts)==3 and parts[2] in {"good","bad","gone"}:
                with self.db:
                    result=self.db.execute("UPDATE cards SET vote=? WHERE id=? AND user_id=? AND shown=1",(parts[2],parts[1],uid))
                if result.rowcount and parts[2]=="gone":
                    card=self.db.execute("SELECT batch,position FROM cards WHERE id=? AND user_id=?",(parts[1],uid)).fetchone()
                    next_pos=card["position"]+1
                    if self.db.execute("SELECT 1 FROM cards WHERE user_id=? AND batch=? AND position=?",(uid,card["batch"],next_pos)).fetchone():
                        self.page(uid,lang,card["batch"],next_pos,mid)
                    else: self.render(uid,w["no_more"],[[button(w["new_search"],"new")]],mid)
            return
        elif action=="go" and step=="confirm":   # an old saved search without a district or rooms: asked below
            pass
        elif action=="search": # old keyboards require confirmation too
            step="confirm"
        elif not action:
            step="home"
        else:
            return
        # A search always has a district and a number of rooms. Ask for whichever is still missing.
        if step in ("rooms","budget","custom","confirm") and not filters["districts"]:
            step = "district"
        elif step in ("budget","custom","confirm") and not filters["rooms"]:
            step = "rooms"
        with self.db:
            self.db.execute("UPDATE users SET filters=? WHERE id=?",(json.dumps(filters),uid))
        self.show_step(uid,lang,filters,step,mid)

    def poll(self, pool=None):
        row = self.db.execute("SELECT value FROM state WHERE key='offset'").fetchone()
        offset = row[0] if row else 0
        while True:
            try:
                self.cleanup()
                updates = self.api.call("getUpdates", offset=offset, timeout=25, allowed_updates=["message", "callback_query"])
                for update in updates:
                    try:
                        if pool:
                            pool.submit(update)
                        else:
                            self.handle(update)
                    except APIError as error:
                        if error.code not in (400, 403):
                            raise
                        LOG.warning("Cannot reply to update: status %s", error.code)
                    except sqlite3.OperationalError:
                        raise
                    except Exception as error:      # skip it, or the same update would crash every restart
                        report(error)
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


def report(error):
    """Type and place only: an exception text could contain something a user wrote."""
    trace = error.__traceback__
    while trace and trace.tb_next:
        trace = trace.tb_next
    LOG.error("Update skipped: %s at line %s", type(error).__name__, trace.tb_lineno if trace else "?")


class Pool:
    """Handles different people at the same time and each person's taps in order.
    Every thread has its own Bot and database connection. A person always gets the same thread.
    """
    def __init__(self, make, size=4):
        self.make = make
        self.queues = [queue.Queue() for _ in range(size)]
        self.threads = [threading.Thread(target=self.work, args=(q,), daemon=True) for q in self.queues]
        for thread in self.threads:
            thread.start()

    def submit(self, update):
        sender = (update.get("callback_query") or update.get("message") or {}).get("from") or {}
        self.queues[sender.get("id", 0) % len(self.queues)].put(update)

    def work(self, inbox):
        app = None
        while True:
            update = inbox.get()
            if update is None:
                return
            for attempt in range(3):
                try:
                    app = app or self.make()
                    app.handle(update)
                    break
                except APIError as error:
                    if error.code in (400, 401, 403, 404):
                        LOG.warning("Cannot reply to update: status %s", error.code)
                        break
                    time.sleep(min(error.retry_after, 30))
                except sqlite3.OperationalError:
                    LOG.warning("Database busy; retrying")
                    time.sleep(1)
                except Exception as error:
                    report(error)
                    break
            else:
                LOG.error("Update dropped after 3 tries")

    def close(self, seconds=8):
        """Finish the taps already received before a restart."""
        for inbox in self.queues:
            inbox.put(None)
        deadline = time.monotonic() + seconds
        for thread in self.threads:
            thread.join(max(0, deadline - time.monotonic()))


class Notifier:
    """Messages the admins from its own thread, so nobody waits for it and its failures touch no one else."""
    def __init__(self, api, admins):
        self.api, self.admins = api, sorted(admins)
        self.inbox = queue.Queue(maxsize=500)
        self.thread = threading.Thread(target=self.work, daemon=True)
        self.thread.start()

    def send(self, text):
        if self.admins:
            try:
                self.inbox.put_nowait(text)
            except queue.Full:
                LOG.warning("Notification dropped: too many waiting")

    def work(self):
        while True:
            text = self.inbox.get()
            if text is None:
                return
            for admin in self.admins:
                self.deliver(admin, text)
            time.sleep(1.1)             # Telegram allows about one message a second to one chat

    def deliver(self, admin, text):
        for attempt in range(3):
            try:
                self.api.call("sendMessage", chat_id=admin, text=text)
                return
            except APIError as error:
                if error.code in (400, 401, 403, 404):
                    LOG.warning("Admin notification refused: status %s (has the admin pressed /start?)", error.code)
                    return
                time.sleep(min(error.retry_after, 60))
            except Exception as error:
                report(error)
                return
        LOG.warning("Admin notification dropped after 3 tries")

    def close(self, seconds=3):
        try:
            self.inbox.put_nowait(None)
        except queue.Full:
            return
        self.thread.join(seconds)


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
        index = SearchIndex(data / "listings.db", cfg)
        allowed, admins = ids(os.getenv("BOT_ALLOWED_USER_IDS", "")), ids(os.getenv("BOT_ADMIN_IDS", ""))
        app = Bot(api, data / "bot.db", index, cfg, allowed, admins)

        app.live = LiveChecks(data / "live.db")
        notifier = Notifier(api, admins)
        LOG.info("New users and searches are reported to %s admin(s)", len(admins))

        def make():
            worker = Bot(api, data / "bot.db", index, cfg, allowed, admins)
            worker.claude_audit = app.claude_audit
            worker.notify = notifier.send
            worker.live = app.live
            return worker

        pool = Pool(make)
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt))
        LOG.info("@%s ready; %s access", expected, "selected participant" if app.allowed else "public")
        try:
            app.poll(pool)
        finally:
            pool.close(6)
            notifier.close(2)
    except APIError as error:
        raise SystemExit(f"Bot startup failed: Telegram status {error.code}.") from None
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    main()
