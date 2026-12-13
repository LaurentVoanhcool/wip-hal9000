# -*- coding: utf-8 -*-
"""Base SQLite de voanh2027 : data/voanh2027.db.

SQLite stdlib, WAL pour la concurrence, un seul point d'acces _db().
Tables : memories, drawers, memory_links, conversations, messages,
cms_blocks, bulk_jobs, versions, audit, settings.
"""
from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from pathlib import Path

from .config import DATA

_CHEMIN = DATA / "voanh2027.db"
_LOCK = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories(
  id TEXT PRIMARY KEY,
  category TEXT NOT NULL,
  subcategory TEXT DEFAULT '',
  content TEXT NOT NULL,
  summary TEXT DEFAULT '',
  embedding_blob BLOB,
  created_at REAL,
  future_at REAL,
  source TEXT DEFAULT '',
  importance REAL DEFAULT 0.5
);
CREATE TABLE IF NOT EXISTS drawers(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
  description TEXT DEFAULT '',
  rule_json TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS memory_links(
  from_id TEXT NOT NULL,
  to_id TEXT NOT NULL,
  weight REAL DEFAULT 1.0,
  PRIMARY KEY(from_id, to_id)
);
CREATE TABLE IF NOT EXISTS conversations(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  titre TEXT DEFAULT 'Nouvelle conversation',
  moteur TEXT DEFAULT '',
  horodatage REAL
);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  conv_id INTEGER NOT NULL,
  role TEXT NOT NULL,
  contenu TEXT NOT NULL,
  image TEXT DEFAULT '',
  outils TEXT DEFAULT '',
  horodatage REAL
);
CREATE TABLE IF NOT EXISTS cms_blocks(
  id TEXT PRIMARY KEY,
  name TEXT, type TEXT DEFAULT 'widget',
  version INTEGER DEFAULT 1,
  enabled INTEGER DEFAULT 0,
  ast_hash TEXT DEFAULT '',
  horodatage REAL
);
CREATE TABLE IF NOT EXISTS bulk_jobs(
  id TEXT PRIMARY KEY,
  kind TEXT, total INTEGER DEFAULT 0, fait INTEGER DEFAULT 0,
  statut TEXT DEFAULT 'en_cours', annule INTEGER DEFAULT 0,
  manifest TEXT DEFAULT '[]', horodatage REAL
);
CREATE TABLE IF NOT EXISTS versions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cible TEXT, chemin TEXT, note TEXT DEFAULT '',
  horodatage REAL
);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  action TEXT, details TEXT DEFAULT '', horodatage REAL
);
CREATE TABLE IF NOT EXISTS settings(
  cle TEXT PRIMARY KEY, valeur TEXT
);
CREATE INDEX IF NOT EXISTS idx_mem_cat ON memories(category);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conv_id);
"""

def _db() -> sqlite3.Connection:
    """Connexion configuree (WAL, row_factory). A appeler par requete."""
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(_CHEMIN, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=8000")
    return con

def init() -> None:
    """Cree le schema + les tiroirs par defaut (idempotent)."""
    with _LOCK:
        con = _db()
        con.executescript(SCHEMA)
        for nom, desc in (
            ("chat", "Conversations et echanges avec l'utilisateur"),
            ("code", "Blocs de code, patchs, auto-amelioration"),
            ("outils", "Resultats d'outils et de bulk"),
            ("selfimprove", "Propositions et versions de l'agent IA"),
            ("images", "Descriptions et generations d'images"),
            ("utilisateur", "Profil, preferences, style de Laurent"),
            ("relation", "Contexte des reponses de l'agent relation"),
        ):
            con.execute(
                "INSERT OR IGNORE INTO drawers(name, description) VALUES(?,?)",
                (nom, desc))
        con.commit()
        con.close()

def q(sql: str, args: tuple = ()) -> list:
    """SELECT -> liste de dict."""
    with _LOCK:
        con = _db()
        try:
            rows = con.execute(sql, args).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

def w(sql: str, args: tuple = ()) -> int:
    """INSERT/UPDATE/DELETE -> lastrowid."""
    with _LOCK:
        con = _db()
        try:
            cur = con.execute(sql, args)
            con.commit()
            return cur.lastrowid
        finally:
            con.close()

def uid() -> str:
    """Identifiant court lisible (horodatage + hasard)."""
    return f"{int(time.time()*1000):x}-{uuid.uuid4().hex[:6]}"

def audit(action: str, details: str = "") -> None:
    """Journal d'audit des actions sensibles."""
    try:
        w("INSERT INTO audit(action, details, horodatage) VALUES(?,?,?)",
          (action, details[:2000], time.time()))
    except Exception:
        pass

def setting(cle: str, defaut: str = "") -> str:
    r = q("SELECT valeur FROM settings WHERE cle=?", (cle,))
    return r[0]["valeur"] if r else defaut

def set_setting(cle: str, valeur: str) -> None:
    w("INSERT INTO settings(cle,valeur) VALUES(?,?) "
      "ON CONFLICT(cle) DO UPDATE SET valeur=excluded.valeur", (cle, valeur))
