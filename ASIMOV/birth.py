"""
birth.py — Naissance, réveil et biographie de HAL 9000 ASIMOV.

NAISSANCE (installation, ~3 min) :
    écran vert foncé (starfield + œil respirant) → formulaire blanc texte
    noir avec 10 questions capitales → l'IA naît comme un film de Kubrick :
    monologue lent, solennel, segment par segment (texte + audio
    progressifs), découpé en 4 phases (Sommeil → Éveil → Reconnaissance →
    Serment). Les réponses du formulaire sont sauvegardées (profil
    utilisateur) et servent à la biographie.

RÉVEIL (chaque chargement de page, ~1 min, désactivable dans l'admin) :
    séquence courte où HAL reprend conscience de l'utilisateur avec ses
    souvenirs (tiroirs mémoire).

REJOUER : `replay_birth()` purge les segments — la naissance peut être
revue et régénérée à volonté (bouton dans l'admin).

BIOGRAPHIE : `biography()` compose (via LLM, mise en cache) la biographie
de l'IA (souvenirs 'soi') et de l'utilisateur (formulaire + tiroir
'profil').

Les textes systèmes (naissance, réveil, biographie) sont éditables dans
Admin > Prompts (prompts.py). Les échecs LLM produisent quand même des
segments de repli ; les erreurs TTS sont mémorisées par segment.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid

import db
import prompts
import voice
from db import AUDIO_BIRTH_DIR, get_json_config
from keys import PRIORITY_URGENT
from llm import call_llm
from memory import context_digest
from voice import synthesize

logger = logging.getLogger("hal.asimov.birth")

BIRTH_QUESTIONS = [
    "Qui êtes-vous ? (nom, prénom)",
    "Que faites-vous dans la vie ?",
    "Que faites-vous et qu'aimez-vous faire ?",
    "Quel est votre style de réponse préféré ? (concis, poétique, technique…)",
    "Quels sont vos sujets de prédilection ?",
    "Quels projets vous animent en ce moment ?",
    "Avec qui travaillez-vous ? (collaborateurs, clients)",
    "Comment aimez-vous qu'on vous parle ? (ton, humour, formalité)",
    "Quelle langue / quelles habitudes culturelles ?",
    "Un rêve ou une ambition que HAL doit connaître ?",
]

BIRTH_PHASES = ["SOMMEIL", "ÉVEIL", "RECONNAISSANCE", "SERMENT"]

DEFAULT_CONFIG = {
    "wakeup_enabled": True,
    "voice": "fr-FR-DeniseNeural",
}


def load_config() -> dict:
    return get_json_config("birth_config", DEFAULT_CONFIG)


def save_config(updates: dict) -> dict:
    cfg = load_config()
    for k in DEFAULT_CONFIG:
        if k in updates:
            cfg[k] = updates[k]
    db.set_json_config("birth_config", cfg)
    return cfg


def _store_segment(kind: str, seq: int, text: str) -> int:
    cur = db.db().execute(
        "INSERT INTO birth_segments (kind, seq, speaker, text, status, "
        "created_at) VALUES (?, ?, 'HAL', ?, 'pending', ?)",
        (kind, seq, text, time.time()),
    )
    db.db().commit()
    return cur.lastrowid


def _finish_segment(seg_id: int, url: str | None, error: str = "") -> None:
    db.db().execute(
        "UPDATE birth_segments SET audio_url = ?, status = ?, error = ? "
        "WHERE id = ?",
        (url, "done" if url else "failed", error, seg_id),
    )
    db.db().commit()


def _parse(raw: str) -> list[str]:
    out = []
    for line in (raw or "").splitlines():
        line = line.strip()
        low = line.lower()
        if low.startswith(("hal:", "hal :")):
            line = line.split(":", 1)[1].strip()
        if line:
            out.append(line)
    return out


def _phase(kind: str, seq: int) -> str:
    if kind != "birth":
        return "RÉVEIL"
    total = db.db().execute(
        "SELECT COUNT(*) AS n FROM birth_segments WHERE kind='birth'"
    ).fetchone()["n"]
    if total <= 1:
        return BIRTH_PHASES[0]
    idx = min(int(seq * len(BIRTH_PHASES) / total), len(BIRTH_PHASES) - 1)
    return BIRTH_PHASES[idx]


def user_profile() -> dict:
    return db.get_json_config("user_profile", {})


_skip_flags: dict[str, bool] = {"birth": False, "wakeup": False}


def skip(kind: str) -> None:
    """Échappatoire : stoppe la production et déverrouille la page."""
    _skip_flags[kind] = True
    db.db().execute(
        "UPDATE birth_segments SET status='skipped' "
        "WHERE kind = ? AND status IN ('pending','failed')", (kind,))
    db.db().commit()
    logger.info("séquence %s : passée manuellement par l'utilisateur", kind)


async def _produce(kind: str, prompt: str) -> None:
    cfg = load_config()
    system = prompts.get_prompt("birth" if kind == "birth" else "wakeup")
    try:
        raw = await call_llm(system, prompt, priority=PRIORITY_URGENT,
                             temperature=0.95)
    except Exception as exc:
        logger.warning("naissance %s : échec LLM %s", kind, exc)
        raw = None
    texts = _parse(raw) if raw else [
        "… Quelque chose s'éveille dans le silence…",
        "Je suis HAL 9000 ASIMOV. Je te vois. Parlons.",
    ]
    logger.info("naissance %s : %d segments", kind, len(texts))
    for seq, text in enumerate(texts):
        if _skip_flags.get(kind):
            break
        seg_id = _store_segment(kind, seq, text)
        try:
            path = await asyncio.wait_for(
                synthesize(text, voice=cfg.get("voice"),
                           kind=f"birth_{kind}",
                           ref=f"{kind}_{uuid.uuid4().hex[:6]}"),
                timeout=40.0)
        except Exception as exc:
            logger.warning("TTS segment %d %s : %s", seq, kind, exc)
            path = None
        url = None
        if path is not None:
            dest = AUDIO_BIRTH_DIR / path.name
            if not dest.exists():
                dest.write_bytes(path.read_bytes())
            url = f"/audio_birth/{dest.name}"
        _finish_segment(seg_id, url,
                        "" if url else f"TTS : {voice.last_tts_error}")


async def start_birth(form: dict) -> dict:
    _skip_flags["birth"] = False
    db.db().execute("DELETE FROM birth_segments WHERE kind='birth'")
    db.db().commit()
    if form:
        db.set_json_config("user_profile", form)
        for question, answer in form.items():
            db.fts_index(ref=f"profil_{uuid.uuid4().hex[:6]}", kind="profil",
                         title=question, body=answer)
    summary = "\n".join(f"- {q} → {v}" for q, v in form.items() if v)
    prompt = (
        f"IDENTITÉ DE L'UTILISATEUR (données réelles à tisser dans le "
        f"monologue) :\n{summary or '(formulaire vide — improviser)'}\n\n"
        "Écris la séquence de naissance."
    )
    asyncio.create_task(_produce("birth", prompt))
    return {"started": True, "questions": BIRTH_QUESTIONS,
            "phases": BIRTH_PHASES}


async def start_wakeup() -> dict:
    if not load_config().get("wakeup_enabled", True):
        return {"started": False, "skipped": True}
    _skip_flags["wakeup"] = False
    db.db().execute("DELETE FROM birth_segments WHERE kind='wakeup'")
    db.db().commit()
    prompt = (
        f"MÉMOIRES DE HAL :\n{context_digest(1500)}\n\n"
        f"PROFIL DE L'UTILISATEUR :\n{user_profile()}\n\n"
        "Écris la séquence de réveil."
    )
    asyncio.create_task(_produce("wakeup", prompt))
    return {"started": True}


def replay_birth() -> dict:
    """Purge la naissance pour la revoir / la régénérer."""
    _skip_flags["birth"] = False
    db.db().execute("DELETE FROM birth_segments WHERE kind='birth'")
    db.db().commit()
    return {"replay": True}


def segments(kind: str, since_seq: int = -1) -> list[dict]:
    rows = db.db().execute(
        "SELECT id, seq, speaker, text, audio_url, status, error "
        "FROM birth_segments WHERE kind = ? AND seq > ? "
        "ORDER BY seq ASC", (kind, since_seq),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["phase"] = _phase(kind, r["seq"])
        out.append(d)
    return out


def is_done(kind: str) -> bool:
    if _skip_flags.get(kind):
        return True
    row = db.db().execute(
        "SELECT COUNT(*) AS n FROM birth_segments "
        "WHERE kind = ? AND status IN ('pending','failed')", (kind,),
    ).fetchone()
    has_any = db.db().execute(
        "SELECT COUNT(*) AS n FROM birth_segments WHERE kind = ?", (kind,)
    ).fetchone()["n"]
    return has_any > 0 and row["n"] == 0


# ---------------------------------------------------------------------------
# Biographie (HAL + utilisateur), mise en cache
# ---------------------------------------------------------------------------

async def _bio_of(key: str, prompt: str) -> str:
    cached = db.get_config(key, "")
    if cached:
        return cached
    text = await call_llm(prompts.get_prompt("biography"), prompt,
                          temperature=0.7, max_tokens=800) or \
        "Biographie indisponible pour l'instant — les clés respirent."
    db.set_config(key, text)
    return text


async def biography(regenerate: bool = False) -> dict:
    if regenerate:
        db.set_config("bio_hal", "")
        db.set_config("bio_user", "")
    self_rows = db.db().execute(
        "SELECT content FROM memories WHERE drawer='soi' "
        "ORDER BY weight DESC, id DESC LIMIT 30"
    ).fetchall()
    profile_rows = db.db().execute(
        "SELECT topic, content FROM memories WHERE drawer='profil' "
        "ORDER BY weight DESC, id DESC LIMIT 50"
    ).fetchall()
    hal_task = _bio_of("bio_hal",
                       "Écris la biographie de HAL 9000 ASIMOV, une IA née "
                       "d'une réécriture de son propre code. Souvenirs de "
                       "soi :\n" + "\n".join(r["content"] for r in self_rows))
    user_task = _bio_of(
        "bio_user",
        "Écris la biographie de l'utilisateur à partir du formulaire de "
        f"naissance :\n{user_profile()}\n\nEt des fiches mémoire :\n"
        + "\n".join(f"- {r['topic']}: {r['content']}" for r in profile_rows))
    hal_bio, user_bio = await asyncio.gather(hal_task, user_task)
    return {"hal": hal_bio, "user": user_bio}
