import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DATA_DIR = Path(os.environ.get("SINGLAB_DATA_DIR", Path(__file__).resolve().parents[1] / "data")).resolve()
STORAGE_DIR = DATA_DIR / "storage"
DB_PATH = DATA_DIR / "singlab.sqlite3"


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def connection():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _add_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def initialize_database() -> None:
    with connection() as conn:
        conn.executescript("""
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
                duration_seconds REAL,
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
                progress REAL NOT NULL DEFAULT 0,
                error TEXT,
                result_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS jobs_project_idx ON jobs(project_id);
        """)
        # Migrations for databases created by earlier versions.
        _add_column(conn, "projects", "status", "TEXT NOT NULL DEFAULT 'draft'")
        _add_column(conn, "projects", "analysis_json", "TEXT")
        _add_column(conn, "projects", "settings_json", "TEXT")
        _add_column(conn, "assets", "meta_json", "TEXT")
        _add_column(conn, "jobs", "message", "TEXT")
        _add_column(conn, "jobs", "settings_json", "TEXT")
        _add_column(conn, "jobs", "compute_seconds", "REAL")
        # Older versions stored the backing track as kind 'upload'.
        conn.execute("UPDATE assets SET kind='backing' WHERE kind='upload'")
        # Jobs interrupted by a server restart can never finish.
        conn.execute("UPDATE jobs SET status='failed', error='השרת הופעל מחדש באמצע העיבוד' "
                     "WHERE status IN ('queued','running')")
        conn.execute("UPDATE projects SET status=CASE WHEN EXISTS (SELECT 1 FROM assets a WHERE a.project_id=projects.id "
                     "AND a.kind='out:mix') THEN 'ready' ELSE 'recorded' END WHERE status='processing'")
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
