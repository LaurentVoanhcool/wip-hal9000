"""
radio.py — Radio contextuelle de HAL 9000 R1.

Deux flux :
    1. ÉPISODES : émissions homme/femme générées en BULK à partir du
       contexte des chats, des tiroirs mémoire et des sujets manuels
       (champ multi-lignes dans l'admin). La playlist tourne en continu.
    2. AUDIO D'ATTENTE : quand l'utilisateur demande l'audio d'une réponse
       (long à créer), l'IA déroule un dialogue d'attente épisodique
       (trame homme/femme pré-générée, servie segment par segment) nourri
       par TOUTES les mémoires. L'utilisateur n'attend jamais dans le vide.

Créneaux : chaque épisode a une catégorie (matinée/après-midi/soir/nuit).
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

import db
from db import AUDIO_EPISODES_DIR, AUDIO_WAIT_DIR, get_json_config
from keys import PRIORITY_BULK
from llm import call_llm
from memory import context_digest
from voice import concat, synthesize_many

logger = logging.getLogger("hal.r1.radio")

DEFAULT_CONFIG = {
    "manual_topics": "",
    "voice_male": "fr-FR-HenriNeural",
    "voice_female": "fr-FR-DeniseNeural",
    "episodes_per_cycle": 3,
    "style": "radio culturelle vivante, ton complice, jamais ennuyeux",
}

RADIO_SYSTEM = (
    "Tu es l'Agent Maître d'une radio non-stop qui parle de l'utilisateur, "
    "de ses sujets, des réponses de l'IA et des mémoires du système. "
    "Tu écris des dialogues radio LUI (homme) / ELLE (femme) en français. "
    "Format STRICT, une réplique par ligne : "
    "LUI: <réplique>\nELLE: <réplique>\n... "
    "8 à 12 répliques. Accroche forte, contenu riche issu du contexte, "
    "fin qui donne envie de rester."
)


def _slot_now() -> str:
    h = time.localtime().tm_hour
    if 6 <= h < 12:
        return "matinee"
    if 12 <= h < 18:
        return "apres_midi"
    if 18 <= h < 23:
        return "soir"
    return "nuit"


def load_config() -> dict:
    return get_json_config("radio_config", DEFAULT_CONFIG)


def save_config(updates: dict) -> dict:
    cfg = load_config()
    for k in DEFAULT_CONFIG:
        if k in updates:
            cfg[k] = updates[k]
    db.set_json_config("radio_config", cfg)
    return cfg


def _topics_pool() -> list[str]:
    cfg = load_config()
    return [t.strip() for t in (cfg.get("manual_topics") or "").splitlines()
            if t.strip()]


def _episode_prompt(extra_topic: str = "") -> str:
    cfg = load_config()
    return (
        f"CONTEXTE MÉMOIRE :\n{context_digest(2000)}\n\n"
        f"CRÉNEAU : {_slot_now()}. STYLE : {cfg.get('style', '')}\n"
        + (f"SUJET IMPOSÉ : {extra_topic}\n" if extra_topic else "")
        + "Écris le dialogue du prochain épisode."
    )


def _parse_dialogue(raw: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        low = line.lower()
        if low.startswith(("lui:", "lui :", "h:", "homme:")):
            out.append(("LUI", line.split(":", 1)[1].strip()))
        elif low.startswith(("elle:", "elle :", "f:", "femme:")):
            out.append(("ELLE", line.split(":", 1)[1].strip()))
    return out


def _title_from(raw: str, fallback: str) -> str:
    first = next((l for l in (raw or "").splitlines() if l.strip()), fallback)
    return (first.strip().lstrip("# ").replace("LUI:", "").strip()[:90]
            or fallback)


# ---------------------------------------------------------------------------
# Épisodes
# ---------------------------------------------------------------------------

async def generate_episode(extra_topic: str = "") -> int | None:
    raw = await call_llm(RADIO_SYSTEM, _episode_prompt(extra_topic),
                         priority=PRIORITY_BULK, temperature=1.0)
    if not raw:
        return None
    dialogue = _parse_dialogue(raw)
    if len(dialogue) < 4:
        return None
    title = _title_from(raw, "Épisode sans titre")
    category = _slot_now()
    cur = db.db().execute(
        "INSERT INTO episodes (title, category, script, status, created_at) "
        "VALUES (?, ?, ?, 'generating', ?)",
        (title, category, raw, time.time()),
    )
    db.db().commit()
    ep_id = cur.lastrowid
    out = AUDIO_EPISODES_DIR / f"ep_{ep_id}.mp3"
    segs_dir = AUDIO_EPISODES_DIR / f"ep_{ep_id}_segs"
    segs_dir.mkdir(exist_ok=True)
    paths = await synthesize_many(dialogue, segs_dir)
    ok = await concat(paths, out)
    status = "done" if ok else "failed"
    url = f"/audio_episodes/{out.name}" if ok else None
    db.db().execute(
        "UPDATE episodes SET status = ?, audio_url = ? WHERE id = ?",
        (status, url, ep_id),
    )
    db.db().commit()
    db.fts_index(ref=f"e{ep_id}", kind="episode", title=title, body=raw)
    return ep_id


def playlist(limit: int = 50) -> list[dict]:
    rows = db.db().execute(
        "SELECT id, title, category, audio_url, status, played_count, "
        "last_played, created_at FROM episodes "
        "ORDER BY (status='done') DESC, played_count ASC, id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def next_episode() -> dict | None:
    slot = _slot_now()
    row = db.db().execute(
        "SELECT * FROM episodes WHERE status='done' "
        "ORDER BY (category=?) DESC, played_count ASC, id ASC LIMIT 1",
        (slot,),
    ).fetchone()
    if row is None:
        row = db.db().execute(
            "SELECT * FROM episodes WHERE status='done' "
            "ORDER BY played_count ASC, id ASC LIMIT 1"
        ).fetchone()
    if row is None:
        return None
    db.db().execute(
        "UPDATE episodes SET played_count = played_count + 1, "
        "last_played = ? WHERE id = ?", (time.time(), row["id"]),
    )
    db.db().commit()
    return dict(row)


def stats() -> dict:
    rows = db.db().execute(
        "SELECT status, COUNT(*) AS n FROM episodes GROUP BY status"
    ).fetchall()
    total = db.db().execute("SELECT COUNT(*) AS n FROM episodes").fetchone()
    return {"total": total["n"],
            "by_status": {r["status"]: r["n"] for r in rows}}


async def cleanup(max_episodes: int = 120) -> int:
    rows = db.db().execute(
        "SELECT id FROM episodes ORDER BY id DESC LIMIT -1 OFFSET ?",
        (max_episodes,),
    ).fetchall()
    n = 0
    for r in rows:
        row = db.db().execute(
            "SELECT audio_url FROM episodes WHERE id = ?", (r["id"],)
        ).fetchone()
        if row and row["audio_url"]:
            f = AUDIO_EPISODES_DIR / Path(row["audio_url"]).name
            f.unlink(missing_ok=True)
        db.db().execute("DELETE FROM episodes WHERE id = ?", (r["id"],))
        n += 1
    db.db().commit()
    return n


# ---------------------------------------------------------------------------
# Audio d'attente (dialogue homme/femme déroulé pendant la génération)
# ---------------------------------------------------------------------------

class WaitingTrack:
    """Trame d'attente : segments générés d'avance, servis au fil de l'eau."""

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        self.seq = 0
        self.buffer: asyncio.Queue[dict] = asyncio.Queue()
        self.done = False

    async def start(self, context_hint: str = "") -> None:
        await self._producer(context_hint)

    async def _producer(self, hint: str) -> None:
        try:
            for part in range(6):
                prompt = (
                    f"CONTEXTE MÉMOIRE :\n{context_digest(1800)}\n\n"
                    + (f"SUJET DU MOMENT : {hint}\n" if hint else "")
                    + f"Écris la suite du dialogue d'attente (partie "
                      f"{part + 1}/6), 4 à 6 répliques, varie les angles "
                      "(anecdotes, croisements de thèmes, questions à "
                      "l'auditeur)."
                )
                raw = await call_llm(RADIO_SYSTEM, prompt,
                                     priority=PRIORITY_BULK,
                                     temperature=1.0)
                dialogue = _parse_dialogue(raw) if raw else []
                if not dialogue:
                    await self.buffer.put({
                        "seq": self.seq, "speaker": "ELLE",
                        "text": "… la connexion avec HAL se poursuit…",
                        "audio_url": None, "done": False,
                    })
                    self.seq += 1
                    continue
                segs_dir = AUDIO_WAIT_DIR / self.job_id
                segs_dir.mkdir(exist_ok=True)
                paths = await synthesize_many(dialogue, segs_dir)
                for i, (speaker, text) in enumerate(dialogue):
                    url = None
                    if i < len(paths):
                        url = f"/audio_wait/{self.job_id}/{paths[i].name}"
                    await self.buffer.put({
                        "seq": self.seq, "speaker": speaker, "text": text,
                        "audio_url": url, "done": False,
                    })
                    self.seq += 1
        except Exception as exc:
            logger.warning("Producteur d'attente arrêté : %s", exc)
        finally:
            self.done = True
            await self.buffer.put({"seq": self.seq, "done": True})

    async def next_segment(self, timeout: float = 20.0) -> dict | None:
        try:
            return await asyncio.wait_for(self.buffer.get(), timeout=timeout)
        except asyncio.TimeoutError:
            return {"seq": self.seq, "wait": True, "done": False}


_tracks: dict[str, WaitingTrack] = {}


def start_waiting_track(job_id: str, hint: str = "") -> WaitingTrack:
    track = WaitingTrack(job_id)
    _tracks[job_id] = track
    asyncio.create_task(track.start(hint))
    return track


def get_waiting_track(job_id: str) -> WaitingTrack | None:
    track = _tracks.get(job_id)
    if track and track.done:
        _tracks.pop(job_id, None)
    return track


# ---------------------------------------------------------------------------
# Boucle de fond : génère les épisodes en continu (BULK)
# ---------------------------------------------------------------------------

async def radio_loop() -> None:
    while True:
        try:
            pending = db.db().execute(
                "SELECT COUNT(*) AS n FROM episodes "
                "WHERE status IN ('pending','generating')"
            ).fetchone()["n"]
            total = db.db().execute(
                "SELECT COUNT(*) AS n FROM episodes WHERE status='done'"
            ).fetchone()["n"]
            if pending == 0 and total < 200:
                topics = _topics_pool()
                extra = topics[int(time.time()) % len(topics)] if topics else ""
                await generate_episode(extra)
        except Exception as exc:
            logger.warning("Boucle radio : %s", exc)
        await asyncio.sleep(60.0)
