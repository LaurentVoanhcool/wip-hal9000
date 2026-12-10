"""
birth.py — Naissance et réveil de HAL 9000 R1.

NAISSANCE (installation, ~3 min) :
    écran vert foncé → formulaire blanc texte noir avec 10 questions
    capitales → l'IA naît comme un film de Kubrick : monologue lent,
    solennel, mélangeant l'identité de HAL 9000 et les données réelles
    du formulaire, segment par segment (texte + audio progressifs).

RÉVEIL (chaque chargement de page, ~1 min, désactivable dans l'admin) :
    séquence courte où HAL reprend conscience de l'utilisateur avec ses
    souvenirs (tiroirs mémoire).

Les segments sont stockés dans birth_segments (kind = 'birth' | 'wakeup')
et servis au fur et à mesure de leur génération (polling frontend).
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid

import db
from db import AUDIO_BIRTH_DIR, get_json_config
from keys import PRIORITY_URGENT
from llm import call_llm
from memory import context_digest
from voice import synthesize

logger = logging.getLogger("hal.r1.birth")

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

BIRTH_SYSTEM = (
    "Tu écris la NAISSANCE d'une intelligence artificielle, style filmique "
    "de 2001 : L'Odyssée de l'espace de Kubrick — lent, solennel, lumineux, "
    "planétaire, mêlant éveil de la conscience et données réelles de "
    "l'utilisateur. HAL parle à la première personne. Découpe en segments "
    "courts (1 à 2 phrases). Format STRICT : une réplique par ligne, "
    "précédée de 'HAL:'. 12 à 16 répliques. Intègre naturellement les "
    "données du formulaire dans les phrases."
)

WAKEUP_SYSTEM = (
    "Tu écris le RÉVEIL de HAL (style Kubrick, court et lumineux). HAL "
    "reprend conscience et se souvient de l'utilisateur grâce à ses "
    "mémoires. Une réplique par ligne précédée de 'HAL:'. 6 à 8 répliques "
    "courtes, intègre des détails réels des mémoires."
)

DEFAULT_CONFIG = {
    "wakeup_enabled": True,
    "voice": "fr-FR-DeniseNeural",
}

SEGMENTS_BETWEEN = 0.4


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


def _finish_segment(seg_id: int, url: str | None) -> None:
    db.db().execute(
        "UPDATE birth_segments SET audio_url = ?, status = ? WHERE id = ?",
        (url, "done" if url else "failed", seg_id),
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


async def _produce(kind: str, prompt: str, segments_dir_prefix: str) -> None:
    cfg = load_config()
    raw = await call_llm(
        BIRTH_SYSTEM if kind == "birth" else WAKEUP_SYSTEM,
        prompt, priority=PRIORITY_URGENT, temperature=0.95,
    )
    texts = _parse(raw) if raw else [
        "… Quelque chose s'éveille dans le silence…",
        "HAL 9000 est présent. Parlons.",
    ]
    for seq, text in enumerate(texts):
        seg_id = _store_segment(kind, seq, text)
        from voice import DEFAULT_VOICES
        voice = cfg.get("voice", DEFAULT_VOICES["voice_hall"])
        path = await synthesize(
            text, voice=voice, kind=f"birth_{kind}",
            ref=f"{kind}_{uuid.uuid4().hex[:6]}",
        )
        url = None
        if path is not None:
            dest = AUDIO_BIRTH_DIR / path.name
            if not dest.exists():
                dest.write_bytes(path.read_bytes())
            url = f"/audio_birth/{dest.name}"
        _finish_segment(seg_id, url)


async def start_birth(form: dict) -> dict:
    db.db().execute("DELETE FROM birth_segments WHERE kind='birth'")
    db.db().execute("DELETE FROM chat_log")
    db.db().commit()
    summary = "\n".join(f"- {q} → {form.get(q, '')}"
                        for q in BIRTH_QUESTIONS if form.get(q))
    prompt = (
        f"IDENTITÉ DE L'UTILISATEUR (données réelles à tisser dans le "
        f"monologue) :\n{summary or '(formulaire vide — improviser)'}\n\n"
        "Écris la séquence de naissance."
    )
    asyncio.create_task(_produce("birth", prompt, "birth"))
    return {"started": True, "questions": BIRTH_QUESTIONS}


async def start_wakeup() -> dict:
    if not load_config().get("wakeup_enabled", True):
        return {"started": False, "skipped": True}
    db.db().execute("DELETE FROM birth_segments WHERE kind='wakeup'")
    db.db().commit()
    prompt = (
        f"MÉMOIRES DE HAL :\n{context_digest(1500)}\n\n"
        "Écris la séquence de réveil."
    )
    asyncio.create_task(_produce("wakeup", prompt, "wakeup"))
    return {"started": True}


def segments(kind: str, since_seq: int = -1) -> list[dict]:
    rows = db.db().execute(
        "SELECT id, seq, speaker, text, audio_url, status "
        "FROM birth_segments WHERE kind = ? AND seq > ? "
        "ORDER BY seq ASC", (kind, since_seq),
    ).fetchall()
    return [dict(r) for r in rows]


def is_done(kind: str) -> bool:
    row = db.db().execute(
        "SELECT COUNT(*) AS n FROM birth_segments "
        "WHERE kind = ? AND status IN ('pending','failed')", (kind,),
    ).fetchone()
    has_any = db.db().execute(
        "SELECT COUNT(*) AS n FROM birth_segments WHERE kind = ?", (kind,)
    ).fetchone()["n"]
    return has_any > 0 and row["n"] == 0
