"""
voice.py — Voix de HAL 9000 R1.

    - synthèse  : edge_tts (voix homme fr-FR-HenriNeural / femme
                  fr-FR-DeniseNeural, paramétrables),
    - concat    : ffmpeg concat demuxer si dispo, sinon concat binaire mp3,
    - transcription : faster-whisper small int8 CPU (webm du navigateur).

Tout audio produit est enregistré dans audio_records (texte + URL) pour la
recherche intelligente.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path

import db
from db import AUDIO_TTS_DIR

logger = logging.getLogger("hal.r1.voice")

DEFAULT_VOICES = {
    "voice_male": "fr-FR-HenriNeural",
    "voice_female": "fr-FR-DeniseNeural",
    "voice_hall": "fr-FR-DeniseNeural",
}


def clean_speak(text: str) -> str:
    return re.sub(r"[*_`#>]", "", text or "").strip()


def _register_audio(text: str, url: str, kind: str, ref: str = "") -> None:
    db.db().execute(
        "INSERT INTO audio_records (text, url, kind, ref, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (text, url, kind, ref, time.time()),
    )
    db.db().commit()
    db.fts_index(ref=ref or f"a{url}", kind="audio", title=kind, body=text)


async def synthesize(text: str, voice: str | None = None,
                     rate: str = "+0%", kind: str = "tts",
                     ref: str = "") -> Path | None:
    text = clean_speak(text)
    if not text:
        return None
    voices = {**DEFAULT_VOICES,
              **db.get_json_config("voice_config", DEFAULT_VOICES)}
    voice = voice or voices.get("voice_hall", "fr-FR-DeniseNeural")
    try:
        import edge_tts
    except ImportError:
        logger.error("edge-tts non installé.")
        return None
    out = AUDIO_TTS_DIR / f"tts_{int(time.time())}_{uuid.uuid4().hex[:8]}.mp3"
    try:
        communicate = edge_tts.Communicate(text, voice=voice, rate=rate)
        await communicate.save(str(out))
    except Exception as exc:
        logger.warning("TTS échoué : %s", exc)
        return None
    if not out.exists() or out.stat().st_size < 256:
        return None
    url = f"/audio_tts/{out.name}"
    _register_audio(text, url, kind, ref)
    return out


async def synthesize_many(texts: list[tuple[str, str]],
                          out_dir: Path) -> list[Path]:
    """Synthétise une liste (speaker, texte) et retourne les mp3 dans l'ordre."""
    voices = {**DEFAULT_VOICES,
              **db.get_json_config("voice_config", DEFAULT_VOICES)}
    paths: list[Path] = []
    for i, (speaker, text) in enumerate(texts):
        clean = clean_speak(text)
        if not clean:
            continue
        voice = voices.get(
            "voice_male" if speaker.lower().startswith(("h", "lui", "homme"))
            else "voice_female"
        )
        out = out_dir / f"seg_{i:03d}_{uuid.uuid4().hex[:6]}.mp3"
        try:
            import edge_tts
            communicate = edge_tts.Communicate(clean, voice=voice)
            await communicate.save(str(out))
            if out.exists() and out.stat().st_size > 256:
                paths.append(out)
        except Exception as exc:
            logger.warning("Segment %d TTS échoué : %s", i, exc)
    return paths


async def concat(paths: list[Path], out: Path) -> bool:
    if not paths:
        return False
    if len(paths) == 1:
        shutil.copyfile(paths[0], out)
        return True
    if shutil.which("ffmpeg"):
        list_file = out.with_suffix(".txt")
        list_file.write_text(
            "".join(f"file '{p.as_posix()}'\n" for p in paths), encoding="utf-8"
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-f", "concat", "-safe", "0",
                "-i", str(list_file), "-c", "copy", str(out),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
        except Exception as exc:
            logger.debug("ffmpeg concat exception : %s", exc)
        finally:
            list_file.unlink(missing_ok=True)
        if out.exists() and out.stat().st_size > 256:
            return True
    try:
        with open(out, "wb") as w:
            for p in paths:
                w.write(p.read_bytes())
        return out.stat().st_size > 256
    except OSError as exc:
        logger.warning("Concat binaire échoué : %s", exc)
        return False


_whisper = None
_whisper_lock = asyncio.Lock()


async def transcribe(webm_bytes: bytes) -> str:
    global _whisper
    if not webm_bytes:
        return ""
    async with _whisper_lock:
        if _whisper is None:
            from faster_whisper import WhisperModel
            logger.info("Chargement Whisper small (CPU int8)...")
            _whisper = WhisperModel("small", device="cpu",
                                    compute_type="int8")
    with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as f:
        f.write(webm_bytes)
        path = f.name
    try:
        segments, _ = await asyncio.to_thread(
            _whisper.transcribe, path, language="fr", vad_filter=True,
            beam_size=1,
        )
        return " ".join(seg.text for seg in segments).strip()
    finally:
        try:
            if os.path.exists(path):
                os.unlink(path)
        except OSError:
            pass
