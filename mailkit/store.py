"""The local mail cache (SQLite): folders, message headers and (once opened) whole messages, so mail can be read and
searched without internet. One file per computer: <config>/digonto/mail/cache.db"""
import os
import sqlite3
import threading
import time

from .accounts import config_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (acc TEXT, name TEXT, role TEXT, uidvalidity INTEGER, unread INTEGER DEFAULT 0,
  total INTEGER DEFAULT 0, PRIMARY KEY (acc, name));
CREATE TABLE IF NOT EXISTS messages (acc TEXT, folder TEXT, uid INTEGER, msgid TEXT, subject TEXT, sender TEXT,
  recipients TEXT, date REAL, seen INTEGER, flagged INTEGER, answered INTEGER, size INTEGER, attach INTEGER,
  snippet TEXT, raw BLOB, PRIMARY KEY (acc, folder, uid));
CREATE INDEX IF NOT EXISTS m_date ON messages (acc, folder, date DESC);
"""


class Store:
    def __init__(self, path=None):
        self.path = path or os.path.join(config_dir(), "cache.db")
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.execute("PRAGMA journal_mode=WAL")

    def x(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def q(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    # ---- folders
    def set_folders(self, acc, folders):
        """folders: [(name, role)]"""
        names = {n for n, _r in folders}
        with self.lock:
            for n, r in folders:
                self.db.execute("INSERT INTO folders (acc, name, role) VALUES (?,?,?) ON CONFLICT(acc, name) DO "
                                "UPDATE SET role=excluded.role", (acc, n, r))
            for row in self.db.execute("SELECT name FROM folders WHERE acc=?", (acc,)).fetchall():
                if row["name"] not in names:
                    self.db.execute("DELETE FROM folders WHERE acc=? AND name=?", (acc, row["name"]))
                    self.db.execute("DELETE FROM messages WHERE acc=? AND folder=?", (acc, row["name"]))
            self.db.commit()

    def folders(self, acc):
        return self.q("SELECT * FROM folders WHERE acc=? ORDER BY CASE role WHEN 'inbox' THEN 0 WHEN 'drafts' THEN 1 "
                      "WHEN 'sent' THEN 2 WHEN 'archive' THEN 3 WHEN 'junk' THEN 4 WHEN 'trash' THEN 5 ELSE 6 END, "
                      "name", (acc,))

    def folder_role(self, acc, role):
        r = self.q("SELECT name FROM folders WHERE acc=? AND role=?", (acc, role))
        return r[0]["name"] if r else None

    def uidvalidity(self, acc, folder):
        r = self.q("SELECT uidvalidity FROM folders WHERE acc=? AND name=?", (acc, folder))
        return r[0]["uidvalidity"] if r else None

    def set_uidvalidity(self, acc, folder, v):
        with self.lock:
            old = self.uidvalidity(acc, folder)
            if old is not None and old != v:                      # the server renumbered the folder: start again
                self.db.execute("DELETE FROM messages WHERE acc=? AND folder=?", (acc, folder))
            self.db.execute("UPDATE folders SET uidvalidity=? WHERE acc=? AND name=?", (v, acc, folder))
            self.db.commit()

    def count(self, acc, folder):
        r = self.q("SELECT COUNT(*) AS n, SUM(CASE WHEN seen=0 THEN 1 ELSE 0 END) AS u FROM messages WHERE acc=? AND "
                   "folder=?", (acc, folder))
        self.x("UPDATE folders SET total=?, unread=? WHERE acc=? AND name=?", (r[0]["n"] or 0, r[0]["u"] or 0, acc,
                                                                            folder))
        return r[0]["n"] or 0, r[0]["u"] or 0

    # ---- messages
    def uids(self, acc, folder):
        return {r["uid"] for r in self.q("SELECT uid FROM messages WHERE acc=? AND folder=?", (acc, folder))}

    def add(self, acc, folder, rows):
        with self.lock:
            self.db.executemany(
                "INSERT OR REPLACE INTO messages (acc, folder, uid, msgid, subject, sender, recipients, date, seen, "
                "flagged, answered, size, attach, snippet, raw) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
                "(SELECT raw FROM messages WHERE acc=? AND folder=? AND uid=?))",
                [(acc, folder, r["uid"], r.get("msgid", ""), r.get("subject", ""), r.get("sender", ""),
                  r.get("recipients", ""), r.get("date", 0), int(r.get("seen", 0)), int(r.get("flagged", 0)),
                  int(r.get("answered", 0)), r.get("size", 0), int(r.get("attach", 0)), r.get("snippet", ""),
                  acc, folder, r["uid"]) for r in rows])
            self.db.commit()

    def remove(self, acc, folder, uids):
        with self.lock:
            self.db.executemany("DELETE FROM messages WHERE acc=? AND folder=? AND uid=?",
                                [(acc, folder, u) for u in uids])
            self.db.commit()

    def set_flags(self, acc, folder, uid, **flags):
        sets = ", ".join(f"{k}=?" for k in flags)
        self.x(f"UPDATE messages SET {sets} WHERE acc=? AND folder=? AND uid=?",
               [int(v) for v in flags.values()] + [acc, folder, uid])

    def set_raw(self, acc, folder, uid, raw, snippet=None):
        if snippet is None:
            self.x("UPDATE messages SET raw=? WHERE acc=? AND folder=? AND uid=?", (raw, acc, folder, uid))
        else:
            self.x("UPDATE messages SET raw=?, snippet=? WHERE acc=? AND folder=? AND uid=?",
                   (raw, snippet, acc, folder, uid))

    def raw(self, acc, folder, uid):
        r = self.q("SELECT raw FROM messages WHERE acc=? AND folder=? AND uid=?", (acc, folder, uid))
        return r[0]["raw"] if r and r[0]["raw"] else None

    def messages(self, acc, folder, search="", limit=2000):
        if search:
            like = f"%{search}%"
            return self.q("SELECT acc, folder, uid, subject, sender, recipients, date, seen, flagged, answered, "
                          "attach, snippet FROM messages WHERE acc=? AND folder=? AND (subject LIKE ? OR sender LIKE ? "
                          "OR recipients LIKE ? OR snippet LIKE ?) ORDER BY date DESC LIMIT ?",
                          (acc, folder, like, like, like, like, limit))
        return self.q("SELECT acc, folder, uid, subject, sender, recipients, date, seen, flagged, answered, attach, "
                      "snippet FROM messages WHERE acc=? AND folder=? ORDER BY date DESC LIMIT ?", (acc, folder, limit))

    def search_all(self, words, limit=500):
        like = f"%{words}%"
        return self.q("SELECT acc, folder, uid, subject, sender, recipients, date, seen, flagged, answered, attach, "
                      "snippet FROM messages WHERE subject LIKE ? OR sender LIKE ? OR recipients LIKE ? OR snippet "
                      "LIKE ? ORDER BY date DESC LIMIT ?", (like, like, like, like, limit))

    def forget_account(self, acc):
        self.x("DELETE FROM messages WHERE acc=?", (acc,))
        self.x("DELETE FROM folders WHERE acc=?", (acc,))


def ts(date_header):
    import email.utils
    try:
        d = email.utils.parsedate_to_datetime(date_header)
        return d.timestamp()
    except Exception:  # noqa: BLE001
        return time.time()
