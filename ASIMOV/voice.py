"""
voice.py — Voix de HAL 9000 R1.

Deux moteurs de synthèse, en cascade :
    1. edge_tts (Henri / Denise, qualité neuronale) — nécessite Internet,
    2. **Windows SAPI** via PowerShell (System.Speech) — hors ligne,
       toujours présent sur Windows : si edge-tts échoue (réseau, 403,
       version), on bascule automatiquement sur SAPI en .wav.

    - concat : ffmpeg si dispo, sinon concat binaire mp3, ou concat WAV
      native (stdlib `wave`) quand les segments viennent de SAPI,
    - transcription : faster-whisper small int8 CPU (webm du navigateur).

Robustesse :
    - chaque synthèse est retentée une fois,
    - la dernière erreur est mémorisée (`last_tts_error`) et affichée
      dans l'admin et /api/health,
    - `preflight_tts()` teste le TTS au démarrage.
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
import wave
from pathlib import Path

import db
from db import AUDIO_TTS_DIR

logger = logging.getLogger("hal.asimov.voice")

DEFAULT_VOICES = {
    "voice_male": "fr-FR-HenriNeural",
    "voice_female": "fr-FR-DeniseNeural",
    "voice_hall": "fr-FR-DeniseNeural",
}

last_tts_error: str = ""
tts_available: bool | None = None

_tts_fail_streak = 0
_tts_open_until = 0.0
_tts_last_log = 0.0
_TTS_BREAKER_THRESHOLD = 3
_TTS_BREAKER_COOLDOWN = 60.0


def tts_blocked() -> bool:
    return time.time() < _tts_open_until


def _tts_fail(exc: Exception) -> None:
    global last_tts_error, _tts_last_log
    last_tts_error = f"{type(exc).__name__}: {exc}"[:300]
    if time.time() - _tts_last_log >= 30.0:
        _tts_last_log = time.time()
        logger.warning("TTS échoué : %s (les suivants seront silencieux "
                       "30 s)", last_tts_error)


def clean_speak(text: str) -> str:
    return re.sub(r"[*_`#>|]", "", text or "").strip()


def _register_audio(text: str, url: str, kind: str, ref: str = "") -> None:
    db.db().execute(
        "INSERT INTO audio_records (text, url, kind, ref, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (text, url, kind, ref, time.time()),
    )
    db.db().commit()
    db.fts_index(ref=ref or f"a{url}", kind="audio", title=kind, body=text)


# ---------------------------------------------------------------------------
# Moteur 1.5 : Piper (local, instantané, aucune latence réseau)
# ---------------------------------------------------------------------------

PIPER_DIR = Path(__file__).resolve().parent / "piper"
PIPER_MODEL = PIPER_DIR / "fr_FR-siwis-medium.onnx"


def piper_available() -> bool:
    exe = PIPER_DIR / ("piper.exe" if os.name == "nt" else "piper")
    return exe.exists() and PIPER_MODEL.exists()


async def _piper_tts(text: str, out: Path) -> bool:
    """Synthèse via Piper en local : rapide, hors ligne, qualité neuronale."""
    if not piper_available():
        return False
    exe = PIPER_DIR / ("piper.exe" if os.name == "nt" else "piper")
    try:
        proc = await asyncio.create_subprocess_exec(
            str(exe), "-m", str(PIPER_MODEL), "-f", str(out), "-q",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(
            proc.communicate(text.encode("utf-8")), timeout=30.0)
    except Exception as exc:
        _tts_fail(exc)
        return False
    ok = out.exists() and out.stat().st_size > 1024
    if ok:
        global tts_available
        tts_available = True
    else:
        global last_tts_error
        last_tts_error = "Piper : fichier wav non produit"
    return ok


# ---------------------------------------------------------------------------
# Moteur 2 : Windows SAPI (hors ligne, toujours disponible sur Windows)
# ---------------------------------------------------------------------------

async def _sapi_tts(text: str, out: Path) -> bool:
    """Synthèse via Windows SAPI en .wav (PowerShell System.Speech)."""
    if not shutil.which("powershell"):
        return False
    escaped = (text or "").replace("'", "''")
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$fr = $s.GetInstalledVoices() | "
        "Where-Object { $_.VoiceInfo.Culture.Name -like 'fr*' } | "
        "Select-Object -First 1; "
        "if ($fr) { $s.SelectVoice($fr.VoiceInfo.Name) }; "
        "$s.Rate = 0; "
        f"$s.SetOutputToWaveFile('{out.as_posix()}'); "
        f"$s.Speak('{escaped}'); "
        "$s.Dispose()"
    )
    try:
        proc = await asyncio.create_subprocess_exec(
            "powershell", "-NoProfile", "-Command", ps,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=30.0)
    except Exception as exc:
        _tts_fail(exc)
        return False
    ok = out.exists() and out.stat().st_size > 1024
    if not ok:
        global last_tts_error
        last_tts_error = "SAPI : fichier wav non produit"
    return ok


# ---------------------------------------------------------------------------
# Moteur 1 : edge_tts
# ---------------------------------------------------------------------------

async def _edge_tts(text: str, voice: str, out: Path) -> bool:
    try:
        import edge_tts
    except ImportError as exc:
        _tts_fail(exc)
        return False
    for attempt in (1, 2):
        try:
            communicate = edge_tts.Communicate(text, voice=voice)
            await communicate.save(str(out))
            if out.exists() and out.stat().st_size > 256:
                global tts_available
                tts_available = True
                return True
            raise RuntimeError("fichier audio vide ou absent")
        except Exception as exc:
            _tts_fail(exc)
            if attempt == 2:
                return False
            await asyncio.sleep(1.5)
    return False


async def _tts_one(text: str, voice: str, out: Path) -> Path | None:
    """edge_tts (qualité) → Piper (local, instantané) → SAPI (système).

    Coupe-circuit : après 3 échecs complets consécutifs, la voix se taire
    60 s au lieu de bloquer chaque appel (mode texte seul, puis re-test).
    """
    global _tts_fail_streak, _tts_open_until
    if tts_blocked():
        return None
    path: Path | None = None
    if await _edge_tts(text, voice, out):
        path = out
    else:
        piper_out = out.with_suffix(".wav")
        if await _piper_tts(text, piper_out):
            path = piper_out
        else:
            sapi_out = out.with_suffix(".sapi.wav")
            if await _sapi_tts(text, sapi_out):
                path = sapi_out
    if path is not None:
        _tts_fail_streak = 0
        _tts_open_until = 0.0
        return path
    _tts_fail_streak += 1
    if _tts_fail_streak >= _TTS_BREAKER_THRESHOLD:
        _tts_open_until = time.time() + _TTS_BREAKER_COOLDOWN
        _tts_fail_streak = 0
        last_tts_error = ("voix coupée 60 s (3 échecs TTS consécutifs) — "
                          "HAL continue en texte seul")
        logger.warning("Coupe-circuit TTS : %s", last_tts_error)
    return None


async def synthesize(text: str, voice: str | None = None,
                     rate: str = "+0%", kind: str = "tts",
                     ref: str = "") -> Path | None:
    text = clean_speak(text)
    if not text:
        return None
    voices = {**DEFAULT_VOICES,
              **db.get_json_config("voice_config", DEFAULT_VOICES)}
    voice = voice or voices.get("voice_hall", "fr-FR-DeniseNeural")
    out = AUDIO_TTS_DIR / f"tts_{int(time.time())}_{uuid.uuid4().hex[:8]}.mp3"
    path = await _tts_one(text, voice, out)
    if path is None:
        return None
    _register_audio(text, f"/audio_tts/{path.name}", kind, ref)
    return path


async def synthesize_many(texts: list[tuple[str, str]],
                          out_dir: Path) -> list[Path]:
    """Synthétise une liste (speaker, texte), fichiers retournés dans l'ordre."""
    voices = {**DEFAULT_VOICES,
              **db.get_json_config("voice_config", DEFAULT_VOICES)}
    out_dir.mkdir(parents=True, exist_ok=True)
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
        path = await _tts_one(clean, voice, out)
        if path is not None:
            paths.append(path)
    return paths


# ---------------------------------------------------------------------------
# Concaténation : ffmpeg, ou WAV native (stdlib) si segments SAPI
# ---------------------------------------------------------------------------

def _concat_wav(paths: list[Path], out: Path) -> bool:
    """Concatène des .wav de mêmes paramètres sans ffmpeg (stdlib wave)."""
    params = None
    frames: list[bytes] = []
    try:
        for p in paths:
            with wave.open(str(p), "rb") as w:
                current = (w.getnchannels(), w.getsampwidth(),
                           w.getframerate())
                if params is None:
                    params = current
                elif current != params:
                    logger.warning("Concat WAV : paramètres hétérogènes.")
                    return False
                frames.append(w.readframes(w.getnframes()))
        with wave.open(str(out), "wb") as w:
            w.setnchannels(params[0])
            w.setsampwidth(params[1])
            w.setframerate(params[2])
            for f in frames:
                w.writeframes(f)
        return out.stat().st_size > 1024
    except (wave.Error, OSError) as exc:
        logger.warning("Concat WAV échouée : %s", exc)
        return False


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
                "-i", str(list_file), str(out),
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
    if all(p.suffix.lower() == ".wav" for p in paths):
        return _concat_wav(paths, out.with_suffix(".wav"))
    try:
        with open(out, "wb") as w:
            for p in paths:
                w.write(p.read_bytes())
        return out.stat().st_size > 256
    except OSError as exc:
        logger.warning("Concat binaire échoué : %s", exc)
        return False


async def preflight_tts() -> bool:
    """Teste le TTS une fois au démarrage ; résultat exposé via /api/health."""
    global tts_available
    path = await synthesize("Test de voix.", kind="preflight",
                            ref="preflight")
    tts_available = path is not None
    if not tts_available:
        logger.error("PREFLIGHT TTS ÉCHOUÉ : %s — ni edge-tts ni SAPI "
                     "n'ont répondu.", last_tts_error)
    return tts_available


_whisper = None
_whisper_lock = asyncio.Lock()


async def preload_whisper() -> bool:
    """Précharge Whisper au démarrage (micro prêt dès la 1re parole)."""
    global _whisper
    async with _whisper_lock:
        if _whisper is None:
            try:
                from faster_whisper import WhisperModel
                logger.info("Préchargement Whisper small (CPU int8)...")
                _whisper = WhisperModel("small", device="cpu",
                                        compute_type="int8")
            except Exception as exc:
                logger.warning("Whisper non préchargé : %s", exc)
                return False
    return True


async def transcribe(webm_bytes: bytes) -> str:
    global _whisper
    if not webm_bytes:
        return ""
    async with _whisper_lock:
        if _whisper is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise RuntimeError(
                    "Mon oreille (faster-whisper) n'est pas installée dans ce "
                    "Python. Tu as lancé le Python GLOBAL : ferme cette "
                    "fenêtre et relance install_asimov.bat (il utilise le "
                    "venv tout seul).") from exc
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
