"""
memory.py — Mémoire en tiroirs de HAL 9000 R1.

Architecture :
    - Tiroirs (drawers) : catégories auto-gérées par l'IA maîtresse
      (profil, métier, goûts, projets, relations, en_cours, soi).
    - Chaque tiroir contient des fiches (topic + contenu + poids).
    - L'IA maîtresse (tournée en BULK via les clés) :
        1. organise la mémoire (crée/déplace/fusionne des tiroirs),
        2. propose des contenus croisés (articles, émissions) sur les
           thèmes traversants,
        3. écrit des questions indispensables à l'utilisateur pour progresser,
        4. alimente la radio et les images avec le contexte global.

Tout est persisté dans `memories` + `config` (proposals / questions JSON).
"""

from __future__ import annotations

import json
import logging
import time

import db
from db import get_config, set_config
from keys import PRIORITY_BULK, PRIORITY_NORMAL, PRIORITY_URGENT
from llm import call_llm

logger = logging.getLogger("hal.r1.memory")

DEFAULT_DRAWERS = ["profil", "metier", "gouts", "projets", "relations",
                   "en_cours", "soi"]

PROPOSALS_KEY = "memory_proposals"
QUESTIONS_KEY = "memory_questions"
CUSTOM_DRAWERS_KEY = "custom_drawers"
MASTER_CHAT_KEY = "master_chat"


def custom_drawers() -> list[str]:
    try:
        return json.loads(db.get_config(CUSTOM_DRAWERS_KEY, "[]"))
    except (ValueError, TypeError):
        return []


def create_drawer(name: str) -> dict:
    name = (name or "").strip().lower().replace(" ", "_")
    if not name or not all(c.isalnum() or c == "_" for c in name):
        return {"error": "nom de tiroir invalide"}
    drawers = custom_drawers()
    if name not in DEFAULT_DRAWERS and name not in drawers:
        drawers.append(name)
        db.set_config(CUSTOM_DRAWERS_KEY, json.dumps(drawers))
    return {"drawer": name, "drawers": DEFAULT_DRAWERS + drawers}


def all_drawer_names() -> list[str]:
    return DEFAULT_DRAWERS + custom_drawers()


async def master_chat(user_text: str) -> str:
    """Dialogue direct avec l'IA maîtresse (interaction capitale)."""
    try:
        history = json.loads(db.get_config(MASTER_CHAT_KEY, "[]"))
    except (ValueError, TypeError):
        history = []
    hist = "\n".join(f"{'UTILISATEUR' if m['role'] == 'user' else 'MAÎTRE'}: "
                     f"{m['content'][:400]}" for m in history[-8:])
    proposals = get_proposals()
    prop_json = json.dumps(proposals["proposals"][-5:], ensure_ascii=False)
    quest_json = json.dumps(proposals["questions"][-5:], ensure_ascii=False)
    system = (
        "Tu es l'IA maîtresse de HAL 9000 R1. Tu gères la mémoire en "
        "tiroirs, tu l'optimises en continu et tu dialogues directement "
        "avec l'utilisateur pour améliorer tout le système : le chat, la "
        "radio, les réponses, la mémoire. Chaque interaction est capitale : "
        "pose les bonnes questions, propose des améliorations concrètes, "
        "mémorise ce que tu apprends. Réponds en français.\n\n"
        f"MÉMOIRE :\n{context_digest(3000)}\n\n"
        f"PROPOSITIONS EN COURS : {prop_json}\n"
        f"QUESTIONS POSÉES : {quest_json}\n\nHISTORIQUE MAÎTRE :\n{hist or '(vide)'}"
    )
    reply = await call_llm(system, user_text, priority=PRIORITY_URGENT,
                           temperature=0.9, max_tokens=1000) or \
        "Je suis momentanément hors ligne — réessaie."
    history.append({"role": "user", "content": user_text})
    history.append({"role": "assistant", "content": reply})
    db.set_config(MASTER_CHAT_KEY, json.dumps(history[-40:],
                                              ensure_ascii=False))
    cur = db.db().execute(
        "INSERT INTO chat_log (role, content, channel, created_at) "
        "VALUES ('assistant', ?, 'master', ?)", (reply, time.time()),
    )
    db.db().commit()
    db.fts_index(ref=f"mchat{cur.lastrowid}", kind="master", title="maîtresse",
                 body=f"{user_text} {reply}")
    return reply


def add_memory(drawer: str, content: str, topic: str = "",
               weight: float = 1.0, source: str = "chat") -> int:
    drawer = (drawer or "en_cours").strip().lower().replace(" ", "_")
    cur = db.db().execute(
        "INSERT INTO memories (drawer, topic, content, weight, source, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (drawer, topic, content, weight, source, time.time()),
    )
    db.db().commit()
    db.fts_index(ref=f"m{cur.lastrowid}", kind="memoire", title=drawer,
                 body=f"{topic} {content}")
    return cur.lastrowid


def list_drawers() -> list[dict]:
    rows = db.db().execute(
        "SELECT drawer, COUNT(*) AS n, SUM(weight) AS w "
        "FROM memories GROUP BY drawer ORDER BY w DESC"
    ).fetchall()
    return [dict(r) for r in rows]


def get_drawer(drawer: str, limit: int = 50) -> list[dict]:
    rows = db.db().execute(
        "SELECT id, drawer, topic, content, weight, source, created_at "
        "FROM memories WHERE drawer = ? ORDER BY weight DESC, id DESC "
        "LIMIT ?", (drawer, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def context_digest(max_chars: int = 3000) -> str:
    """Résumé compact de toute la mémoire pour nourrir les prompts."""
    parts: list[str] = []
    total = 0
    for d in list_drawers():
        rows = get_drawer(d["drawer"], limit=6)
        if not rows:
            continue
        block = f"[{d['drawer']}]\n" + "\n".join(
            f"- {r['topic'] + ' : ' if r['topic'] else ''}{r['content']}"
            for r in rows
        )
        parts.append(block)
        total += len(block)
        if total > max_chars:
            break
    return "\n\n".join(parts) if parts else "(mémoire vide)"


async def learn_from_exchange(question: str, answer: str) -> None:
    """Extrait 0 à 3 fiches mémoire durables d'un échange."""
    system = (
        "Tu es le gestionnaire de mémoire d'une IA. À partir de l'échange, "
        "extrais 0 à 3 fiches de mémorisation durables sur l'utilisateur ou "
        "ses sujets. Réponds STRICTEMENT en JSON : "
        '[{"drawer":"profil|metier|gouts|projets|relations|en_cours",'
        '"topic":"court","content":"une phrase","weight":1.0}]'
    )
    raw = await call_llm(system, f"UTILISATEUR : {question}\nIA : {answer[:2000]}",
                         priority=PRIORITY_NORMAL, temperature=0.3,
                         max_tokens=500)
    if not raw:
        return
    try:
        start, end = raw.find("["), raw.rfind("]")
        items = json.loads(raw[start:end + 1])
        for it in items if isinstance(items, list) else []:
            if isinstance(it, dict) and it.get("content"):
                add_memory(it.get("drawer", "en_cours"), it["content"],
                           it.get("topic", ""), float(it.get("weight", 1)),
                           "learning")
    except (ValueError, TypeError) as exc:
        logger.debug("Extraction mémoire échouée : %s", exc)


async def run_master() -> dict:
    """Passe de l'IA maîtresse : propositions croisées + questions."""
    digest = context_digest(2500)
    proposals: list = []
    questions: list = []
    try:
        proposals = json.loads(get_config(PROPOSALS_KEY, "[]"))
        questions = json.loads(get_config(QUESTIONS_KEY, "[]"))
    except (ValueError, TypeError):
        proposals, questions = [], []

    sys_org = (
        "Tu es l'IA maîtresse d'un système de mémoire en tiroirs. Ton but : "
        "améliorer le dialogue humain-IA. Tu as le résumé de la mémoire. "
        "1) Propose 3 à 5 CONTENUS CROISÉS (articles, émissions, analyses) "
        "à partir des thèmes traversants, surtout croisés. "
        "2) Liste 3 QUESTIONS indispensables à poser à l'utilisateur pour "
        "réellement progresser. "
        'Réponds STRICTEMENT en JSON : {"proposals":[{"title":"","theme":"",'
        '"why":""}],"questions":["..."]}'
    )
    raw = await call_llm(sys_org, digest, priority=PRIORITY_BULK,
                         temperature=0.8)
    if raw:
        try:
            start, end = raw.find("{"), raw.rfind("}")
            data = json.loads(raw[start:end + 1])
            for p in data.get("proposals", []):
                if isinstance(p, dict) and p.get("title"):
                    p.setdefault("created_at", time.time())
                    proposals.append(p)
            for q in data.get("questions", []):
                if isinstance(q, str) and q not in questions:
                    questions.append(q)
            proposals = proposals[-40:]
            questions = questions[-20:]
            set_config(PROPOSALS_KEY, json.dumps(proposals, ensure_ascii=False))
            set_config(QUESTIONS_KEY, json.dumps(questions, ensure_ascii=False))
        except (ValueError, TypeError) as exc:
            logger.warning("Réponse maîtresse illisible : %s", exc)

    for p in proposals[-3:]:
        add_memory("en_cours", f"Proposition : {p.get('title')} — "
                               f"{p.get('why', '')}", p.get("theme", ""),
                   0.8, "master")
    return {"proposals": proposals, "questions": questions}


def get_proposals() -> dict:
    try:
        return {
            "proposals": json.loads(get_config(PROPOSALS_KEY, "[]")),
            "questions": json.loads(get_config(QUESTIONS_KEY, "[]")),
        }
    except (ValueError, TypeError):
        return {"proposals": [], "questions": []}


def clear_all() -> None:
    db.db().execute("DELETE FROM memories")
    db.db().commit()
