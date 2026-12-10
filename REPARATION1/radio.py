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

Robustesse :
    - parsing tolérant du dialogue (markdown, puces, tirets),
    - en cas d'échec TTS, l'épisode passe en 'text_only' (script conservé,
      rejouable) au lieu d'être perdu,
    - chaque épisode mémorise son erreur (`error`) et peut être relancé
      (`retry_episode`),
    - l'état du TTS (`voice.preflight_tts`) évite de créer des épisodes
      audio condamnés.

Créneaux : chaque épisode a une catégorie (matinée/après-midi/soir/nuit).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path

import db
import voice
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
    "Format STRICT, une réplique par ligne, sans mise en forme markdown : "
    "LUI: <réplique>\nELLE: <réplique>\n... "
    "8 à 12 répliques. Accroche forte, contenu riche issu du contexte, "
    "fin qui donne envie de rester."
)

_DIALOGUE_RE = re.compile(
    r"^\s*[*_#>\-\s]*\**(lui|elle|h|f|homme|femme)\**\s*[:：\-–—]\s*\**(.+?)\**\s*$",
    re.IGNORECASE,
)
_MALE = ("lui", "h", "homme")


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
        m = _DIALOGUE_RE.match(line)
        if not m:
            continue
        speaker = "LUI" if m.group(1).lower() in _MALE else "ELLE"
        text = m.group(2).strip()
        if text:
            out.append((speaker, text))
    return out


def _title_from(raw: str, fallback: str) -> str:
    first = next((l for l in (raw or "").splitlines() if l.strip()), fallback)
    return (first.strip().lstrip("# ").replace("LUI:", "").strip()[:90]
            or fallback)


def _set_episode(ep_id: int, status: str, url: str | None = None,
                 error: str = "") -> None:
    db.db().execute(
        "UPDATE episodes SET status = ?, audio_url = ?, error = ? "
        "WHERE id = ?", (status, url, error, ep_id),
    )
    db.db().commit()


# ---------------------------------------------------------------------------
# Épisodes
# ---------------------------------------------------------------------------

async def generate_episode(extra_topic: str = "") -> int | None:
    raw = await call_llm(RADIO_SYSTEM, _episode_prompt(extra_topic),
                         priority=PRIORITY_BULK, temperature=1.0)
    if not raw:
        return None
    dialogue = _parse_dialogue(raw)
    if len(dialogue) < 3:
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
    db.fts_index(ref=f"e{ep_id}", kind="episode", title=title, body=raw)

    if voice.tts_available is False:
        _set_episode(ep_id, "text_only",
                     error=f"TTS indisponible : {voice.last_tts_error}")
        return ep_id

    out = AUDIO_EPISODES_DIR / f"ep_{ep_id}.mp3"
    segs_dir = AUDIO_EPISODES_DIR / f"ep_{ep_id}_segs"
    segs_dir.mkdir(exist_ok=True)
    paths = await synthesize_many(dialogue, segs_dir)
    if not paths:
        _set_episode(ep_id, "text_only",
                     error=f"TTS échoué : {voice.last_tts_error}")
        return ep_id
    ok = await concat(paths, out)
    if ok:
        _set_episode(ep_id, "done", f"/audio_episodes/{out.name}")
    else:
        _set_episode(ep_id, "text_only", error="concat audio échouée")
    return ep_id


async def retry_episode(ep_id: int) -> bool:
    row = db.db().execute(
        "SELECT title, category, script FROM episodes WHERE id = ?",
        (ep_id,),
    ).fetchone()
    if row is None:
        return False
    dialogue = _parse_dialogue(row["script"])
    if len(dialogue) < 3:
        _set_episode(ep_id, "failed", error="script illisible")
        return False
    if voice.tts_available is False:
        _set_episode(ep_id, "text_only",
                     error=f"TTS indisponible : {voice.last_tts_error}")
        return False
    out = AUDIO_EPISODES_DIR / f"ep_{ep_id}.mp3"
    segs_dir = AUDIO_EPISODES_DIR / f"ep_{ep_id}_segs"
    segs_dir.mkdir(exist_ok=True)
    paths = await synthesize_many(dialogue, segs_dir)
    if not paths:
        _set_episode(ep_id, "text_only",
                     error=f"TTS échoué : {voice.last_tts_error}")
        return False
    ok = await concat(paths, out)
    if ok:
        _set_episode(ep_id, "done", f"/audio_episodes/{out.name}")
        return True
    _set_episode(ep_id, "text_only", error="concat audio échouée")
    return False


def playlist(limit: int = 50) -> list[dict]:
    rows = db.db().execute(
        "SELECT id, title, category, script, audio_url, status, error, "
        "played_count, last_played, created_at FROM episodes "
        "ORDER BY (status='done') DESC, (status='text_only') DESC, "
        "played_count ASC, id DESC LIMIT ?",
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
            "by_status": {r["status"]: r["n"] for r in rows},
            "tts_available": voice.tts_available,
            "tts_error": voice.last_tts_error}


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


async def generate_gallery_episode() -> dict | None:
    """Émission radio qui accompagne la galerie : thème = images récentes."""
    rows = db.db().execute(
        "SELECT prompt FROM images ORDER BY id DESC LIMIT 12"
    ).fetchall()
    if not rows:
        return None
    theme = " ; ".join(r["prompt"][:120] for r in rows)
    topic = (
        f"ÉMISSION SPÉCIALE GALERIE D'ART : commente comme des critiques "
        f"d'art les œuvres nées de ces thèmes visuels : {theme}"
    )
    ep_id = await generate_episode(topic)
    return {"episode_id": ep_id}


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
    consecutive_fail = 0
    while True:
        try:
            if voice.tts_available is False:
                await asyncio.sleep(300.0)
                continue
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
                ep_id = await generate_episode(extra)
                if ep_id is None:
                    consecutive_fail += 1
                else:
                    consecutive_fail = 0
        except Exception as exc:
            logger.warning("Boucle radio : %s", exc)
        await asyncio.sleep(60.0 if consecutive_fail < 3 else 300.0)
