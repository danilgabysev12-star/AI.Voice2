"""Database layer: SQLite by default, PostgreSQL when DATABASE_URL is set."""
from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any, AsyncIterator

import aiosqlite

from .catalog import SUPPORT_SYSTEM_PROMPT, CALL_SYSTEM_PROMPT
from .config import settings

try:  # optional dependency: needed only for PostgreSQL
    import asyncpg
except ImportError:  # pragma: no cover
    asyncpg = None

log = logging.getLogger("dvoice.db")
CATALOG_VERSION = "aivoice-2026-12-v8"


class IntegrityError(Exception):
    """Backend-neutral unique/constraint violation."""


class _Cursor:
    def __init__(self, rows: list[Any] | None = None, lastrowid: int | str = 0):
        self._rows = rows or []
        self.lastrowid = lastrowid

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return list(self._rows)

    async def close(self) -> None:
        self._rows = []


class SQLiteConnection:
    def __init__(self, raw: aiosqlite.Connection):
        self.raw = raw

    async def execute(self, sql: str, params: tuple[Any, ...] = ()):
        try:
            cursor = await self.raw.execute(sql, params)
        except aiosqlite.IntegrityError as exc:
            raise IntegrityError(str(exc)) from exc
        return cursor

    async def commit(self) -> None:
        await self.raw.commit()

    async def rollback(self) -> None:
        await self.raw.rollback()

    async def close(self) -> None:
        await self.raw.close()

    @property
    def in_transaction(self) -> bool:
        return bool(self.raw.in_transaction)


def _pg_sql(sql: str) -> str:
    counter = 0

    def repl(_match):
        nonlocal counter
        counter += 1
        return f"${counter}"

    return re.sub(r"\?", repl, sql)


class PGConnection:
    def __init__(self, raw):
        self.raw = raw
        self._tx = None

    async def execute(self, sql: str, params: tuple[Any, ...] = ()):
        statement = sql.strip()
        if statement.upper() in {"BEGIN IMMEDIATE", "BEGIN"}:
            self._tx = self.raw.transaction()
            await self._tx.start()
            return _Cursor()
        translated = _pg_sql(statement)
        upper = translated.upper()
        if upper.startswith("INSERT") and "RETURNING" not in upper and "INTO SETTINGS" not in upper:
            translated = f"{translated} RETURNING id"
        try:
            if upper.startswith(("SELECT", "WITH", "INSERT", "UPDATE", "DELETE")):
                rows = await self.raw.fetch(translated, *params)
                first = dict(rows[0]) if rows else {}
                return _Cursor(list(rows), first.get("id", 0))
            await self.raw.execute(translated, *params)
            return _Cursor()
        except Exception as exc:  # asyncpg exceptions are optional imports
            name = type(exc).__name__
            if "Violation" in name or name in {"IntegrityError", "UniqueViolationError"}:
                raise IntegrityError(str(exc)) from exc
            raise

    async def commit(self) -> None:
        if self._tx is not None:
            await self._tx.commit()
            self._tx = None

    async def rollback(self) -> None:
        if self._tx is not None:
            await self._tx.rollback()
            self._tx = None

    async def close(self) -> None:
        await self.raw.close()

    @property
    def in_transaction(self) -> bool:
        return self._tx is not None


SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    phone         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'USER' CHECK (role IN ('USER','SUPER_ADMIN')),
    display_name  TEXT NOT NULL DEFAULT '',
    is_active     INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    is_banned     INTEGER NOT NULL DEFAULT 0 CHECK (is_banned IN (0,1)),
    ban_reason    TEXT,
    token_version INTEGER NOT NULL DEFAULT 1,
    settings_json TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS phone_verifications (
    id            TEXT PRIMARY KEY,
    phone         TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    display_name  TEXT NOT NULL DEFAULT '',
    provider      TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','code_sent','blocked','verified','expired','failed')),
    code_hash     TEXT NOT NULL DEFAULT '',
    attempts      INTEGER NOT NULL DEFAULT 0,
    telegram_chat_id TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    sent_at       TEXT,
    consumed_at   TEXT
);
CREATE TABLE IF NOT EXISTS devices (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    ip          TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    UNIQUE (user_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS trial_claims (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    phone       TEXT NOT NULL UNIQUE,
    device_fp   TEXT NOT NULL UNIQUE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    ip          TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS calls (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL CHECK (kind IN ('webrtc_demo','sip')),
    mode         TEXT NOT NULL DEFAULT 'text',
    status       TEXT NOT NULL DEFAULT 'in_progress'
                 CHECK (status IN ('in_progress','completed','failed')),
    is_trial     INTEGER NOT NULL DEFAULT 0 CHECK (is_trial IN (0,1)),
    transcript   TEXT NOT NULL DEFAULT '[]',
    duration_sec INTEGER NOT NULL DEFAULT 0,
    started_at   TEXT NOT NULL,
    ended_at     TEXT,
    model        TEXT NOT NULL DEFAULT '',
    phone        TEXT NOT NULL DEFAULT '',
    outcome      TEXT NOT NULL DEFAULT '',
    summary      TEXT NOT NULL DEFAULT '',
    line_no      INTEGER NOT NULL DEFAULT 0,
    plan_id      TEXT NOT NULL DEFAULT '',
    tags         TEXT NOT NULL DEFAULT '',
    ab_variant   TEXT NOT NULL DEFAULT '',
    lang         TEXT NOT NULL DEFAULT 'ru',
    needs_human  INTEGER NOT NULL DEFAULT 0,
    is_demo      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS orders (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id     TEXT NOT NULL UNIQUE,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    service_id    TEXT NOT NULL,
    service_title TEXT NOT NULL,
    amount        INTEGER NOT NULL CHECK (amount >= 0),
    quantity      INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1 AND quantity <= 25),
    bank          TEXT NOT NULL DEFAULT '',
    comment       TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','submitted','confirmed','rejected')),
    created_at    TEXT NOT NULL,
    submitted_at  TEXT,
    reviewed_at   TEXT,
    reviewed_by   INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS subscriptions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    service_id    TEXT NOT NULL,
    order_id      INTEGER REFERENCES orders(id),
    minutes_total INTEGER NOT NULL DEFAULT 0,
    minutes_left  INTEGER NOT NULL DEFAULT 0,
    active        INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS support_messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    user_id    INTEGER,
    role       TEXT NOT NULL CHECK (role IN ('user','assistant')),
    content    TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT 'ai',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id   INTEGER,
    action     TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT '',
    ip         TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mockups (
    id            TEXT PRIMARY KEY,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title         TEXT NOT NULL,
    business_name TEXT NOT NULL,
    niche         TEXT NOT NULL,
    accent        TEXT NOT NULL,
    html          TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vip_projects (
    id         TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,
    title      TEXT NOT NULL,
    brief      TEXT NOT NULL DEFAULT '',
    html       TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS voice_profiles (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lang           TEXT NOT NULL DEFAULT 'ru',
    gender         TEXT NOT NULL DEFAULT 'male',
    style          TEXT NOT NULL DEFAULT 'live',
    reference_path TEXT NOT NULL DEFAULT '',
    reference_name TEXT NOT NULL DEFAULT '',
    analysis_json  TEXT NOT NULL DEFAULT '',
    rate           TEXT NOT NULL DEFAULT '',
    pitch          TEXT NOT NULL DEFAULT '',
    speed          REAL NOT NULL DEFAULT 1.0,
    instructions   TEXT NOT NULL DEFAULT '',
    clone_voice_id TEXT NOT NULL DEFAULT '',
    updated_at     TEXT NOT NULL DEFAULT '',
    UNIQUE(user_id, lang, gender)
);
CREATE INDEX IF NOT EXISTS idx_calls_user ON calls(user_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status, created_at);
CREATE INDEX IF NOT EXISTS idx_support_session ON support_messages(session_id, id);
CREATE INDEX IF NOT EXISTS idx_subs_user ON subscriptions(user_id, active);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_mockups_user ON mockups(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_vip_user ON vip_projects(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_calls_started ON calls(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_trial_ip ON trial_claims(ip, created_at);
CREATE INDEX IF NOT EXISTS idx_verify_phone ON phone_verifications(phone, created_at DESC);
CREATE TABLE IF NOT EXISTS demo_sites (
    id            TEXT PRIMARY KEY,
    slug          TEXT NOT NULL UNIQUE,
    provider      TEXT NOT NULL DEFAULT 'render',
    public_url    TEXT NOT NULL DEFAULT '',
    title         TEXT NOT NULL DEFAULT '',
    html          TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
"""

POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            BIGSERIAL PRIMARY KEY,
    phone         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'USER' CHECK (role IN ('USER','SUPER_ADMIN')),
    display_name  TEXT NOT NULL DEFAULT '',
    is_active     INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    is_banned     INTEGER NOT NULL DEFAULT 0 CHECK (is_banned IN (0,1)),
    ban_reason    TEXT,
    token_version INTEGER NOT NULL DEFAULT 1,
    settings_json TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS phone_verifications (
    id            TEXT PRIMARY KEY,
    phone         TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    display_name  TEXT NOT NULL DEFAULT '',
    provider      TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','code_sent','blocked','verified','expired','failed')),
    code_hash     TEXT NOT NULL DEFAULT '',
    attempts      INTEGER NOT NULL DEFAULT 0,
    telegram_chat_id TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    sent_at       TEXT,
    consumed_at   TEXT
);
CREATE TABLE IF NOT EXISTS devices (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    ip          TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    UNIQUE (user_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS trial_claims (
    id          BIGSERIAL PRIMARY KEY,
    phone       TEXT NOT NULL UNIQUE,
    device_fp   TEXT NOT NULL UNIQUE,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    ip          TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS calls (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL CHECK (kind IN ('webrtc_demo','sip')),
    mode         TEXT NOT NULL DEFAULT 'text',
    status       TEXT NOT NULL DEFAULT 'in_progress'
                 CHECK (status IN ('in_progress','completed','failed')),
    is_trial     INTEGER NOT NULL DEFAULT 0 CHECK (is_trial IN (0,1)),
    transcript   TEXT NOT NULL DEFAULT '[]',
    duration_sec INTEGER NOT NULL DEFAULT 0,
    started_at   TEXT NOT NULL,
    ended_at     TEXT,
    model        TEXT NOT NULL DEFAULT '',
    phone        TEXT NOT NULL DEFAULT '',
    outcome      TEXT NOT NULL DEFAULT '',
    summary      TEXT NOT NULL DEFAULT '',
    line_no      INTEGER NOT NULL DEFAULT 0,
    plan_id      TEXT NOT NULL DEFAULT '',
    tags         TEXT NOT NULL DEFAULT '',
    ab_variant   TEXT NOT NULL DEFAULT '',
    lang         TEXT NOT NULL DEFAULT 'ru',
    needs_human  INTEGER NOT NULL DEFAULT 0,
    is_demo      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS orders (
    id            BIGSERIAL PRIMARY KEY,
    public_id     TEXT NOT NULL UNIQUE,
    user_id       BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    service_id    TEXT NOT NULL,
    service_title TEXT NOT NULL,
    amount        INTEGER NOT NULL CHECK (amount >= 0),
    quantity      INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1 AND quantity <= 25),
    bank          TEXT NOT NULL DEFAULT '',
    comment       TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','submitted','confirmed','rejected')),
    created_at    TEXT NOT NULL,
    submitted_at  TEXT,
    reviewed_at   TEXT,
    reviewed_by   BIGINT REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS subscriptions (
    id            BIGSERIAL PRIMARY KEY,
    user_id       BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    service_id    TEXT NOT NULL,
    order_id      BIGINT REFERENCES orders(id),
    minutes_total INTEGER NOT NULL DEFAULT 0,
    minutes_left  INTEGER NOT NULL DEFAULT 0,
    active        INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS support_messages (
    id         BIGSERIAL PRIMARY KEY,
    session_id TEXT NOT NULL,
    user_id    BIGINT,
    role       TEXT NOT NULL CHECK (role IN ('user','assistant')),
    content    TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT 'ai',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id         BIGSERIAL PRIMARY KEY,
    actor_id   BIGINT,
    action     TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT '',
    ip         TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mockups (
    id            TEXT PRIMARY KEY,
    user_id       BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title         TEXT NOT NULL,
    business_name TEXT NOT NULL,
    niche         TEXT NOT NULL,
    accent        TEXT NOT NULL,
    html          TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vip_projects (
    id         TEXT PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,
    title      TEXT NOT NULL,
    brief      TEXT NOT NULL DEFAULT '',
    html       TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS voice_profiles (
    id             BIGSERIAL PRIMARY KEY,
    user_id        BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lang           TEXT NOT NULL DEFAULT 'ru',
    gender         TEXT NOT NULL DEFAULT 'male',
    style          TEXT NOT NULL DEFAULT 'live',
    reference_path TEXT NOT NULL DEFAULT '',
    reference_name TEXT NOT NULL DEFAULT '',
    analysis_json  TEXT NOT NULL DEFAULT '',
    rate           TEXT NOT NULL DEFAULT '',
    pitch          TEXT NOT NULL DEFAULT '',
    speed          REAL NOT NULL DEFAULT 1.0,
    instructions   TEXT NOT NULL DEFAULT '',
    clone_voice_id TEXT NOT NULL DEFAULT '',
    updated_at     TEXT NOT NULL DEFAULT '',
    UNIQUE(user_id, lang, gender)
);
CREATE INDEX IF NOT EXISTS idx_calls_user ON calls(user_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status, created_at);
CREATE INDEX IF NOT EXISTS idx_support_session ON support_messages(session_id, id);
CREATE INDEX IF NOT EXISTS idx_subs_user ON subscriptions(user_id, active);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_mockups_user ON mockups(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_vip_user ON vip_projects(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_calls_started ON calls(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_trial_ip ON trial_claims(ip, created_at);
CREATE INDEX IF NOT EXISTS idx_verify_phone ON phone_verifications(phone, created_at DESC);
CREATE TABLE IF NOT EXISTS demo_sites (
    id            TEXT PRIMARY KEY,
    slug          TEXT NOT NULL UNIQUE,
    provider      TEXT NOT NULL DEFAULT 'render',
    public_url    TEXT NOT NULL DEFAULT '',
    title         TEXT NOT NULL DEFAULT '',
    html          TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
"""


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


async def get_db() -> AsyncIterator[Any]:
    if settings.is_postgres:
        if asyncpg is None:
            raise RuntimeError("DATABASE_URL задан, но пакет asyncpg не установлен")
        raw = await asyncpg.connect(settings.database_dsn)
        db = PGConnection(raw)
    else:
        raw = await aiosqlite.connect(settings.db_path, timeout=15)
        raw.row_factory = aiosqlite.Row
        await raw.execute("PRAGMA foreign_keys = ON")
        await raw.execute("PRAGMA busy_timeout = 10000")
        db = SQLiteConnection(raw)
    try:
        yield db
    finally:
        await db.close()


async def _init_sqlite() -> None:
    async with aiosqlite.connect(settings.db_path, timeout=15) as raw:
        raw.row_factory = aiosqlite.Row
        await raw.execute("PRAGMA journal_mode = WAL")
        await raw.execute("PRAGMA foreign_keys = ON")
        await raw.executescript(SQLITE_SCHEMA)
        for table, column, ddl in (
            ("users", "is_banned", "ALTER TABLE users ADD COLUMN is_banned INTEGER NOT NULL DEFAULT 0"),
            ("users", "ban_reason", "ALTER TABLE users ADD COLUMN ban_reason TEXT"),
            (
                "users",
                "token_version",
                "ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 1",
            ),
            ("users", "settings_json", "ALTER TABLE users ADD COLUMN settings_json TEXT NOT NULL DEFAULT ''"),
            ("orders", "quantity", "ALTER TABLE orders ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1"),
            ("calls", "model", "ALTER TABLE calls ADD COLUMN model TEXT NOT NULL DEFAULT ''"),
            ("calls", "phone", "ALTER TABLE calls ADD COLUMN phone TEXT NOT NULL DEFAULT ''"),
            ("calls", "outcome", "ALTER TABLE calls ADD COLUMN outcome TEXT NOT NULL DEFAULT ''"),
            ("calls", "summary", "ALTER TABLE calls ADD COLUMN summary TEXT NOT NULL DEFAULT ''"),
            ("calls", "line_no", "ALTER TABLE calls ADD COLUMN line_no INTEGER NOT NULL DEFAULT 0"),
            ("calls", "plan_id", "ALTER TABLE calls ADD COLUMN plan_id TEXT NOT NULL DEFAULT ''"),
            ("calls", "tags", "ALTER TABLE calls ADD COLUMN tags TEXT NOT NULL DEFAULT ''"),
            ("calls", "ab_variant", "ALTER TABLE calls ADD COLUMN ab_variant TEXT NOT NULL DEFAULT ''"),
            ("calls", "lang", "ALTER TABLE calls ADD COLUMN lang TEXT NOT NULL DEFAULT 'ru'"),
            ("calls", "needs_human", "ALTER TABLE calls ADD COLUMN needs_human INTEGER NOT NULL DEFAULT 0"),
            ("calls", "is_demo", "ALTER TABLE calls ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0"),
        ):
            cursor = await raw.execute(f"PRAGMA table_info({table})")
            columns = {row["name"] for row in await cursor.fetchall()}
            await cursor.close()
            if column not in columns:
                await raw.execute(ddl)
        await _migrate_voice_profiles_sqlite(raw)
        await _seed_prompts(raw)
        await raw.commit()


async def _migrate_voice_profiles_sqlite(raw) -> None:
    """Rebuild ``voice_profiles`` from one row per user to four (lang, gender)
    slots, preserving any previously uploaded reference.

    The old schema had ``user_id INTEGER NOT NULL UNIQUE``, which allowed a
    single clone per account. SQLite cannot drop a UNIQUE constraint in place,
    so the table is recreated with ``UNIQUE(user_id, lang, gender)`` and the
    existing rows are carried over as the ``(ru, male)`` slot.
    """
    cursor = await raw.execute("PRAGMA table_info(voice_profiles)")
    columns = {row["name"] for row in await cursor.fetchall()}
    await cursor.close()
    if "lang" in columns and "gender" in columns:
        return  # already migrated
    await raw.execute("ALTER TABLE voice_profiles RENAME TO voice_profiles_old")
    await raw.execute(
        """
        CREATE TABLE voice_profiles (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            lang           TEXT NOT NULL DEFAULT 'ru',
            gender         TEXT NOT NULL DEFAULT 'male',
            style          TEXT NOT NULL DEFAULT 'live',
            reference_path TEXT NOT NULL DEFAULT '',
            reference_name TEXT NOT NULL DEFAULT '',
            analysis_json  TEXT NOT NULL DEFAULT '',
            rate           TEXT NOT NULL DEFAULT '',
            pitch          TEXT NOT NULL DEFAULT '',
            speed          REAL NOT NULL DEFAULT 1.0,
            instructions   TEXT NOT NULL DEFAULT '',
            clone_voice_id TEXT NOT NULL DEFAULT '',
            updated_at     TEXT NOT NULL DEFAULT '',
            UNIQUE(user_id, lang, gender)
        )
        """
    )
    await raw.execute(
        """
        INSERT INTO voice_profiles(
            user_id, lang, gender, style, reference_path, reference_name,
            analysis_json, rate, pitch, speed, instructions, clone_voice_id, updated_at
        )
        SELECT user_id, 'ru', 'male', style, reference_path, reference_name,
            analysis_json, rate, pitch, speed, instructions, clone_voice_id, updated_at
        FROM voice_profiles_old
        """
    )
    await raw.execute("DROP TABLE voice_profiles_old")


async def _init_postgres() -> None:
    if asyncpg is None:
        raise RuntimeError("DATABASE_URL задан, но пакет asyncpg не установлен")
    raw = await asyncpg.connect(settings.database_dsn)
    try:
        for statement in POSTGRES_SCHEMA.split(";\n"):
            if statement.strip():
                await raw.execute(statement)
        await raw.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS quantity INTEGER NOT NULL DEFAULT 1")
        await raw.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_banned INTEGER NOT NULL DEFAULT 0")
        await raw.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS ban_reason TEXT")
        # Session version: bumping it revokes every JWT of that user at once.
        await raw.execute(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS token_version INTEGER DEFAULT 1"
        )
        await raw.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS settings_json TEXT NOT NULL DEFAULT ''")
        await raw.execute("ALTER TABLE calls ADD COLUMN IF NOT EXISTS model TEXT NOT NULL DEFAULT ''")
        await raw.execute("ALTER TABLE calls ADD COLUMN IF NOT EXISTS phone TEXT NOT NULL DEFAULT ''")
        await raw.execute("ALTER TABLE calls ADD COLUMN IF NOT EXISTS outcome TEXT NOT NULL DEFAULT ''")
        await raw.execute("ALTER TABLE calls ADD COLUMN IF NOT EXISTS summary TEXT NOT NULL DEFAULT ''")
        await raw.execute("ALTER TABLE calls ADD COLUMN IF NOT EXISTS line_no INTEGER NOT NULL DEFAULT 0")
        await raw.execute("ALTER TABLE calls ADD COLUMN IF NOT EXISTS plan_id TEXT NOT NULL DEFAULT ''")
        await raw.execute("ALTER TABLE calls ADD COLUMN IF NOT EXISTS tags TEXT NOT NULL DEFAULT ''")
        await raw.execute("ALTER TABLE calls ADD COLUMN IF NOT EXISTS ab_variant TEXT NOT NULL DEFAULT ''")
        await raw.execute("ALTER TABLE calls ADD COLUMN IF NOT EXISTS lang TEXT NOT NULL DEFAULT 'ru'")
        await raw.execute("ALTER TABLE calls ADD COLUMN IF NOT EXISTS needs_human INTEGER NOT NULL DEFAULT 0")
        await raw.execute("ALTER TABLE calls ADD COLUMN IF NOT EXISTS is_demo INTEGER NOT NULL DEFAULT 0")
        # voice_profiles: one row per (lang, gender) slot instead of one per user.
        await raw.execute("ALTER TABLE voice_profiles ADD COLUMN IF NOT EXISTS lang TEXT NOT NULL DEFAULT 'ru'")
        await raw.execute("ALTER TABLE voice_profiles ADD COLUMN IF NOT EXISTS gender TEXT NOT NULL DEFAULT 'male'")
        await raw.execute("ALTER TABLE voice_profiles DROP CONSTRAINT IF EXISTS voice_profiles_user_id_key")
        await raw.execute(
            """
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint WHERE conname = 'voice_profiles_lang_gender_key'
                ) THEN
                    ALTER TABLE voice_profiles
                        ADD CONSTRAINT voice_profiles_lang_gender_key UNIQUE(user_id, lang, gender);
                END IF;
            END $$;
            """
        )
        row = await raw.fetchrow("SELECT value FROM settings WHERE key = 'catalog_version'")
        if row is None or row["value"] != CATALOG_VERSION:
            await raw.execute(
                "INSERT INTO settings(key, value) VALUES ('support_prompt', $1) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                SUPPORT_SYSTEM_PROMPT,
            )
            await raw.execute(
                "INSERT INTO settings(key, value) VALUES ('call_prompt', $1) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                CALL_SYSTEM_PROMPT,
            )
            await raw.execute(
                "INSERT INTO settings(key, value) VALUES ('catalog_version', $1) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                CATALOG_VERSION,
            )
    finally:
        await raw.close()


async def _seed_prompts(raw) -> None:
    cursor = await raw.execute("SELECT value FROM settings WHERE key = 'catalog_version'")
    row = await cursor.fetchone()
    await cursor.close()
    if row is not None and row["value"] == CATALOG_VERSION:
        return
    cursor = await raw.execute(
        "INSERT INTO settings(key, value) VALUES ('support_prompt', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SUPPORT_SYSTEM_PROMPT,),
    )
    await cursor.close()
    cursor = await raw.execute(
        "INSERT INTO settings(key, value) VALUES ('call_prompt', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (CALL_SYSTEM_PROMPT,),
    )
    await cursor.close()
    cursor = await raw.execute(
        "INSERT INTO settings(key, value) VALUES ('catalog_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (CATALOG_VERSION,),
    )
    await cursor.close()


async def init_db() -> None:
    if settings.is_postgres:
        await _init_postgres()
    else:
        await _init_sqlite()
    log.info("database backend: %s", "postgresql" if settings.is_postgres else "sqlite")
    # A container filesystem is ephemeral: SQLite inside it is recreated empty
    # on every restart/deploy, which silently wipes accounts and settings_json.
    # Postgres (DATABASE_URL -> Neon) or a mounted persistent DATA_DIR is the
    # only durable setup, so say it loudly instead of failing quietly.
    if not settings.is_postgres:
        if settings.is_production:
            log.warning(
                "SQLite в production: %s. Файловая система контейнера Render "
                "эфемерна — задайте DATABASE_URL (Neon/Postgres) или смонтируйте "
                "постоянный диск и укажите его в DATA_DIR, иначе аккаунты, "
                "settings_json и демо-сайты исчезнут при перезапуске.",
                settings.db_path,
            )
        else:
            log.info("SQLite: %s (persistent local file)", settings.db_path)


async def fetchone(db, sql: str, params: tuple[Any, ...] = ()) -> Any | None:
    cursor = await db.execute(sql, params)
    try:
        return await cursor.fetchone()
    finally:
        await cursor.close()


async def fetchall(db, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
    cursor = await db.execute(sql, params)
    try:
        return list(await cursor.fetchall())
    finally:
        await cursor.close()


async def execute(db, sql: str, params: tuple[Any, ...] = ()) -> int:
    cursor = await db.execute(sql, params)
    await db.commit()
    try:
        return cursor.lastrowid or 0
    finally:
        await cursor.close()


async def get_setting(db, key: str, default: str = "") -> str:
    row = await fetchone(db, "SELECT value FROM settings WHERE key = ?", (key,))
    return row["value"] if row else default


async def audit(
    db,
    actor_id: int | None,
    action: str,
    detail: str = "",
    ip: str = "",
) -> None:
    await execute(
        db,
        "INSERT INTO audit_log(actor_id, action, detail, ip, created_at) VALUES (?, ?, ?, ?, ?)",
        (actor_id, action[:80], detail[:500], ip[:64], utcnow()),
    )
