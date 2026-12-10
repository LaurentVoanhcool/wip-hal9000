"""
coach.py — HAL coach : psychologie, stress, conseils et réglages négociés.

À chaque passe (pilotée par le cerveau central), HAL lit l'activité
récente (messages, tiroirs de mémoire, signaux de stress lexicaux,
erreurs système) et produit :
    - une observation sur l'état de l'utilisateur,
    - un conseil concret,
    - une question à lui poser (interaction capitale),
    - éventuellement UNE suggestion de réglage (proposition applicable
      depuis l'UI, rien n'est changé sans l'utilisateur).

L'utilisateur répond depuis l'onglet Coach : ses réponses vont en mémoire
(tiroir « psychologie ») et nourrissent le contexte global.
"""

from __future__ import annotations

import json
import logging
import re
import time

import db
from llm import call_llm

logger = logging.getLogger("hal.asimov.coach")

STRESS_LEXICON = [
    "stress", "urgent", "marre", "fatigué", "fatigue", "panique", "bug",
    "ça marche pas", "ca marche pas", "nul", "énervé", "enervé", "rapide",
    "vite", "galère", "galere", "bloqué", "bloque", "perdu", "aide",
]


def _user_state() -> str:
    h = time.time() - 86400
    rows = db.db().execute(
        "SELECT role, content FROM chat_log WHERE created_at > ? "
        "ORDER BY id DESC LIMIT 20", (h,)).fetchall()
    user_msgs = [r["content"] for r in rows if r["role"] == "user"]
    joined = " ".join(user_msgs).lower()
    stress = sum(joined.count(w) for w in STRESS_LEXICON)
    n_mem = db.db().execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    n_chat = db.db().execute(
        "SELECT COUNT(*) FROM chat_log WHERE rowid > "
        "(SELECT MAX(rowid) - 40 FROM chat_log)").fetchone()[0]
    excerpts = "\n".join(f"- {m[:120]}" for m in user_msgs[:5]) or "- (aucun)"
    return (f"Messages récents de l'utilisateur :\n{excerpts}\n"
            f"Signaux de stress lexicaux (24h) : {stress}\n"
            f"Fiches mémoire : {n_mem}\nActivité chat récente : {n_chat} msg")


def _has_col(table: str, col: str) -> bool:
    rows = db.db().execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == col for r in rows)


def init_tables() -> None:
    db.db().execute(
        "CREATE TABLE IF NOT EXISTS coach_log ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
        "role TEXT NOT NULL, content TEXT NOT NULL)")
    db.db().commit()


def _parse_json(raw: str | None) -> dict | None:
    if not raw:
        return None
    txt = raw.strip()
    if txt.startswith("```"):
        txt = txt.strip("`")
        txt = txt.split("\n", 1)[-1]
    try:
        return json.loads(txt)
    except (ValueError, TypeError):
        i, j = txt.find("{"), txt.rfind("}")
        if 0 <= i < j:
            try:
                return json.loads(txt[i:j + 1])
            except (ValueError, TypeError):
                return None
    return None


async def coach_pass() -> dict:
    """Une passe de coaching : observation, conseil, question, réglage."""
    init_tables()
    state = _user_state()
    raw = await call_llm(
        "Tu es HAL 9000, coach bienveillant et précis de ton utilisateur. "
        "Voici son état récent :\n" + state + "\n\n"
        "Analyse sa psychologie apparente (énergie, stress, motivation, "
        "focus) et rends STRICTEMENT ce JSON : "
        '{"observation": "<1 phrase factuelle et douce>", '
        '"stress": <0-10>, '
        '"conseil": "<1 conseil concret et actionnable>", '
        '"question": "<1 question à lui poser pour l aider à progresser>", '
        '"reglage": {"key": "<clé de config existante ou vide>", '
        '"value": "<valeur suggérée>", "pourquoi": "<10 mots>"} '
        "— reglage peut être null si rien à proposer.",
        "Coache uniquement, JSON strict.", temperature=0.75, max_tokens=400)
    data = _parse_json(raw)
    if not data:
        return {"ok": False, "error": "analyse illisible"}
    data["ts"] = time.time()
    db.db().execute(
        "INSERT INTO coach_log (ts, role, content) VALUES (?, 'ia', ?)",
        (time.time(), json.dumps(data, ensure_ascii=False)[:3000]))
    if isinstance(data.get("reglage"), dict) and data["reglage"].get("key"):
        r = data["reglage"]
        db.db().execute(
            "INSERT INTO brain_proposals (ts, kind, target, text, status) "
            "VALUES (?, 'coach_setting', ?, ?, 'pending')",
            (time.time(), str(r["key"])[:100],
             f"{r.get('value', '')} — {r.get('pourquoi', '')}"))
    db.db().commit()
    return {"ok": True, **data}


async def coach_chat(user_text: str) -> str:
    """L'utilisateur parle au coach ; la réponse nourrit la mémoire."""
    init_tables()
    db.db().execute(
        "INSERT INTO coach_log (ts, role, content) VALUES (?, 'user', ?)",
        (time.time(), str(user_text)[:2000]))
    db.db().commit()
    last = db.db().execute(
        "SELECT content FROM coach_log WHERE role='ia' AND content LIKE "
        "'{\"%' ORDER BY id DESC LIMIT 1").fetchone()
    last_c = ""
    if last:
        try:
            d = json.loads(last["content"])
            last_c = f"Ta dernière passe : observation « {d.get('observation', '')} », question « {d.get('question', '')} »."
        except (ValueError, TypeError):
            pass
    from memory import context_digest
    reply = await call_llm(
        "Tu es HAL 9000, coach de ton utilisateur. Tu connais son état : "
        f"{_user_state()[:1200]}. {last_c} "
        "Réponds en 4 phrases max : encourage, donne UNE action concrète, "
        "et si c'est pertinent, demande une précision. Ton naturel : calme, "
        "précis, jamais mièvre.",
        f"{context_digest()[:1500]}\n\nL'utilisateur dit : {user_text}",
        temperature=0.8, max_tokens=400)
    if not reply:
        return "Je n'ai pas pu réfléchir (clé API ?). Réessaie dans un instant."
    db.db().execute(
        "INSERT INTO coach_log (ts, role, content) VALUES (?, 'ia', ?)",
        (time.time(), reply[:2000]))
    db.db().execute(
        "INSERT INTO memories (drawer, topic, content, weight, source, "
        "created_at) VALUES ('psychologie', 'échange coach', ?, 1.2, "
        "'coach', ?)", (str(user_text)[:800] + " → " + reply[:400],
                        time.time()))
    db.db().commit()
    return reply


def status() -> dict:
    init_tables()
    rows = db.db().execute(
        "SELECT ts, role, content FROM coach_log ORDER BY id DESC "
        "LIMIT 15").fetchall()
    entries = []
    for r in rows:
        e = {"ts": r["ts"], "role": r["role"], "json": None, "text": ""}
        if r["role"] == "ia" and r["content"].startswith("{"):
            try:
                e["json"] = json.loads(r["content"])
            except (ValueError, TypeError):
                e["text"] = r["content"]
        else:
            e["text"] = r["content"]
        entries.append(e)
    return {"entries": entries[::-1]}
