"""
db.py — Couche de stockage unique de HAL 9000 R1.

Une seule base SQLite (data/asimov.db) partagée par tous les modules :
    - config        : clé/valeur (réglages globaux)
    - memories      : mémoire en tiroirs (drawer / topic / contenu / poids)
    - chat_log      : tous les échanges utilisateur / IA
    - audio_records : TOUS les audios avec leur texte (recherche plein texte)
    - episodes      : épisodes de la radio contextuelle
    - wait_segments : segments du dialogue d'attente (homme/femme)
    - images        : images générées en bulk (galerie d'art)
    - birth_segments: segments audio de la naissance / du réveil
    - search_fts    : index FTS5 (recherche intelligente)

SQLite est en WAL, chaque module ouvre sa connexion courte.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
AUDIO_WAIT_DIR = DATA_DIR / "audio_wait"
AUDIO_EPISODES_DIR = DATA_DIR / "audio_episodes"
AUDIO_TTS_DIR = DATA_DIR / "audio_tts"
AUDIO_BIRTH_DIR = DATA_DIR / "audio_birth"
IMAGES_DIR = DATA_DIR / "images"
PLUGINS_DIR = Path(__file__).resolve().parent / "plugins"

for _d in (DATA_DIR, AUDIO_WAIT_DIR, AUDIO_EPISODES_DIR, AUDIO_TTS_DIR,
           AUDIO_BIRTH_DIR, IMAGES_DIR, PLUGINS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

DB_FILE = DATA_DIR / "asimov.db"
_local = threading.local()


def db() -> sqlite3.Connection:
    """Connexion SQLite par thread, WAL activé."""
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(DB_FILE, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        _local.conn = conn
    return conn


def init_db() -> None:
    c = db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS config (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS memories (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        drawer     TEXT NOT NULL,
        topic      TEXT NOT NULL DEFAULT '',
        content    TEXT NOT NULL,
        weight     REAL NOT NULL DEFAULT 1.0,
        source     TEXT NOT NULL DEFAULT 'chat',
        created_at REAL NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_mem_drawer ON memories(drawer, weight DESC);
    CREATE TABLE IF NOT EXISTS chat_log (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        role       TEXT NOT NULL,
        content    TEXT NOT NULL,
        channel    TEXT NOT NULL DEFAULT 'text',
        created_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS audio_records (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        text       TEXT NOT NULL,
        url        TEXT NOT NULL,
        kind       TEXT NOT NULL DEFAULT 'tts',
        ref        TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS episodes (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        title        TEXT NOT NULL,
        category     TEXT NOT NULL DEFAULT 'general',
        script       TEXT NOT NULL DEFAULT '',
        audio_url    TEXT,
        status       TEXT NOT NULL DEFAULT 'pending',
        error        TEXT NOT NULL DEFAULT '',
        played_count INTEGER NOT NULL DEFAULT 0,
        last_played  REAL,
        created_at   REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS wait_segments (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id     TEXT NOT NULL,
        seq        INTEGER NOT NULL,
        speaker    TEXT NOT NULL,
        text       TEXT NOT NULL,
        audio_url  TEXT,
        status     TEXT NOT NULL DEFAULT 'pending',
        created_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS images (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        filename   TEXT NOT NULL,
        url        TEXT NOT NULL,
        prompt     TEXT NOT NULL,
        style      TEXT NOT NULL DEFAULT '',
        context    TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS birth_segments (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        kind       TEXT NOT NULL,
        seq        INTEGER NOT NULL,
        speaker    TEXT NOT NULL,
        text       TEXT NOT NULL,
        audio_url  TEXT,
        status     TEXT NOT NULL DEFAULT 'pending',
        error      TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS code_proposals (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        filename   TEXT NOT NULL,
        summary    TEXT NOT NULL,
        code_path  TEXT NOT NULL,
        status     TEXT NOT NULL DEFAULT 'proposed',
        created_at REAL NOT NULL
    );
    """)
    try:
        c.executescript("""
        CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
            ref UNINDEXED, kind UNINDEXED, title, body
        );
        """)
    except sqlite3.OperationalError:
        pass
    for alter in (
        "ALTER TABLE episodes ADD COLUMN error TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE birth_segments ADD COLUMN error TEXT NOT NULL DEFAULT ''",
    ):
        try:
            c.execute(alter)
        except sqlite3.OperationalError:
            pass
    c.commit()


def get_config(key: str, default: str = "") -> str:
    row = db().execute(
        "SELECT value FROM config WHERE key = ?", (key,)
    ).fetchone()
    return row["value"] if row else default


def set_config(key: str, value: str) -> None:
    db().execute(
        "INSERT INTO config (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )
    db().commit()


def get_json_config(key: str, default: dict) -> dict:
    import json
    raw = get_config(key, "")
    if not raw:
        return dict(default)
    try:
        merged = dict(default)
        merged.update(json.loads(raw))
        return merged
    except (ValueError, TypeError):
        return dict(default)


def set_json_config(key: str, data: dict) -> None:
    import json
    set_config(key, json.dumps(data, ensure_ascii=False))


def fts_index(ref: str, kind: str, title: str, body: str) -> None:
    try:
        db().execute(
            "INSERT INTO search_fts (ref, kind, title, body) VALUES (?, ?, ?, ?)",
            (ref, kind, title, body),
        )
        db().commit()
    except sqlite3.OperationalError:
        pass


def search(query: str, limit: int = 40) -> list[dict]:
    q = query.strip()
    if not q:
        return []
    c = db()
    # Insensible aux accents + recherche par préfixe (« opera » trouve
    # « opéra », « chien » trouve « chiens ») : recherche sémantique légère.
    import unicodedata
    q = "".join(ch for ch in unicodedata.normalize("NFD", q)
                if unicodedata.category(ch) != "Mn")
    terms = [t + "*" for t in q.split() if len(t) > 2] or [q + "*"]
    q = " OR ".join(terms)
    try:
        rows = c.execute(
            "SELECT ref, kind, title, body FROM search_fts "
            "WHERE search_fts MATCH ? ORDER BY rank LIMIT ?",
            (q, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        like = f"%{q}%"
        rows = c.execute(
            "SELECT id AS ref, 'chat' AS kind, role AS title, content AS body "
            "FROM chat_log WHERE content LIKE ? LIMIT ?",
            (like, limit),
        ).fetchall()
        return [dict(r) for r in rows]
