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
from main import PARSER_VERSION, flats_per_phone, judge, matches, same_flat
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
        "home":"🔑 Kalit — Toshkentda kvartira toping.", "find":"🏠 Kvartira izlash", "saved":"Oxirgi filtrlar",
        "district":"📍 Qaysi tumanlardan izlaymiz? Bir yoki bir nechta tumanni tanlang.",
        "rooms":"🏠 Necha xonali kvartira kerak? Bir nechta variantni tanlash mumkin.",
        "budget":"💵 Oylik ijara uchun qancha to‘lay olasiz? Budjetni dollarda tanlang.",
        "custom":"Boshqa budjet", "custom_prompt":"Eng kam va eng ko‘p summani yozing. Masalan: 300 500",
        "continue":"Davom etish →", "back":"← Orqaga", "confirm":"Qidiruv sozlamalarini tekshiring.",
        "whole":"Faqat butun kvartiralar, oylik ijara.", "go":"🔎 Shu filtrlar bo‘yicha qidirish",
        "edit":"Filtrlarni o‘zgartirish", "home_button":"Bosh sahifa",
        "searching":"🔎 E’lonlar tekshirilmoqda…", "result":"Variant", "prev":"← Oldingi", "next":"Keyingi →",
        "verify":"E’lon hali faol ekanini asl postdan tekshiring. Narx va makler belgisi taxminiy.",
        "coverage":"So‘nggi 30 daqiqada o‘qilgan manbalar: {n}/{total}",
    },
    "ru": {
        "home":"🔑 Kalit — найдите квартиру в Ташкенте.", "find":"🏠 Найти квартиру", "saved":"Последние фильтры",
        "district":"📍 В каких районах искать? Выберите один или несколько.",
        "rooms":"🏠 Сколько комнат нужно? Можно выбрать несколько вариантов.",
        "budget":"💵 Выберите диапазон месячной аренды в долларах.",
        "custom":"Другой бюджет", "custom_prompt":"Напишите минимум и максимум, например: 300 500",
        "continue":"Далее →", "back":"← Назад", "confirm":"Проверьте параметры поиска.",
        "whole":"Только целые квартиры, помесячная аренда.", "go":"🔎 Искать по этим фильтрам",
        "edit":"Изменить фильтры", "home_button":"Главная",
        "searching":"🔎 Проверяем объявления…", "result":"Вариант", "prev":"← Назад", "next":"Далее →",
        "verify":"Уточните актуальность в исходном посте. Цена и статус маклера приблизительные.",
        "coverage":"Источников обновлено за 30 мин: {n}/{total}",
    },
}
TEXT["uz"]["open"] = "Asl e’lonni ko‘rish"
TEXT["ru"]["open"] = "Открыть исходный пост"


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
            failure = APIError(error.code, data.get("parameters", {}).get("retry_after", 3))
            failure.not_modified = "message is not modified" in data.get("description", "").lower()
            raise failure from None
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
    areas = {int(m) for m in re.findall(r"(?<!\d)([1-9]\d{1,2})\s*(?:m²|m2|м²|м2|кв\.?\s*м|kv\.?\s*m|kvadrat)", normalise(row["text"])) if 10 <= int(m) <= 500}
    # A single unambiguous area only; no dimensions or raw description copied.
    area = next(iter(areas)) if len(areas) == 1 else None
    return dict(link=link, district=district, inferred=not bool(row["district"]), area=area,
                rooms=int(row["rooms"]), floor=floor if re.fullmatch(r"\d{1,2}/\d{1,2}", floor) else "",
                usd=round(float(row["price_uzs"]) / rate), label=label, date=row["posted"][:10])


class SearchIndex:
    def __init__(self, path, cfg):
        self.path, self.cfg = Path(path), cfg
        self.loaded = -1000
        self.rows, self.counts = [], {}
        self.sources = None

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
                if matches(row, filters, rate) is not True:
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
            CREATE TABLE IF NOT EXISTS wizard (user_id INTEGER PRIMARY KEY, step TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS active_batch (user_id INTEGER PRIMARY KEY, batch TEXT NOT NULL);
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
            self.db.execute("DELETE FROM wizard WHERE user_id NOT IN (SELECT id FROM users)")
            self.db.execute("DELETE FROM active_batch WHERE user_id NOT IN (SELECT id FROM users)")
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
        t = TEXT[lang]
        w = FLOW[lang]
        self.set_step(uid, step)
        back = button(w["back"], "back")
        if step == "home":
            self.render(uid, w["home"], [[button(w["find"], "new")],
                [button(w["saved"], "confirm")], [button("O‘zbekcha / Русский", "lang")]], mid)
        elif step == "district":
            labels = DISTRICT_LABELS[lang]
            selected = filters["districts"]
            choices = [button(("✓ " if name in selected else "") + labels[i], f"d:{i}") for i, name in enumerate(DISTRICTS)]
            self.render(uid, w["district"], [choices[i:i+2] for i in range(0, len(choices), 2)] +
                        [[button(("✓ " if not selected else "") + t["any"], "d:all")],
                         [back, button(w["continue"], "rooms")]], mid)
        elif step == "rooms":
            choices = [button(("✓ " if n in filters["rooms"] else "") + str(n), f"r:{n}") for n in range(1, 10)]
            self.render(uid, w["rooms"], [choices[:5], choices[5:],
                        [button(("✓ " if not filters["rooms"] else "") + t["any"], "r:all")],
                        [back, button(w["continue"], "budget")]], mid)
        elif step == "budget":
            self.render(uid, w["budget"], [[button(f"${lo}–{hi}", f"b:{lo}:{hi}"),
                        button(f"${lo2}–{hi2}", f"b:{lo2}:{hi2}")]
                        for (lo,hi),(lo2,hi2) in [((100,250),(200,350)),((250,400),(300,500)),((400,600),(500,800)),((700,1000),(1000,1500))]]
                        + [[button(w["custom"], "custom")], [back]], mid)
        elif step == "custom":
            self.render(uid, w["custom_prompt"], [[back]], mid)
        elif step == "confirm":
            districts = [DISTRICT_LABELS[lang][list(DISTRICTS).index(d)] for d in filters["districts"] if d in DISTRICTS]
            summary = (w["confirm"] + "\n\n" + t["district"] + ": " + (", ".join(districts) or t["any"]) +
                       "\n" + t["rooms"] + ": " + (", ".join(map(str, sorted(filters["rooms"]))) or t["any"]) +
                       f"\n{t['budget']}: ${filters['price_min_usd']}–{filters['price_max_usd']} / {t['month']}" +
                       "\n" + w["whole"])
            self.render(uid, summary, [[button(t["maklers"] + ": " + t["yes" if filters["hide_maklers"] else "no"], "maklers")],
                [button(w["go"], "go")], [button(w["edit"], "district"), button(w["home_button"], "home")]], mid)

    def page(self, uid, lang, batch, position, mid=None):
        t, w = TEXT[lang], FLOW[lang]
        active = self.db.execute("SELECT batch FROM active_batch WHERE user_id=?", (uid,)).fetchone()
        row = self.db.execute("SELECT * FROM cards WHERE user_id=? AND batch=? AND position=?", (uid,batch,position)).fetchone()
        if not active or active[0] != batch or not row:
            self.render(uid, t["expired"], [[button(w["find"], "new")]], mid)
            return
        count = self.db.execute("SELECT COUNT(*) FROM cards WHERE user_id=? AND batch=?", (uid,batch)).fetchone()[0]
        c = json.loads(row["data"])
        district = DISTRICT_LABELS[lang][list(DISTRICTS).index(c["district"])]
        text = (f"🔑 {w['result']} {position+1}/{count}{'+' if count == RESULT_LIMIT else ''}\n\n"
                f"📍 {district}\n🏠 {c['rooms']} {t['room_word']}\n"
                f"💵 ≈ ${c['usd']} / {t['month']}\n{t['floor']}: {c['floor'] or t['unknown']}\n"
                f"{t[c['label']]}\n📅 {c['date']}")
        if c.get("area"):
            text += f"\n📐 {c['area']} m²"
        if c["inferred"]:
            text += "\n⚠️ " + t["landmark"]
        source_count = getattr(self.index, "sources", None)
        if source_count is not None:
            total = len(self.cfg["scan"]["channels"])
            text += "\n" + w["coverage"].format(n=source_count, total=total)
        text += "\n\n" + w["verify"]
        nav = []
        if position:
            nav.append(button(w["prev"], f"page:{batch}:{position-1}"))
        if position + 1 < count:
            nav.append(button(w["next"], f"page:{batch}:{position+1}"))
        keyboard = [[{"text": t["open"], "url": c["link"]}]]
        if nav:
            keyboard.append(nav)
        keyboard.extend([[button(w["edit"], "confirm"), button(w["home_button"], "home")],
                         [button(t["gone"], f"vote:{row['id']}:gone")]])
        self.render(uid, text, keyboard, mid)
        with self.db:
            self.db.execute("UPDATE cards SET shown=1 WHERE id=?", (row["id"],))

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
                self.db.execute("DELETE FROM users WHERE id=?", (uid,))
            self.say(uid,t["deleted"])
            return
        if self.allowed and uid not in self.allowed and uid not in self.admins:
            self.render(uid,t["restricted"],message_id=mid)
            return
        if command == "/stats" and uid in self.admins:
            users = self.db.execute("SELECT COUNT(*), COALESCE(SUM(searches),0) FROM users").fetchone()
            votes = dict(self.db.execute("SELECT vote, COUNT(*) FROM cards WHERE vote IS NOT NULL GROUP BY vote"))
            self.say(uid, f"Participants: {users[0]}\nSearches: {users[1]}\nFeedback: {json.dumps(votes)}")
            return
        if action in ("language:uz","language:ru"):
            lang = action.split(":")[1]
            t, w = TEXT[lang], FLOW[lang]
            if user:
                with self.db:
                    self.db.execute("UPDATE users SET lang=?, touched=? WHERE id=?", (lang,time.time(),uid))
                self.show_step(uid,lang,json.loads(user["filters"]),"home",mid)
            else:
                self.render(uid,t["welcome"],[[button(t["agree"], "agree:"+lang)], [button("O‘zbekcha","language:uz"),button("Русский","language:ru")]],mid)
            return
        if not user:
            if action.startswith("agree:") and action[6:] in TEXT:
                lang = action[6:]
                filters = copy.deepcopy(self.cfg["filter"])
                filters.update(districts=[],rooms=[],whole_flat_only=True,skip_unknown_district=True,for_whom="",hide_maklers=False)
                with self.db:
                    self.db.execute("INSERT INTO users(id,lang,filters,touched) VALUES(?,?,?,?)",(uid,lang,json.dumps(filters),time.time()))
                self.show_step(uid,lang,filters,"home",mid)
            else:
                self.render(uid,"🔑 Kalit\nTilni tanlang / Выберите язык",[[button("O‘zbekcha","language:uz"),button("Русский","language:ru")]],mid)
            return
        filters = json.loads(user["filters"])
        stage = self.db.execute("SELECT step FROM wizard WHERE user_id=?", (uid,)).fetchone()
        step = stage[0] if stage else "home"
        with self.db:
            self.db.execute("UPDATE users SET touched=? WHERE id=?",(time.time(),uid))
        if command == "/privacy":
            self.say(uid,t["welcome"]); return
        if command == "/help":
            self.say(uid,t["help"]); return
        if action == "lang":
            self.render(uid,"Tilni tanlang / Выберите язык",[[button("O‘zbekcha","language:uz"),button("Русский","language:ru")]],mid); return
        if action == "new":
            filters.update(districts=[],rooms=[],whole_flat_only=True,for_whom="")
            step = "district"
        elif action in ("home","district","rooms","budget","confirm","custom"):
            step = action
        elif action == "back":
            step = {"district":"home","rooms":"district","budget":"rooms","custom":"budget","confirm":"budget"}.get(step,"home")
        elif action.startswith("d:"):
            v=action[2:]
            if v=="all":
                filters["districts"]=[]
            elif v.isdigit() and int(v)<len(DISTRICTS):
                name=list(DISTRICTS)[int(v)]
                if name in filters["districts"]: filters["districts"].remove(name)
                else: filters["districts"].append(name)
            else: return
            step="district"
        elif action.startswith("r:"):
            v=action[2:]
            if v=="all": filters["rooms"]=[]
            elif v in "123456789" and len(v)==1:
                n=int(v)
                if n in filters["rooms"]: filters["rooms"].remove(n)
                else: filters["rooms"].append(n)
            else: return
            step="rooms"
        elif action.startswith("b:") or command=="/budget" or (step=="custom" and not cb and text and not command.startswith("/")):
            values=action.split(":")[1:] if action else (text.split()[1:] if command=="/budget" else re.split(r"\s+|\s*[–—]\s*|(?<=\d)-(?=\d)",text.strip()))
            if len(values)!=2 or not all(re.fullmatch(r"\d{1,6}",v) for v in values) or not 0<=int(values[0])<int(values[1])<=100000:
                self.render(uid,t["invalid_budget"],[[button(w["back"],"budget")]],mid); return
            filters.update(price_min_usd=int(values[0]),price_max_usd=int(values[1]))
            step="confirm"
        elif action=="maklers":
            filters["hide_maklers"]=not filters["hide_maklers"]
            step="confirm"
        elif action=="go" and step=="confirm":
            progress = self.render(uid,w["searching"],message_id=mid)
            if not mid and isinstance(progress, dict):
                mid = progress.get("message_id")
            try:
                found=self.index.search(filters)
                if getattr(self.index, "sources", None) == 0 and not getattr(self.index, "rows", []):
                    self.render(uid,t["waiting"],[[button(w["go"],"go"),button(w["edit"],"confirm")]],mid)
                    return
                hidden = {json.loads(r[0])["link"] for r in self.db.execute(
                    "SELECT data FROM cards WHERE user_id=? AND vote='gone'",(uid,))}
                found = [item for item in found if item["link"] not in hidden]
            except sqlite3.Error:
                self.render(uid,t["waiting"],[[button(w["go"],"go"),button(w["edit"],"confirm")]],mid); return
            batch=uuid.uuid4().hex[:12]
            with self.db:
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
                self.render(uid,t["empty"],[[button(w["edit"],"confirm"),button(w["home_button"],"home")]],mid)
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
                    else: self.render(uid,t["thanks"],[[button(w["edit"],"confirm")]],mid)
            return
        elif action=="search": # old keyboards require confirmation too
            step="confirm"
        elif not action:
            step="home"
        else:
            return
        with self.db:
            self.db.execute("UPDATE users SET filters=? WHERE id=?",(json.dumps(filters),uid))
        self.show_step(uid,lang,filters,step,mid)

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
