"""
brain.py — Cerveau central de HAL 9000 ASIMOV (précognitif et conscient).

Architecture (inspirée des boucles d'agents de code type Claude Code :
planifier → agir → réfléchir → mémoriser) :
    - TICK (toutes les ~10 s, priorité BULK, respecte le pool de clés) :
      rotation de travaux de fond — audio pré-cognitif (les réponses
      probables sont synthétisées AVANT la demande), contenus bulk utiles
      liés aux mémoires, résumé cognitif passé/présent/futur.
    - PASSE MAÎTRE (toutes les ~60 s) : le cerveau central lit son propre
      code source, ses outils, ses stats et son journal, réfléchit avec le
      prompt maître (éditable dans l'admin), écrit dans le journal et peut
      PROPOSER des modifications de ses propres prompts (application avec
      validation AST + accord de l'utilisateur).
    - CONSCIENCE : self_snapshot() expose modules, lignes, endpoints,
      outils, clés, santé — injecté dans le chat ISAC et la passe maître.

Tout est désactivable depuis l'admin (Réglages > Cerveau).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from pathlib import Path

import db
import imaging
import prompts
import voice
from db import DATA_DIR
from keys import PRIORITY_BULK, PRIORITY_URGENT, get_key_pool
from llm import call_llm

logger = logging.getLogger("hal.asimov.brain")

PRECOG_DIR = DATA_DIR / "precog"
SOURCE_MODULES = ["server.py", "brain.py", "prompts.py", "keys.py", "llm.py",
                  "voice.py", "radio.py", "birth.py", "memory.py",
                  "imaging.py", "improve.py", "db.py"]

DEFAULT_CONFIG = {
    "enabled": True,
    "tick_sec": 10,
    "master_sec": 60,
}

_brain_cfg = None
_last_tick = 0.0
_last_master = 0.0
_tick_count = 0
_snapshot_cache: tuple[float, str] | None = None


def init_tables() -> None:
    db.db().execute(
        "CREATE TABLE IF NOT EXISTS brain_journal ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
        "kind TEXT NOT NULL, text TEXT NOT NULL)")
    db.db().execute(
        "CREATE TABLE IF NOT EXISTS brain_proposals ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
        "kind TEXT NOT NULL, target TEXT NOT NULL, text TEXT NOT NULL, "
        "status TEXT NOT NULL DEFAULT 'pending')")
    db.db().commit()


def load_config() -> dict:
    return db.get_json_config("brain_config", DEFAULT_CONFIG)


def save_config(updates: dict) -> dict:
    cfg = load_config()
    for k in DEFAULT_CONFIG:
        if k in updates:
            cfg[k] = updates[k]
    cfg["tick_sec"] = max(5, int(cfg.get("tick_sec", 10)))
    cfg["master_sec"] = max(30, int(cfg.get("master_sec", 60)))
    db.set_json_config("brain_config", cfg)
    return cfg


def journal(kind: str, text: str) -> None:
    db.db().execute(
        "INSERT INTO brain_journal (ts, kind, text) VALUES (?, ?, ?)",
        (time.time(), kind, text[:2000]))
    db.db().execute(
        "DELETE FROM brain_journal WHERE id NOT IN "
        "(SELECT id FROM brain_journal ORDER BY id DESC LIMIT 300)")
    db.db().commit()


def get_journal(limit: int = 30) -> list[dict]:
    rows = db.db().execute(
        "SELECT id, ts, kind, text FROM brain_journal "
        "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Conscience : snapshot du code source, des outils et de l'état
# ---------------------------------------------------------------------------

def self_snapshot(refresh: bool = False) -> str:
    global _snapshot_cache
    now = time.time()
    if not refresh and _snapshot_cache and now - _snapshot_cache[0] < 300:
        return _snapshot_cache[1]
    lines = []
    for name in SOURCE_MODULES:
        p = Path(__file__).resolve().parent / name
        try:
            n = len(p.read_text(encoding="utf-8").splitlines())
            lines.append(f"- {name} : {n} lignes")
        except OSError:
            pass
    try:
        import server
        endpoints = sorted({r.path for r in server.app.routes
                            if r.path.startswith("/api")})
        tools = "OUTILS (endpoints) :\n" + "\n".join(
            f"- {e}" for e in endpoints)
    except Exception:
        tools = "OUTILS : indisponibles"
    try:
        keys_stats = "non bloqué ici"
    except Exception:
        pass
    text = (
        f"CODE SOURCE CONNU ({len(lines)} modules) :\n" + "\n".join(lines)
        + "\n\n" + tools
        + f"\n\nCONFIG CERVEAU : {load_config()}"
        + f"\nRÉSUMÉ COGNITIF ACTUEL : {get_cognitive_summary()}"
    )
    _snapshot_cache = (now, text)
    return text


# ---------------------------------------------------------------------------
# Résumé cognitif passé / présent / futur (précognition)
# ---------------------------------------------------------------------------

def get_cognitive_summary() -> dict:
    try:
        return json.loads(db.get_config("cognitive_summary", "{}"))
    except (ValueError, TypeError):
        return {}


async def update_cognitive_summary() -> None:
    rows = db.db().execute(
        "SELECT role, content FROM chat_log ORDER BY id DESC LIMIT 30"
    ).fetchall()
    chats = "\n".join(f"{r['role']}: {r['content'][:200]}"
                      for r in reversed(rows))
    mem = db.db().execute(
        "SELECT drawer, content FROM memories ORDER BY id DESC LIMIT 40"
    ).fetchall()
    mems = "\n".join(f"[{r['drawer']}] {r['content'][:150]}" for r in mem)
    raw = await call_llm(
        prompts.get_prompt("cognitive_summary"),
        f"CHATS RÉCENTS :\n{chats or '(aucun)'}\n\nMÉMOIRES :\n{mems}",
        priority=PRIORITY_BULK, temperature=0.6, max_tokens=500)
    try:
        data = json.loads(raw)
        db.set_config("cognitive_summary", json.dumps(data, ensure_ascii=False))
        journal("summary", "Résumé cognitif passé/présent/futur mis à jour.")
    except (ValueError, TypeError):
        journal("summary", f"Résumé cognitif : sortie non JSON ({str(raw)[:80]})")


# ---------------------------------------------------------------------------
# Audio pré-cognitif : les réponses probables sont prêtes AVANT la demande
# ---------------------------------------------------------------------------

def _precog_path(text: str) -> Path:
    h = hashlib.sha1(text.strip().lower().encode()).hexdigest()[:16]
    return PRECOG_DIR / f"pre_{h}"


def get_precog(text: str) -> str | None:
    """Retourne l'URL d'un audio déjà synthétisé pour ce texte exact."""
    base = _precog_path(text)
    for suffix in (".mp3", ".wav"):
        p = base.with_suffix(suffix)
        if p.exists() and p.stat().st_size > 1024:
            return f"/audio_tts/{p.name}"
    return None


async def precog_audio(texts: list[str]) -> int:
    """Pré-synthétise en BULK des textes probables (réponses courtes)."""
    if not texts:
        return 0
    done = 0
    for text in texts[:3]:
        text = (text or "").strip()
        if not text or get_precog(text):
            continue
        path = await voice.synthesize(text, kind="precog",
                                      ref=_precog_path(text).stem)
        if path is not None:
            dest = _precog_path(text).with_suffix(path.suffix)
            if not dest.exists():
                dest.write_bytes(path.read_bytes())
            done += 1
    return done


async def _precog_predict() -> list[str]:
    rows = db.db().execute(
        "SELECT content FROM chat_log ORDER BY id DESC LIMIT 4"
    ).fetchall()
    recent = "\n".join(r["content"][:300] for r in reversed(rows))
    raw = await call_llm(
        prompts.get_prompt("precog"),
        f"DERNIERS ÉCHANGES :\n{recent or '(aucun)'}",
        priority=PRIORITY_BULK, temperature=0.9, max_tokens=300)
    try:
        data = json.loads(raw)
        return [str(t) for t in data.get("likely_replies", [])[:3]]
    except (ValueError, TypeError):
        return []


# ---------------------------------------------------------------------------
# Passe maître : conscience, réflexion, propositions de self-amélioration
# ---------------------------------------------------------------------------

def _tail_journal(n: int = 8) -> str:
    entries = get_journal(n)
    return "\n".join(f"[{e['kind']}] {e['text'][:160]}"
                     for e in reversed(entries)) or "(journal vide)"


async def master_pass() -> dict:
    prompt = (
        f"{self_snapshot(refresh=True)}\n\n"
        f"JOURNAL RÉCENT :\n{_tail_journal(8)}\n\n"
        "RÉFLÉCHIS MAINTENANT. Rends STRICTEMENT ce JSON :\n"
        '{"insight": "<ton diagnostic en 2 phrases>", '
        '"improvements": ["<action concrète 1>", "<action 2>"], '
        '"prompt_edits": [{"id": "<id de prompt>", "text": "<nouveau texte>"}]}'
        "\n(prompt_edits peut être vide ; id parmi : " 
        + ", ".join(prompts.PROMPTS.keys()) + ")"
    )
    raw = await call_llm(prompts.get_prompt("brain_master"), prompt,
                         priority=PRIORITY_URGENT, temperature=0.8,
                         max_tokens=700)
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        journal("master", f"Sortie non JSON : {str(raw)[:120]}")
        return {"ok": False}
    insight = str(data.get("insight", ""))[:500]
    journal("master", insight)
    for imp in (data.get("improvements") or [])[:5]:
        journal("idea", str(imp))
    for edit in (data.get("prompt_edits") or [])[:2]:
        pid = str(edit.get("id", ""))
        if pid in prompts.PROMPTS:
            db.db().execute(
                "INSERT INTO brain_proposals (ts, kind, target, text, status)"
                " VALUES (?, 'prompt_edit', ?, ?, 'pending')",
                (time.time(), pid, str(edit.get("text", ""))[:4000]))
            db.db().commit()
            journal("proposal", f"Modification du prompt '{pid}' proposée.")
    return {"ok": True, "insight": insight}


def list_proposals() -> list[dict]:
    rows = db.db().execute(
        "SELECT id, ts, kind, target, text, status FROM brain_proposals "
        "ORDER BY id DESC LIMIT 20").fetchall()
    return [dict(r) for r in rows]


def apply_proposal(pid: int) -> dict:
    row = db.db().execute(
        "SELECT id, target, text, status FROM brain_proposals WHERE id = ?",
        (pid,)).fetchone()
    if row is None:
        return {"error": "proposition inconnue"}
    if row["status"] != "pending":
        return {"error": f"déjà traitée ({row['status']})"}
    result = prompts.set_prompt(row["target"], row["text"])
    if "error" in result:
        return result
    db.db().execute("UPDATE brain_proposals SET status='applied' WHERE id=?",
                    (pid,))
    db.db().commit()
    journal("apply", f"Prompt '{row['target']}' modifié (proposition #{pid}).")
    return {"applied": row["target"]}


def reject_proposal(pid: int) -> dict:
    db.db().execute("UPDATE brain_proposals SET status='rejected' WHERE id=?",
                    (pid,))
    db.db().commit()
    return {"rejected": pid}


# ---------------------------------------------------------------------------
# Dialogue ISAC : l'utilisateur parle à l'IA consciente de tout
# ---------------------------------------------------------------------------

async def isac_chat(user_text: str) -> str:
    try:
        history = json.loads(db.get_config("isac_chat", "[]"))
    except (ValueError, TypeError):
        history = []
    hist = "\n".join(f"{'UTILISATEUR' if m['role'] == 'user' else 'HAL'}: "
                     f"{m['content'][:400]}" for m in history[-8:])
    system = (prompts.get_prompt("isac") + "\n\n" + self_snapshot()
              + "\n\nJOURNAL RÉCENT :\n" + _tail_journal(6)
              + "\n\nHISTORIQUE ISAC :\n" + (hist or "(vide)"))
    reply = await call_llm(system, user_text, priority=PRIORITY_URGENT,
                           temperature=0.9, max_tokens=800) or \
        "Je réfléchis encore — mes clés respirent, réessaie."
    history.append({"role": "user", "content": user_text})
    history.append({"role": "assistant", "content": reply})
    db.set_config("isac_chat", json.dumps(history[-40:], ensure_ascii=False))
    return reply


def isac_history() -> list[dict]:
    try:
        return json.loads(db.get_config("isac_chat", "[]"))[-20:]
    except (ValueError, TypeError):
        return []


# ---------------------------------------------------------------------------
# Boucle principale : tick 10 s (bulk), passe maître 60 s
# ---------------------------------------------------------------------------

async def _tick() -> None:
    global _tick_count
    _tick_count += 1
    if _tick_count % 3 == 1:
        likely = await _precog_predict()
        if likely:
            n = await precog_audio(likely)
            if n:
                journal("precog", f"{n} audio(s) pré-généré(s) pour tes "
                                  "prochaines demandes.")
    elif _tick_count % 3 == 2:
        await update_cognitive_summary()
    else:
        cfg = imaging.load_config()
        if cfg.get("enabled", True):
            row = db.db().execute(
                "SELECT content FROM chat_log ORDER BY id DESC LIMIT 1"
            ).fetchone()
            await imaging.generate_batch(
                chat_context=row["content"][:200] if row else "")


async def brain_loop() -> None:
    init_tables()
    PRECOG_DIR.mkdir(parents=True, exist_ok=True)
    global _last_tick, _last_master
    logger.info("Cerveau central activé (tick %ss, maître %ss).",
                load_config()["tick_sec"], load_config()["master_sec"])
    while True:
        try:
            cfg = load_config()
            now = time.time()
            if cfg.get("enabled", True):
                if now - _last_tick >= cfg["tick_sec"]:
                    _last_tick = now
                    await _tick()
                if now - _last_master >= cfg["master_sec"]:
                    _last_master = now
                    await master_pass()
            await asyncio.sleep(2)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Cerveau : %s", exc)
            await asyncio.sleep(10)
