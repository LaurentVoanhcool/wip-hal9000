"""
warmup.py — Moteur de warmups audio pour HAL 9000 V2.

Ce module génère les dialogues radio (LUI / ELLE), les synthétise en audio,
les concatène et les stocke pour réutilisation. Il est appelé par server.py
(mode live), par radio_manager.py (mode liaison), par installation.py (seed
massif) et par les workers de prefetch.

Modes supportés :
    - live       : déclenché à la fin d'un enregistrement/question (URGENT)
    - prefetch   : génération à l'avance pour les sujets probables (BULK)
    - liaison    : transitions / billets d'humeur pour la radio (BULK)

Le mode "transition" est géré séparément par generate_transition().

Dépendances internes : keys.py (pool de clés partagé)
Dépendances externes : httpx, edge_tts (installé par le .bat), ffmpeg (optionnel)
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shutil
import sqlite3
import time
import uuid
from pathlib import Path
from typing import List, Optional

import httpx

from keys import (
    get_key_pool,
    PRIORITY_URGENT,
    PRIORITY_NORMAL,
    PRIORITY_BULK,
    KEY_TYPE_TEXT,
)

# ---------------------------------------------------------------------------
# Configuration globale
# ---------------------------------------------------------------------------
logger = logging.getLogger("hal.warmup")

AGNES_BASE = "https://apihub.agnes-ai.com/v1"
AGNES_TEXT_MODEL = "agnes-3.0-flash"
AGNES_TEXT_MODEL_FALLBACK = "agnes-2.5-flash"

WARMUP_DIR = Path("audio_warmup")
RADIO_DIR = Path("audio_radio")
TMP_DIR = WARMUP_DIR / "tmp"
DB_FILE = Path("hall_memory.db")
CONFIG_FILE = Path("config.json")

for _d in (WARMUP_DIR, RADIO_DIR, TMP_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Prompt et configuration par défaut
# ---------------------------------------------------------------------------
DEFAULT_DIALOGUE_PROMPT = (
    "Tu es scénariste radio pour une émission nocturne entre LUI (voix masculine "
    "grave) et ELLE (voix féminine claire). Génère un dialogue LONG de "
    "{target_replies} répliques alternant exactement \"LUI:\" et \"ELLE:\", "
    "pour viser {target_minutes} minutes à l'oral (≈ 20 s par réplique). "
    "Sujet : {question}. Intègre ces éléments du profil : {memory}. "
    "Ton : {tone}. Fais des digressions savantes (anecdotes, citations, "
    "actualité). Ne mentionne jamais que tu es une IA, ne dis jamais "
    "\"je vais chercher\". Termine par : ELLE: « et pendant ce temps, "
    "HAL réfléchit... ». Réponds UNIQUEMENT avec les lignes de dialogue, "
    "sans introduction ni conclusion ni markdown."
)

DEFAULT_CONFIG = {
    "dialogue_prompt": DEFAULT_DIALOGUE_PROMPT,
    "target_minutes": 12,
    "target_replies": 50,
    "max_tokens_dialogue": 2400,
    "voice_male": "fr-FR-HenriNeural",
    "voice_female": "fr-FR-DeniseNeural",
    "tts_rate": "+0%",
    "inter_reply_pause_ms": 300,
    "intro_audio_url": None,
    "outro_audio_url": None,
    "transition_text": None,
    "transition_voice": "random",
    "max_warmup_duration_sec": 300,
    "max_parallel_tts": 10,
    "live_short_replies": 10,
    "fallback_question": "la vie, l'univers, et le reste",
    "tone": "vif, drôle, cultivé, complice",
    "prefetch_enabled": True,
    "prefetch_interval_min": 5,
    "prefetch_topics_count": 5,
    "max_parallel_warmup_jobs": 3,
    "category_blacklist": [],
    "radio_reuse_threshold": 3,
}

# ---------------------------------------------------------------------------
# Catégories et détection heuristique
# ---------------------------------------------------------------------------
_CATEGORY_KEYWORDS = {
    "Philosophie": [
        "philosoph", "sens", "conscience", "exist", "morale", "éthique",
        "dieu", "vérit", "libert", "métaphys", "kant", "nietzsche",
        "socrate", "spinoza", "heidegger",
    ],
    "Géopolitique": [
        "guerre", "politi", "pays", "frontière", "ukrain", "russie",
        "chine", "euro", "état", "diplomat", "otan", "élection",
        "président", "sanction", "traité",
    ],
    "Code": [
        "code", "python", "javascript", "programme", "algorithm", "debug",
        "fonction", "variable", "api", "git", "compile", "bug", "script",
    ],
    "Musique": [
        "musique", "chanson", "jazz", "rock", "guitare", "piano",
        "symphonie", "mélodie", "opéra", "compositeur", "album",
    ],
    "Cinéma": [
        "film", "cinéma", "réalisateur", "acteur", "scène", "kubrick",
        "hitchcock", "pellicule", "montage", "scénario",
    ],
    "Sciences": [
        "science", "physique", "chimie", "biologie", "quantique",
        "espace", "étoile", "atome", "relativ", "adn", "cellule",
        "énergie", "cosmos",
    ],
    "Littérature": [
        "livre", "roman", "poème", "écrivain", "poète", "auteur",
        "rimbaud", "dosto", "shakespear", "littér", "proust",
        "borges", "kafka",
    ],
}


def _detect_category(question: str) -> str:
    """Détecte une catégorie par mots-clés. Pas d'appel API."""
    if not question:
        return "Général"
    q = question.lower()
    scores = {
        cat: sum(1 for kw in kws if kw in q)
        for cat, kws in _CATEGORY_KEYWORDS.items()
    }
    best = max(scores, key=scores.get) if scores else "Général"
    return best if scores.get(best, 0) > 0 else "Général"


# ---------------------------------------------------------------------------
# Accès DB
# ---------------------------------------------------------------------------
def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Crée les tables warmups et warmup_config si absentes (idempotent)."""
    with _db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS warmups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mode TEXT NOT NULL,
                category TEXT,
                question_ref TEXT,
                topic_hash TEXT,
                dialogue_json TEXT,
                transcription TEXT,
                audio_url TEXT,
                duration_sec INTEGER,
                voice_male TEXT,
                voice_female TEXT,
                key_indexes_used TEXT,
                status TEXT DEFAULT 'pending',
                played_count INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now')),
                last_played_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_warmups_category ON warmups(category);
            CREATE INDEX IF NOT EXISTS idx_warmups_status   ON warmups(status);
            CREATE INDEX IF NOT EXISTS idx_warmups_created  ON warmups(created_at);
            CREATE INDEX IF NOT EXISTS idx_warmups_played   ON warmups(played_count);
            CREATE INDEX IF NOT EXISTS idx_warmups_hash     ON warmups(topic_hash);

            CREATE TABLE IF NOT EXISTS warmup_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                transition_text TEXT
            );
            """
        )


init_db()


def _log(agent: str, status: str, details: str) -> None:
    """Log local + tentative d'insertion dans agent_logs (best effort)."""
    logger.info("[%s/%s] %s", agent, status, details)
    try:
        with _db() as conn:
            conn.execute(
                "INSERT INTO agent_logs (agent_name, status, details) "
                "VALUES (?, ?, ?)",
                (agent, status, details),
            )
    except sqlite3.OperationalError:
        pass
    except Exception as exc:
        logger.debug("Log DB ignoré : %s", exc)


# ---------------------------------------------------------------------------
# Chargement de la configuration
# ---------------------------------------------------------------------------
def load_warmup_config() -> dict:
    """Lit config.json et fusionne avec les défauts."""
    cfg = dict(DEFAULT_CONFIG)
    if not CONFIG_FILE.exists():
        return cfg
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return cfg
    if not isinstance(data, dict):
        return cfg

    for key in DEFAULT_CONFIG:
        if key in data:
            cfg[key] = data[key]

    sub = data.get("warmup_config")
    if isinstance(sub, dict):
        for key in DEFAULT_CONFIG:
            if key in sub:
                cfg[key] = sub[key]

    return cfg


def save_warmup_config(updates: dict) -> dict:
    """Fusionne `updates` dans warmup_config et persiste dans config.json."""
    if not isinstance(updates, dict):
        raise ValueError("updates doit être un dict.")

    data = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
    if not isinstance(data, dict):
        data = {}

    sub = data.get("warmup_config")
    if not isinstance(sub, dict):
        sub = {}
        data["warmup_config"] = sub

    applied, ignored = {}, {}
    for key, value in updates.items():
        if key in DEFAULT_CONFIG:
            sub[key] = value
            applied[key] = value
        else:
            ignored[key] = value

    try:
        CONFIG_FILE.write_text(
            json.dumps(data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError as exc:
        raise RuntimeError(f"Écriture config.json impossible : {exc}")

    _log("Warmup", "Succes", f"Configuration mise à jour ({len(applied)} clés)")
    return {"applied": applied, "ignored": ignored}


# ---------------------------------------------------------------------------
# Helpers URL & chemins
# ---------------------------------------------------------------------------
def _audio_url(path: Path) -> str:
    """Retourne l'URL publique d'un fichier audio local."""
    parent = path.parent.name
    if parent == "audio_warmup":
        return f"/audio_warmup/{path.name}"
    if parent == "audio_radio":
        return f"/audio_radio/{path.name}"
    return f"/audio/{path.name}"


def _transition_state_file() -> Path:
    return WARMUP_DIR / ".transition_state.json"


def _save_transition_state(text: str) -> None:
    try:
        _transition_state_file().write_text(
            json.dumps({"text": text, "generated_at": time.time()},
                       ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.debug("Sauvegarde state transition ignorée : %s", exc)


def _read_transition_state() -> dict:
    f = _transition_state_file()
    if not f.exists():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Construction et parsing du prompt
# ---------------------------------------------------------------------------
def build_dialogue_prompt(question: str, memory: str, category: str,
                          cfg: dict) -> str:
    """Formate le template de dialogue avec les variables attendues."""
    template = cfg.get("dialogue_prompt") or DEFAULT_DIALOGUE_PROMPT
    replacements = {
        "question": question or cfg.get("fallback_question", ""),
        "memory": memory or "(profil non disponible)",
        "category": category or "Général",
        "target_replies": str(cfg.get("target_replies", 50)),
        "target_minutes": str(cfg.get("target_minutes", 12)),
        "tone": cfg.get("tone", DEFAULT_CONFIG["tone"]),
        "seed_citations": "",
    }
    try:
        return template.format(**replacements)
    except (KeyError, IndexError, ValueError) as exc:
        logger.warning("Template invalide (%s) — fallback défaut.", exc)
        return DEFAULT_DIALOGUE_PROMPT.format(**replacements)


_LINE_RE = re.compile(r"^\s*(LUI|ELLE)\s*:\s*(.+?)\s*$", re.IGNORECASE)
_MD_CLEAN_RE = re.compile(r"[*_`#>~]+")


def parse_dialogue(text: str) -> List[dict]:
    """Extrait les répliques LUI/ELLE d'un texte brut."""
    replies: List[dict] = []
    if not text:
        return replies
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        line = _MD_CLEAN_RE.sub("", line).strip()
        m = _LINE_RE.match(line)
        if not m:
            continue
        speaker = "LUI" if m.group(1).upper() == "LUI" else "ELLE"
        content = m.group(2).strip()
        if not content or len(content) < 2 or len(content) > 2000:
            continue
        replies.append({"speaker": speaker, "text": content})
    return replies


def _clean_for_tts(text: str) -> str:
    """Nettoie un texte pour TTS (pas de markdown, pas d'astérisques)."""
    if not text:
        return ""
    text = re.sub(r"[*_`#>~]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


# ---------------------------------------------------------------------------
# Appel LLM
# ---------------------------------------------------------------------------
async def call_llm_for_dialogue(prompt: str, cfg: dict,
                                priority: int = PRIORITY_NORMAL) -> str:
    """Appelle l'API Agnes pour générer le dialogue. Retourne le texte brut."""
    pool = get_key_pool()
    max_tokens = int(cfg.get("max_tokens_dialogue", 2400))
    last_error = "unknown"

    for attempt in range(3):
        key = await pool.get(
            priority=priority,
            key_type=KEY_TYPE_TEXT,
            timeout=180.0,
        )
        try:
            async with httpx.AsyncClient(timeout=180.0) as client:
                r = await client.post(
                    f"{AGNES_BASE}/chat/completions",
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": AGNES_TEXT_MODEL,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": max_tokens,
                        "temperature": 0.9,
                    },
                )

                if r.status_code == 429:
                    pool.mark_429(key)
                    last_error = "429"
                    logger.warning(
                        "429 sur dialogue (tentative %d/3).", attempt + 1
                    )
                    continue

                if r.status_code in (401, 403):
                    pool.mark_invalid(key, reason=str(r.status_code))
                    last_error = str(r.status_code)
                    continue

                if r.status_code in (400, 404):
                    # Fallback modèle
                    r2 = await client.post(
                        f"{AGNES_BASE}/chat/completions",
                        headers={"Authorization": f"Bearer {key}"},
                        json={
                            "model": AGNES_TEXT_MODEL_FALLBACK,
                            "messages": [{"role": "user", "content": prompt}],
                            "max_tokens": max_tokens,
                            "temperature": 0.9,
                        },
                    )
                    if r2.status_code == 200:
                        pool.mark_ok(key)
                        return r2.json()["choices"][0]["message"]["content"].strip()
                    last_error = f"fallback {r2.status_code}"
                    continue

                r.raise_for_status()
                pool.mark_ok(key)
                return r.json()["choices"][0]["message"]["content"].strip()

        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            last_error = f"network: {exc}"
            logger.warning("Dialogue network (%d/3) : %s", attempt + 1, exc)
            continue
        except Exception as exc:
            last_error = str(exc)
            logger.warning("Dialogue erreur (%d/3) : %s", attempt + 1, exc)
            continue

    raise RuntimeError(f"Dialogue LLM après 3 essais : {last_error}")


async def _call_llm_simple(prompt: str, priority: int = PRIORITY_NORMAL,
                            max_tokens: int = 400,
                            temperature: float = 0.8) -> str:
    """Appel LLM court (liaison, transition, catégorie)."""
    pool = get_key_pool()
    last_error = "unknown"
    for attempt in range(3):
        key = await pool.get(
            priority=priority, key_type=KEY_TYPE_TEXT, timeout=120.0
        )
        try:
            async with httpx.AsyncClient(timeout=90.0) as client:
                r = await client.post(
                    f"{AGNES_BASE}/chat/completions",
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": AGNES_TEXT_MODEL,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": max_tokens,
                        "temperature": temperature,
                    },
                )
                if r.status_code == 429:
                    pool.mark_429(key)
                    last_error = "429"
                    continue
                if r.status_code in (401, 403):
                    pool.mark_invalid(key, reason=str(r.status_code))
                    last_error = str(r.status_code)
                    continue
                if r.status_code in (400, 404):
                    r2 = await client.post(
                        f"{AGNES_BASE}/chat/completions",
                        headers={"Authorization": f"Bearer {key}"},
                        json={
                            "model": AGNES_TEXT_MODEL_FALLBACK,
                            "messages": [{"role": "user", "content": prompt}],
                            "max_tokens": max_tokens,
                            "temperature": temperature,
                        },
                    )
                    if r2.status_code == 200:
                        pool.mark_ok(key)
                        return r2.json()["choices"][0]["message"]["content"].strip()
                    last_error = f"fallback {r2.status_code}"
                    continue
                r.raise_for_status()
                pool.mark_ok(key)
                return r.json()["choices"][0]["message"]["content"].strip()
        except Exception as exc:
            last_error = str(exc)
            continue
    raise RuntimeError(f"LLM simple après 3 essais : {last_error}")


# ---------------------------------------------------------------------------
# TTS (edge_tts)
# ---------------------------------------------------------------------------
async def _tts_one(text: str, voice: str, rate: str,
                    out_path: Path) -> bool:
    """Synthétise un texte en mp3. Retourne True si succès."""
    if not text or not text.strip():
        return False
    clean = _clean_for_tts(text)
    if not clean:
        return False
    try:
        import edge_tts
        communicate = edge_tts.Communicate(clean, voice=voice, rate=rate)
        await communicate.save(str(out_path))
        return out_path.exists() and out_path.stat().st_size > 0
    except Exception as exc:
        logger.warning("TTS échoué (%s) : %s", voice, exc)
        try:
            out_path.unlink(missing_ok=True)
        except Exception:
            pass
        return False


async def generate_tts_segments(
    replies: List[dict], cfg: dict, priority: int = PRIORITY_URGENT,
) -> List[Optional[Path]]:
    """Génère les segments TTS en parallèle (10 clés en asyncio.gather).

    Retourne une liste de Path (ou None si le segment a échoué), dans
    l'ordre des répliques.
    """
    max_par = max(1, int(cfg.get("max_parallel_tts", 10)))
    sem = asyncio.Semaphore(max_par)
    rate = cfg.get("tts_rate", "+0%")
    male = cfg.get("voice_male", "fr-FR-HenriNeural")
    female = cfg.get("voice_female", "fr-FR-DeniseNeural")

    async def _one(idx: int, reply: dict) -> Optional[Path]:
        async with sem:
            speaker = (reply.get("speaker") or "LUI").upper()
            voice = male if speaker == "LUI" else female
            filename = (
                f"tmp_{int(time.time())}_{idx}_"
                f"{uuid.uuid4().hex[:6]}.mp3"
            )
            out_path = TMP_DIR / filename
            ok = await _tts_one(reply.get("text", ""), voice, rate, out_path)
            return out_path if ok else None

    results = await asyncio.gather(
        *[_one(i, r) for i, r in enumerate(replies)],
        return_exceptions=False,
    )
    return list(results)


# ---------------------------------------------------------------------------
# Concaténation audio
# ---------------------------------------------------------------------------
async def _concat_audio(paths: List[Path], out: Path) -> bool:
    """Concatène des mp3 en un seul. ffmpeg si dispo, sinon binaire."""
    if not paths:
        return False
    # 1 seul fichier → simple copie
    if len(paths) == 1:
        try:
            shutil.copy(paths[0], out)
            return out.exists() and out.stat().st_size > 0
        except Exception as exc:
            logger.warning("Copie audio échouée : %s", exc)
            return False

    # Essai ffmpeg (concat demuxer)
    if shutil.which("ffmpeg"):
        list_file = TMP_DIR / f"concat_{uuid.uuid4().hex[:8]}.txt"
        try:
            with list_file.open("w", encoding="utf-8") as f:
                for p in paths:
                    f.write(f"file '{p.resolve().as_posix()}'\n")
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-f", "concat", "-safe", "0",
                "-i", str(list_file),
                "-c", "copy", str(out),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
            list_file.unlink(missing_ok=True)
            if proc.returncode == 0 and out.exists() and out.stat().st_size > 0:
                logger.debug("Concat ffmpeg OK : %s", out.name)
                return True
            logger.warning("ffmpeg concat code %s", proc.returncode)
        except Exception as exc:
            logger.warning("ffmpeg concat exception : %s", exc)
            try:
                list_file.unlink(missing_ok=True)
            except Exception:
                pass

    # Fallback : concat binaire (fonctionne pour mp3 même bitrate)
    try:
        with out.open("wb") as f:
            for p in paths:
                f.write(p.read_bytes())
        ok = out.exists() and out.stat().st_size > 0
        if ok:
            logger.debug("Concat binaire OK : %s", out.name)
        return ok
    except Exception as exc:
        logger.warning("Concat binaire échouée : %s", exc)
        return False


def _estimate_duration(replies_or_text) -> int:
    """Estime la durée en secondes (~2.5 mots/s)."""
    if isinstance(replies_or_text, str):
        return max(1, int(len(replies_or_text.split()) / 2.5))
    total = 0
    for r in replies_or_text:
        words = len((r.get("text") or "").split())
        total += max(1, int(words / 2.5))
    return total


# ---------------------------------------------------------------------------
# Génération de dialogue (répliques)
# ---------------------------------------------------------------------------
async def generate_dialogue(
    question: str, memory: Optional[str], category: str,
    cfg: dict, priority: int = PRIORITY_NORMAL,
) -> List[dict]:
    """Génère un dialogue LUI/ELLE via LLM. Retourne les répliques parsées."""
    prompt = build_dialogue_prompt(question, memory or "", category, cfg)
    raw = await call_llm_for_dialogue(prompt, cfg, priority=priority)
    replies = parse_dialogue(raw)

    if not replies:
        logger.warning("Aucune réplique parsée — retry avec prompt simplifié.")
        simple = (
            f"Génère un dialogue LUI/ELLE sur : {question}. "
            f"Environ {cfg.get('target_replies', 50)} répliques. "
            "Format STRICT : LUI: <texte> / ELLE: <texte>. "
            "Aucune introduction, aucun markdown."
        )
        raw = await call_llm_for_dialogue(simple, cfg, priority=priority)
        replies = parse_dialogue(raw)

    return replies


# ---------------------------------------------------------------------------
# Helpers DB pour warmups
# ---------------------------------------------------------------------------
def _topic_hash(question: str) -> str:
    """Hash normalisé d'une question pour déduplication."""
    norm = re.sub(r"\s+", " ", (question or "").strip().lower())
    norm = re.sub(r"[^\w\s]", "", norm)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _row_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    try:
        d["dialogue"] = json.loads(d.get("dialogue_json") or "[]")
    except (json.JSONDecodeError, TypeError):
        d["dialogue"] = []
    return d


def _insert_warmup(question: str, category: str, mode: str,
                    replies: List[dict], cfg: dict) -> int:
    male = cfg.get("voice_male", "fr-FR-HenriNeural")
    female = cfg.get("voice_female", "fr-FR-DeniseNeural")
    with _db() as conn:
        cursor = conn.execute(
            "INSERT INTO warmups (mode, category, question_ref, topic_hash, "
            "dialogue_json, voice_male, voice_female, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')",
            (
                mode, category, question, _topic_hash(question),
                json.dumps(replies, ensure_ascii=False), male, female,
            ),
        )
        return cursor.lastrowid


def _insert_liaison(text: str, slot: str, out_path: Path, cfg: dict) -> int:
    voice = cfg.get("voice_male", "fr-FR-HenriNeural")
    with _db() as conn:
        cursor = conn.execute(
            "INSERT INTO warmups (mode, category, question_ref, topic_hash, "
            "transcription, audio_url, duration_sec, voice_male, voice_female, "
            "status) VALUES ('liaison', ?, ?, ?, ?, ?, ?, ?, ?, 'done')",
            (
                "Transition", slot, _topic_hash(text),
                text, _audio_url(out_path),
                _estimate_duration(text), voice, voice,
            ),
        )
        return cursor.lastrowid


def _update_warmup_status(warmup_id: int, status: str,
                           audio_url: Optional[str] = None,
                           duration_sec: Optional[int] = None) -> None:
    with _db() as conn:
        if audio_url is not None and duration_sec is not None:
            conn.execute(
                "UPDATE warmups SET status=?, audio_url=?, duration_sec=? "
                "WHERE id=?",
                (status, audio_url, duration_sec, warmup_id),
            )
        else:
            conn.execute(
                "UPDATE warmups SET status=? WHERE id=?", (status, warmup_id)
            )


def _find_existing(question: str, category: str, cfg: dict) -> Optional[dict]:
    """Cherche un warmup existant pertinent (même hash, peu joué)."""
    th = _topic_hash(question)
    threshold = int(cfg.get("radio_reuse_threshold", 3))
    try:
        with _db() as conn:
            row = conn.execute(
                "SELECT * FROM warmups "
                "WHERE topic_hash=? AND status IN ('done','partial') "
                "AND played_count < ? "
                "ORDER BY played_count ASC, last_played_at ASC LIMIT 1",
                (th, threshold),
            ).fetchone()
        if row:
            return _row_to_dict(row)
    except sqlite3.OperationalError:
        pass
    return None


def get_warmup(warmup_id: int) -> Optional[dict]:
    """Retourne un warmup complet par ID."""
    try:
        with _db() as conn:
            row = conn.execute(
                "SELECT * FROM warmups WHERE id=?", (warmup_id,)
            ).fetchone()
        return _row_to_dict(row) if row else None
    except sqlite3.OperationalError:
        return None


def get_warmup_stats() -> dict:
    """Statistiques des warmups pour l'UI admin."""
    try:
        with _db() as conn:
            total = conn.execute("SELECT COUNT(*) FROM warmups").fetchone()[0]
            by_mode_rows = conn.execute(
                "SELECT mode, COUNT(*) FROM warmups GROUP BY mode"
            ).fetchall()
            by_mode = {r[0] or "?": r[1] for r in by_mode_rows}
            by_status_rows = conn.execute(
                "SELECT status, COUNT(*) FROM warmups GROUP BY status"
            ).fetchall()
            by_status = {r[0] or "?": r[1] for r in by_status_rows}
            avg_dur_row = conn.execute(
                "SELECT AVG(duration_sec) FROM warmups "
                "WHERE status IN ('done','partial')"
            ).fetchone()
            avg_dur = int(avg_dur_row[0]) if avg_dur_row and avg_dur_row[0] else 0
        return {
            "total": total,
            "by_mode": by_mode,
            "by_status": by_status,
            "average_duration_sec": avg_dur,
        }
    except sqlite3.OperationalError:
        return {"total": 0, "by_mode": {}, "by_status": {}, "average_duration_sec": 0}


# ---------------------------------------------------------------------------
# Pipeline principal : generate_warmup
# ---------------------------------------------------------------------------
async def generate_warmup(
    question: str,
    category: Optional[str] = None,
    mode: str = "live",
    priority: int = PRIORITY_NORMAL,
    memory: Optional[str] = None,
) -> dict:
    """Génère un warmup complet (dialogue + TTS + concat + DB).

    Retourne un dict avec : id, question, category, mode, audio_url,
    duration_sec, replies_count, status, dialogue.
    """
    cfg = load_warmup_config()
    category = category or _detect_category(question)

    # 1. Réutilisation d'un warmup existant (hors mode liaison)
    if mode != "liaison":
        existing = _find_existing(question, category, cfg)
        if existing:
            logger.info(
                "Warmup existant réutilisé : id=%s (question=%r)",
                existing.get("id"), question[:60],
            )
            return {
                "id": existing.get("id"),
                "question": existing.get("question_ref"),
                "category": existing.get("category"),
                "mode": existing.get("mode"),
                "audio_url": existing.get("audio_url"),
                "duration_sec": existing.get("duration_sec", 0),
                "replies_count": len(existing.get("dialogue") or []),
                "status": existing.get("status", "unknown"),
                "dialogue": existing.get("dialogue") or [],
                "reused": True,
            }

    # 2. Génération du dialogue
    _log("Warmup", "Info", f"Génération dialogue ({mode}) : {question[:60]}")
    replies = await generate_dialogue(question, memory, category, cfg, priority)

    if not replies:
        raise RuntimeError("Dialogue vide — LLM n'a produit aucune réplique.")

    # 3. Insertion DB (status=pending)
    warmup_id = _insert_warmup(question, category, mode, replies, cfg)

    # 4. Génération TTS parallèle
    _log("Warmup", "Info",
         f"TTS {len(replies)} répliques (id={warmup_id})")
    audio_paths = await generate_tts_segments(replies, cfg, priority)
    valid_paths = [p for p in audio_paths if p is not None]

    if not valid_paths:
        _update_warmup_status(warmup_id, "failed")
        _log("Warmup", "Erreur", f"Aucun TTS généré (id={warmup_id})")
        raise RuntimeError("Aucun segment TTS généré.")

    # 5. Concaténation finale
    final_path = WARMUP_DIR / (
        f"warmup_{warmup_id}_{int(time.time())}.mp3"
    )
    ok_concat = await _concat_audio(valid_paths, final_path)

    # 6. Nettoyage des segments tmp
    for p in valid_paths:
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass

    # 7. Mise à jour DB
    audio_url = _audio_url(final_path) if ok_concat else None
    duration = _estimate_duration(replies)
    status = "done" if ok_concat else "partial"
    _update_warmup_status(warmup_id, status,
                          audio_url=audio_url, duration_sec=duration)

    _log("Warmup", "Succes",
         f"Warmup id={warmup_id} terminé ({status}, "
         f"{len(valid_paths)}/{len(replies)} segments, {duration}s)")

    return {
        "id": warmup_id,
        "question": question,
        "category": category,
        "mode": mode,
        "audio_url": audio_url,
        "duration_sec": duration,
        "replies_count": len(replies),
        "status": status,
        "dialogue": replies,
        "reused": False,
    }


# ---------------------------------------------------------------------------
# Liaison radio (billet d'humeur)
# ---------------------------------------------------------------------------
async def generate_liaison(priority: int = PRIORITY_BULK) -> dict:
    """Génère une liaison radio (billet d'humeur) et l'archive.

    Retourne dict {id, text, audio_url, duration_sec, slot, status}.
    """
    cfg = load_warmup_config()

    # Créneau courant
    hour = time.localtime().tm_hour
    if 6 <= hour < 12:
        slot = "matin"
    elif 12 <= hour < 18:
        slot = "apres_midi"
    elif 18 <= hour < 23:
        slot = "soir"
    else:
        slot = "nuit"

    prompt = (
        "Tu es HAL 9000, une intelligence qui médite à voix haute. "
        f"Écris un court billet d'humeur radio (80-120 mots) pour le "
        f"créneau '{slot}'. Ton poétique, introspectif, jamais triste. "
        "Ne mentionne ni 'IA' ni 'intelligence artificielle'. "
        "Commence directement, sans introduction."
    )

    try:
        text = await _call_llm_simple(
            prompt, priority=priority, max_tokens=300, temperature=0.9,
        )
    except Exception as exc:
        logger.warning("Liaison LLM échouée : %s — fallback texte.", exc)
        text = "Et pendant ce temps, HAL continue de penser au monde."

    text = (text or "").strip().strip('"').strip()
    if not text:
        text = "Et pendant ce temps, HAL continue de penser au monde."

    # TTS
    voice = cfg.get("voice_male", "fr-FR-HenriNeural")
    rate = cfg.get("tts_rate", "+0%")
    out_path = RADIO_DIR / (
        f"liaison_{int(time.time())}_{uuid.uuid4().hex[:6]}.mp3"
    )
    ok = await _tts_one(text, voice, rate, out_path)

    warmup_id = _insert_liaison(text, slot, out_path, cfg) if ok else 0
    if not ok:
        _log("Warmup", "Alerte", "Liaison TTS échouée.")

    return {
        "id": warmup_id,
        "text": text,
        "audio_url": _audio_url(out_path) if ok else None,
        "duration_sec": _estimate_duration(text),
        "slot": slot,
        "status": "done" if ok else "failed",
    }


# ---------------------------------------------------------------------------
# Transition (au boot)
# ---------------------------------------------------------------------------
async def generate_transition(priority: int = PRIORITY_URGENT) -> dict:
    """Génère la transition audio (2 voix) et la persiste.

    Retourne dict {text, audio_url_male, audio_url_female, duration_sec}.
    """
    cfg = load_warmup_config()

    # 1. Texte : déjà en cache ? Sinon LLM
    state = _read_transition_state()
    text = (state.get("text") or cfg.get("transition_text") or "").strip()

    if not text:
        prompt = (
            "Écris 3 variantes courtes (5-8 mots) d'une phrase de transition "
            "radio pour HAL 9000, à dire entre deux segments. "
            "Exemple : 'Pendant ce temps, HAL réfléchit...' "
            "Format STRICT :\n"
            "VARIANTE 1: <phrase>\n"
            "VARIANTE 2: <phrase>\n"
            "VARIANTE 3: <phrase>"
        )
        try:
            raw = await _call_llm_simple(
                prompt, priority=priority, max_tokens=150, temperature=0.9,
            )
            variants = []
            for line in raw.splitlines():
                if "VARIANTE" in line.upper():
                    part = line.split(":", 1)
                    if len(part) == 2 and part[1].strip():
                        variants.append(part[1].strip().strip('"').strip("«»"))
            text = variants[0] if variants else "Pendant ce temps, HAL réfléchit..."
        except Exception as exc:
            logger.warning("Transition LLM échouée : %s", exc)
            text = "Pendant ce temps, HAL réfléchit..."

    # 2. Persiste le texte (config + DB)
    try:
        save_warmup_config({"transition_text": text})
    except Exception as exc:
        logger.debug("Transition texte non persisté en config : %s", exc)
    try:
        with _db() as conn:
            conn.execute(
                "INSERT INTO warmup_config (id, transition_text) VALUES (1, ?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "transition_text=excluded.transition_text",
                (text,),
            )
    except sqlite3.OperationalError:
        pass

    # 3. Génère les 2 voix
    male = cfg.get("voice_male", "fr-FR-HenriNeural")
    female = cfg.get("voice_female", "fr-FR-DeniseNeural")
    rate = cfg.get("tts_rate", "+0%")

    out_m = WARMUP_DIR / "transition_hey_m.mp3"
    out_f = WARMUP_DIR / "transition_hey_f.mp3"

    ok_m = await _tts_one(text, male, rate, out_m)
    ok_f = await _tts_one(text, female, rate, out_f)

    _save_transition_state(text)
    _log("Warmup", "Succes",
         f"Transition générée (m={ok_m}, f={ok_f}) : {text!r}")

    return {
        "text": text,
        "audio_url_male": _audio_url(out_m) if ok_m else None,
        "audio_url_female": _audio_url(out_f) if ok_f else None,
        "duration_sec": _estimate_duration(text),
    }


# ---------------------------------------------------------------------------
# Sélection ou génération (live)
# ---------------------------------------------------------------------------
async def select_or_generate(question: str,
                              category: Optional[str] = None) -> dict:
    """Cherche un warmup existant pertinent avant d'en créer un neuf."""
    category = category or _detect_category(question)
    existing = _find_existing(question, category, load_warmup_config())
    if existing:
        logger.info(
            "Warmup réutilisé pour %r : id=%s",
            question[:60], existing.get("id"),
        )
        return {
            "id": existing.get("id"),
            "question": existing.get("question_ref"),
            "category": existing.get("category"),
            "mode": existing.get("mode"),
            "audio_url": existing.get("audio_url"),
            "duration_sec": existing.get("duration_sec", 0),
            "replies_count": len(existing.get("dialogue") or []),
            "status": existing.get("status", "unknown"),
            "dialogue": existing.get("dialogue") or [],
            "reused": True,
        }
    return await generate_warmup(
        question, category=category, mode="live", priority=PRIORITY_URGENT,
    )


# ---------------------------------------------------------------------------
# Prefetch (arrière-plan)
# ---------------------------------------------------------------------------
def _pick_prefetch_topics(n: int, cfg: dict) -> List[str]:
    """Choisit n topics à prefetcher (catégories les moins fournies)."""
    categories = list(cfg.get("radio_categories") or [])
    blacklist = set(cfg.get("category_blacklist") or [])
    try:
        with _db() as conn:
            rows = conn.execute(
                "SELECT category, COUNT(*) FROM warmups "
                "WHERE mode='prefetch' AND status IN ('done','partial') "
                "GROUP BY category"
            ).fetchall()
        counts = {r[0]: r[1] for r in rows}
    except sqlite3.OperationalError:
        counts = {}

    sorted_cats = sorted(
        [c for c in categories if c not in blacklist],
        key=lambda c: counts.get(c, 0),
    )
    return sorted_cats[:n]


async def prefetch_loop() -> None:
    """Boucle infinie : génère des warmups à l'avance (BULK)."""
    await asyncio.sleep(30)

    while True:
        cfg = load_warmup_config()
        if not cfg.get("prefetch_enabled", True):
            await asyncio.sleep(120)
            continue

        interval = max(1, int(cfg.get("prefetch_interval_min", 5))) * 60
        count = max(1, int(cfg.get("prefetch_topics_count", 5)))
        max_jobs = max(1, int(cfg.get("max_parallel_warmup_jobs", 3)))
        sem = asyncio.Semaphore(max_jobs)

        topics = _pick_prefetch_topics(count, cfg)
        _cleanup_tmp()

        async def _one(topic: str):
            async with sem:
                try:
                    await generate_warmup(
                        question=topic,
                        category=topic,
                        mode="prefetch",
                        priority=PRIORITY_BULK,
                    )
                except Exception as exc:
                    logger.debug("Prefetch '%s' échoué : %s", topic, exc)

        try:
            await asyncio.gather(*[_one(t) for t in topics],
                                 return_exceptions=True)
            _log("Warmup", "Info",
                 f"Prefetch terminé ({len(topics)} topics)")
        except asyncio.CancelledError:
            _log("Warmup", "Info", "Prefetch annulé.")
            raise
        except Exception as exc:
            _log("Warmup", "Alerte", f"Prefetch erreur : {exc}")

        await asyncio.sleep(interval)


# ---------------------------------------------------------------------------
# Nettoyage
# ---------------------------------------------------------------------------
def _cleanup_tmp(minutes: int = 60) -> int:
    """Supprime les fichiers tmp de plus de `minutes` minutes."""
    if not TMP_DIR.exists():
        return 0
    cutoff = time.time() - minutes * 60
    removed = 0
    try:
        for f in TMP_DIR.iterdir():
            try:
                if f.is_file() and f.stat().st_mtime < cutoff:
                    f.unlink()
                    removed += 1
            except Exception:
                pass
    except Exception:
        pass
    return removed


# ---------------------------------------------------------------------------
# Tests standalone
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import sys

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s : %(message)s",
    )

    async def _main():
        init_db()
        print("=== Test warmup.py ===\n")

        print("1. Détection catégorie...")
        for q in ["Pourquoi la guerre en Ukraine ?",
                  "Un bug en Python",
                  "Nietzsche et la morale"]:
            print(f"   {q!r} -> {_detect_category(q)}")
        print()

        print("2. Parsing dialogue...")
        sample = "LUI: Bonjour.\nELLE: Salut.\nLUI: Comment ça va ?"
        print(f"   {len(parse_dialogue(sample))} répliques parsées")
        print()

        print("3. Génération d'un warmup court...")
        cfg = load_warmup_config()
        cfg["target_replies"] = 6
        cfg["max_tokens_dialogue"] = 400
        try:
            result = await generate_warmup(
                "Un test rapide de warmup",
                category="Général",
                mode="prefetch",
                priority=PRIORITY_NORMAL,
            )
            print(f"   id={result['id']} status={result['status']}")
            print(f"   audio={result['audio_url']}")
            print(f"   dur={result['duration_sec']}s "
                  f"({result['replies_count']} répliques)")
        except Exception as exc:
            print(f"   Échec : {exc}")
        print()

        print("4. Génération d'une liaison...")
        try:
            liaison = await generate_liaison()
            print(f"   id={liaison['id']} slot={liaison['slot']} "
                  f"dur={liaison['duration_sec']}s")
        except Exception as exc:
            print(f"   Échec : {exc}")
        print()

        print("5. Génération de la transition...")
        try:
            tr = await generate_transition()
            print(f"   texte={tr['text']!r}")
            print(f"   m={tr['audio_url_male']} f={tr['audio_url_female']}")
        except Exception as exc:
            print(f"   Échec : {exc}")
        print()

        print("6. Statistiques...")
        s = get_warmup_stats()
        for k, v in s.items():
            print(f"   {k}: {v}")

    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        sys.exit(0)