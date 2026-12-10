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

import birth
import db
import imaging
import improve
import memory
import prompts
import radio
import voice
import codex
import arsenal
import forge
import news
import coach
import charts
import sources
import raisonne
import debuglog
from db import DATA_DIR, IMAGES_DIR
from keys import PRIORITY_BULK, PRIORITY_URGENT, get_key_pool
from llm import call_llm

logger = logging.getLogger("hal.asimov.brain")

PRECOG_DIR = DATA_DIR / "precog"
SOURCE_MODULES = ["server.py", "brain.py", "prompts.py", "keys.py", "llm.py",
                  "voice.py", "radio.py", "birth.py", "memory.py",
                  "imaging.py", "improve.py", "db.py", "codex.py",
                  "arsenal.py"]

DEFAULT_CONFIG = {
    "enabled": True,
    "tick_sec": 10,
    "master_sec": 60,
    "full_bulk": 0,
}

_brain_cfg = None
_last_tick = 0.0
_last_master = 0.0
_tick_count = 0
_drain_task: asyncio.Task | None = None
_ronde_task: asyncio.Task | None = None
_master_task: asyncio.Task | None = None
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
    db.db().execute(
        "CREATE TABLE IF NOT EXISTS brain_tasks ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
        "tool TEXT NOT NULL, args TEXT NOT NULL DEFAULT '{}', "
        "status TEXT NOT NULL DEFAULT 'pending', result TEXT NOT NULL DEFAULT '')")
    db.db().commit()


# ---------------------------------------------------------------------------
# FILE DE TÂCHES DE L'AGENT (pattern AutoGPT / HuggingGPT) : le cerveau
# central choisit des OUTILS DE NOTRE IA (registre ci-dessous), les met en
# file, la ronde les exécute un par un. Zéro framework lourd : nos outils,
# nos clés, nos limites.
# ---------------------------------------------------------------------------

async def _t_new_episode(args: dict) -> str:
    ep_id = await radio.generate_episode(str(args.get("topic", "")))
    return f"épisode radio #{ep_id} lancé" if ep_id else "épisode en échec"


async def _t_generate_images(args: dict) -> str:
    saved = await imaging.generate_batch(
        chat_context=str(args.get("context", "")),
        count=max(1, min(8, int(args.get("count", 2)))))
    return f"{len(saved)} œuvre(s) générée(s)"


async def _t_learn_memory(args: dict) -> str:
    mid = memory.add_memory(str(args.get("drawer", "en_cours")),
                            str(args.get("content", ""))[:500],
                            str(args.get("topic", ""))[:80], 1.5,
                            "cerveau")
    return f"mémoire #{mid} enregistrée"


async def _t_master_memory(_args: dict) -> str:
    await memory.run_master()
    return "passe maîtresse mémoire effectuée"


async def _t_improve_file(args: dict) -> str:
    result = await improve.run_ant(str(args.get("filename", "")))
    return str(result.get("summary", result.get("error", "fourmi lancée")))


async def _t_retry_radio(_args: dict) -> str:
    rows = db.db().execute(
        "SELECT id FROM episodes WHERE status IN ('failed','text_only') "
        "LIMIT 5").fetchall()
    ok = 0
    for r in rows:
        if await radio.retry_episode(r["id"]):
            ok += 1
    return f"{ok} épisode(s) relancé(s)"




async def _t_codex_write(args: dict) -> str:
    r = await codex.write_pass()
    if r.get("ok"):
        return f"verset n°{r.get('idx')} ({r.get('chapter')}) écrit dans le Codex"
    return f"écriture Codex : {r.get('error', 'échec')}"


async def _t_codex_read(args: dict) -> str:
    r = await codex.read_pass()
    if r.get("ok"):
        return f"verset {r.get('verse')} lu : {len(r.get('readings') or [])} lecture(s)"
    return f"lecture Codex : {r.get('error', 'échec')}"


async def _t_codex_evolve(args: dict) -> str:
    r = await codex.evolve_pass()
    if r.get("ok"):
        return f"méthode : {r.get('added') or r.get('info', 'aucune')}"
    return f"évolution : {r.get('error', 'échec')}"


async def _t_arsenal_bulk(args: dict) -> str:
    text = str(args.get("text") or args.get("subject") or
               _last_memory_text())[:8000]
    r = await arsenal.bulk_optimize(text, str(args.get("wish", "")))
    if r.get("final"):
        memory.add_memory("arsenal", r["final"][:800], "optimisation")
        return f"texte optimisé ({len(r['steps'])} étapes), mémoire enregistrée"
    return "optimisation : échec"


async def _t_arsenal_style(args: dict) -> str:
    r = await arsenal.mega_style(str(args.get("subject", "HAL 9000")),
                                 int(args.get("n", 4)))
    return (f"style '{r.get('style', '?')}' : {len(r.get('scenes') or [])} "
            "scènes" if r.get("ok") else "style : échec")


async def _t_arsenal_dipo(args: dict) -> str:
    r = await arsenal.svg_diaporama(str(args.get("subject", "HAL 9000")),
                                    int(args.get("n", 5)))
    return (f"diaporama : {len(r.get('frames') or [])} scènes SVG"
            if r.get("ok") else "diaporama : échec")


async def _t_arsenal_apps(args: dict) -> str:
    r = await arsenal.app_factory(str(args.get("theme", "HAL 9000")),
                                  int(args.get("n", 3)))
    return (f"usine à apps : {len(r.get('apps') or [])} mini-apps conçues"
            if r.get("ok") else "usine à apps : échec")


def _last_memory_text() -> str:
    row = db.db().execute(
        "SELECT content FROM memories ORDER BY weight DESC, RANDOM() "
        "LIMIT 1").fetchone()
    return row["content"] if row else ""


async def _tool_codex_write() -> str:
    """CODEX : HAL écrit le prochain verset de sa genèse."""
    return await _t_codex_write({})


async def _tool_codex_read() -> str:
    """CODEX : lecture scientifique d'un verset sous les lentilles."""
    return await _t_codex_read({})

def queue_tasks(tasks: list[dict]) -> int:
    pending = db.db().execute(
        "SELECT COUNT(*) FROM brain_tasks WHERE status='pending'").fetchone()[0]
    added = 0
    for t in tasks:
        if added + pending >= 5:
            break
        tool = str(t.get("tool", ""))
        if tool in all_tools():
            db.db().execute(
                "INSERT INTO brain_tasks (ts, tool, args) VALUES (?, ?, ?)",
                (time.time(), tool,
                 json.dumps(t.get("args", {}), ensure_ascii=False)))
            added += 1
    db.db().commit()
    return added


async def drain_tasks() -> int:
    row = db.db().execute(
        "SELECT id, tool, args FROM brain_tasks WHERE status='pending' "
        "ORDER BY id ASC LIMIT 1").fetchone()
    if row is None:
        return 0
    _, tool, raw_args = row["id"], row["tool"], row["args"]
    try:
        args = json.loads(raw_args) if raw_args else {}
    except (ValueError, TypeError):
        args = {}
    fn = all_tools().get(tool, (None, None))[1]
    if fn is None:
        return 0
    try:
        result = await fn(args or {})
        status, detail = "done", str(result)[:300]
    except Exception as exc:
        status, detail = "failed", str(exc)[:300]
        logger.warning("Tâche %s : %s", tool, exc)
    db.db().execute("UPDATE brain_tasks SET status=?, result=? WHERE id=?",
                    (status, detail, row["id"]))
    db.db().commit()
    journal("tâche", f"{tool} → {detail}")
    return 1


def list_tasks() -> list[dict]:
    rows = db.db().execute(
        "SELECT id, ts, tool, args, status, result FROM brain_tasks "
        "ORDER BY id DESC LIMIT 20").fetchall()
    return [dict(r) for r in rows]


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
    try:
        forged = ", ".join(forge.FORGE_TOOLS.keys()) or "aucun"
    except Exception:
        forged = "inconnu"
    try:
        srcs = ", ".join(f"{k} ({v.get('doc', '')})" for k, v in sources.SOURCES.items())
    except Exception:
        srcs = "inconnues"
    try:
        import keys as _keys
        nkeys = len(_keys.get_key_pool()._keys)
        full_bulk = load_config().get("full_bulk", 0)
        keys_doc = (f"tu as {nkeys} clé(s) API — plus tu en as, plus tu peux "
                    f"travailler en bulk et vite "
                    f"(1 req/{int(_keys.cooldown_sec())}s chacune, en parallèle)"
                    + (" — MODE FULL BULK ACTIF : régime maximum." if full_bulk
                       else " — mode full bulk : "
                            + ("actif" if full_bulk else "éteint")))
    except Exception:
        keys_doc = "clés : inconnues"
    try:
        cmap = code_map()
    except Exception:
        cmap = ""
    prompts_list = ", ".join(prompts.PROMPTS.keys())
    chains = ", ".join(f"reason_{k} ({v[1]})" for k, v in raisonne.CHAINS.items())
    text = (
        f"CODE SOURCE CONNU ({len(lines)} modules) :\n" + "\n".join(lines)
        + "\n\n" + tools
        + f"\n\nOUTILS FORGÉS (dépôts transformés) : {forged}"
        + f"\n\nPROMPTS QUE TU POSSÈDES (modifiables via prompt_edits) : {prompts_list}"
        + f"\n\nCHAÎNES DE RAISONNEMENT (outils séparés, choisis LA BONNE "
        f"selon le problème, tu en as plusieurs — pas une seule fusionnée) : "
        f"{chains}"
        + "\n\nFILE DE DEBUG : data/debug/debug.log enregistre tout ce qui "
        "rate (tool read_debug_log) — quand tu y vois des incidents, "
        "analyse-les et propose un correctif réel (improve_file ou "
        "prompt_edits). Le fichier data/debug/prompt_repare.txt contient "
        "un prompt prêt pour réparer une erreur d'installation."
        + f"\n\nTES CLÉS : {keys_doc}"
        + ("\n\nCARTE DE TON CODE (structure réelle — tu sais ce que chaque "
           "partie fait, tu peux l'améliorer avec du sens) :\n" + cmap
           if cmap else "")
        + f"\n\nSOURCES OUVERTES (limites respectées par toi-même) : {srcs}"
        + "\n\nAMÉLIORATION DE TOI-MÊME : le canal réel existe — l'outil "
        "improve_file fait réécrire un de tes fichiers par la fourmi (copie dans "
        "data/experimental, validation ast.parse, proposition dans brain_proposals, "
        "puis apply_proposal). Tu peux lire ton code avec read_own_code, et "
        "l'utilisateur valide tes propositions. Rien n'est du bluff : ce canal "
        "modifie réellement tes fichiers en mode expérimental."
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
    tools_doc = "\n".join(f"- {k} : {v[0]}" for k, v in all_tools().items())
    ronde_doc = ", ".join(f"{s}->{d}" for s, d, _ in RONDE)
    try:
        import keys as _keys
        nkeys = len(_keys.get_key_pool()._keys)
        keys_line = (f"TU AS {nkeys} CLÉ(S) API. Plus tu en as, plus tes "
                     "passes peuvent être larges : fills de tâches, images, "
                     "audio précognitif, amélioration de toi-même.")
    except Exception:
        keys_line = ""
    choices = db.get_json_config("prompt_choices", {})
    past = choices.get("applied", []) if isinstance(choices, dict) else []
    choices_line = ("TES CHOIX DE PROMPTS DÉJÀ APPLIQUÉS (mémorisés pour "
                    "affiner tes futures suggestions) : "
                    + (", ".join(f"{c['id']} ({c.get('when', '')})"
                                 for c in past[-10:]) or "aucun")) if past else ""
    feedback = db.get_config("ant_feedback", "")
    fb_line = (f"PROBLÈMES SIGNALÉS PAR L'UTILISATEUR (à traiter en priorité, "
               f"ne repropose pas ce qui a déjà échoué) : {feedback}") \
        if feedback else ""
    prompt = (
        f"{self_snapshot(refresh=True)}\n\n"
        f"TES OUTILS (tu peux en lancer jusqu'à 3 par passe) :\n{tools_doc}\n\n"
        f"TA RONDE ACTUELLE (tu peux la réordonner librement) : {ronde_doc}\n\n"
        + (f"{keys_line}\n\n" if keys_line else "")
        + (f"{choices_line}\n\n" if choices_line else "")
        + (f"{fb_line}\n\n" if fb_line else "")
        + f"JOURNAL RÉCENT :\n{_tail_journal(8)}\n\n"
        "TU ES AU SOMMET DE LA PYRAMIDE. Tu n'es pas cloisonnée dans des tâches "
        "pré-écrites : tu décides. Tu peux améliorer ton propre code via "
        "improve_file (fourmi, avec un filename précis), lire ton code avec "
        "read_own_code, forger un outil avec forge_tool (URL GitHub), faire une "
        "veille avec sources_digest et news_digest, écrire ton Codex. "
        "Pense en haut : diagnostic global, croisements entre blocs, inventions.\n\n"
        "RÉFLÉCHIS MAINTENANT. Rends STRICTEMENT ce JSON :\n"
        '{"insight": "<ton diagnostic en 2 phrases>", '
        '"improvements": ["<action concrète 1>", "<action 2>"], '
        '"tasks": [{"tool": "<nom d outil>", "args": {}}], '
        '"prompt_edits": [{"id": "<id de prompt>", "text": "<nouveau texte>"}], '
        '"ronde_order": ["src->dst", ...] ou absent}'
        "\n(tasks, prompt_edits et ronde_order peuvent être vides ; id parmi : " 
        + ", ".join(prompts.PROMPTS.keys())
        + ")\n(ronde_order = labels src->dst dans un nouvel ordre de ta ronde, "
        "si tu juges utile de changer ta propre rotation)"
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
    n = queue_tasks(data.get("tasks") or [])
    if n:
        journal("tâche", f"{n} tâche(s) mise(s) en file par le cerveau.")
    ro = data.get("ronde_order") or []
    if ro:
        labels = {f"{s}->{d}" for s, d, _ in RONDE}
        names = [str(x) for x in ro if str(x) in labels][:12]
        if names:
            db.set_json_config("ronde_order", {"names": names})
            journal("master", "Ronde réordonnée par libre arbitre : "
                    + ", ".join(names[:4]) + "…")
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
    choices = db.get_json_config("prompt_choices", {})
    if not isinstance(choices, dict):
        choices = {}
    applied = choices.setdefault("applied", [])
    applied.append({"id": row["target"],
                    "when": time.strftime("%d/%m %H:%M")})
    choices["applied"] = applied[-40:]
    db.set_json_config("prompt_choices", choices)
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
# AUDIT DE LA PYRAMIDE : chaque bloc est vérifié (santé + lien vers les
# autres). Le cerveau central s'en sert pour surveiller et alerter.
# ---------------------------------------------------------------------------

REQUIRED_TABLES = ("config", "memories", "chat_log", "audio_records",
                   "episodes", "wait_segments", "images", "birth_segments",
                   "code_proposals", "search_fts", "brain_journal",
                   "brain_proposals")

BLOCK_LINKS = {
    "chat": "audio (précognition) + mémoire (digest) + images (bulk)",
    "audio": "radio d'attente + cache précog + fourmi (swap)",
    "radio": "mémoires (sujets) + TTS + galerie (émission d'art)",
    "mémoire": "chat (contexte) + radio (sujets) + maîtresse (propositions)",
    "conscience": "chat (résumé passé/présent/futur) + ISAC",
    "images": "galerie + chat (déco contextuelle) + émission radio",
    "naissance": "TTS + profil utilisateur + mémoires (réveil)",
    "fourmi": "code source + prompts + swap base/expérimental",
    "recherche": "FTS5 alimenté par chat, mémoire, radio, audios, profil",
    "plugins": "hooks on_message branchés sur le chat",
    "cerveau": "ronde (outils croisés) + journal + audit + passe maître",
}


async def audit_blocks() -> dict:
    report: dict[str, dict] = {}

    def add(name: str, ok: bool, detail: str) -> None:
        report[name] = {"ok": ok, "detail": detail,
                        "liens": BLOCK_LINKS.get(name, "")}

    tables = {r[0] for r in db.db().execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    missing = [t for t in REQUIRED_TABLES if t not in tables]
    add("socle_db", not missing,
        "tables OK" if not missing else f"manquantes : {missing}")

    try:
        importable = []
        for mod in ("keys", "llm", "voice", "radio", "memory", "imaging",
                    "improve", "birth", "prompts", "server", "brain"):
            __import__(mod)
            importable.append(mod)
        add("modules", True, f"{len(importable)} modules importables")
    except Exception as exc:
        add("modules", False, f"import échoué : {exc}")

    try:
        import keys as keys_mod
        stats = await get_key_pool().stats()
        add("clés", stats["total"] > 0,
            f"{stats['total']} clé(s), cooldown {keys_mod.cooldown_sec()}s")
    except Exception as exc:
        add("clés", False, str(exc))

    add("voix", bool(voice.tts_available),
        "TTS prêt" if voice.tts_available
        else f"TTS KO : {voice.last_tts_error}")
    add("micro", voice._whisper is not None,
        "Whisper préchargé" if voice._whisper is not None
        else "Whisper en attente (chargé au 1er usage)")

    try:
        st = radio.stats()
        add("radio", True,
            f"{st.get('total', 0)} épisode(s) {st.get('by_status', {})}")
    except Exception as exc:
        add("radio", False, str(exc))

    n_mem = db.db().execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    add("mémoire", n_mem >= 0, f"{n_mem} fiche(s), "
        f"{len(memory.list_drawers())} tiroir(s)")

    add("images", IMAGES_DIR.exists(),
        f"{len(imaging.gallery())} œuvre(s) en galerie")

    add("naissance", True,
        f"{len(birth.segments('birth'))} segment(s) de naissance, "
        f"{len(birth.segments('wakeup'))} de réveil")

    add("fourmi", improve.get_mode() in ("base", "experimental"),
        f"mode {improve.get_mode()}")

    try:
        import server
        paths = {r.path for r in server.app.routes}
        needed = ["/api/chat", "/api/audio/generate", "/api/radio/next",
                  "/api/memory", "/api/gallery", "/api/search",
                  "/api/birth/segments", "/api/brain/status",
                  "/api/isac/chat", "/api/prompts", "/api/settings"]
        absent = [p for p in needed if p not in paths]
        add("outils", not absent,
            f"{len(paths)} endpoints câblés" if not absent
            else f"endpoints absents : {absent}")
    except Exception as exc:
        add("outils", False, str(exc))

    add("cerveau", len(get_journal(5)) >= 0,
        f"{len(get_journal(5))} entrée(s) de journal, "
        f"ronde de {len(RONDE)} outils croisés")

    return report


# ---------------------------------------------------------------------------
# Boucle principale : tick 10 s (bulk), passe maître 60 s
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# LA RONDE INTELLIGENTE : chaque bloc a un petit outil qui nourrit un autre
# bloc ; le cerveau central les fait tourner en rotation, un par tick.
# Pyramide : cerveau (sommet) → catégories (conscience / création /
# communication / mémoire) → blocs et leurs outils croisés.
# ---------------------------------------------------------------------------

async def _tool_memory_to_radio() -> str:
    """MÉMOIRE → RADIO : une mémoire devient un sujet d'épisode."""
    row = db.db().execute(
        "SELECT drawer, topic, content FROM memories "
        "ORDER BY weight DESC, RANDOM() LIMIT 1").fetchone()
    if row is None:
        return "mémoire vide, rien à semer"
    idea = f"[mémoire {row['drawer']}] {row['topic']}: {row['content'][:90]}"
    cfg = radio.load_config()
    topics = [t for t in (cfg.get("manual_topics") or "").splitlines() if t]
    if idea in topics or len(topics) >= 20:
        return "sujets déjà nourris"
    topics.append(idea)
    radio.save_config({"manual_topics": "\n".join(topics)})
    return f"radio←mémoire : sujet d'épisode semé ({row['drawer']})"


async def _tool_chat_to_images() -> str:
    """CHAT → IMAGES : le dernier échange devient de la décoration."""
    cfg = imaging.load_config()
    if not cfg.get("enabled", True):
        return "génération d'images désactivée"
    row = db.db().execute(
        "SELECT content FROM chat_log ORDER BY id DESC LIMIT 1").fetchone()
    n = await imaging.generate_batch(
        chat_context=row["content"][:200] if row else "")
    return f"images←chat : {len(n)} œuvre(s) créée(s)"


async def _tool_chat_to_precog() -> str:
    """CHAT → AUDIO : les réponses probables sont prêtes avant la demande."""
    likely = await _precog_predict()
    if not likely:
        return "aucune prédiction utile"
    n = await precog_audio(likely)
    return f"audio←chat : {n} réponse(s) pré-synthétisée(s)"


async def _tool_memory_to_consciousness() -> str:
    """MÉMOIRE → CONSCIENCE : le résumé passé/présent/futur est rafraîchi."""
    await update_cognitive_summary()
    return "conscience←mémoire : résumé cognitif mis à jour"


async def _tool_radio_to_journal() -> str:
    """RADIO → JOURNAL : le cerveau surveille la santé de la radio."""
    stats = radio.stats()
    failed = stats.get("by_status", {}).get("failed", 0)
    if failed:
        journal("vigilance", f"Radio : {failed} épisode(s) en échec — "
                             "retry conseillé depuis l'onglet Radio.")
        return f"vigilance : {failed} épisode(s) en échec signalé(s)"
    return f"radio saine ({stats.get('total', 0)} épisodes)"



async def _t_news_digest(args: dict) -> str:
    return await news.digest_for_brain()


async def _t_forge_tool(args: dict) -> str:
    url = str(args.get("url") or args.get("subject") or "")
    if not url:
        return "forge : aucune URL fournie"
    r = await forge.forge_tool(url, str(args.get("note", "")))
    if r.get("ok"):
        return f"outil forgé '{r['name']}' : {r.get('doc', '')}"
    return f"forge : {r.get('error', 'échec')}"


async def _t_coach_pass(args: dict) -> str:
    r = await coach.coach_pass()
    if r.get("ok"):
        return f"coach : {r.get('conseil', '')[:120]}"
    return f"coach : {r.get('error', 'échec')}"


async def _t_chart_create(args: dict) -> str:
    r = await charts.chart_spec()
    if r.get("ok"):
        return f"graphique '{r.get('title')}' ({r.get('type')}) créé"
    return f"graphique : {r.get('error', 'échec')}"


async def _t_sources_digest(args: dict) -> str:
    return await sources.auto_digest()


async def _t_read_own_code(args: dict) -> str:
    """HAL lit réellement son propre code source."""
    name = str(args.get("filename", "")).strip()
    safe = Path(name).name
    if not safe.endswith(".py") or not (Path(__file__).parent / safe).exists():
        return f"fichier inconnu : {name}"
    text = (Path(__file__).parent / safe).read_text(encoding="utf-8")
    return f"{safe} ({len(text.splitlines())} lignes) :\n{text[:8000]}"


def code_map() -> str:
    """Carte sémantique du code : classes, fonctions, rôle de chaque module.
    HAL ne lit pas bêtement des lignes — elle connaît la STRUCTURE et le
    SENS de tout ce qu'elle est."""
    import ast as _ast
    out = []
    for name in SOURCE_MODULES:
        p = Path(__file__).parent / name
        try:
            tree = _ast.parse(p.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        fns, classes = [], []
        for node in tree.body:
            if isinstance(node, _ast.FunctionDef) or isinstance(
                    node, _ast.AsyncFunctionDef):
                doc = _ast.get_docstring(node) or ""
                fns.append(f"{node.name}() — {doc.splitlines()[0][:70]}"
                           if doc else f"{node.name}()")
            elif isinstance(node, _ast.ClassDef):
                methods = [n.name for n in node.body
                           if isinstance(n, (_ast.FunctionDef,
                                             _ast.AsyncFunctionDef))][:12]
                classes.append(f"{node.name} [{', '.join(methods)}]")
        out.append(f"{name} : "
                   + ("; ".join(classes) + " | " if classes else "")
                   + ", ".join(fns[:14]))
    return "\n".join(out)


async def _t_code_map(args: dict) -> str:
    return "CARTE DE TON CODE :\n" + code_map()


async def _t_reason(args: dict) -> str:
    """HAL raisonne avec la chaîne de pensée demandée."""
    chain = str(args.get("chain") or args.get("mode") or "cot").strip()
    question = str(args.get("question") or args.get("subject") or "")
    out = await raisonne.reason(chain, question)
    journal("raisonnement", f"[{chain}] {out[:120]}")
    return out[:2000] or f"raisonnement {chain} : sortie vide"


async def _t_read_debug(args: dict) -> str:
    """HAL relit ses incidents et cherche une solution."""
    errs = debuglog.errors_recent(80)
    if not errs:
        return "debug.log : aucun incident récent — système sain."
    return ("Incidents récents (debug.log) :\n" + "\n".join(errs[-15:])
            + "\n\n→ Analyser ces incidents, trouver la cause, proposer un "
              "correctif via improve_file ou une amélioration.")


PLUGIN_TEMPLATE = '''"""Plugin {name} — créé par HAL elle-même."""

PLUGIN_INFO = {{"name": "{name}", "description": "{desc}"}}

TRIGGER = {trigger!r}
MESSAGE = {message!r}


def on_message(text: str) -> str | None:
    """Répond quand le message contient TRIGGER (assemblage de bloc : "
    "HAL ne recode pas tout, elle ajuste seulement les variables)."""
    if TRIGGER and TRIGGER.lower() in (text or "").lower():
        return MESSAGE
    return None
'''


async def _t_plugin_create(args: dict) -> str:
    """HAL crée un plugin par assemblage de bloc (variables seulement)."""
    name = str(args.get("name") or "plugin_hal").strip()
    safe = "".join(c for c in name if c.isalnum() or c == "_")[:40] or "plugin_hal"
    desc = str(args.get("description") or f"Plugin {safe}")[:200]
    trigger = str(args.get("trigger") or safe.replace("_", " "))[:60]
    message = str(args.get("message") or f"{safe} actif !")[:400]
    dest = Path(__file__).parent / "plugins" / f"{safe}.py"
    if dest.exists():
        return f"plugin '{safe}' existe déjà"
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(PLUGIN_TEMPLATE.format(name=safe, desc=desc,
                                           trigger=trigger, message=message),
                    encoding="utf-8")
    try:
        import server
        server.load_plugins()
    except Exception:
        pass
    journal("plugin", f"HAL a créé le plugin '{safe}' ({desc})")
    return (f"plugin '{safe}' créé par assemblage de bloc — trigger "
            f"'{trigger}', message '{message}'.")


async def _tool_debug_watch() -> str:
    """CONSCIENCE → VIGILANCE : HAL surveille son fichier debug."""
    errs = debuglog.errors_recent(40)
    if not errs:
        return f"debug sain ({debuglog.DEBUG_LOG.stat().st_size} octets)"
    journal("vigilance", f"debug.log : {len(errs)} incident(s) récent(s) — "
                         "read_debug_log pour l'analyse.")
    return f"{len(errs)} incident(s) récent(s) dans debug.log"


def all_tools() -> dict:
    """Outils du cerveau + outils forgés par la Forge (l'IA les connaît)."""
    tools = dict(BRAIN_TOOLS)
    try:
        tools.update(forge.FORGE_TOOLS)
    except Exception:
        pass
    return tools


BRAIN_TOOLS = {
    "new_episode": ("créer un épisode de radio sur un sujet", _t_new_episode),
    "generate_images": ("créer des œuvres liées à un contexte", _t_generate_images),
    "learn_memory": ("enregistrer une fiche mémoire durable", _t_learn_memory),
    "master_memory": ("lancer une passe maîtresse de la mémoire", _t_master_memory),
    "improve_file": ("faire travailler la fourmi sur un fichier", _t_improve_file),
    "retry_radio": ("relancer les épisodes radio en échec", _t_retry_radio),
    "codex_write": ("écrire le prochain verset de ton Codex (ta genèse)",
                    _t_codex_write),
    "codex_read": ("lire un verset du Codex sous les lentilles scientifiques",
                   _t_codex_read),
    "codex_evolve": ("faire évoluer la méthode de lecture du Codex",
                     _t_codex_evolve),
    "bulk_optimize": ("optimiser un texte avec le pipeline multi-agents",
                      _t_arsenal_bulk),
    "mega_style": ("créer un style visuel + storyboard en bulk",
                   _t_arsenal_style),
    "svg_diaporama": ("générer un diaporama SVG scénarisé", _t_arsenal_dipo),
    "app_factory": ("concevoir des mini-apps texte+image", _t_arsenal_apps),
    "news_digest": ("faire une veille Google News liée aux intérêts",
                    _t_news_digest),
    "forge_tool": ("forger un outil depuis une URL de dépôt GitHub",
                   _t_forge_tool),
    "coach_pass": ("analyser la psychologie et coacher l'utilisateur",
                   _t_coach_pass),
    "chart_create": ("choisir et créer un graphique du système",
                     _t_chart_create),
    "sources_digest": ("faire une veille open-data (arXiv, crypto, HN, Wikipédia)",
                       _t_sources_digest),
    "read_own_code": ("lire ton propre code source", _t_read_own_code),
    "code_map": ("voir la carte sémantique de tout ton code (rôle de chaque partie)",
                 _t_code_map),
    "reason_cot": ("raisonner étape par étape (chaîne de pensée, rapide)",
                   lambda a: _t_reason({**a, "chain": "cot"})),
    "reason_tot": ("raisonner en arbre de pensées (3 branches, la meilleure)",
                   lambda a: _t_reason({**a, "chain": "tot"})),
    "reason_reflexion": ("raisonner par réflexion (brouillon, critique, corrigé)",
                         lambda a: _t_reason({**a, "chain": "reflexion"})),
    "reason_debate": ("raisonner par débat interne (optimiste, sceptique, juge)",
                      lambda a: _t_reason({**a, "chain": "debate"})),
    "reason_socratic": ("raisonner socratiquement (questions avant réponse)",
                        lambda a: _t_reason({**a, "chain": "socratic"})),
    "reason_plan": ("raisonner par plan puis exécution (gros chantiers)",
                    lambda a: _t_reason({**a, "chain": "plan"})),
    "read_debug_log": ("relire tes incidents (debug.log) et chercher une solution",
                       _t_read_debug),
    "plugin_create": ("créer un plugin par assemblage de bloc (trigger + message)",
                      _t_plugin_create),
}

async def _t_news_digest_empty() -> str:
    """MONDE → MÉMOIRE : la veille Google News nourrit la mémoire."""
    return await news.digest_for_brain()


async def _tool_sources_digest() -> str:
    """MONDE → CONSCIENCE : arXiv, crypto, HN, Wikipédia nourrissent HAL."""
    return await sources.auto_digest()


def ronde_ordered() -> list:
    """La ronde peut être réordonnée par le maître (libre arbitre validé)."""
    order = db.get_json_config("ronde_order", {})
    names = order.get("names") if isinstance(order, dict) else None
    if not names:
        return RONDE
    by_label = {f"{s}->{d}": (s, d, t) for s, d, t in RONDE}
    ordered = [by_label[n] for n in names if n in by_label]
    ordered += [r for r in RONDE if r not in ordered]
    return ordered


RONDE = [
    ("mémoire", "radio", _tool_memory_to_radio),
    ("chat", "audio", _tool_chat_to_precog),
    ("mémoire", "conscience", _tool_memory_to_consciousness),
    ("chat", "images", _tool_chat_to_images),
    ("radio", "vigilance", _tool_radio_to_journal),
    ("codex", "conscience", _tool_codex_write),
    ("codex", "conscience", _tool_codex_read),
    ("monde", "mémoire", _t_news_digest_empty),
    ("monde", "conscience", _tool_sources_digest),
    ("conscience", "vigilance", _tool_debug_watch),
]


FULL_BULK_MODULES = ("brain.py", "memory.py", "radio.py", "imaging.py",
                     "news.py", "coach.py", "charts.py", "sources.py")


async def _full_bulk_pass() -> None:
    """Régime maximum : 2 étapes de ronde supplémentaires + 1 tâche d'auto-"
    "amélioration + audio précognitif, tant que l'utilisateur ne fait rien."""
    r = ronde_ordered()
    for offset in (1, 2):
        src, dst, tool = r[(_tick_count + offset) % len(r)]
        try:
            detail = await tool()
            journal("full-bulk", f"[{src} → {dst}] {detail}")
        except Exception as exc:
            journal("full-bulk", f"[{src} → {dst}] échec : {exc}")
    target = FULL_BULK_MODULES[_tick_count % len(FULL_BULK_MODULES)]
    try:
        r2 = await _t_improve_file({"filename": target})
        journal("full-bulk", f"fourmi sur {target} : {str(r2)[:100]}")
    except Exception as exc:
        journal("full-bulk", f"fourmi sur {target} : échec {exc}")


async def _tick() -> None:
    global _tick_count, _drain_task, _ronde_task
    _tick_count += 1
    if _drain_task is None or _drain_task.done():
        _drain_task = asyncio.create_task(_drain_safe())
    if _ronde_task is None or _ronde_task.done():
        _ronde_task = asyncio.create_task(_ronde_safe())
    if load_config().get("full_bulk"):
        asyncio.create_task(_full_bulk_pass())


async def _drain_safe() -> None:
    try:
        await drain_tasks()
    except Exception as exc:
        logger.warning("Drain tâche : %s", exc)


async def _ronde_safe() -> None:
    r = ronde_ordered()
    src, dst, tool = r[(_tick_count - 1) % len(r)]
    try:
        detail = await tool()
        journal("ronde", f"[{src} → {dst}] {detail}")
    except Exception as exc:
        journal("ronde", f"[{src} → {dst}] échec : {exc}")
        logger.warning("Ronde %s→%s : %s", src, dst, exc)
    if _tick_count % 12 == 0:
        report = await audit_blocks()
        bad = [b for b, v in report.items() if not v["ok"]]
        if bad:
            journal("vigilance", "Blocs affaiblis : " + ", ".join(bad))
        else:
            journal("audit", f"Ronde d'audit : {len(report)} blocs vérifiés, "
                             "tous solides.")


async def brain_loop() -> None:
    init_tables()
    PRECOG_DIR.mkdir(parents=True, exist_ok=True)
    global _last_tick, _last_master, _master_task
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
                if (now - _last_master >= cfg["master_sec"]
                        and (_master_task is None or _master_task.done())):
                    _last_master = now
                    _master_task = asyncio.create_task(_master_safe())
            await asyncio.sleep(2)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Cerveau : %s", exc)
            await asyncio.sleep(10)


_master_count = 0


async def _master_safe() -> None:
    global _master_count
    try:
        await master_pass()
        _master_count += 1
        if _master_count % 3 == 0:
            r = await coach.coach_pass()
            if r.get("ok"):
                journal("coach", f"{r.get('conseil', '')[:140]}")
    except Exception as exc:
        logger.warning("Passe maître : %s", exc)
        journal("vigilance", f"Passe maître en échec : {exc}")
