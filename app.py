#!/usr/bin/env python3
"""AIZERE — shaxsiy AI Telegram kotib (bitta fayl).

Ishga tushirish:   python app.py
Session olish:     python app.py --session     (telethon kerak, faqat sizning kompyuteringizda)
Konfiguratsiya:    .env (qarang: .env.example) — faqat shu faylga yoniga qo'ying.
Talab:             Python 3.11+, pip install telethon
"""
from __future__ import annotations


# ===== utils/secrets =====
"""Secret detection and redaction (used by logs, memory, notes, prompts)."""

import re

_PATTERNS = [
    re.compile(r"gsk_[A-Za-z0-9]{20,}"),                       # Groq
    re.compile(r"tvly-[A-Za-z0-9_\-]{10,}"),                    # Tavily
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),                      # generic sk- keys
    re.compile(r"\b\d{6,12}:[A-Za-z0-9_\-]{30,}\b"),            # bot token
    re.compile(r"\b1[A-Za-z0-9_\-+/=]{200,}"),                  # Telethon StringSession
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),          # private key
    re.compile(r"\b[a-f0-9]{32}\b(?=.*hash)", re.I),            # api hash near word "hash"
    re.compile(
        r"(?i)\b(password|passwd|parol|пароль|api[_ -]?key|api[_ -]?hash|secret|token|"
        r"session|recovery code|seed phrase|private key|otp|cvv)\b\s*[:=\-]\s*\S+"
    ),
]


def contains_secret(text: str) -> bool:
    return bool(text) and any(p.search(text) for p in _PATTERNS)


def redact(text: str) -> str:
    if not text:
        return text
    for p in _PATTERNS:
        text = p.sub("[REDACTED]", text)
    return text

# ===== utils/logging =====

import logging



class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact(record.getMessage())
            record.args = ()
        except Exception:  # never break logging
            pass
        return True


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(getattr(logging, level, logging.INFO))
    # Telethon/httpx can be chatty
    logging.getLogger("telethon").setLevel(logging.WARNING)

# ===== utils/text =====

import time


def truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def now() -> float:
    return time.time()


def iso_date(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts or time.time()))

# ===== config/settings =====
"""Configuration loaded from .env / environment. Secrets never appear in repr()."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional


def load_env_file(path: str | Path) -> dict[str, str]:
    values: dict[str, str] = {}
    p = Path(path)
    if not p.is_file():
        return values
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        values[key.strip()] = val
    return values


def _int(v: Optional[str], default: int) -> int:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Settings:
    api_id: int = 0
    api_hash: str = field(default="", repr=False)
    session: str = field(default="", repr=False)
    owner_id: int = 0
    groq_api_key: str = field(default="", repr=False)
    groq_model: str = "openai/gpt-oss-120b"
    tavily_api_key: str = field(default="", repr=False)
    bot_token: str = field(default="", repr=False)
    db_path: str = "data/aizere.db"
    backup_dir: str = "data/backups"
    cooldown_seconds: int = 60
    max_replies_per_hour: int = 10
    max_input_chars: int = 4000
    owner_name: str = "egasi"
    log_level: str = "INFO"

    @classmethod
    def load(cls, env_path: str | Path = ".env",
             environ: Optional[Mapping[str, str]] = None) -> "Settings":
        env = dict(load_env_file(env_path))
        env.update(environ if environ is not None else os.environ)
        g = env.get
        return cls(
            api_id=_int(g("TELEGRAM_API_ID"), 0),
            api_hash=g("TELEGRAM_API_HASH", ""),
            session=g("TELEGRAM_SESSION", ""),
            owner_id=_int(g("OWNER_TELEGRAM_ID"), 0),
            groq_api_key=g("GROQ_API_KEY", ""),
            groq_model=g("GROQ_MODEL") or "openai/gpt-oss-120b",
            tavily_api_key=g("TAVILY_API_KEY", ""),
            bot_token=g("BOT_TOKEN", ""),
            db_path=g("AIZERE_DB_PATH") or "data/aizere.db",
            backup_dir=g("AIZERE_BACKUP_DIR") or "data/backups",
            cooldown_seconds=max(0, _int(g("COOLDOWN_SECONDS"), 60)),
            max_replies_per_hour=max(1, _int(g("MAX_REPLIES_PER_HOUR"), 10)),
            max_input_chars=max(100, _int(g("MAX_INPUT_CHARS"), 4000)),
            owner_name=g("OWNER_NAME") or "egasi",
            log_level=(g("LOG_LEVEL") or "INFO").upper(),
        )

    def problems(self) -> list[str]:
        out = []
        if not self.api_id:
            out.append("TELEGRAM_API_ID yo'q yoki noto'g'ri")
        if not self.api_hash:
            out.append("TELEGRAM_API_HASH yo'q")
        if not self.session:
            out.append("TELEGRAM_SESSION yo'q (scripts/generate_session.py)")
        if not self.owner_id:
            out.append("OWNER_TELEGRAM_ID yo'q yoki noto'g'ri")
        if not self.groq_api_key:
            out.append("GROQ_API_KEY yo'q")
        return out

# ===== database/db =====
"""SQLite wrapper: foreign keys, WAL, migrations (PRAGMA user_version), transactions, backup."""

import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Optional

MIGRATIONS: list[tuple[int, str]] = [
    (1, """
    CREATE TABLE users(
        id INTEGER PRIMARY KEY, telegram_id INTEGER NOT NULL UNIQUE,
        name TEXT, role TEXT NOT NULL DEFAULT 'contact', created_at REAL NOT NULL);
    CREATE TABLE conversations(
        id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL UNIQUE, title TEXT,
        summary TEXT, updated_at REAL NOT NULL);
    CREATE TABLE messages(
        id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL
            REFERENCES conversations(chat_id) ON DELETE CASCADE,
        tg_msg_id INTEGER, role TEXT NOT NULL CHECK(role IN ('user','assistant','owner','system')),
        content TEXT NOT NULL, created_at REAL NOT NULL);
    CREATE INDEX idx_messages_chat ON messages(chat_id, id);
    CREATE TABLE memories(
        id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(telegram_id),
        key TEXT, content TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL);
    CREATE INDEX idx_memories_owner ON memories(owner_id);
    CREATE TABLE tasks(
        id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(telegram_id),
        title TEXT NOT NULL, detail TEXT,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK(status IN ('pending','running','done','cancelled','needs_review','failed')),
        stage TEXT, result TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL);
    CREATE TABLE notes(
        id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(telegram_id),
        title TEXT NOT NULL, note TEXT NOT NULL, date TEXT NOT NULL);
    CREATE TABLE prompt_versions(
        id INTEGER PRIMARY KEY, scope TEXT NOT NULL, version INTEGER NOT NULL,
        content TEXT NOT NULL, digest TEXT NOT NULL,
        owner_id INTEGER NOT NULL REFERENCES users(telegram_id),
        status TEXT NOT NULL CHECK(status IN ('proposed','active','superseded','rejected')),
        created_at REAL NOT NULL, UNIQUE(scope, version));
    CREATE UNIQUE INDEX idx_prompt_active ON prompt_versions(scope) WHERE status='active';
    CREATE TABLE chat_policy(
        chat_id INTEGER PRIMARY KEY, allowed INTEGER NOT NULL CHECK(allowed IN (0,1)),
        updated_at REAL NOT NULL);
    CREATE TABLE pending_replies(
        id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, orig_msg_id INTEGER,
        original_text TEXT NOT NULL, draft TEXT NOT NULL, reason TEXT,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK(status IN ('pending','approved','rejected','sent','send_failed','blocked')),
        created_at REAL NOT NULL, decided_at REAL);
    CREATE TABLE rate_limits(
        id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, ts REAL NOT NULL);
    CREATE INDEX idx_rate_chat ON rate_limits(chat_id, ts);
    CREATE TABLE processed_messages(
        chat_id INTEGER NOT NULL, msg_id INTEGER NOT NULL, ts REAL NOT NULL,
        PRIMARY KEY(chat_id, msg_id));
    CREATE TABLE agent_logs(
        id INTEGER PRIMARY KEY, level TEXT NOT NULL, event TEXT NOT NULL,
        detail TEXT, created_at REAL NOT NULL);
    CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """),
]


class Database:
    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._depth = 0
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=5000")
        if self.path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.migrate()

    # ---- migrations
    def schema_version(self) -> int:
        return self.conn.execute("PRAGMA user_version").fetchone()[0]

    def migrate(self) -> None:
        with self._lock:
            current = self.schema_version()
            for version, script in MIGRATIONS:
                if version <= current:
                    continue
                try:
                    self.conn.executescript(f"BEGIN;{script};PRAGMA user_version={version};COMMIT;")
                except sqlite3.Error:
                    if self.conn.in_transaction:
                        self.conn.execute("ROLLBACK")
                    raise

    # ---- queries
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.execute(sql, tuple(params))

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return self.execute(sql, params).fetchall()

    def one(self, sql: str, params: Iterable[Any] = ()) -> Optional[sqlite3.Row]:
        return self.execute(sql, params).fetchone()

    @contextmanager
    def tx(self):
        """Atomic transaction (re-entrant: inner calls join the outer one)."""
        with self._lock:
            outer = self._depth == 0
            if outer:
                self.conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self
            except BaseException:
                self._depth -= 1
                if outer:
                    self.conn.execute("ROLLBACK")
                raise
            else:
                self._depth -= 1
                if outer:
                    self.conn.execute("COMMIT")

    # ---- backup
    def backup(self, dest_dir: str | Path, keep: int = 7) -> Path:
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"aizere-{time.strftime('%Y%m%d-%H%M%S')}.db"
        n = 1
        while dest.exists():
            dest = dest_dir / f"aizere-{time.strftime('%Y%m%d-%H%M%S')}-{n}.db"
            n += 1
        target = sqlite3.connect(str(dest))
        try:
            with self._lock:
                self.conn.backup(target)
        finally:
            target.close()
        old = sorted(dest_dir.glob("aizere-*.db"))
        for f in old[:-keep] if keep > 0 else []:
            f.unlink(missing_ok=True)
        return dest

    def close(self) -> None:
        with self._lock:
            self.conn.close()

# ===== database/repository =====
"""Core repository: users, conversations/messages, state, chat policy, dedupe, logs."""

import time
from typing import Optional



class Repository:
    def __init__(self, db: Database):
        self.db = db

    # users
    def ensure_user(self, telegram_id: int, name: str | None = None, role: str = "contact") -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO users(telegram_id,name,role,created_at) VALUES(?,?,?,?)",
            (telegram_id, name, role, time.time()))

    # state
    def get_state(self, key: str, default: Optional[str] = None) -> Optional[str]:
        row = self.db.one("SELECT value FROM app_state WHERE key=?", (key,))
        return row["value"] if row else default

    def set_state(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO app_state(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    # conversations
    def add_message(self, chat_id: int, role: str, content: str,
                    tg_msg_id: int | None = None, title: str | None = None) -> int:
        now = time.time()
        with self.db.tx():
            self.db.execute(
                "INSERT INTO conversations(chat_id,title,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET updated_at=excluded.updated_at, "
                "title=COALESCE(excluded.title, conversations.title)", (chat_id, title, now))
            cur = self.db.execute(
                "INSERT INTO messages(chat_id,tg_msg_id,role,content,created_at) VALUES(?,?,?,?,?)",
                (chat_id, tg_msg_id, role, content, now))
            return cur.lastrowid

    def history(self, chat_id: int, limit: int = 12) -> list[dict]:
        rows = self.db.query(
            "SELECT role,content,created_at FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT ?",
            (chat_id, limit))
        return [dict(r) for r in reversed(rows)]

    def message_count(self, chat_id: int, role: str | None = None) -> int:
        if role:
            r = self.db.one("SELECT COUNT(*) c FROM messages WHERE chat_id=? AND role=?", (chat_id, role))
        else:
            r = self.db.one("SELECT COUNT(*) c FROM messages WHERE chat_id=?", (chat_id,))
        return r["c"]

    def unanswered(self, chat_id: int) -> list[dict]:
        """User messages after the last assistant/owner message (not yet replied to)."""
        row = self.db.one("SELECT COALESCE(MAX(id),0) m FROM messages WHERE chat_id=? "
                          "AND role IN ('assistant','owner')", (chat_id,))
        rows = self.db.query("SELECT id,tg_msg_id,content FROM messages WHERE chat_id=? AND role='user' "
                             "AND id>? ORDER BY id", (chat_id, row["m"]))
        return [dict(r) for r in rows]

    def get_title(self, chat_id: int) -> Optional[str]:
        r = self.db.one("SELECT title FROM conversations WHERE chat_id=?", (chat_id,))
        return r["title"] if r else None

    def get_summary(self, chat_id: int) -> Optional[str]:
        r = self.db.one("SELECT summary FROM conversations WHERE chat_id=?", (chat_id,))
        return r["summary"] if r else None

    def set_summary(self, chat_id: int, summary: str) -> None:
        self.db.execute("UPDATE conversations SET summary=? WHERE chat_id=?", (summary, chat_id))

    # chat policy (allowlist)
    def set_policy(self, chat_id: int, allowed: bool) -> None:
        self.db.execute(
            "INSERT INTO chat_policy(chat_id,allowed,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET allowed=excluded.allowed, updated_at=excluded.updated_at",
            (chat_id, 1 if allowed else 0, time.time()))

    def is_allowed(self, chat_id: int) -> bool:
        r = self.db.one("SELECT allowed FROM chat_policy WHERE chat_id=?", (chat_id,))
        return bool(r and r["allowed"])

    def list_policies(self) -> list[dict]:
        return [dict(r) for r in self.db.query("SELECT chat_id,allowed FROM chat_policy ORDER BY chat_id")]

    # dedupe
    def mark_processed(self, chat_id: int, msg_id: int) -> bool:
        """True if first time seen; False if duplicate (unique constraint)."""
        cur = self.db.execute(
            "INSERT OR IGNORE INTO processed_messages(chat_id,msg_id,ts) VALUES(?,?,?)",
            (chat_id, msg_id, time.time()))
        return cur.rowcount == 1

    # logs
    def log(self, level: str, event: str, detail: str = "") -> None:
        try:
            self.db.execute(
                "INSERT INTO agent_logs(level,event,detail,created_at) VALUES(?,?,?,?)",
                (level, event, redact(detail)[:1000], time.time()))
        except Exception:
            pass

# ===== security/guard =====
"""Owner check, allowlist, pause/resume, emergency stop. Everything fails closed."""



class Guard:
    def __init__(self, repo: Repository, owner_id: int):
        self.repo = repo
        self.owner_id = int(owner_id)

    def is_owner(self, user_id: int | None) -> bool:
        return user_id is not None and int(user_id) == self.owner_id

    def is_paused(self) -> bool:
        try:
            # missing state => paused (first run starts PAUSED)
            return self.repo.get_state("paused", "1") != "0" or self.is_emergency()
        except Exception:
            return True

    def is_emergency(self) -> bool:
        try:
            return self.repo.get_state("emergency", "0") == "1"
        except Exception:
            return True

    def pause(self) -> None:
        self.repo.set_state("paused", "1")

    def resume(self) -> None:
        self.repo.set_state("emergency", "0")
        self.repo.set_state("paused", "0")

    def emergency_stop(self) -> None:
        self.repo.set_state("emergency", "1")
        self.repo.set_state("paused", "1")

    def allow(self, chat_id: int) -> None:
        if chat_id == self.owner_id:
            raise ValueError("Egasining o'z chati allowlistga qo'shilmaydi")
        self.repo.set_policy(chat_id, True)

    def deny(self, chat_id: int) -> None:
        self.repo.set_policy(chat_id, False)

    def is_chat_allowed(self, chat_id: int) -> bool:
        try:
            return chat_id != self.owner_id and self.repo.is_allowed(chat_id)
        except Exception:
            return False

    def can_auto_reply(self, chat_id: int) -> bool:
        return (not self.is_paused()) and self.is_chat_allowed(chat_id)

# ===== security/rate_limit =====
"""Persistent per-chat cooldown + hourly cap. Atomic via BEGIN IMMEDIATE."""

import math
import time
from typing import Callable



class RateLimiter:
    def __init__(self, db: Database, cooldown: int = 60, per_hour: int = 10,
                 clock: Callable[[], float] = time.time):
        self.db, self.cooldown, self.per_hour, self.clock = db, cooldown, per_hour, clock

    def peek(self, chat_id: int) -> tuple[bool, int, str]:
        """(ok, wait_seconds, reason) WITHOUT reserving a slot."""
        now = self.clock()
        last = self.db.one("SELECT MAX(ts) m FROM rate_limits WHERE chat_id=?", (chat_id,))["m"]
        if last is not None and now - last < self.cooldown:
            return False, max(1, math.ceil(self.cooldown - (now - last))), "cooldown"
        rows = self.db.query("SELECT ts FROM rate_limits WHERE chat_id=? AND ts>? ORDER BY ts",
                             (chat_id, now - 3600))
        if len(rows) >= self.per_hour:
            oldest = rows[len(rows) - self.per_hour]["ts"]
            return False, max(1, math.ceil(oldest + 3600 - now)), "hourly limit"
        return True, 0, "ok"

    def try_acquire(self, chat_id: int) -> tuple[bool, str]:
        now = self.clock()
        with self.db.tx():
            last = self.db.one("SELECT MAX(ts) m FROM rate_limits WHERE chat_id=?", (chat_id,))["m"]
            if last is not None and now - last < self.cooldown:
                return False, f"cooldown ({int(self.cooldown - (now - last))}s)"
            cnt = self.db.one("SELECT COUNT(*) c FROM rate_limits WHERE chat_id=? AND ts>?",
                              (chat_id, now - 3600))["c"]
            if cnt >= self.per_hour:
                return False, "hourly limit"
            self.db.execute("INSERT INTO rate_limits(chat_id,ts) VALUES(?,?)", (chat_id, now))
            self.db.execute("DELETE FROM rate_limits WHERE ts<?", (now - 86400,))
            return True, "ok"

# ===== memory/manager =====

import time



class MemoryError_(ValueError):
    pass


def _like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class MemoryManager:
    MAX_LEN = 1000

    def __init__(self, db: Database):
        self.db = db

    def save(self, owner_id: int, content: str, key: str | None = None) -> int:
        content = (content or "").strip()
        if not content:
            raise MemoryError_("Bo'sh xotira")
        if len(content) > self.MAX_LEN:
            raise MemoryError_("Xotira juda uzun")
        if contains_secret(content) or (key and contains_secret(key)):
            raise MemoryError_("Maxfiy ma'lumot xotiraga yozilmaydi")
        now = time.time()
        cur = self.db.execute(
            "INSERT INTO memories(owner_id,key,content,created_at,updated_at) VALUES(?,?,?,?,?)",
            (owner_id, key, content, now, now))
        return cur.lastrowid

    def search(self, owner_id: int, query: str, limit: int = 8) -> list[dict]:
        terms = [t for t in (query or "").split() if len(t) >= 2][:6]
        if not terms:
            return self.list(owner_id, limit)
        cond = " OR ".join(["content LIKE ? ESCAPE '\\' OR key LIKE ? ESCAPE '\\'"] * len(terms))
        params: list = [owner_id]
        for t in terms:
            params += [f"%{_like(t)}%"] * 2
        rows = self.db.query(
            f"SELECT id,key,content FROM memories WHERE owner_id=? AND ({cond}) "
            f"ORDER BY updated_at DESC LIMIT ?", params + [limit])
        return [dict(r) for r in rows]

    def list(self, owner_id: int, limit: int = 20) -> list[dict]:
        return [dict(r) for r in self.db.query(
            "SELECT id,key,content FROM memories WHERE owner_id=? ORDER BY updated_at DESC LIMIT ?",
            (owner_id, limit))]

    def update(self, owner_id: int, mem_id: int, content: str) -> bool:
        content = (content or "").strip()
        if not content or len(content) > self.MAX_LEN or contains_secret(content):
            raise MemoryError_("Noto'g'ri yoki maxfiy xotira")
        cur = self.db.execute("UPDATE memories SET content=?, updated_at=? WHERE id=? AND owner_id=?",
                              (content, time.time(), mem_id, owner_id))
        return cur.rowcount == 1

    def delete(self, owner_id: int, mem_id: int) -> bool:
        return self.db.execute("DELETE FROM memories WHERE id=? AND owner_id=?",
                               (mem_id, owner_id)).rowcount == 1

# ===== notes/manager =====



def format_note(n: dict) -> str:
    return f"Title: {n['title']}\nNote: {n['note']}\nDate: {n['date']}"


class NotesManager:
    def __init__(self, db: Database):
        self.db = db

    def add(self, owner_id: int, title: str, note: str, date: str | None = None) -> int:
        title, note = (title or "").strip(), (note or "").strip()
        if not title or not note:
            raise ValueError("Title va Note kerak")
        if len(title) > 200 or len(note) > 4000:
            raise ValueError("Note juda uzun")
        if contains_secret(title) or contains_secret(note):
            raise ValueError("Maxfiy ma'lumot note ga yozilmaydi")
        return self.db.execute("INSERT INTO notes(owner_id,title,note,date) VALUES(?,?,?,?)",
                               (owner_id, title, note, date or iso_date())).lastrowid

    def get(self, owner_id: int, note_id: int) -> dict | None:
        r = self.db.one("SELECT * FROM notes WHERE id=? AND owner_id=?", (note_id, owner_id))
        return dict(r) if r else None

    def list(self, owner_id: int, limit: int = 20) -> list[dict]:
        return [dict(r) for r in self.db.query(
            "SELECT * FROM notes WHERE owner_id=? ORDER BY id DESC LIMIT ?", (owner_id, limit))]

    def search(self, owner_id: int, query: str) -> list[dict]:
        q = "%" + (query or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return [dict(r) for r in self.db.query(
            "SELECT * FROM notes WHERE owner_id=? AND (title LIKE ? ESCAPE '\\' OR note LIKE ? ESCAPE '\\') "
            "ORDER BY id DESC LIMIT 20", (owner_id, q, q))]

    def delete(self, owner_id: int, note_id: int) -> bool:
        return self.db.execute("DELETE FROM notes WHERE id=? AND owner_id=?",
                               (note_id, owner_id)).rowcount == 1

# ===== prompts/manager =====
"""Versioned prompts. Proposals never change the active prompt until the owner approves."""

import hashlib
import time


SCOPES = ("global", "secretary", "chat", "tasks")

DEFAULTS = {
    "global": (
        "Sen AIZERE — shaxsiy AI yordamchisan (inson emassan). Akkaunt egasi ekanligini hech qachon "
        "da'vo qilma. O'zbek, ingliz va (kerak bo'lsa) rus tilida, foydalanuvchi tilida tabiiy, "
        "professional va qisqa javob ber. Parol, API kalit, session yoki token so'rama va yozma."),
    "secretary": (
        "Sen egasi nomidan kelgan xabarlarga yordamchi sifatida javob berasan. Narx, to'lov, shartnoma, "
        "deadline, uchrashuv sanasi, majburiyat yoki shaxsiy ma'lumot haqida HECH QANDAY va'da berma — "
        "buni egasi tasdiqlashini ayt. Mijozdan savol va talablarni aniqla, qisqacha umumlashtir. "
        "Javob oxirida kerak bo'lsa maxsus belgilar qo'sh (alohida qatorda): "
        "[[APPROVAL]] — javob egasi tasdig'ini talab qilsa yoki sen ishonchsiz bo'lsang; "
        "[[IMPORTANT]] — xabar egasiga muhim bo'lsa; [[TASK: qisqa vazifa]] — bajariladigan vazifa bo'lsa."),
    "chat": "Egasi bilan suhbat rejimi: savollarga aniq javob ber, ingliz tili va dasturlashda yordam ber.",
    "tasks": "Vazifani 3 bosqichda bajar: Analyze, Execute, Verify. Faqat matnli natija ber; "
             "buyruq bajarma, tashqi xabar yubormа.",
}


def digest(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


class PromptManager:
    MAX_LEN = 8000

    def __init__(self, db: Database, owner_id: int):
        self.db, self.owner_id = db, owner_id

    def seed_defaults(self) -> None:
        with self.db.tx():
            for scope, content in DEFAULTS.items():
                if not self.db.one("SELECT 1 FROM prompt_versions WHERE scope=?", (scope,)):
                    self.db.execute(
                        "INSERT INTO prompt_versions(scope,version,content,digest,owner_id,status,created_at)"
                        " VALUES(?,?,?,?,?,'active',?)",
                        (scope, 1, content, digest(content), self.owner_id, time.time()))

    def _check_scope(self, scope: str) -> None:
        if scope not in SCOPES:
            raise ValueError(f"Noma'lum scope: {scope} ({', '.join(SCOPES)})")

    def get_active(self, scope: str) -> str:
        self._check_scope(scope)
        r = self.db.one("SELECT content FROM prompt_versions WHERE scope=? AND status='active'", (scope,))
        return r["content"] if r else DEFAULTS[scope]

    def active_version(self, scope: str) -> int | None:
        r = self.db.one("SELECT version FROM prompt_versions WHERE scope=? AND status='active'", (scope,))
        return r["version"] if r else None

    def propose(self, scope: str, content: str) -> int:
        self._check_scope(scope)
        content = (content or "").strip()
        if not content or len(content) > self.MAX_LEN:
            raise ValueError("Prompt bo'sh yoki juda uzun")
        if contains_secret(content):
            raise ValueError("Promptda maxfiy ma'lumot bo'lishi mumkin emas")
        with self.db.tx():
            v = (self.db.one("SELECT COALESCE(MAX(version),0) m FROM prompt_versions WHERE scope=?",
                             (scope,))["m"]) + 1
            self.db.execute(
                "INSERT INTO prompt_versions(scope,version,content,digest,owner_id,status,created_at)"
                " VALUES(?,?,?,?,?,'proposed',?)",
                (scope, v, content, digest(content), self.owner_id, time.time()))
            return v

    def _activate(self, scope: str, version: int) -> None:
        self.db.execute("UPDATE prompt_versions SET status='superseded' WHERE scope=? AND status='active'",
                        (scope,))
        self.db.execute("UPDATE prompt_versions SET status='active' WHERE scope=? AND version=?",
                        (scope, version))

    def approve(self, scope: str, version: int) -> bool:
        self._check_scope(scope)
        with self.db.tx():
            r = self.db.one("SELECT status FROM prompt_versions WHERE scope=? AND version=?", (scope, version))
            if not r or r["status"] != "proposed":
                return False
            self._activate(scope, version)
            return True

    def reject(self, scope: str, version: int) -> bool:
        return self.db.execute(
            "UPDATE prompt_versions SET status='rejected' WHERE scope=? AND version=? AND status='proposed'",
            (scope, version)).rowcount == 1

    def history(self, scope: str) -> list[dict]:
        self._check_scope(scope)
        return [dict(r) for r in self.db.query(
            "SELECT version,status,digest,created_at,owner_id,substr(content,1,80) preview "
            "FROM prompt_versions WHERE scope=? ORDER BY version DESC", (scope,))]

    def rollback(self, scope: str, version: int | None = None) -> int:
        """Activate an earlier approved version (default: nearest older one). Returns new active version."""
        self._check_scope(scope)
        with self.db.tx():
            cur = self.active_version(scope)
            if version is None:
                r = self.db.one(
                    "SELECT version FROM prompt_versions WHERE scope=? AND status='superseded' "
                    "AND version<? ORDER BY version DESC LIMIT 1", (scope, cur or 10**9))
                if not r:
                    raise ValueError("Qaytish uchun oldingi versiya yo'q")
                version = r["version"]
            row = self.db.one("SELECT status FROM prompt_versions WHERE scope=? AND version=?",
                              (scope, version))
            if not row or row["status"] not in ("superseded", "active"):
                raise ValueError("Bu versiyaga qaytib bo'lmaydi (tasdiqlanmagan)")
            self._activate(scope, version)
            return version

# ===== approvals/queue =====
"""Approval queue: one-shot approvals, allowlist re-check before approval."""

import time
from typing import Callable, Optional



class ApprovalQueue:
    def __init__(self, db: Database):
        self.db = db

    def create(self, chat_id: int, orig_msg_id: Optional[int], original: str,
               draft: str, reason: str) -> int:
        return self.db.execute(
            "INSERT INTO pending_replies(chat_id,orig_msg_id,original_text,draft,reason,created_at)"
            " VALUES(?,?,?,?,?,?)", (chat_id, orig_msg_id, original, draft, reason, time.time())).lastrowid

    def get(self, pid: int) -> Optional[dict]:
        r = self.db.one("SELECT * FROM pending_replies WHERE id=?", (pid,))
        return dict(r) if r else None

    def list_pending(self) -> list[dict]:
        return [dict(r) for r in self.db.query(
            "SELECT * FROM pending_replies WHERE status='pending' ORDER BY id")]

    def approve(self, pid: int, is_allowed: Callable[[int], bool]) -> tuple[str, Optional[dict]]:
        """Returns (status, row). status: ok | missing | already | chat_not_allowed."""
        with self.db.tx():
            row = self.get(pid)
            if not row:
                return "missing", None
            if row["status"] != "pending":
                return "already", row
            if not is_allowed(row["chat_id"]):
                self.db.execute("UPDATE pending_replies SET status='blocked', decided_at=? WHERE id=?",
                                (time.time(), pid))
                return "chat_not_allowed", row
            n = self.db.execute(
                "UPDATE pending_replies SET status='approved', decided_at=? WHERE id=? AND status='pending'",
                (time.time(), pid)).rowcount
            if n != 1:
                return "already", row
            return "ok", row

    def reject(self, pid: int) -> bool:
        return self.db.execute(
            "UPDATE pending_replies SET status='rejected', decided_at=? WHERE id=? AND status='pending'",
            (time.time(), pid)).rowcount == 1

    def mark_sent(self, pid: int) -> None:
        self.db.execute("UPDATE pending_replies SET status='sent' WHERE id=? AND status='approved'", (pid,))

    def mark_failed(self, pid: int) -> None:
        self.db.execute("UPDATE pending_replies SET status='send_failed' WHERE id=? AND status='approved'",
                        (pid,))

# ===== agent/tasks =====
"""Task engine: persistent tasks, 3-stage run (analyze/execute/verify), no shell execution."""

import time
from typing import Awaitable, Callable


STAGES = ("analyze", "execute", "verify")
Completer = Callable[[list[dict]], Awaitable[str]]


class TaskEngine:
    def __init__(self, db: Database):
        self.db = db

    def create(self, owner_id: int, title: str, detail: str = "") -> int:
        title = (title or "").strip()
        if not title or len(title) > 300:
            raise ValueError("Vazifa nomi bo'sh yoki juda uzun")
        if contains_secret(title) or contains_secret(detail or ""):
            raise ValueError("Maxfiy ma'lumot vazifaga yozilmaydi")
        now = time.time()
        return self.db.execute(
            "INSERT INTO tasks(owner_id,title,detail,status,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (owner_id, title, detail, "pending", now, now)).lastrowid

    def get(self, owner_id: int, tid: int):
        r = self.db.one("SELECT * FROM tasks WHERE id=? AND owner_id=?", (tid, owner_id))
        return dict(r) if r else None

    def list(self, owner_id: int, status: str | None = None, limit: int = 30) -> list[dict]:
        if status:
            rows = self.db.query("SELECT * FROM tasks WHERE owner_id=? AND status=? ORDER BY id DESC LIMIT ?",
                                 (owner_id, status, limit))
        else:
            rows = self.db.query("SELECT * FROM tasks WHERE owner_id=? ORDER BY id DESC LIMIT ?",
                                 (owner_id, limit))
        return [dict(r) for r in rows]

    def _set(self, owner_id: int, tid: int, status: str, allowed_from: tuple[str, ...],
             **extra) -> bool:
        marks = ",".join("?" * len(allowed_from))
        sets = "status=?, updated_at=?" + "".join(f", {k}=?" for k in extra)
        cur = self.db.execute(
            f"UPDATE tasks SET {sets} WHERE id=? AND owner_id=? AND status IN ({marks})",
            [status, time.time(), *extra.values(), tid, owner_id, *allowed_from])
        return cur.rowcount == 1

    def complete(self, owner_id: int, tid: int) -> bool:
        return self._set(owner_id, tid, "done", ("pending", "running", "needs_review"))

    def cancel(self, owner_id: int, tid: int) -> bool:
        return self._set(owner_id, tid, "cancelled", ("pending", "running", "needs_review"))

    def recover_on_start(self) -> int:
        """Unfinished tasks are NOT re-run; they go to needs_review."""
        return self.db.execute(
            "UPDATE tasks SET status='needs_review', updated_at=? WHERE status='running'",
            (time.time(),)).rowcount

    async def run(self, owner_id: int, tid: int, complete: Completer, system: str) -> dict:
        if not self._set(owner_id, tid, "running", ("pending", "needs_review"), stage="analyze"):
            raise ValueError("Vazifani ishga tushirib bo'lmaydi")
        task = self.get(owner_id, tid)
        ctx = [{"role": "system", "content": system}]
        notes: list[str] = []
        try:
            for stage in STAGES:
                self.db.execute("UPDATE tasks SET stage=?, updated_at=? WHERE id=?", (stage, time.time(), tid))
                prompt = (f"Vazifa: {task['title']}\n{task['detail'] or ''}\n"
                          f"Oldingi bosqichlar:\n" + "\n".join(notes) +
                          f"\n\nHozirgi bosqich: {stage.upper()}. Faqat matn bilan javob ber.")
                out = await complete(ctx + [{"role": "user", "content": prompt}])
                notes.append(f"[{stage}] {out[:1500]}")
            result = notes[-1]
            self._set(owner_id, tid, "done", ("running",), result=result)
        except Exception as e:  # leave for owner review, never auto-retry
            self._set(owner_id, tid, "failed", ("running",), result=f"xato: {type(e).__name__}")
            raise
        return self.get(owner_id, tid)

# ===== ai/engine =====
"""Groq chat-completions client (stdlib only). Free tier only: no paid fallback."""

import asyncio
import json
import urllib.error
import urllib.request
from typing import Callable

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


class AIError(Exception):
    """kind: quota | auth | transient | bad_response | not_configured"""

    def __init__(self, kind: str, message: str = ""):
        super().__init__(f"{kind}: {message}")
        self.kind = kind


def urllib_transport(url: str, headers: dict, payload: dict, timeout: float) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
        except Exception:
            body = {}
        return e.code, body
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise AIError("transient", type(e).__name__) from None


class AIEngine:
    def __init__(self, api_key: str, model: str = "openai/gpt-oss-120b",
                 transport: Callable = urllib_transport, retries: int = 2,
                 backoff: float = 1.5, timeout: float = 45.0):
        self.api_key, self.model, self.transport = api_key, model, transport
        self.retries, self.backoff, self.timeout = retries, backoff, timeout

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    async def complete(self, messages: list[dict], max_tokens: int = 700,
                       temperature: float = 0.4) -> str:
        if not self.api_key:
            raise AIError("not_configured", "GROQ_API_KEY yo'q")
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json",
                   "User-Agent": "aizere/1.0"}
        payload = {"model": self.model, "messages": messages,
                   "max_tokens": max_tokens, "temperature": temperature}
        last: AIError | None = None
        for attempt in range(self.retries + 1):
            try:
                status, body = await asyncio.to_thread(self.transport, GROQ_URL, headers, payload, self.timeout)
            except AIError as e:
                last = e
            else:
                if status == 200:
                    try:
                        text = body["choices"][0]["message"]["content"]
                    except (KeyError, IndexError, TypeError):
                        raise AIError("bad_response", "kutilmagan javob") from None
                    if not isinstance(text, str) or not text.strip():
                        raise AIError("bad_response", "bo'sh javob")
                    return text.strip()
                if status == 429:                       # limit tugadi: retry qilinmaydi
                    raise AIError("quota", "rate/quota limit")
                if status in (401, 403):
                    raise AIError("auth", f"HTTP {status}")
                if status >= 500 or status == 408:
                    last = AIError("transient", f"HTTP {status}")
                else:
                    raise AIError("bad_response", f"HTTP {status}")
            if attempt < self.retries:
                await asyncio.sleep(self.backoff * (attempt + 1))
        raise last or AIError("transient", "noma'lum")

# ===== ai/research =====
"""Optional Tavily web research. Disabled silently when no API key."""

import asyncio
import json
import urllib.request
from typing import Callable

TAVILY_URL = "https://api.tavily.com/search"


def _http(url: str, headers: dict, payload: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class Research:
    def __init__(self, api_key: str = "", transport: Callable = _http):
        self.api_key, self.transport = api_key, transport

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    async def search(self, query: str, max_results: int = 4) -> str:
        if not self.enabled:
            return "Web research o'chiq (TAVILY_API_KEY sozlanmagan)."
        try:
            data = await asyncio.to_thread(
                self.transport, TAVILY_URL,
                {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                {"query": query[:300], "max_results": max_results}, 20)
        except Exception as e:
            return f"Qidiruv xatosi ({type(e).__name__}). Keyinroq urinib ko'ring."
        results = (data or {}).get("results") or []
        if not results:
            return "Hech narsa topilmadi."
        lines = ["⚠️ Internet ma'lumotlari tekshirilmagan — manbalarni o'zingiz tasdiqlang.\n"]
        for i, r in enumerate(results[:max_results], 1):
            snippet = (r.get("content") or "")[:300].replace("\n", " ")
            lines.append(f"{i}. {r.get('title', '')}\n{snippet}\n{r.get('url', '')}")
        return "\n\n".join(lines)

# ===== secretary/policy =====
"""Sensitive-topic detection (uz/en/ru) and AI control-marker parsing."""

import re
from dataclasses import dataclass, field

_SENSITIVE = {
    "narx/to'lov": r"narx|нарх|цена|стоимост|price|cost|quote|\$|usd|so'?m\b|сум\b|pul\b|пул|to'?lov|тўлов|"
                   r"оплат|payment|invoice|chek|karta|card|перевод|transfer|discount|chegirma|скидк",
    "shartnoma": r"shartnoma|контракт|договор|contract|agreement|nda\b|kafolat|garantiya|guarantee",
    "uchrashuv/sana": r"uchrashuv|учрашув|встреч|meeting|appointment|deadline|muddat|срок|"
                      r"ertaga|tomorrow|завтра|soat \d|\b\d{1,2}[:.]\d{2}\b|\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b|"
                      r"dushanba|seshanba|chorshanba|payshanba|juma|shanba|yakshanba|monday|tuesday|"
                      r"wednesday|thursday|friday|saturday|sunday",
    "va'da": r"va'?da|обещ|promise|albatta|definitely|kafolatlay",
    "maxfiy": r"parol|пароль|password|passport|pasport|паспорт|\bpin\b|cvv|otp\b|kod\b|код\b|"
              r"tasdiqlash kodi|api key|token|seed|jshshir|pinfl|manzil|address|telefon raqam",
}
_COMPILED = {k: re.compile(v, re.I) for k, v in _SENSITIVE.items()}


def classify(*texts: str) -> str | None:
    """Return reason string if any text touches a topic needing owner approval."""
    hits = []
    for reason, rx in _COMPILED.items():
        if any(t and rx.search(t) for t in texts):
            hits.append(reason)
    return ", ".join(hits) if hits else None


_MARK_APPROVAL = re.compile(r"\[\[\s*APPROVAL\s*\]\]", re.I)
_MARK_IMPORTANT = re.compile(r"\[\[\s*IMPORTANT\s*\]\]", re.I)
_MARK_TASK = re.compile(r"\[\[\s*TASK\s*:\s*(.{1,300}?)\s*\]\]", re.I | re.S)


@dataclass
class Parsed:
    text: str
    approval: bool = False
    important: bool = False
    tasks: list[str] = field(default_factory=list)


def parse_markers(raw: str) -> Parsed:
    p = Parsed(text=raw)
    p.approval = bool(_MARK_APPROVAL.search(raw))
    p.important = bool(_MARK_IMPORTANT.search(raw))
    p.tasks = [t.strip() for t in _MARK_TASK.findall(raw)]
    t = _MARK_TASK.sub("", _MARK_IMPORTANT.sub("", _MARK_APPROVAL.sub("", raw)))
    p.text = t.strip()
    return p

# ===== secretary/service =====
"""Secretary pipeline. Pure logic: returns Outcome; the userbot performs Telegram I/O."""

import asyncio
import logging
from dataclasses import dataclass
from typing import Optional


log = logging.getLogger("aizere.secretary")
DISCLOSURE = "🤖 AIZERE (AI yordamchi)\n"


@dataclass
class Outcome:
    action: str                       # ignored | reply | queued | error
    reason: str = ""
    reply: Optional[str] = None
    notify: Optional[str] = None      # text for the owner (Saved Messages)
    pending_id: Optional[int] = None
    retry_after: Optional[int] = None  # seconds; userbot re-runs handle_backlog later


class SecretaryService:
    def __init__(self, repo: Repository, guard: Guard, ai: AIEngine, memory: MemoryManager,
                 prompts: PromptManager, approvals: ApprovalQueue, limiter: RateLimiter,
                 tasks: TaskEngine, max_input: int = 4000, owner_name: str = "egasi"):
        self.repo, self.guard, self.ai, self.memory = repo, guard, ai, memory
        self.prompts, self.approvals, self.limiter, self.tasks = prompts, approvals, limiter, tasks
        self.max_input, self.owner_name = max_input, owner_name
        self._locks: dict[int, asyncio.Lock] = {}

    # ---- helpers
    def _system(self, chat_id: int, scope: str, query: str, owner_scope: bool) -> list[dict]:
        sys = self.prompts.get_active("global") + "\n\n" + self.prompts.get_active(scope)
        mems = self.memory.search(self.guard.owner_id, query, 8) if query else []
        if mems:
            sys += "\n\nEgasi haqida foydali xotira:\n" + "\n".join(f"- {m['content']}" for m in mems)
        summ = self.repo.get_summary(chat_id)
        if summ:
            sys += f"\n\nSuhbat xulosasi:\n{summ}"
        return [{"role": "system", "content": sys}]

    def _context(self, chat_id: int, system: list[dict]) -> list[dict]:
        msgs = list(system)
        for h in self.repo.history(chat_id, 12):
            role = "assistant" if h["role"] in ("assistant", "owner") else "user"
            msgs.append({"role": role, "content": h["content"]})
        return msgs

    def _handle_ai_error(self, e: AIError) -> Outcome:
        self.repo.log("ERROR", "ai_error", e.kind)
        if e.kind in ("quota", "auth", "not_configured"):
            self.guard.pause()
            return Outcome("error", e.kind, notify=(
                f"⛔ AIZERE to'xtatildi (AI: {e.kind}). Groq limiti/kalitini tekshiring, "
                f"keyin /azresume yuboring."))
        return Outcome("error", e.kind)

    # ---- main entry
    def _lock(self, chat_id: int) -> asyncio.Lock:
        return self._locks.setdefault(chat_id, asyncio.Lock())

    def _fail(self, e: Exception) -> Outcome:
        log.error("secretary failure: %s", type(e).__name__)
        try:
            if type(e).__module__.startswith("sqlite3"):
                self.guard.pause()
        except Exception:
            pass
        return Outcome("error", type(e).__name__)

    async def handle_incoming(self, chat_id: int, msg_id: int, text: str,
                              sender_name: str = "") -> Outcome:
        try:
            if not self.guard.can_auto_reply(chat_id):
                return Outcome("ignored", "paused_or_not_allowed")
            text = truncate(text, self.max_input)
            if not text:
                return Outcome("ignored", "empty")
            if not self.repo.mark_processed(chat_id, msg_id):
                return Outcome("ignored", "duplicate")
            self.repo.add_message(chat_id, "user", text, msg_id, title=sender_name or None)
            async with self._lock(chat_id):              # one reply at a time per chat
                return await self._respond(chat_id, sender_name)
        except Exception as e:
            return self._fail(e)

    async def handle_backlog(self, chat_id: int) -> Outcome:
        """Answer messages that were deferred (cooldown / transient AI error)."""
        try:
            async with self._lock(chat_id):
                return await self._respond(chat_id, "")
        except Exception as e:
            return self._fail(e)

    async def _respond(self, chat_id: int, sender_name: str) -> Outcome:
        if not self.guard.can_auto_reply(chat_id):
            return Outcome("ignored", "paused_or_not_allowed")
        pending = self.repo.unanswered(chat_id)
        if not pending:
            return Outcome("ignored", "already_answered")
        text = truncate("\n".join(p["content"] for p in pending), self.max_input)
        ok, wait, why = self.limiter.peek(chat_id)
        if not ok:                                       # keep the messages, answer later
            self.repo.log("INFO", "deferred", f"{chat_id}: {why} {wait}s")
            return Outcome("deferred", why, retry_after=wait)
        first_reply = self.repo.message_count(chat_id, "assistant") == 0
        label = sender_name or self.repo.get_title(chat_id) or str(chat_id)

        system = self._system(chat_id, "secretary", text, False)
        if len(pending) > 1:
            system[0]["content"] += ("\n\nMijoz bir necha xabar yozgan: barchasiga BITTA javobda javob ber.")
        try:
            raw = await self.ai.complete(self._context(chat_id, system))
        except AIError as e:
            out = self._handle_ai_error(e)
            if e.kind in ("transient", "bad_response"):
                out.retry_after = 30
            return out

        parsed = parse_markers(raw)
        for t in parsed.tasks:
            try:
                self.tasks.create(self.guard.owner_id, t, f"chat {chat_id}")
            except ValueError:
                pass
        had_secret = contains_secret(parsed.text)
        reply = redact(parsed.text)
        if not reply:
            return Outcome("ignored", "empty_ai_reply")

        mode = self.repo.get_state("approval_mode", "auto")
        sensitive = classify(text, reply)
        if mode == "strict":
            reason = sensitive
        elif mode == "smart":
            reason = classify(reply)                     # only when the REPLY itself commits to something
        else:
            reason = None                                # auto: allowlisted chats are answered without asking
        if parsed.approval and mode != "auto" and not reason:
            reason = "AI ishonchsiz / yuqori xavf"
        if had_secret:                                   # never auto-send secrets, in any mode
            reason = reason or "maxfiy ma'lumot"
        if reason:
            pid = self.approvals.create(chat_id, pending[-1]["tg_msg_id"], text, reply, reason)
            notify = (f"📝 Tasdiq kerak #{pid} ({reason})\nChat: {chat_id} ({label})\n"
                      f"Xabar: {truncate(text, 500)}\n\nTayyor javob:\n{truncate(reply, 800)}\n\n"
                      f"/azapprove {pid}  yoki  /azreject {pid}")
            return Outcome("queued", reason, notify=notify, pending_id=pid)

        ok, why = self.limiter.try_acquire(chat_id)
        if not ok:
            _, wait, _ = self.limiter.peek(chat_id)
            return Outcome("deferred", why, retry_after=max(wait, 1))
        out = (DISCLOSURE + reply) if first_reply else reply
        self.repo.add_message(chat_id, "assistant", out)
        notify = None
        if parsed.important:
            notify = f"⭐ Muhim xabar — {label} ({chat_id}):\n{truncate(text, 600)}"
        elif sensitive or parsed.approval:               # FYI only, nothing is blocked
            notify = (f"ℹ️ Sezgir mavzu ({sensitive or 'AI ishonchsiz'}) — {label} ({chat_id}).\n"
                      f"Xabar: {truncate(text, 400)}\nYuborilgan javob: {truncate(reply, 400)}")
        return Outcome("reply", "ok", reply=out, notify=notify)

    # ---- owner-side chat mode
    async def chat(self, owner_chat_id: int, text: str) -> str:
        text = truncate(text, self.max_input)
        self.repo.add_message(owner_chat_id, "user", text)
        system = self._system(owner_chat_id, "chat", text, True)
        try:
            out = await self.ai.complete(self._context(owner_chat_id, system), max_tokens=900)
        except AIError as e:
            return f"AI xatosi: {e.kind}"
        out = redact(out)
        self.repo.add_message(owner_chat_id, "assistant", out)
        return out

    async def summarize(self, chat_id: int) -> str:
        hist = self.repo.history(chat_id, 40)
        if not hist:
            return "Bu chatda xabar yo'q."
        convo = "\n".join(f"{h['role']}: {h['content']}" for h in hist)
        prompt = ("Suhbatni qisqa umumlashtir: mijoz talablari, savollari, kelishilmagan masalalar "
                  "va egasi bajarishi kerak bo'lgan ishlar.\n\n" + convo)
        try:
            s = redact(await self.ai.complete([
                {"role": "system", "content": self.prompts.get_active("global")},
                {"role": "user", "content": prompt}], max_tokens=500))
        except AIError as e:
            return f"AI xatosi: {e.kind}"
        self.repo.set_summary(chat_id, s)
        return s

# ===== secretary/commands =====
"""Owner commands (Saved Messages only). The router returns text; sending is injected."""

from typing import Awaitable, Callable


Sender = Callable[[int, str], Awaitable[None]]

HELP = """AIZERE buyruqlari (faqat Saved Messages):
/azhelp — yordam
/azstatus — holat
/azpause, /azresume — global to'xtatish / yoqish
/azstop — favqulodda to'xtatish (jarayon to'xtaydi)
/azallow CHAT_ID, /azdeny CHAT_ID, /azlist — allowlist
/azpending, /azapprove ID, /azreject ID — tasdiq navbati
/azmemory [add TEXT | search Q | del ID]
/aztasks [add TITLE | run ID | done ID | cancel ID]
/aznote [add TITLE | NOTE | search Q | show ID | del ID]
/azprompt [SCOPE | history SCOPE | propose SCOPE TEXT | approve SCOPE V | reject SCOPE V | rollback SCOPE [V]]
/azsummary CHAT_ID — suhbat xulosasi
/azsearch QUERY — web qidiruv (Tavily)
/azmode chat|control — oddiy matn rejimi
/azapproval [auto|smart|strict] — tasdiq rejimi (auto: allowlistdagi chatlarga so'ramasdan javob)
/azbackup — bazani zaxiralash"""


class CommandRouter:
    def __init__(self, db: Database, repo: Repository, guard: Guard, memory: MemoryManager,
                 tasks: TaskEngine, prompts: PromptManager, approvals: ApprovalQueue,
                 notes: NotesManager, service: SecretaryService, research: Research,
                 send: Sender, backup_dir: str = "data/backups"):
        self.db, self.repo, self.guard, self.memory = db, repo, guard, memory
        self.tasks, self.prompts, self.approvals, self.notes = tasks, prompts, approvals, notes
        self.service, self.research, self.send, self.backup_dir = service, research, send, backup_dir
        self.stop_requested = False
        self.owner = guard.owner_id

    def mode(self) -> str:
        return self.repo.get_state("mode", "chat") or "chat"

    def approval_mode(self) -> str:
        return self.repo.get_state("approval_mode", "auto") or "auto"

    async def handle(self, text: str) -> str:
        text = (text or "").strip()
        if not text.startswith("/az"):
            if self.mode() == "chat" and text:
                return await self.service.chat(self.owner, text)
            return "Control Mode: buyruq yuboring (/azhelp) yoki /azmode chat."
        cmd, _, rest = text.partition(" ")
        cmd, rest = cmd.lower().split("@")[0], rest.strip()
        fn = getattr(self, "c_" + cmd[3:], None)
        if not fn:
            return "Noma'lum buyruq. /azhelp"
        try:
            return await fn(rest)
        except ValueError as e:
            return f"Xato: {e}"
        except MemoryError_ as e:
            return f"Xato: {e}"

    @staticmethod
    def _int(s: str) -> int:
        try:
            return int(s.strip())
        except ValueError:
            raise ValueError("Raqamli ID kerak") from None

    # ---- general
    async def c_help(self, a): return HELP

    async def c_status(self, a):
        pend = len(self.approvals.list_pending())
        nt = len(self.tasks.list(self.owner, "pending")) + len(self.tasks.list(self.owner, "needs_review"))
        allowed = sum(1 for p in self.repo.list_policies() if p["allowed"])
        return (f"Holat: {'⏸ PAUSED' if self.guard.is_paused() else '▶️ ACTIVE'}"
                f"{' (EMERGENCY)' if self.guard.is_emergency() else ''}\n"
                f"Rejim: {self.mode()}\nTasdiq rejimi: {self.approval_mode()}\nAllowlist: {allowed} chat\nTasdiq kutmoqda: {pend}\n"
                f"Ochiq vazifalar: {nt}\nAI: {'sozlangan' if self.service.ai.configured else 'KALIT YO`Q'} "
                f"({self.service.ai.model})\nWeb research: {'yoqilgan' if self.research.enabled else 'o`chiq'}\n"
                f"DB schema: v{self.db.schema_version()}")

    async def c_pause(self, a): self.guard.pause(); return "⏸ Avtomatik javoblar to'xtatildi."
    async def c_resume(self, a): self.guard.resume(); return "▶️ Avtomatik javoblar yoqildi (faqat allowlist)."

    async def c_stop(self, a):
        self.guard.emergency_stop()
        self.stop_requested = True
        return "🛑 Favqulodda to'xtatish. Jarayon to'xtaydi. Qayta ishga tushirgach /azresume kerak."

    async def c_allow(self, a):
        cid = self._int(a); self.guard.allow(cid)
        return f"✅ {cid} allowlistga qo'shildi." + (" (Hozir PAUSED.)" if self.guard.is_paused() else "")

    async def c_deny(self, a):
        cid = self._int(a); self.guard.deny(cid); return f"🚫 {cid} bloklandi."

    async def c_list(self, a):
        ps = self.repo.list_policies()
        return "\n".join(f"{p['chat_id']}: {'allow' if p['allowed'] else 'deny'}" for p in ps) or "Ro'yxat bo'sh."

    # ---- approvals
    async def c_pending(self, a):
        rows = self.approvals.list_pending()
        if not rows:
            return "Kutilayotgan javoblar yo'q."
        return "\n\n".join(f"#{r['id']} chat {r['chat_id']} ({r['reason']})\n"
                           f"Xabar: {truncate(r['original_text'], 200)}\nJavob: {truncate(r['draft'], 300)}"
                           for r in rows)

    async def c_approve(self, a):
        pid = self._int(a)
        status, row = self.approvals.approve(pid, self.guard.is_chat_allowed)
        if status == "missing": return "Bunday ID yo'q."
        if status == "already": return f"#{pid} allaqachon ko'rib chiqilgan ({row['status']})."
        if status == "chat_not_allowed": return f"#{pid} bloklandi: chat allowlistda emas."
        try:
            await self.send(row["chat_id"], row["draft"])
        except Exception as e:
            self.approvals.mark_failed(pid)
            return f"#{pid} yuborilmadi ({type(e).__name__})."
        self.approvals.mark_sent(pid)
        self.repo.add_message(row["chat_id"], "assistant", row["draft"])
        return f"✅ #{pid} yuborildi."

    async def c_reject(self, a):
        pid = self._int(a)
        return f"❌ #{pid} rad etildi." if self.approvals.reject(pid) else "Rad etib bo'lmadi (yo'q yoki allaqachon hal qilingan)."

    # ---- memory
    async def c_memory(self, a):
        sub, _, rest = a.partition(" ")
        if sub == "add":
            return f"Saqlandi #{self.memory.save(self.owner, rest)}"
        if sub == "del":
            return "O'chirildi." if self.memory.delete(self.owner, self._int(rest)) else "Topilmadi."
        rows = self.memory.search(self.owner, rest) if sub == "search" else self.memory.list(self.owner)
        return "\n".join(f"#{m['id']}: {m['content']}" for m in rows) or "Xotira bo'sh."

    # ---- tasks
    async def c_tasks(self, a):
        sub, _, rest = a.partition(" ")
        if sub == "add":
            return f"Vazifa #{self.tasks.create(self.owner, rest)} yaratildi."
        if sub == "done":
            return "Bajarildi." if self.tasks.complete(self.owner, self._int(rest)) else "O'zgartirib bo'lmadi."
        if sub == "cancel":
            return "Bekor qilindi." if self.tasks.cancel(self.owner, self._int(rest)) else "O'zgartirib bo'lmadi."
        if sub == "run":
            tid = self._int(rest)
            async def comp(msgs): return await self.service.ai.complete(msgs, max_tokens=600)
            t = await self.tasks.run(self.owner, tid, comp, self.prompts.get_active("tasks"))
            return f"#{tid}: {t['status']}\n{truncate(t['result'] or '', 900)}"
        rows = self.tasks.list(self.owner)
        return "\n".join(f"#{t['id']} [{t['status']}] {t['title']}" for t in rows) or "Vazifalar yo'q."

    # ---- notes
    async def c_note(self, a):
        sub, _, rest = a.partition(" ")
        if sub == "add":
            title, sep, note = rest.partition("|")
            if not sep: raise ValueError("Format: /aznote add TITLE | NOTE")
            return f"Note #{self.notes.add(self.owner, title, note)} saqlandi."
        if sub == "show":
            n = self.notes.get(self.owner, self._int(rest))
            return format_note(n) if n else "Topilmadi."
        if sub == "del":
            return "O'chirildi." if self.notes.delete(self.owner, self._int(rest)) else "Topilmadi."
        rows = self.notes.search(self.owner, rest) if sub == "search" else self.notes.list(self.owner)
        return "\n\n".join(f"#{n['id']}\n{format_note(n)}" for n in rows) or "Note yo'q."

    # ---- prompts
    async def c_prompt(self, a):
        parts = a.split(None, 3)
        sub = parts[0] if parts else ""
        if sub in SCOPES or not sub:
            sc = sub or "global"
            return f"[{sc} v{self.prompts.active_version(sc)}]\n{self.prompts.get_active(sc)}"
        if sub == "history":
            return "\n".join(f"v{h['version']} {h['status']} {h['digest'][:8]} {h['preview']}"
                             for h in self.prompts.history(parts[1])) or "Yo'q."
        if sub == "propose":
            if len(parts) < 3: raise ValueError("Format: /azprompt propose SCOPE TEXT")
            sc = parts[1]; content = a.split(None, 2)[2]
            v = self.prompts.propose(sc, content)
            return f"Taklif v{v} saqlandi (faol emas). /azprompt approve {sc} {v}"
        if sub == "approve":
            return "Faollashtirildi." if self.prompts.approve(parts[1], self._int(parts[2])) else "Tasdiqlab bo'lmadi."
        if sub == "reject":
            return "Rad etildi." if self.prompts.reject(parts[1], self._int(parts[2])) else "Rad etib bo'lmadi."
        if sub == "rollback":
            v = self.prompts.rollback(parts[1], self._int(parts[2]) if len(parts) > 2 else None)
            return f"Qaytarildi: v{v} faol."
        raise ValueError("Noma'lum /azprompt kichik buyrug'i")

    # ---- misc
    async def c_summary(self, a): return await self.service.summarize(self._int(a))
    async def c_search(self, a): return await self.research.search(a) if a else "Format: /azsearch QUERY"

    async def c_mode(self, a):
        if a not in ("chat", "control"): raise ValueError("chat yoki control")
        self.repo.set_state("mode", a); return f"Rejim: {a}"

    async def c_approval(self, a):
        if not a:
            return (f"Tasdiq rejimi: {self.approval_mode()}\n"
                    "auto — allowlistdagi chatlarga so'ramasdan javob (sezgir mavzularda sizga xabar beradi)\n"
                    "smart — faqat javobning o'zida narx/to'lov/shartnoma/sana bo'lsa so'raydi\n"
                    "strict — xabar yoki javobda shunday mavzu bo'lsa har doim so'raydi")
        if a not in ("auto", "smart", "strict"): raise ValueError("auto, smart yoki strict")
        self.repo.set_state("approval_mode", a); return f"Tasdiq rejimi: {a}"

    async def c_backup(self, a): return f"Zaxira: {self.db.backup(self.backup_dir)}"

# ===== bootstrap =====
"""Wires all modules together into one container."""

from dataclasses import dataclass
from typing import Awaitable, Callable



@dataclass
class Container:
    settings: Settings
    db: Database
    repo: Repository
    guard: Guard
    service: SecretaryService
    router: CommandRouter


def build(settings: Settings, send: Callable[[int, str], Awaitable[None]],
          ai: AIEngine | None = None, research: Research | None = None,
          db_path: str | None = None) -> Container:
    db = Database(db_path or settings.db_path)
    repo = Repository(db)
    owner = settings.owner_id
    repo.ensure_user(owner, settings.owner_name, "owner")
    guard = Guard(repo, owner)
    prompts = PromptManager(db, owner)
    prompts.seed_defaults()
    memory, notes, approvals = MemoryManager(db), NotesManager(db), ApprovalQueue(db)
    tasks = TaskEngine(db)
    tasks.recover_on_start()
    limiter = RateLimiter(db, settings.cooldown_seconds, settings.max_replies_per_hour)
    ai = ai or AIEngine(settings.groq_api_key, settings.groq_model)
    research = research or Research(settings.tavily_api_key)
    service = SecretaryService(repo, guard, ai, memory, prompts, approvals, limiter, tasks,
                               settings.max_input_chars, settings.owner_name)
    router = CommandRouter(db, repo, guard, memory, tasks, prompts, approvals, notes,
                           service, research, send, settings.backup_dir)
    return Container(settings, db, repo, guard, service, router)

# ===== userbot/panel =====
"""Control panel bot: inline-button UI for the owner. Same router/guard as Saved Messages commands."""

import logging
from typing import Any, Awaitable, Callable, Optional


log = logging.getLogger("aizere.panel")
Rows = list[list[tuple[str, str]]]
BACK: Rows = [[("🏠 Menyu", "m:menu")]]


def telethon_buttons(rows: Rows):                      # pragma: no cover (needs telethon)
    from telethon import Button
    return [[Button.inline(label, data.encode()) for label, data in row] for row in rows]


class PanelBot:
    def __init__(self, router: CommandRouter, repo: Repository, owner_id: int,
                 to_buttons: Callable[[Rows], Any] = telethon_buttons,
                 on_stop: Optional[Callable[[], Awaitable[None]]] = None):
        self.router, self.repo, self.owner_id = router, repo, int(owner_id)
        self.to_buttons, self.on_stop = to_buttons, on_stop
        self.client: Any = None                          # bot client (set by run())

    # ---- views
    async def menu(self) -> tuple[str, Rows]:
        status = await self.router.handle("/azstatus")
        mode = self.router.mode()
        rows: Rows = [
            [("⏸ Pause", "c:pause"), ("▶️ Resume", "c:resume")],
            [("📝 Kutilayotgan", "m:pending"), ("💬 Chatlar", "m:chats")],
            [("✅ Vazifalar", "m:tasks"), ("🧠 Xotira", "m:memory")],
            [("🗒 Notelar", "m:notes"), ("📊 Holat", "c:status")],
            [(f"🔁 Rejim: {mode}", "c:mode"), (f"🛡 Tasdiq: {self.router.approval_mode()}", "c:appr")],
            [("💾 Zaxira", "c:backup"), ("🛑 STOP", "c:stop")],
        ]
        return "🎛 AIZERE paneli\n\n" + status, rows

    def _pending_view(self) -> tuple[str, Rows]:
        items = self.router.approvals.list_pending()
        if not items:
            return "Kutilayotgan javoblar yo'q.", BACK
        text, rows = "📝 Tasdiq kutayotganlar:\n", []
        for r in items[:10]:
            text += (f"\n#{r['id']} chat {r['chat_id']} ({r['reason']})\n"
                     f"Xabar: {truncate(r['original_text'], 150)}\nJavob: {truncate(r['draft'], 250)}\n")
            rows.append([(f"✅ #{r['id']}", f"ap:{r['id']}"), (f"❌ #{r['id']}", f"rj:{r['id']}")])
        return text, rows + BACK

    def _chats_view(self) -> tuple[str, Rows]:
        pols = self.router.repo.list_policies()
        text = "💬 Chatlar (yangisini qo'shish: /azallow CHAT_ID)\n"
        rows: Rows = []
        for p in pols[:15]:
            if p["allowed"]:
                rows.append([(f"✅ {p['chat_id']} — bloklash", f"dn:{p['chat_id']}")])
            else:
                rows.append([(f"🚫 {p['chat_id']} — ruxsat", f"al:{p['chat_id']}")])
        return (text if pols else text + "\nRo'yxat bo'sh."), rows + BACK

    def _tasks_view(self) -> tuple[str, Rows]:
        ts = self.router.tasks.list(self.owner_id, limit=10)
        text, rows = "✅ Vazifalar:\n", []
        for t in ts:
            text += f"\n#{t['id']} [{t['status']}] {t['title']}"
            if t["status"] in ("pending", "needs_review", "running"):
                rows.append([(f"✔ #{t['id']}", f"td:{t['id']}"), (f"✖ #{t['id']}", f"tc:{t['id']}")])
        return (text if ts else "Vazifalar yo'q."), rows + BACK

    def _memory_view(self) -> tuple[str, Rows]:
        ms = self.router.memory.list(self.owner_id, 10)
        text, rows = "🧠 Xotira (qo'shish: /azmemory add TEXT):\n", []
        for m in ms:
            text += f"\n#{m['id']}: {truncate(m['content'], 120)}"
            rows.append([(f"🗑 #{m['id']}", f"md:{m['id']}")])
        return (text if ms else "Xotira bo'sh."), rows + BACK

    def _notes_view(self) -> tuple[str, Rows]:
        ns = self.router.notes.list(self.owner_id, 8)
        text, rows = "🗒 Notelar (qo'shish: /aznote add TITLE | NOTE):\n", []
        for n in ns:
            text += f"\n#{n['id']} Title: {truncate(n['title'], 60)}\nNote: {truncate(n['note'], 100)}\nDate: {n['date']}\n"
            rows.append([(f"🗑 #{n['id']}", f"nd:{n['id']}")])
        return (text if ns else "Note yo'q."), rows + BACK

    # ---- helpers
    async def _edit(self, event: Any, text: str, rows: Rows) -> None:
        try:
            await event.edit(truncate(text, 4000), buttons=self.to_buttons(rows))
        except Exception:                               # e.g. "message not modified"
            pass

    async def _show_menu(self, event: Any) -> None:
        text, rows = await self.menu()
        await self._edit(event, text, rows)

    # ---- events
    async def handle_message(self, event: Any) -> None:
        try:
            if not getattr(event, "is_private", False) or int(event.sender_id) != self.owner_id:
                return                                   # strangers are ignored silently
            text = (event.raw_text or "").strip()
            if not text:
                return
            if text.split("@")[0] in ("/start", "/panel", "/menu"):
                self.repo.set_state("panel_chat", "1")
                t, rows = await self.menu()
                await event.respond(t, buttons=self.to_buttons(rows))
                return
            reply = await self.router.handle(text)
            await event.respond(truncate(reply, 4000), buttons=self.to_buttons(BACK))
            await self._maybe_stop()
        except Exception as e:
            log.error("panel message failed: %s", type(e).__name__)

    async def handle_callback(self, event: Any) -> None:
        try:
            if int(event.sender_id) != self.owner_id:
                return
            data = event.data.decode() if isinstance(event.data, bytes) else str(event.data)
            try:
                await event.answer()
            except Exception:
                pass
            kind, _, arg = data.partition(":")
            r = self.router
            if data == "m:menu":
                await self._show_menu(event)
            elif data in ("c:pause", "c:resume"):
                await r.handle("/az" + arg)
                await self._show_menu(event)
            elif data == "c:mode":
                await r.handle("/azmode " + ("control" if r.mode() == "chat" else "chat"))
                await self._show_menu(event)
            elif data == "c:appr":
                nxt = {"auto": "smart", "smart": "strict", "strict": "auto"}[r.approval_mode()]
                await r.handle("/azapproval " + nxt)
                await self._show_menu(event)
            elif data in ("c:status", "c:backup"):
                await self._edit(event, await r.handle("/az" + arg), BACK)
            elif data == "c:stop":
                await self._edit(event, "🛑 Aizere to'liq to'xtatilsinmi? (qayta ishga tushirgach /azresume kerak)",
                                 [[("Ha, to'xtat", "c:stopyes"), ("Bekor", "m:menu")]])
            elif data == "c:stopyes":
                await r.handle("/azstop")
                await self._edit(event, "🛑 To'xtatildi.", [])
                await self._maybe_stop()
            elif data == "m:pending":
                await self._edit(event, *self._pending_view())
            elif data == "m:chats":
                await self._edit(event, *self._chats_view())
            elif data == "m:tasks":
                await self._edit(event, *self._tasks_view())
            elif data == "m:memory":
                await self._edit(event, *self._memory_view())
            elif data == "m:notes":
                await self._edit(event, *self._notes_view())
            elif kind in ("ap", "rj"):
                reply = await r.handle(f"/az{'approve' if kind == 'ap' else 'reject'} {int(arg)}")
                text, rows = self._pending_view()
                await self._edit(event, reply + "\n\n" + text, rows)
            elif kind in ("al", "dn"):
                await r.handle(f"/az{'allow' if kind == 'al' else 'deny'} {int(arg)}")
                await self._edit(event, *self._chats_view())
            elif kind in ("td", "tc"):
                await r.handle(f"/aztasks {'done' if kind == 'td' else 'cancel'} {int(arg)}")
                await self._edit(event, *self._tasks_view())
            elif kind == "md":
                await r.handle(f"/azmemory del {int(arg)}")
                await self._edit(event, *self._memory_view())
            elif kind == "nd":
                await r.handle(f"/aznote del {int(arg)}")
                await self._edit(event, *self._notes_view())
        except Exception as e:
            log.error("panel callback failed: %s", type(e).__name__)

    async def _maybe_stop(self) -> None:
        if self.router.stop_requested and self.on_stop:
            await self.on_stop()

    # ---- outbound (approval requests etc.)
    async def notify(self, text: str, pending_id: Optional[int] = None) -> bool:
        if self.client is None or self.repo.get_state("panel_chat") != "1":
            return False
        rows = ([[(f"✅ Tasdiqlash #{pending_id}", f"ap:{pending_id}"),
                  (f"❌ Rad #{pending_id}", f"rj:{pending_id}")]] if pending_id else None)
        try:
            await self.client.send_message(self.owner_id, text[:4000],
                                           buttons=self.to_buttons(rows) if rows else None)
            return True
        except Exception as e:
            log.error("panel notify failed: %s", type(e).__name__)
            return False

# ===== userbot/client =====
"""Telethon userbot glue. Event handling is isolated in UserbotApp.handle_event (mock-testable)."""

import asyncio
import logging
from typing import Any


log = logging.getLogger("aizere.userbot")


class UserbotApp:
    def __init__(self, settings: Settings, client: Any, container: Container | None = None):
        self.settings, self.client = settings, client
        self.c = container or build(settings, self.send)
        self.panel: PanelBot | None = None
        self._retry: dict[int, asyncio.Task] = {}
        self._attempts: dict[int, int] = {}
        self._sleep = asyncio.sleep

    async def send(self, chat_id: int, text: str) -> None:
        await self.client.send_message(chat_id, text[:4000])

    async def verify_session(self) -> None:
        """Owner must match the session account, else refuse to start."""
        me = await self.client.get_me()
        if me is None or int(me.id) != self.settings.owner_id:
            raise SystemExit("Session egasi OWNER_TELEGRAM_ID bilan mos emas. To'xtatildi.")
        if self.c.repo.get_state("initialized") is None:
            self.c.guard.pause()                      # first start: PAUSED
            self.c.repo.set_state("initialized", "1")
        log.info("Session tekshirildi. Holat: %s", "PAUSED" if self.c.guard.is_paused() else "ACTIVE")

    async def handle_event(self, event: Any) -> None:
        try:
            if not getattr(event, "is_private", False):
                return                                       # groups/channels ignored
            text = (getattr(event, "raw_text", "") or "").strip()
            if event.out:
                if event.chat_id == self.settings.owner_id and text:   # Saved Messages only
                    await self._owner_message(event, text)
                return                                       # owner's other outgoing msgs ignored
            sender = await event.get_sender()
            if sender is None or getattr(sender, "bot", False) or self.c.guard.is_owner(sender.id):
                return
            if not text:
                return
            name = " ".join(filter(None, [getattr(sender, "first_name", None),
                                          getattr(sender, "last_name", None)])) or ""
            out = await self.c.service.handle_incoming(event.chat_id, event.id, text, name)
            await self._deliver(event.chat_id, out)
        except Exception as e:
            log.error("event handling failed: %s", type(e).__name__)
            self.c.repo.log("ERROR", "event_failed", type(e).__name__)

    async def _deliver(self, chat_id: int, out: Any) -> None:
        if out.reply:
            self._attempts.pop(chat_id, None)
            try:
                await self.send(chat_id, out.reply)
            except Exception as e:
                self.c.repo.log("ERROR", "send_failed", type(e).__name__)
        if out.notify:
            await self._notify_owner(out.notify, out.pending_id)
        if out.retry_after:
            self._schedule(chat_id, out.retry_after)

    def _schedule(self, chat_id: int, delay: int) -> None:
        """Unanswered messages are never dropped: retry after cooldown / transient error."""
        task = self._retry.get(chat_id)
        if task is not None and not task.done():
            return
        if self._attempts.get(chat_id, 0) >= 5:
            self.c.repo.log("ERROR", "retry_gave_up", str(chat_id))
            return
        self._attempts[chat_id] = self._attempts.get(chat_id, 0) + 1
        self._retry[chat_id] = asyncio.get_running_loop().create_task(self._retry_later(chat_id, delay))

    async def _retry_later(self, chat_id: int, delay: int) -> None:
        try:
            await self._sleep(delay + 1)
            await self._deliver(chat_id, await self.c.service.handle_backlog(chat_id))
        except Exception as e:
            log.error("retry failed: %s", type(e).__name__)

    async def _notify_owner(self, text: str, pending_id: int | None = None) -> None:
        if self.panel is not None and await self.panel.notify(text, pending_id):
            return                                       # delivered with buttons via the panel bot
        try:
            await self.client.send_message("me", text[:4000])
        except Exception as e:
            log.error("owner notify failed: %s", type(e).__name__)

    async def _owner_message(self, event: Any, text: str) -> None:
        reply = await self.c.router.handle(text)
        if reply:
            await self.client.send_message("me", reply[:4000])
        if self.c.router.stop_requested:
            await self.client.disconnect()


def run(settings: Settings) -> None:                    # pragma: no cover (needs real Telegram)
    import asyncio
    from telethon import TelegramClient, events          # lazy import
    from telethon.sessions import StringSession

    async def main() -> None:
        client = TelegramClient(StringSession(settings.session), settings.api_id, settings.api_hash)
        await client.connect()
        if not await client.is_user_authorized():
            raise SystemExit("Session yaroqsiz. scripts/generate_session.py bilan yangisini yarating.")
        app = UserbotApp(settings, client)
        await app.verify_session()
        client.add_event_handler(app.handle_event, events.NewMessage())
        bot = None
        if settings.bot_token:
            try:
                bot = TelegramClient(StringSession(), settings.api_id, settings.api_hash)
                await bot.start(bot_token=settings.bot_token)

                async def stop_all() -> None:
                    await client.disconnect()
                    await bot.disconnect()

                panel = PanelBot(app.c.router, app.c.repo, settings.owner_id, on_stop=stop_all)
                panel.client = bot
                app.panel = panel
                bot.add_event_handler(panel.handle_message, events.NewMessage(incoming=True))
                bot.add_event_handler(panel.handle_callback, events.CallbackQuery())
                log.info("Panel bot yoqildi. Botga /start yuboring.")
            except Exception as e:
                log.error("Panel bot ishga tushmadi: %s", type(e).__name__)
                bot = None
        log.info("AIZERE ishga tushdi.")
        await client.run_until_disconnected()
        if bot is not None:
            await bot.disconnect()

    asyncio.run(main())


# ============================ ENTRY POINT ============================
def _generate_session() -> None:
    import getpass
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    async def go() -> None:
        api_id = int(input("TELEGRAM_API_ID: ").strip())
        api_hash = getpass.getpass("TELEGRAM_API_HASH (yashirin): ").strip()
        async with TelegramClient(StringSession(), api_id, api_hash) as client:
            me = await client.get_me()
            print(f"\nOWNER_TELEGRAM_ID={me.id}")
            print("TELEGRAM_SESSION=" + client.session.save())
            print("\nBularni .env ga ko'chiring. Sessionni hech kimga bermang.")

    asyncio.run(go())


def main() -> int:
    import sys
    if "--session" in sys.argv:
        _generate_session()
        return 0
    settings = Settings.load(".env")
    setup_logging(settings.log_level)
    problems = settings.problems()
    if problems:
        print("Konfiguratsiya xatolari (.env):")
        for p in problems:
            print(" -", p)
        return 2
    run(settings)
    return 0


# ===== RENDER / GUNICORN =====
import os
import threading

_started = False
_lock = threading.Lock()

def _start_bot():
    global _started
    with _lock:
        if _started:
            return
        _started = True
    settings = Settings.load(".env")
    setup_logging(settings.log_level)
    problems = settings.problems()
    if problems:
        print("Konfiguratsiya xatolari:", problems, flush=True)
        return
    print("AIZERE bot ishga tushmoqda...", flush=True)
    run(settings)

def app(environ, start_response):
    # Render portni tekshirganda botni ishga tushiramiz
    if not _started:
        threading.Thread(target=_start_bot, daemon=True).start()
    start_response("200 OK", [("Content-Type", "text/plain")])
    return [b"AIZERE ishlayapti"]

if __name__ == "__main__":
    import sys
    if "--session" in sys.argv:
        _generate_session()
    else:
        _start_bot()
