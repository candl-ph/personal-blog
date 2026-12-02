import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect(path):
    db = sqlite3.connect(path, timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def initialize(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS niches (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, audience TEXT NOT NULL,
            tone TEXT NOT NULL, exclusions TEXT NOT NULL, feeds TEXT NOT NULL DEFAULT '[]',
            enabled INTEGER NOT NULL DEFAULT 0, interval_hours INTEGER NOT NULL DEFAULT 168,
            next_run_at TEXT
        );
        CREATE TABLE IF NOT EXISTS articles (
            id INTEGER PRIMARY KEY, title TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
            summary TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
            niche_id INTEGER REFERENCES niches(id), author TEXT NOT NULL,
            origin TEXT NOT NULL DEFAULT 'manual', sources TEXT NOT NULL DEFAULT '[]',
            contribution TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'draft',
            approved_hash TEXT, scheduled_at TEXT, published_at TEXT, published_content TEXT,
            version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY, niche_id INTEGER NOT NULL REFERENCES niches(id),
            status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
            available_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
            error TEXT, article_id INTEGER REFERENCES articles(id), created_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS one_active_job ON jobs(niche_id)
            WHERE status IN ('queued', 'running');
        CREATE TABLE IF NOT EXISTS login_attempts (address TEXT PRIMARY KEY, attempts INTEGER, since REAL);
        CREATE TABLE IF NOT EXISTS worker_heartbeats (kind TEXT PRIMARY KEY, last_seen TEXT NOT NULL);
        """)
        db.execute("INSERT OR IGNORE INTO settings VALUES (1, ?)", (json.dumps({
            "title": "Chris's fieldnotes", "description": "Practical notes on building, learning, and making things work.",
            "author": "Chris Tiquis", "about": "Experiments, lessons, and useful things worth sharing.",
        }),))
        if not db.execute("SELECT 1 FROM niches LIMIT 1").fetchone():
            db.execute("INSERT INTO niches(name,audience,tone,exclusions) VALUES (?,?,?,?)", (
                "Building & self-hosting", "Developers building useful tools and running their own services",
                "Practical, clear, honest about tradeoffs", "Unverified claims, invented benchmarks, copied tutorials",
            ))


def settings(db):
    return json.loads(db.execute("SELECT data FROM settings WHERE id=1").fetchone()[0])


def article(row):
    result = dict(row)
    result["sources"] = json.loads(result["sources"])
    result["has_published_version"] = bool(result.pop("published_content", None))
    result.pop("approved_hash", None)
    return result
