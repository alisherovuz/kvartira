"""Asks the reader whether a post still exists, at the moment somebody wants to see it.

Only the reader is logged in to Telegram, and the bot is another process, so they talk through a small
database file: the bot writes questions, the reader answers within a second or two.
If the reader is not running, nobody waits for it. No telethon here: bot.py imports this file.
"""
import sqlite3
import time
from contextlib import closing

FRESH = 600                    # an answer younger than this is not asked again
ALIVE = 20                     # the reader reports itself every few seconds


class LiveChecks:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS checks (channel TEXT, msg_id INTEGER, asked REAL NOT NULL,"
                       " done REAL, gone INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (channel, msg_id))")
            db.execute("CREATE TABLE IF NOT EXISTS reader (id INTEGER PRIMARY KEY CHECK (id = 1), seen REAL)")

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    # ---- bot side ----
    def gone(self, posts, wait):
        """The posts, out of (channel, msg_id) pairs, known to be deleted or rented. Waits at most `wait` seconds."""
        posts = set(posts)
        try:
            with closing(self.connect()) as db:
                known = self.known(db, posts)
                now = time.time()
                ask = [p for p in posts if p not in known or not (known[p][1] or (known[p][0] or 0) > now - FRESH)]
                seen = db.execute("SELECT seen FROM reader").fetchone()
                if ask and seen and seen[0] > now - ALIVE:
                    with db:
                        db.executemany("INSERT INTO checks (channel, msg_id, asked) VALUES (?,?,?) ON CONFLICT"
                                       " DO UPDATE SET asked=excluded.asked, done=NULL", [(*p, now) for p in ask])
                    deadline = time.monotonic() + wait
                    while time.monotonic() < deadline:
                        time.sleep(0.15)
                        known = self.known(db, posts)
                        if all(p not in known or known[p][0] for p in ask):      # missing = the reader gave up
                            break
                return {p for p, (_, is_gone) in known.items() if is_gone}
        except sqlite3.Error:
            return set()       # a search must work even when this file does not

    @staticmethod
    def known(db, posts):
        found = {}
        for channel in {c for c, _ in posts}:
            ids = [i for c, i in posts if c == channel]
            for msg_id, done, is_gone in db.execute("SELECT msg_id, done, gone FROM checks WHERE channel=? AND msg_id IN ("
                                                    + ",".join("?" * len(ids)) + ")", (channel, *ids)):
                found[channel, msg_id] = (done, is_gone)
        return found

    # ---- reader side ----
    def pending(self):
        with closing(self.connect()) as db:
            questions = {}
            for channel, msg_id in db.execute("SELECT channel, msg_id FROM checks WHERE done IS NULL AND asked > ?"
                                              " ORDER BY asked LIMIT 400", (time.time() - 30,)):
                questions.setdefault(channel, []).append(msg_id)
            return questions

    def answer(self, channel, results):
        with closing(self.connect()) as db, db:
            db.executemany("UPDATE checks SET done=?, gone=? WHERE channel=? AND msg_id=?",
                           [(time.time(), int(is_gone), channel, msg_id) for msg_id, is_gone in results.items()])

    def give_up(self, channel, ids):
        """Telegram did not answer. Forget the question instead of repeating it many times a second."""
        with closing(self.connect()) as db, db:
            db.executemany("DELETE FROM checks WHERE channel=? AND msg_id=? AND gone=0", [(channel, i) for i in ids])

    def heartbeat(self):
        now = time.time()
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO reader VALUES (1, ?)", (now,))
            db.execute("DELETE FROM checks WHERE asked < ? OR (gone = 0 AND asked < ?)", (now - 30 * 86400, now - 86400))
