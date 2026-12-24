"""Database access: Supabase (Postgres) when SUPABASE_DB_URL is set, otherwise a local SQLite file.

The rest of the server writes the same SQL for both, with `?` placeholders.
"""

import logging
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv

from . import tracks

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

DATA_DIR = Path(os.environ.get("SINGLAB_DATA_DIR") or Path(__file__).resolve().parents[1] / "data").resolve()
STORAGE_DIR = DATA_DIR / "storage"
DB_PATH = DATA_DIR / "singlab.sqlite3"
SUPABASE_DB_URL = os.environ.get("SUPABASE_DB_URL", "").strip()
SUPABASE_DB_PASSWORD = os.environ.get("SUPABASE_DB_PASSWORD", "").strip()
# A schema of our own: Supabase's public web API serves only the `public` schema, so these tables are
# never reachable with the project's publishable key, and cannot clash with other tables in the project.
PG_SCHEMA = "singlab"
INTERRUPTED = "interrupted:"  # in the error of a job that a restart cut off, with how many times

log = logging.getLogger("uvicorn.error")
_pool = None
_pool_lock = threading.Lock()


class UniqueViolation(Exception):
    """A row with the same unique value already exists."""


# ---------- SQLite ----------

def _connect_sqlite() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def _sqlite_connection():
    conn = _connect_sqlite()
    try:
        yield conn
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        if "UNIQUE" in str(exc):
            raise UniqueViolation(str(exc)) from exc
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------- Supabase / Postgres ----------

class _PgConnection:
    """Gives a psycopg connection the small part of the sqlite3 interface used by the server."""

    def __init__(self, raw):
        self._raw = raw

    def execute(self, sql: str, params=()):
        if params:
            return self._raw.execute(sql.replace("%", "%%").replace("?", "%s"), params)
        return self._raw.execute(sql)


def _conninfo() -> str:
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    options = conninfo_to_dict(SUPABASE_DB_URL)
    if SUPABASE_DB_PASSWORD:  # kept apart, so a password with special characters needs no URL encoding
        options["password"] = SUPABASE_DB_PASSWORD
    options.setdefault("sslmode", "require")
    options.setdefault("connect_timeout", 10)
    return make_conninfo(**options)


def _get_pool():
    global _pool
    with _pool_lock:
        if _pool is None:
            import psycopg
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool

            conninfo = _conninfo()
            try:  # one plain connection first: its error says what is wrong, the pool's only says "timeout"
                psycopg.connect(conninfo).close()
            except psycopg.OperationalError as exc:
                raise RuntimeError("Cannot connect to Supabase. Check SUPABASE_DB_URL and SUPABASE_DB_PASSWORD "
                                   f"in backend/.env. {exc}") from exc
            # prepare_threshold=None: prepared statements do not work through Supabase's transaction pooler.
            _pool = ConnectionPool(conninfo, min_size=1, max_size=5, open=True, check=ConnectionPool.check_connection,
                                   kwargs={"row_factory": dict_row, "prepare_threshold": None})
        return _pool


@contextmanager
def _pg_connection():
    import psycopg

    try:
        with _get_pool().connection() as raw:  # commits, or rolls back on an exception
            # Per transaction, because a pooler may hand every transaction to a different session.
            raw.execute(f"SET LOCAL search_path TO {PG_SCHEMA}")
            yield _PgConnection(raw)
    except psycopg.errors.UniqueViolation as exc:
        raise UniqueViolation(str(exc)) from exc


def connection():
    return _pg_connection() if SUPABASE_DB_URL else _sqlite_connection()


# ---------- schema ----------

TABLES = ("users", "sessions", "projects", "assets", "jobs", "tracks")

SCHEMA = """
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        username_key TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS sessions_user_idx ON sessions(user_id);
    CREATE TABLE IF NOT EXISTS projects (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS assets (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        original_name TEXT NOT NULL,
        stored_name TEXT NOT NULL,
        content_type TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        duration_seconds DOUBLE PRECISION,
        sample_rate INTEGER,
        channels INTEGER,
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS assets_project_idx ON assets(project_id);
    CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        status TEXT NOT NULL,
        progress DOUBLE PRECISION NOT NULL DEFAULT 0,
        error TEXT,
        result_json TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS jobs_project_idx ON jobs(project_id);
    CREATE TABLE IF NOT EXISTS tracks (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        role TEXT NOT NULL,
        volume DOUBLE PRECISION NOT NULL DEFAULT 1,
        pan DOUBLE PRECISION NOT NULL DEFAULT 0,
        muted INTEGER NOT NULL DEFAULT 0,
        tune INTEGER NOT NULL DEFAULT 1,
        guest INTEGER NOT NULL DEFAULT 0,
        sort_order INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS tracks_project_idx ON tracks(project_id);
"""


def _add_column(conn, table: str, column: str, definition: str) -> None:
    if SUPABASE_DB_URL:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}")
        return
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _create_tables(conn) -> None:
    if SUPABASE_DB_URL:
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {PG_SCHEMA}")
        conn.execute(SCHEMA)
    else:
        conn.executescript(SCHEMA)
    # Migrations for databases created by earlier versions.
    _add_column(conn, "projects", "status", "TEXT NOT NULL DEFAULT 'draft'")
    _add_column(conn, "projects", "analysis_json", "TEXT")
    _add_column(conn, "projects", "settings_json", "TEXT")
    _add_column(conn, "projects", "user_id", "TEXT REFERENCES users(id) ON DELETE CASCADE")
    _add_column(conn, "assets", "meta_json", "TEXT")
    _add_column(conn, "jobs", "message", "TEXT")
    _add_column(conn, "jobs", "settings_json", "TEXT")
    _add_column(conn, "jobs", "compute_seconds", "DOUBLE PRECISION")
    _add_column(conn, "projects", "kind", "TEXT NOT NULL DEFAULT 'song'")
    _add_column(conn, "projects", "narration_json", "TEXT")
    _add_column(conn, "tracks", "voice", "TEXT NOT NULL DEFAULT 'natural'")
    conn.execute("CREATE INDEX IF NOT EXISTS projects_user_idx ON projects(user_id)")
    if SUPABASE_DB_URL:
        for table in TABLES:  # no policies: only the server's own database user gets in
            conn.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


def _import_local_data(conn) -> None:
    """First start with an empty Supabase database: bring over the users and songs of the local SQLite file."""
    if not DB_PATH.is_file() or conn.execute("SELECT 1 FROM projects LIMIT 1").fetchone() \
            or conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        return
    count = 0
    with _sqlite_connection() as local:
        present = {r["name"] for r in local.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("users", "projects", "assets", "jobs", "tracks"):
            if table not in present:  # a file from before user accounts
                continue
            for row in local.execute(f"SELECT * FROM {table}").fetchall():
                columns = row.keys()
                conn.execute(f"INSERT INTO {table}({', '.join(columns)}) VALUES({', '.join('?' for _ in columns)})",
                             tuple(row))
                count += table == "projects"
    if count:
        log.info("Copied %d local project(s) to Supabase", count)


def initialize_database() -> None:
    with connection() as conn:
        _create_tables(conn)
        if SUPABASE_DB_URL:
            _import_local_data(conn)
        tracks.migrate(conn)
        # Older versions stored the backing track as kind 'upload'.
        conn.execute("UPDATE assets SET kind='backing' WHERE kind='upload'")
        # Jobs interrupted by a server restart start over (worker.start). A job that was cut off again and again
        # is given up: it may be the reason that the server stops.
        conn.execute("UPDATE jobs SET status='failed', error='השרת הופעל מחדש באמצע העיבוד' "
                     "WHERE status='running' AND error=?", (INTERRUPTED + "2",))
        conn.execute("UPDATE jobs SET error=CASE WHEN error=? THEN ? ELSE ? END, status='queued', progress=0 "
                     "WHERE status='running'", (INTERRUPTED + "1", INTERRUPTED + "2", INTERRUPTED + "1"))
        conn.execute("UPDATE projects SET status=CASE WHEN EXISTS (SELECT 1 FROM assets a WHERE a.project_id=projects.id "
                     "AND a.kind='out:mix') THEN 'ready' ELSE 'recorded' END WHERE status='processing' "
                     "AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.project_id=projects.id AND j.status='queued')")
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    log.info("Database: %s", "Supabase" if SUPABASE_DB_URL else f"local file {DB_PATH}")
