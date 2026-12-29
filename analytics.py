"""Private, 30-day operational analytics. No message text, contacts or ad content."""
from datetime import datetime, timedelta, timezone
import time
import json
from collections import Counter

TZ = timezone(timedelta(hours=5), "Tashkent")
RETENTION = 30


FOUR_PLUS = list(range(4, 10))


def room_names(rooms):
    """[1, 2, 4, 5, 6, 7, 8, 9] becomes ["1", "2", "4+"]: what people tapped, not how it is stored."""
    whole = set(FOUR_PLUS) <= set(rooms)
    return [str(r) for r in sorted(rooms) if not (whole and r >= 4)] + (["4+"] if whole else [])


def day_at(stamp=None):
    return datetime.fromtimestamp(time.time() if stamp is None else stamp, TZ).date().isoformat()


class Analytics:
    def __init__(self, db):
        self.db = db
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS activity_daily (
                user_id INTEGER NOT NULL, day TEXT NOT NULL,
                PRIMARY KEY(user_id, day)
            );
            CREATE TABLE IF NOT EXISTS search_events (
                id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
                day TEXT NOT NULL, status TEXT NOT NULL,
                results INTEGER NOT NULL, duration_ms INTEGER NOT NULL,
                districts TEXT NOT NULL DEFAULT '[]', rooms TEXT NOT NULL DEFAULT '[]', budget TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS search_events_day ON search_events(day);
            CREATE INDEX IF NOT EXISTS search_events_user ON search_events(user_id);
            CREATE INDEX IF NOT EXISTS activity_daily_day ON activity_daily(day);
        """)
        # Existing participants have unknown initial join dates; don't fabricate them.
        columns = {r[1] for r in db.execute("PRAGMA table_info(users)")}
        if "joined" not in columns:
            self.db.execute("ALTER TABLE users ADD COLUMN joined REAL")
        event_columns = {r[1] for r in db.execute("PRAGMA table_info(search_events)")}
        for field, default in (("districts","[]"),("rooms","[]"),("budget","")):
            if field not in event_columns:
                self.db.execute(f"ALTER TABLE search_events ADD COLUMN {field} TEXT NOT NULL DEFAULT '{default}'")
        self.db.execute("INSERT OR IGNORE INTO state VALUES ('analytics_since',?)", (int(time.time()),))
        self.db.commit()

    def touch(self, uid, stamp=None):
        self.db.execute("INSERT OR IGNORE INTO activity_daily VALUES(?,?)", (uid, day_at(stamp)))

    def search(self, uid, event_id, status, results, duration_ms, filters=None, stamp=None):
        filters = filters or {}
        districts = filters.get("districts") or ["All districts"]
        rooms = room_names(filters.get("rooms") or []) or ["Any"]
        lo, hi = filters.get("price_min_usd"), filters.get("price_max_usd")
        budget = "" if lo is None or hi is None else (f"${lo}+" if hi==100000 else f"${lo}–{hi}")
        self.db.execute("""INSERT OR IGNORE INTO search_events
            (id,user_id,day,status,results,duration_ms,districts,rooms,budget) VALUES(?,?,?,?,?,?,?,?,?)""",
                        (event_id, uid, day_at(stamp), status, results, max(0, duration_ms),
                         json.dumps(districts),json.dumps(rooms),budget))

    def forget(self, uid):
        self.db.execute("DELETE FROM search_events WHERE user_id=?", (uid,))
        self.db.execute("DELETE FROM activity_daily WHERE user_id=?", (uid,))

    def cleanup(self, now):
        first = day_at(now - (RETENTION-1) * 86400)
        for table in ("activity_daily", "search_events"):
            self.db.execute(f"DELETE FROM {table} WHERE day<? OR user_id NOT IN (SELECT id FROM users)", (first,))

    def totals(self, days=7):
        now = datetime.now(TZ)
        today = now.date().isoformat()
        first = (now.date() - timedelta(days=days-1)).isoformat()
        participants, historical = self.db.execute("SELECT COUNT(*),COALESCE(SUM(searches),0) FROM users").fetchone()
        active = self.db.execute("SELECT COUNT(DISTINCT user_id) FROM activity_daily WHERE day>=?", (first,)).fetchone()[0]
        dau = self.db.execute("SELECT COUNT(*) FROM activity_daily WHERE day=?", (today,)).fetchone()[0]
        new = self.db.execute("SELECT COUNT(*) FROM users WHERE joined>=?", (datetime.fromisoformat(first).replace(tzinfo=TZ).timestamp(),)).fetchone()[0]
        attempts, matches, empty, errors, avg = self.db.execute("""
            SELECT COUNT(*), COALESCE(SUM(status='ok'),0), COALESCE(SUM(status='empty'),0),
                   COALESCE(SUM(status='error'),0), COALESCE(AVG(CASE WHEN status!='error' THEN duration_ms END),0)
            FROM search_events WHERE day>=?
        """, (first,)).fetchone()
        searchers = self.db.execute("SELECT COUNT(DISTINCT user_id) FROM search_events WHERE day>=?", (first,)).fetchone()[0]
        today_searches = self.db.execute("SELECT COUNT(*) FROM search_events WHERE day=?", (today,)).fetchone()[0]
        views = self.db.execute("SELECT COUNT(*) FROM cards WHERE shown=1 AND created>=?",
                                (datetime.fromisoformat(first).replace(tzinfo=TZ).timestamp(),)).fetchone()[0]
        started = self.db.execute("SELECT value FROM state WHERE key='analytics_since'").fetchone()[0]
        daily = dict(self.db.execute("SELECT day, COUNT(*) FROM search_events WHERE day>=? GROUP BY day", (first,)))
        trend = [((now.date() - timedelta(days=i)).isoformat(), daily.get((now.date() - timedelta(days=i)).isoformat(), 0))
                 for i in reversed(range(min(days,7)))]
        langs = dict(self.db.execute("SELECT lang,COUNT(*) FROM users GROUP BY lang"))
        return dict(participants=participants, historical=historical, active=active, dau=dau, new=new,
                    attempts=attempts, matches=matches, empty=empty, errors=errors, avg=avg, searchers=searchers,
                    today_searches=today_searches, views=views, started=day_at(started), trend=trend, langs=langs)

    def demand(self, days):
        first = (datetime.now(TZ).date() - timedelta(days=days-1)).isoformat()
        districts, rooms, budgets = Counter(), Counter(), Counter()
        for d,r,b in self.db.execute("SELECT districts,rooms,budget FROM search_events WHERE day>=?",(first,)):
            districts.update(json.loads(d))
            rooms.update(str(n) for n in json.loads(r))
            if b:
                budgets[b]+=1
        return districts.most_common(6), rooms.most_common(5), budgets.most_common(5)
