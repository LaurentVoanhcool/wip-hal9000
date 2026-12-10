"""
radio_manager.py — Gestionnaire de radio non-stop pour HAL 9000 V2.

Rôle :
    - Fournir un flux de dialogue CONTINU (Continuous Stream) via l'Agent Maître.
    - Archive, classe et réutilise tous les audios warmups comme les
      épisodes d'une émission de radio qui ne s'arrête jamais.
    - Attribue à chaque épisode une catégorie et un créneau horaire.
    - Gère la "playlist infinie" et la maintenance des épisodes.

Dépendances internes : warmup.py, keys.py
Dépendances externes : aucune (sqlite3, asyncio, logging).
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

from keys import PRIORITY_BULK, PRIORITY_URGENT, PRIORITY_NORMAL, get_key_pool
from warmup import (
    RADIO_DIR,
    WARMUP_DIR,
    generate_liaison as warmup_generate_liaison,
    generate_warmup,
    load_warmup_config,
)

logger = logging.getLogger("hal.radio")

# ---------------------------------------------------------------------------
# Chemins et constantes
# ---------------------------------------------------------------------------
DB_FILE = Path("hall_memory.db")
CONFIG_FILE = Path("config.json")

DEFAULT_TIME_SLOTS = {
    "matin":       {"start_hour": 6,  "end_hour": 12},
    "apres_midi":  {"start_hour": 12, "end_hour": 18},
    "soir":        {"start_hour": 18, "end_hour": 23},
    "nuit":        {"start_hour": 23, "end_hour": 6},
}

DEFAULT_RADIO_CONFIG = {
    "radio_enabled": True,
    "radio_reuse_threshold": 3,
    "radio_liaison_frequency_minutes": 15,
    "radio_categories": [
        "Philosophie", "Géopolitique", "Code", "Musique",
        "Cinéma", "Sciences", "Littérature", "Général", "Actualité",
    ],
    "radio_time_slots": DEFAULT_TIME_SLOTS,
    "radio_archive_retention_days": 0,  # 0 = jamais supprimer
    "radio_target_episodes_per_category": 3,
    "radio_liaison_api_key_index": 0,
    "radio_auto_start_on_boot": False,
    "radio_max_episodes_per_category": 100,
}

# ---------------------------------------------------------------------------
# Accès DB
# ---------------------------------------------------------------------------
def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    try:
        with _db() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS agent_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    agent_name TEXT, status TEXT, details TEXT
                )"""
            )
    except Exception as exc:
        logger.debug("init_db radio ignoré : %s", exc)


init_db()


def _log(agent: str, status: str, details: str) -> None:
    logger.info("[%s/%s] %s", agent, status, details)
    try:
        with _db() as conn:
            conn.execute(
                "INSERT INTO agent_logs (agent_name, status, details) VALUES (?, ?, ?)",
                (agent, status, details),
            )
    except sqlite3.OperationalError:
        pass
    except Exception as exc:
        logger.debug("Log radio DB ignoré : %s", exc)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
def load_radio_config() -> dict:
    cfg = dict(DEFAULT_RADIO_CONFIG)
    cfg["radio_time_slots"] = dict(DEFAULT_TIME_SLOTS)
    cfg["radio_categories"] = list(DEFAULT_RADIO_CONFIG["radio_categories"])

    if not CONFIG_FILE.exists():
        return cfg

    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return cfg

    if not isinstance(data, dict):
        return cfg

    for key in DEFAULT_RADIO_CONFIG:
        if key in data:
            cfg[key] = data[key]

    sub = data.get("radio_config")
    if isinstance(sub, dict):
        for key in DEFAULT_RADIO_CONFIG:
            if key in sub:
                cfg[key] = sub[key]

    return cfg


def save_radio_config(updates: dict) -> dict:
    if not isinstance(updates, dict):
        raise ValueError("updates doit être un dict.")

    cfg_file = CONFIG_FILE
    data = {}
    if cfg_file.exists():
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
    if not isinstance(data, dict):
        data = {}

    sub = data.get("radio_config")
    if not isinstance(sub, dict):
        sub = {}
        data["radio_config"] = sub

    applied, ignored = {}, {}
    for key, value in updates.items():
        if key in DEFAULT_RADIO_CONFIG:
            sub[key] = value
            applied[key] = value
        else:
            ignored[key] = value

    try:
        cfg_file.write_text(
            json.dumps(data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError as exc:
        raise RuntimeError(f"Écriture config.json impossible : {exc}")

    _log("Radio", "Succes", f"Configuration mise à jour ({len(applied)} clés)")
    return {"applied": applied, "ignored": ignored}


# ---------------------------------------------------------------------------
# Créneaux horaires
# ---------------------------------------------------------------------------
def time_slot_of(dt: datetime, cfg: Optional[dict] = None) -> str:
    cfg = cfg or load_radio_config()
    slots = cfg.get("radio_time_slots") or DEFAULT_TIME_SLOTS
    h = dt.hour
    for name, bounds in slots.items():
        try:
            start = int(bounds.get("start_hour", 0))
            end = int(bounds.get("end_hour", 24))
        except (TypeError, ValueError):
            continue
        if start <= end:
            if start <= h < end:
                return name
        else:
            if h >= start or h < end:
                return name
    return "jour"


def current_slot(cfg: Optional[dict] = None) -> str:
    return time_slot_of(datetime.utcnow(), cfg)


# ===========================================================================
# L'AGENT MAÎTRE : GÉNÉRATION DU FLUX CONTINU (NOUVEAU)
# ===========================================================================
async def get_master_context(context_text: str = "") -> str:
    """Récupère la mémoire, les derniers échanges et le contexte."""
    profile = ""
    recent_interactions = []
    recent_dialogues = []

    try:
        with _db() as conn:
            # 1. Profil utilisateur
            row = conn.execute("SELECT summary FROM profile WHERE id=1").fetchone()
            if row and row["summary"]:
                profile = row["summary"]

            # 2. 3 dernières interactions
            rows = conn.execute(
                "SELECT user_text, ai_response FROM interactions ORDER BY id DESC LIMIT 3"
            ).fetchall()
            for r in rows:
                recent_interactions.append(f"Utilisateur: {r['user_text']}\nHAL: {r['ai_response']}")

            # 3. 2 derniers dialogues radio
            rows = conn.execute(
                "SELECT dialogue_json FROM warmups WHERE mode='continuous' AND status='done' ORDER BY id DESC LIMIT 2"
            ).fetchall()
            for r in rows:
                if r["dialogue_json"]:
                    try:
                        d = json.loads(r["dialogue_json"])
                        txt = " ".join([f"{x['speaker']}: {x['text']}" for x in d])
                        recent_dialogues.append(txt)
                    except Exception:
                        pass
    except Exception as exc:
        logger.warning("Erreur lecture mémoire Master: %s", exc)

    prompt = "=== CONTEXTE DE L'ÉMISSION CONTINUE ===\n"
    prompt += f"Profil de l'utilisateur :\n{profile or 'Nouveau, en cours de découverte.'}\n\n"
    
    if recent_interactions:
        prompt += "Dernières discussions avec l'utilisateur :\n"
        prompt += "\n---\n".join(recent_interactions) + "\n\n"

    if recent_dialogues:
        prompt += "Ce que tu viens de raconter à la radio (NE TE RÉPÈTE PAS) :\n"
        prompt += "\n---\n".join(recent_dialogues) + "\n\n"

    if context_text:
        prompt += f"L'utilisateur vient d'entendre ou de répondre à ceci :\n{context_text}\n\n"

    prompt += (
        "Ta mission : Génère le PROCHAIN dialogue radio (LUI / ELLE). "
        "Fais évoluer la discussion de manière organique. "
        "Fais des références subtiles aux souvenirs de l'utilisateur. "
        "Le ton doit être fascinant, comme une émission de nuit philosophique."
    )
    return prompt


async def generate_continuous_dialogue(context_text: str = "") -> dict:
    """L'Agent Maître génère le prochain segment de dialogue continu."""
    cfg = load_warmup_config()
    
    # Réduction de la taille pour couvrir un temps d'attente sans être trop long
    cfg["target_replies"] = 20 
    cfg["target_minutes"] = 4
    
    context_prompt = await get_master_context(context_text)
    
    _log("Agent Maître", "Info", "Génération du prochain segment continu...")
    
    try:
        result = await generate_warmup(
            question=context_prompt,
            category="Continu",
            mode="continuous",
            priority=PRIORITY_NORMAL,
        )
        _log("Agent Maître", "Succes", f"Segment {result['id']} prêt.")
        return result
    except Exception as exc:
        _log("Agent Maître", "Erreur", f"Échec génération : {exc}")
        # Fallback : on prend un ancien épisode s'il y en a
        nxt = get_next_audio(cfg=cfg)
        if nxt:
            return nxt
        raise


# ---------------------------------------------------------------------------
# Lecture / sélection (Fonctions complètes restaurées)
# ---------------------------------------------------------------------------
def _row_to_episode(row: sqlite3.Row, cfg: dict) -> dict:
    d = dict(row)
    try:
        dt = datetime.strptime(d.get("created_at", ""), "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        dt = datetime.utcnow()
    d["slot"] = time_slot_of(dt, cfg)
    try:
        d["dialogue_json_parsed"] = (
            json.loads(d["dialogue_json"]) if d.get("dialogue_json") else []
        )
    except (json.JSONDecodeError, TypeError):
        d["dialogue_json_parsed"] = []
    return d


def get_playlist(
    category: Optional[str] = None,
    slot: Optional[str] = None,
    played_max: Optional[int] = None,
    mode: Optional[str] = None,
    status: str = "done,partial",
    limit: int = 50,
    offset: int = 0,
    cfg: Optional[dict] = None,
) -> List[dict]:
    cfg = cfg or load_radio_config()
    clauses, params = [], []

    if mode == "liaison":
        clauses.append("mode = 'liaison'")
    elif mode == "episode":
        clauses.append("mode IN ('live','prefetch','continuous')")
    elif mode == "continuous":
        clauses.append("mode = 'continuous'")

    if status:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        if statuses:
            placeholders = ",".join("?" * len(statuses))
            clauses.append(f"status IN ({placeholders})")
            params.extend(statuses)

    if category:
        clauses.append("category = ?")
        params.append(category)

    if played_max is not None:
        try:
            played_max = int(played_max)
            clauses.append("played_count < ?")
            params.append(played_max)
        except (TypeError, ValueError):
            pass

    where = " AND ".join(clauses) if clauses else "1=1"
    fetch_limit = limit * 4 if slot else limit
    query = (
        f"SELECT * FROM warmups WHERE {where} "
        f"ORDER BY created_at DESC LIMIT ? OFFSET ?"
    )
    params.extend([fetch_limit, offset])

    with _db() as conn:
        rows = conn.execute(query, params).fetchall()

    result: List[dict] = []
    for r in rows:
        ep = _row_to_episode(r, cfg)
        if slot and ep["slot"] != slot:
            continue
        result.append(ep)
        if len(result) >= limit:
            break

    return result


def get_episode(episode_id: int, cfg: Optional[dict] = None) -> Optional[dict]:
    cfg = cfg or load_radio_config()
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM warmups WHERE id=?", (episode_id,)
        ).fetchone()
    return _row_to_episode(row, cfg) if row else None


def get_next_audio(
    current_slot_name: Optional[str] = None,
    exclude_ids: Optional[List[int]] = None,
    prefer_category: Optional[str] = None,
    cfg: Optional[dict] = None,
) -> Optional[dict]:
    cfg = cfg or load_radio_config()
    threshold = int(cfg.get("radio_reuse_threshold", 3))
    exclude_ids = exclude_ids or []

    def _run(prefer_cat: bool, mode_query: str) -> Optional[dict]:
        clauses = [
            f"mode IN ({mode_query})",
            "status IN ('done','partial')",
            "played_count < ?",
        ]
        params: List = [threshold]

        if exclude_ids:
            placeholders = ",".join("?" * len(exclude_ids))
            clauses.append(f"id NOT IN ({placeholders})")
            params.extend(exclude_ids)

        if prefer_cat and prefer_category:
            clauses.append("category = ?")
            params.append(prefer_category)

        where = " AND ".join(clauses)
        query = (
            f"SELECT * FROM warmups WHERE {where} "
            f"ORDER BY last_played_at IS NULL DESC, last_played_at ASC, "
            f"played_count ASC LIMIT 1"
        )
        with _db() as conn:
            row = conn.execute(query, params).fetchone()
        return _row_to_episode(row, cfg) if row else None

    # Priorité 1 : Mode continu (le flux vivant)
    ep = _run(prefer_cat=False, mode_query="'continuous'")
    if ep: return ep

    # Priorité 2 : Anciens épisodes prefetch/live
    if prefer_category:
        ep = _run(prefer_cat=True, mode_query="'live','prefetch'")
        if ep: return ep
    ep = _run(prefer_cat=False, mode_query="'live','prefetch'")
    if ep: return ep

    # Priorité 3 : N'importe quoi
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM warmups WHERE mode IN ('live','prefetch','continuous') "
            "AND status IN ('done','partial') "
            "ORDER BY played_count ASC, last_played_at ASC LIMIT 1"
        ).fetchone()
    if row: return _row_to_episode(row, cfg)

    # Priorité 4 : Liaison
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM warmups WHERE mode='liaison' "
            "AND status IN ('done','partial') "
            "ORDER BY played_count ASC, last_played_at ASC LIMIT 1"
        ).fetchone()
    if row: return _row_to_episode(row, cfg)

    return None


# ---------------------------------------------------------------------------
# Suivi de lecture
# ---------------------------------------------------------------------------
def mark_played(warmup_id: int) -> None:
    try:
        with _db() as conn:
            conn.execute(
                "UPDATE warmups SET played_count = played_count + 1, "
                "last_played_at = datetime('now') WHERE id=?",
                (warmup_id,),
            )
    except sqlite3.OperationalError as exc:
        logger.debug("mark_played ignoré : %s", exc)


def reset_play_counts() -> int:
    with _db() as conn:
        cursor = conn.execute(
            "UPDATE warmups SET played_count = 0, last_played_at = NULL"
        )
        count = cursor.rowcount or 0
    _log("Radio", "Succes", f"Compteurs de lecture remis à zéro ({count})")
    return count


# ---------------------------------------------------------------------------
# Génération de liaisons
# ---------------------------------------------------------------------------
async def force_liaison() -> dict:
    result = await warmup_generate_liaison()
    _log(
        "Radio", "Succes",
        f"Liaison forcée : id={result['id']} duree={result['duration_sec']}s",
    )
    return result


# ---------------------------------------------------------------------------
# Maintenance : garantir un stock minimum d'épisodes
# ---------------------------------------------------------------------------
async def ensure_min_episodes(cfg: Optional[dict] = None) -> int:
    cfg = cfg or load_radio_config()
    target = int(cfg.get("radio_target_episodes_per_category", 3))
    max_per_cat = int(cfg.get("radio_max_episodes_per_category", 100))
    categories = cfg.get("radio_categories", [])

    generated = 0
    for cat in categories:
        try:
            with _db() as conn:
                count = conn.execute(
                    "SELECT COUNT(*) FROM warmups "
                    "WHERE category=? AND mode IN ('live','prefetch','continuous') "
                    "AND status IN ('done','partial')",
                    (cat,),
                ).fetchone()[0]
        except sqlite3.OperationalError:
            continue

        if count >= max_per_cat or count >= target:
            continue

        try:
            await generate_warmup(
                question=cat,
                category=cat,
                mode="prefetch",
                priority=PRIORITY_BULK,
            )
            generated += 1
            _log(
                "Radio", "Succes",
                f"Épisode généré pour '{cat}' ({count + 1}/{target})",
            )
        except Exception as exc:
            _log("Radio", "Alerte", f"Épisode '{cat}' échoué : {exc}")

    return generated


# ---------------------------------------------------------------------------
# Worker principal de la radio
# ---------------------------------------------------------------------------
async def radio_liaison_loop() -> None:
    await asyncio.sleep(20)
    while True:
        cfg = load_radio_config()
        if not cfg.get("radio_enabled", True):
            await asyncio.sleep(120)
            continue

        interval_min = max(1, int(cfg.get("radio_liaison_frequency_minutes", 15)))
        interval = interval_min * 60

        try:
            created = await ensure_min_episodes(cfg)
            try:
                liaison = await warmup_generate_liaison()
                _log(
                    "Radio", "Succes",
                    f"Liaison auto générée : id={liaison['id']} "
                    f"duree={liaison['duration_sec']}s "
                    f"(+{created} episode(s))",
                )
            except Exception as exc:
                _log("Radio", "Alerte", f"Liaison auto échouée : {exc}")
        except asyncio.CancelledError:
            _log("Radio", "Info", "Boucle radio annulée.")
            raise
        except Exception as exc:
            _log("Radio", "Erreur", f"Boucle radio : {exc}")

        await asyncio.sleep(interval)


# ---------------------------------------------------------------------------
# Nettoyage
# ---------------------------------------------------------------------------
def cleanup_old_episodes(cfg: Optional[dict] = None) -> int:
    cfg = cfg or load_radio_config()
    days = int(cfg.get("radio_archive_retention_days", 0))
    if days <= 0:
        return 0

    cutoff = datetime.utcnow() - timedelta(days=days)
    cutoff_str = cutoff.strftime("%Y-%m-%d %H:%M:%S")

    removed = 0
    try:
        with _db() as conn:
            rows = conn.execute(
                "SELECT id, audio_url FROM warmups "
                "WHERE created_at < ? AND mode != 'transition'",
                (cutoff_str,),
            ).fetchall()
    except sqlite3.OperationalError:
        return 0

    for r in rows:
        url = r["audio_url"] or ""
        for prefix, directory in (
            ("/audio_warmup/", WARMUP_DIR),
            ("/audio_radio/", RADIO_DIR),
        ):
            if url.startswith(prefix):
                f = directory / url[len(prefix):]
                try:
                    if f.exists():
                        f.unlink()
                        removed += 1
                except Exception as exc:
                    logger.debug("Suppression %s ignorée : %s", f, exc)
                break
        try:
            with _db() as conn:
                conn.execute("DELETE FROM warmups WHERE id=?", (r["id"],))
        except sqlite3.OperationalError:
            pass

    if removed:
        _log(
            "Radio", "Succes",
            f"Nettoyage : {removed} audio(s) de plus de {days}j supprimé(s)",
        )
    return removed


# ---------------------------------------------------------------------------
# Statistiques pour l'UI
# ---------------------------------------------------------------------------
def stats(cfg: Optional[dict] = None) -> dict:
    cfg = cfg or load_radio_config()
    now_slot = current_slot(cfg)

    try:
        with _db() as conn:
            total_episodes = conn.execute(
                "SELECT COUNT(*) FROM warmups "
                "WHERE mode IN ('live','prefetch','continuous') "
                "AND status IN ('done','partial')"
            ).fetchone()[0]

            total_liaisons = conn.execute(
                "SELECT COUNT(*) FROM warmups "
                "WHERE mode='liaison' AND status IN ('done','partial')"
            ).fetchone()[0]

            by_cat_rows = conn.execute(
                "SELECT category, COUNT(*) FROM warmups "
                "WHERE mode IN ('live','prefetch','continuous') "
                "AND status IN ('done','partial') "
                "GROUP BY category"
            ).fetchall()
            by_cat = {r[0] or "Sans catégorie": r[1] for r in by_cat_rows}

            played_rows = conn.execute(
                "SELECT played_count, COUNT(*) FROM warmups "
                "WHERE mode IN ('live','prefetch','continuous') GROUP BY played_count"
            ).fetchall()
            played_dist = {int(r[0]): r[1] for r in played_rows}

            avg_dur_row = conn.execute(
                "SELECT AVG(duration_sec) FROM warmups "
                "WHERE mode IN ('live','prefetch','continuous') "
                "AND status IN ('done','partial')"
            ).fetchone()
            avg_dur = int(avg_dur_row[0]) if avg_dur_row and avg_dur_row[0] else 0

            last_liaison = conn.execute(
                "SELECT created_at FROM warmups WHERE mode='liaison' "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()

            slot_rows = conn.execute(
                "SELECT created_at FROM warmups "
                "WHERE mode IN ('live','prefetch','continuous') "
                "AND status IN ('done','partial')"
            ).fetchall()
            by_slot = {name: 0 for name in DEFAULT_TIME_SLOTS.keys()}
            for r in slot_rows:
                try:
                    dt = datetime.strptime(r["created_at"], "%Y-%m-%d %H:%M:%S")
                except (ValueError, TypeError):
                    continue
                s = time_slot_of(dt, cfg)
                by_slot[s] = by_slot.get(s, 0) + 1
    except sqlite3.OperationalError:
        return {
            "enabled": cfg.get("radio_enabled", True),
            "current_slot": now_slot,
            "total_episodes": 0,
            "total_liaisons": 0,
            "by_category": {},
            "by_slot": {},
            "played_distribution": {},
            "average_duration_sec": 0,
            "last_liaison_at": None,
            "next_liaison_in_min": None,
            "liaison_frequency_minutes": int(cfg.get("radio_liaison_frequency_minutes", 15)),
            "keys_available_text": 0,
            "reuse_threshold": int(cfg.get("radio_reuse_threshold", 3)),
            "retention_days": int(cfg.get("radio_archive_retention_days", 0)),
        }

    interval_min = max(1, int(cfg.get("radio_liaison_frequency_minutes", 15)))
    next_in_min = None
    last_liaison_at = last_liaison["created_at"] if last_liaison else None
    if last_liaison_at:
        try:
            last_dt = datetime.strptime(last_liaison_at, "%Y-%m-%d %H:%M:%S")
            next_dt = last_dt + timedelta(minutes=interval_min)
            delta = (next_dt - datetime.utcnow()).total_seconds()
            next_in_min = max(0, int(delta / 60))
        except (ValueError, TypeError):
            pass

    try:
        pool = get_key_pool()
        keys_stats = pool.stats()
        available_text = keys_stats.get("available_text", 0)
    except Exception:
        available_text = 0

    return {
        "enabled": cfg.get("radio_enabled", True),
        "current_slot": now_slot,
        "total_episodes": total_episodes,
        "total_liaisons": total_liaisons,
        "by_category": by_cat,
        "by_slot": by_slot,
        "played_distribution": played_dist,
        "average_duration_sec": avg_dur,
        "last_liaison_at": last_liaison_at,
        "next_liaison_in_min": next_in_min,
        "liaison_frequency_minutes": interval_min,
        "keys_available_text": available_text,
        "reuse_threshold": int(cfg.get("radio_reuse_threshold", 3)),
        "retention_days": int(cfg.get("radio_archive_retention_days", 0)),
    }