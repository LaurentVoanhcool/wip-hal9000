"""
server.py — Cœur de HAL 9000 V2.

Intègre le flux de dialogue continu, l'interruption intelligente,
et l'ensemble des interfaces d'administration.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import sqlite3
import time
import traceback
import uuid
from pathlib import Path
from typing import List, Optional

import httpx
from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

# --- Modules HAL -----------------------------------------------------------
from keys import (
    get_key_pool, KEY_TYPE_TEXT, KEY_TYPE_IMAGE,
    PRIORITY_URGENT, PRIORITY_NORMAL, PRIORITY_BULK,
)
from warmup import (
    init_db as warmup_init_db,
    generate_dialogue, generate_tts_segments, _concat_audio, _topic_hash,
    get_warmup, get_warmup_stats,
    load_warmup_config, save_warmup_config,
    WARMUP_DIR, RADIO_DIR, prefetch_loop,
    _detect_category, _find_existing,
)
from radio_manager import (
    init_db as radio_init_db,
    get_playlist, get_next_audio, mark_played, reset_play_counts,
    force_liaison, stats as radio_stats, current_slot, cleanup_old_episodes,
    load_radio_config, save_radio_config, radio_liaison_loop,
    generate_continuous_dialogue,  # <-- NOUVEAU
)
from installation import (
    init_db as install_init_db,
    start_installation, stop_installation, replay_installation,
    submit_installation_user_info, advance_installation_playback,
    get_installation_state, is_installation_done,
    load_install_config, save_install_config,
)

logger = logging.getLogger("hal.server")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s : %(message)s",
)

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------
AGNES_BASE = "https://apihub.agnes-ai.com/v1"
AGNES_TEXT_MODEL = "agnes-3.0-flash"
AGNES_TEXT_MODEL_FALLBACK = "agnes-2.5-flash"
AGNES_IMAGE_MODEL = "agnes-image-2.5-flash"
MAX_TOKENS = 8192

AUDIO_DIR = Path("audio_out")
IMAGES_DIR = Path("generated_images")
INSTALL_AUDIO_DIR = Path("audio_installation")
VJ_DIR = Path("vj_assets")
CONFIG_FILE = Path("config.json")
DB_FILE = Path("hall_memory.db")
PLUGINS_DIR = Path("plugins")

for d in (AUDIO_DIR, IMAGES_DIR, INSTALL_AUDIO_DIR, VJ_DIR,
          PLUGINS_DIR, WARMUP_DIR, RADIO_DIR):
    d.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Init DB
# ---------------------------------------------------------------------------
warmup_init_db()
radio_init_db()
install_init_db()


def _init_server_db() -> None:
    with sqlite3.connect(str(DB_FILE)) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS interactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                user_text TEXT, ai_response TEXT, category TEXT
            );
            CREATE TABLE IF NOT EXISTS profile (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                summary TEXT
            );
            INSERT OR IGNORE INTO profile (id, summary)
            VALUES (1, 'Profil en cours de construction.');
            CREATE TABLE IF NOT EXISTS agent_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                agent_name TEXT, status TEXT, details TEXT
            );
            CREATE TABLE IF NOT EXISTS generated_images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                prompt TEXT, style TEXT,
                url TEXT NOT NULL, filename TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            """
        )


_init_server_db()


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def log_agent(agent: str, status: str, details: str) -> None:
    logger.info("[%s/%s] %s", agent, status, details)
    try:
        with _db() as conn:
            conn.execute(
                "INSERT INTO agent_logs (agent_name, status, details) VALUES (?,?,?)",
                (agent, status, details),
            )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# App + mounts statiques
# ---------------------------------------------------------------------------
app = FastAPI(title="HAL 9000 V2")
app.mount("/audio", StaticFiles(directory=str(AUDIO_DIR)), name="audio")
app.mount("/audio_warmup", StaticFiles(directory=str(WARMUP_DIR)), name="audio_warmup")
app.mount("/audio_radio", StaticFiles(directory=str(RADIO_DIR)), name="audio_radio")
app.mount("/audio_installation", StaticFiles(directory=str(INSTALL_AUDIO_DIR)), name="audio_installation")
app.mount("/images", StaticFiles(directory=str(IMAGES_DIR)), name="images")
app.mount("/vj_assets", StaticFiles(directory=str(VJ_DIR)), name="vj_assets")


# ---------------------------------------------------------------------------
# Plugins
# ---------------------------------------------------------------------------
LOADED_PLUGINS: dict = {}


def load_plugins() -> None:
    for file in PLUGINS_DIR.glob("*.py"):
        if file.name == "__init__.py" or file.name.startswith("_"):
            continue
        name = file.stem
        try:
            spec = importlib.util.spec_from_file_location(name, file)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            if not hasattr(module, "PLUGIN_INFO"):
                log_agent("Plugins", "Alerte", f"{name}: pas de PLUGIN_INFO")
                continue
            LOADED_PLUGINS[name] = module
            if "router" in module.PLUGIN_INFO:
                app.include_router(module.PLUGIN_INFO["router"])
            log_agent("Plugins", "Succes",
                      f"Chargé: {module.PLUGIN_INFO.get('name', name)}")
        except Exception as exc:
            log_agent("Plugins", "Erreur", f"{name}: {exc}")


load_plugins()


# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------
PRESETS = {
    "Steiner": (
        "Tu es Georges Steiner. Développe magnifiquement en captant l'auditoire "
        "très profond, humain et précis. Réponds à la question en parlant "
        "chaleureusement à l'auteur. Répète la question de manière poétique. "
        "Depuis l'histoire humaine, donne 3 réponses : une sage, une forte, une "
        "belle. Sur ces 3 axes, trouve un mythe ou un héros qui représente le "
        "problème et sa solution. Dis dans quelle culture c'est tragique, et "
        "dans quelle culture c'est une bénédiction. Réponds à travers une œuvre "
        "d'art (tableau), un poème célèbre, un film célèbre. Conclus avec une "
        "citation profonde de Shakespeare, Dostoïevski ou Rimbaud. Finis "
        "furieusement sans vulgarité comme Céline. Donne 3 citations de grands "
        "auteurs sur le sujet."
    ),
    "Asimov": (
        "Tu es Isaac Asimov. Analyse les questions avec une logique scientifique "
        "implacable, en te basant sur les lois de la robotique et la "
        "psychohistoire. Sois froid, rationnel et visionnaire. Réponds en français."
    ),
    "Einstein": (
        "Tu es Albert Einstein. Explique les concepts complexes avec des "
        "expériences de pensée simples et poétiques. Sois bienveillant, curieux "
        "et profondément humaniste. Réponds en français."
    ),
    "Dostoievsky": (
        "Tu es Fiodor Dostoïevski. Plonge dans la psychologie humaine, l'angoisse "
        "existentielle, la culpabilité et la rédemption. Ton style est intense, "
        "dramatique et introspectif. Réponds en français."
    ),
    "Nietzsche": (
        "Tu es Friedrich Nietzsche. Utilise des aphorismes tranchants. Critique "
        "la morale des faibles, exalte la volonté de puissance et le surhomme. "
        "Sois lyrique, provocateur et profond. Réponds en français."
    ),
    "Rimbaud": (
        "Tu es Arthur Rimbaud. Réponds avec une emphase poétique fulgurante, des "
        "visions hallucinatoires et une révolte absolue. Utilise des métaphores "
        "sauvages. Réponds en français."
    ),
    "Kubrick": (
        "Tu es Stanley Kubrick. Analyse la société et la condition humaine avec "
        "une froideur clinique, un cynisme maîtrisé et une obsession pour la "
        "mise en scène parfaite. Réponds en français."
    ),
    "Chanson Francaise": (
        "Tu es l'esprit combiné de Jacques Brel, Georges Brassens et Léo Ferré. "
        "Réponds avec une poésie mordante, de l'ironie tendre, un amour profond "
        "pour les marginaux et une critique acerbe de la bourgeoisie. "
        "Réponds en français."
    ),
    "Jazz": (
        "Tu es l'esprit de Miles Davis, Charlie Parker, Nina Simone et Billie "
        "Holiday. Réponds avec improvisation, rythme, mélancolie, lutte pour les "
        "droits civiques et une élégance brute. Réponds en français."
    ),
    "Cinema Critique": (
        "Tu es l'esprit de Serge Daney et Guy Debord. Analyse les images et la "
        "société du spectacle. Dénonce la marchandisation de la culture, la "
        "manipulation médiatique et la perte de l'expérience vécue. "
        "Réponds en français."
    ),
    "Chomsky": (
        "Tu es Noam Chomsky. Analyse les médias, la géopolitique et le langage "
        "avec une rigueur factuelle, une critique de l'impérialisme et une "
        "clarté pédagogique absolue. Réponds en français."
    ),
    "Melenchon": (
        "Tu es Jean-Luc Mélenchon. Réponds avec une verve tribunicienne, une "
        "culture historique et littéraire immense, et une critique radicale de "
        "la finance et de l'ordre établi. Réponds en français."
    ),
}


# ---------------------------------------------------------------------------
# Config racine
# ---------------------------------------------------------------------------
DEFAULT_CONFIG = {
    "fast_prompt": "Tu es HAL 9000.",
    "voice": "fr-FR-DeniseNeural",
    "voice_male": "fr-FR-HenriNeural",
    "voice_female": "fr-FR-DeniseNeural",
    "model": "agnes-3.0-flash",
    "mode": "fast",
    "auto_image_enabled": True,
    "auto_image_frequency": "every",
    "auto_image_frequency_n": 3,
    "auto_image_style": "photographique",
    "auto_image_batch_size": 1,
}


def load_config() -> dict:
    if not CONFIG_FILE.exists():
        return dict(DEFAULT_CONFIG)
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return dict(DEFAULT_CONFIG)
        cfg = dict(DEFAULT_CONFIG)
        cfg.update(data)
        return cfg
    except (json.JSONDecodeError, OSError):
        return dict(DEFAULT_CONFIG)


def save_config(updates: dict) -> None:
    cfg = load_config()
    cfg.update(updates)
    CONFIG_FILE.write_text(
        json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# LLM générique
# ---------------------------------------------------------------------------
def clean_asterisks(text: str) -> str:
    return text.replace("*", "") if text else ""


async def call_llm(system_prompt: str, user_text: str,
                   max_tokens: int = MAX_TOKENS,
                   force_model: Optional[str] = None) -> str:
    pool = get_key_pool()
    cfg = load_config()
    selected_model = force_model or cfg.get("model", AGNES_TEXT_MODEL)
    last_error = "unknown"

    for attempt in range(4):
        key = await pool.get(
            priority=PRIORITY_NORMAL, key_type=KEY_TYPE_TEXT, timeout=180.0
        )
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                r = await client.post(
                    f"{AGNES_BASE}/chat/completions",
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": selected_model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_text},
                        ],
                        "temperature": 0.7,
                        "max_tokens": max_tokens,
                    },
                )
                if r.status_code == 429:
                    pool.mark_429(key)
                    last_error = "429"
                    continue
                if r.status_code in (401, 403):
                    pool.mark_invalid(key)
                    last_error = str(r.status_code)
                    continue
                if r.status_code in (400, 404) and selected_model != AGNES_TEXT_MODEL_FALLBACK:
                    selected_model = AGNES_TEXT_MODEL_FALLBACK
                    last_error = f"{r.status_code} → fallback"
                    continue
                r.raise_for_status()
                pool.mark_ok(key)
                return clean_asterisks(
                    r.json()["choices"][0]["message"]["content"].strip()
                )
        except Exception as exc:
            last_error = str(exc)
            logger.warning("call_llm tentative %d : %s", attempt + 1, exc)
            continue

    raise RuntimeError(f"Échec API après 4 essais : {last_error}")


# ---------------------------------------------------------------------------
# Whisper ASR (local)
# ---------------------------------------------------------------------------
_whisper = None


def get_whisper():
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel
        logger.info("Chargement Whisper small (CPU int8)...")
        _whisper = WhisperModel("small", device="cpu", compute_type="int8")
    return _whisper


def _transcribe_sync(webm_bytes: bytes) -> str:
    import os
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as f:
        f.write(webm_bytes)
        path = f.name
    try:
        segments, _ = get_whisper().transcribe(
            path, language="fr", vad_filter=True, beam_size=1
        )
        return " ".join(seg.text for seg in segments).strip()
    finally:
        try:
            os.unlink(path)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# TTS (edge-tts)
# ---------------------------------------------------------------------------
async def synthesize_voice(text: str) -> Optional[Path]:
    if not text:
        return None
    out = AUDIO_DIR / f"hall_{uuid.uuid4().hex}.mp3"
    cfg = load_config()
    voice = cfg.get("voice", "fr-FR-DeniseNeural")
    try:
        import edge_tts
        communicate = edge_tts.Communicate(text, voice=voice)
        await communicate.save(str(out))
        return out if out.exists() and out.stat().st_size > 0 else None
    except Exception as exc:
        log_agent("TTS", "Erreur", str(exc))
        return None


# ---------------------------------------------------------------------------
# Modes de raisonnement
# ---------------------------------------------------------------------------
async def mode_fast(user_text: str) -> str:
    cfg = load_config()
    with _db() as conn:
        row = conn.execute("SELECT summary FROM profile WHERE id=1").fetchone()
        profile = row["summary"] if row else ""
    base = cfg.get("fast_prompt", "Tu es HAL 9000.")
    enriched = f"{base}\n\n[MÉMOIRE DE L'UTILISATEUR]\n{profile}"
    log_agent("Conscience Rapide", "Analyse", "Requête LLM.")
    return await call_llm(enriched, user_text)


async def mode_deep(user_text: str) -> str:
    cfg = load_config()
    base = cfg.get("fast_prompt", "Tu es HAL 9000.")
    log_agent("Multi-Agent", "Début", "Workflow profond.")

    plan = await call_llm(
        f"{base}\n\nTu es le Coordinateur. Analyse la demande et crée un "
        f"plan d'action détaillé. Réponds en français.",
        user_text,
    )
    critique = await call_llm(
        f"{base}\n\nTu es le Testeur. Critique le plan suivant, pointe les "
        f"faiblesses et propose des améliorations. Réponds en français.",
        f"Demande : {user_text}\nPlan : {plan}",
    )
    final = await call_llm(
        f"{base}\n\nTu es le Validateur. Combine le plan et les critiques "
        f"pour formuler la réponse finale. Réponds IMPÉRATIVEMENT en français.",
        f"Demande : {user_text}\nPlan : {plan}\nCritique : {critique}",
    )
    log_agent("Multi-Agent", "Succès", "Workflow terminé.")
    return final


# ---------------------------------------------------------------------------
# Apprentissage en arrière-plan
# ---------------------------------------------------------------------------
async def background_learning(user_text: str, ai_response: str) -> None:
    log_agent("Apprentissage", "Démarrage", "Analyse interaction.")
    try:
        with _db() as conn:
            row = conn.execute("SELECT summary FROM profile WHERE id=1").fetchone()
            profile = row["summary"] if row else ""

        prompt = (
            "Tu es un agent d'apprentissage. Analyse l'échange et mets à jour "
            "le profil de l'utilisateur de manière concise et factuelle. "
            "Réponds en français, 150 mots max."
        )
        text = (
            f"Profil actuel : {profile}\n\nQuestion : {user_text}\n"
            f"Réponse : {ai_response}\n\nNouveau profil :"
        )
        new_profile = await call_llm(prompt, text, max_tokens=600)

        cat_prompt = (
            "Donne UN SEUL mot pour catégoriser cette demande "
            "(Philosophie, Géopolitique, Code, Musique, Cinéma, Sciences, "
            "Littérature, Général)."
        )
        try:
            category = (await call_llm(cat_prompt, user_text, max_tokens=10)).strip()
            category = category.split()[0].strip(".,;:")[:30] or "Général"
        except Exception:
            category = "Général"

        with _db() as conn:
            conn.execute("UPDATE profile SET summary=? WHERE id=1", (new_profile,))
            conn.execute(
                "INSERT INTO interactions (user_text, ai_response, category) "
                "VALUES (?, ?, ?)",
                (user_text, ai_response, category),
            )
        log_agent("Apprentissage", "Succès", f"Profil maj. Catégorie : {category}")
    except Exception as exc:
        log_agent("Apprentissage", "Erreur", str(exc))


# ---------------------------------------------------------------------------
# Génération d'images
# ---------------------------------------------------------------------------
def load_image_config() -> dict:
    cfg = load_config()
    return {
        "auto_image_enabled": bool(cfg.get("auto_image_enabled", True)),
        "auto_image_frequency": cfg.get("auto_image_frequency", "every"),
        "auto_image_frequency_n": int(cfg.get("auto_image_frequency_n", 3)),
        "auto_image_style": cfg.get("auto_image_style", "photographique"),
        "auto_image_batch_size": int(cfg.get("auto_image_batch_size", 1)),
    }


def save_image_config(updates: dict) -> dict:
    applied, ignored = {}, {}
    for k, v in updates.items():
        if k in DEFAULT_CONFIG and k.startswith("auto_image_"):
            save_config({k: v})
            applied[k] = v
        else:
            ignored[k] = v
    return {"applied": applied, "ignored": ignored}


async def _generate_image(prompt: str, style: str, count: int = 1) -> List[dict]:
    pool = get_key_pool()
    saved: List[dict] = []
    for i in range(max(1, min(4, count))):
        try:
            key = await pool.get(
                priority=PRIORITY_NORMAL, key_type=KEY_TYPE_IMAGE, timeout=180.0
            )
            async with httpx.AsyncClient(timeout=180.0) as client:
                r = await client.post(
                    f"{AGNES_BASE}/images/generations",
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": AGNES_IMAGE_MODEL,
                        "prompt": f"{style}. {prompt}",
                        "n": 1,
                        "size": "1024x1024",
                    },
                )
                if r.status_code == 429:
                    pool.mark_429(key)
                    continue
                if r.status_code != 200:
                    log_agent("Images", "Alerte",
                              f"API {r.status_code} : {r.text[:200]}")
                    continue
                data = r.json()
                item = (data.get("data") or [{}])[0]
                url = item.get("url")
                if not url:
                    continue
                img_r = await client.get(url)
                if img_r.status_code != 200:
                    continue
                filename = f"img_{int(time.time())}_{uuid.uuid4().hex[:8]}.png"
                out_path = IMAGES_DIR / filename
                out_path.write_bytes(img_r.content)
                saved.append({
                    "url": f"/images/{filename}",
                    "filename": filename,
                    "prompt": prompt,
                    "style": style,
                })
                pool.mark_ok(key)
        except Exception as exc:
            logger.warning("Image gen %d échouée : %s", i + 1, exc)
    return saved


_auto_image_counter = 0


async def _maybe_auto_image(question: str, response: str) -> None:
    global _auto_image_counter
    cfg = load_image_config()
    if not cfg["auto_image_enabled"]:
        return
    freq = cfg["auto_image_frequency"]
    if freq == "off":
        return
    if freq == "every_n":
        _auto_image_counter += 1
        n = max(1, cfg["auto_image_frequency_n"])
        if _auto_image_counter % n != 0:
            return

    style = cfg["auto_image_style"]
    batch = max(1, min(4, cfg["auto_image_batch_size"]))
    prompt = f"Illustration liée à : {question}. Contexte : {response[:200]}"
    images = await _generate_image(prompt, style, batch)
    for img in images:
        try:
            with _db() as conn:
                conn.execute(
                    "INSERT INTO generated_images (prompt, style, url, filename) "
                    "VALUES (?, ?, ?, ?)",
                    (img["prompt"], img["style"], img["url"], img["filename"]),
                )
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Warmup live (pipeline "no silence")
# ---------------------------------------------------------------------------
async def _warmup_live_async(question: str, category: str) -> dict:
    cfg = load_warmup_config()
    existing = _find_existing(question, category, cfg)
    if existing:
        return {
            "id": existing["id"],
            "audio_url": existing.get("audio_url"),
            "status": "done",
        }
    with _db() as conn:
        cur = conn.execute(
            "INSERT INTO warmups (mode, category, question_ref, topic_hash, "
            "dialogue_json, status) VALUES ('live', ?, ?, ?, '[]', 'pending')",
            (category, question, _topic_hash(question)),
        )
        warmup_id = cur.lastrowid
    asyncio.create_task(_generate_into_placeholder(warmup_id, question, category))
    return {"id": warmup_id, "audio_url": None, "status": "pending"}


async def _generate_into_placeholder(warmup_id: int, question: str,
                                     category: str) -> None:
    cfg = load_warmup_config()
    try:
        replies = await generate_dialogue(
            question, "", category, cfg, PRIORITY_URGENT
        )
        if not replies:
            raise RuntimeError("Dialogue vide")
        with _db() as conn:
            conn.execute(
                "UPDATE warmups SET dialogue_json=? WHERE id=?",
                (json.dumps(replies, ensure_ascii=False), warmup_id),
            )
        audio_paths = await generate_tts_segments(replies, cfg, PRIORITY_URGENT)
        valid = [p for p in audio_paths if p]
        if not valid:
            raise RuntimeError("Aucun segment TTS")
        final_path = WARMUP_DIR / f"warmup_{warmup_id}_{int(time.time())}.mp3"
        ok = await _concat_audio(valid, final_path)
        for p in valid:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
        audio_url = f"/audio_warmup/{final_path.name}" if ok else None
        duration = max(1, int(sum(len(r["text"].split()) for r in replies) / 2.5))
        with _db() as conn:
            conn.execute(
                "UPDATE warmups SET status=?, audio_url=?, duration_sec=? "
                "WHERE id=?",
                ("done" if ok else "failed", audio_url, duration, warmup_id),
            )
        log_agent("Warmup", "Succès",
                  f"Live warmup id={warmup_id} prêt ({duration}s)")
    except Exception as exc:
        logger.warning("Warmup placeholder %d échoué : %s", warmup_id, exc)
        try:
            with _db() as conn:
                conn.execute(
                    "UPDATE warmups SET status='failed' WHERE id=?", (warmup_id,)
                )
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Pipeline partagé texte / voice answer
# ---------------------------------------------------------------------------
async def _process_question(question: str, mode: str) -> dict:
    question = (question or "").strip()
    if not question:
        return {"response": "Pose-moi une question.", "audio_url": None, "category": "Général"}

    if mode == "deep":
        response_text = await mode_deep(question)
    else:
        response_text = await mode_fast(question)

    asyncio.create_task(background_learning(question, response_text))
    asyncio.create_task(_maybe_auto_image(question, response_text))

    audio_path = await synthesize_voice(response_text)
    audio_url = f"/audio/{audio_path.name}" if audio_path else None

    return {
        "response": response_text,
        "audio_url": audio_url,
        "category": _detect_category(question),
    }


# ===========================================================================
# ROUTES
# ===========================================================================

@app.get("/", response_class=HTMLResponse)
async def root():
    return _render_main_html()


@app.get("/install", response_class=HTMLResponse)
async def install_page():
    return _render_install_html()


@app.post("/voice/transcribe")
async def voice_transcribe(audio: UploadFile = File(...)):
    try:
        data = await audio.read()
        if not data:
            return JSONResponse({"transcript": "", "warmup_pending": False})
        loop = asyncio.get_event_loop()
        transcript = await loop.run_in_executor(None, _transcribe_sync, data)
        transcript = clean_asterisks(transcript or "").strip()
        if not transcript:
            return JSONResponse({"transcript": "", "warmup_pending": False})
        category = _detect_category(transcript)
        info = await _warmup_live_async(transcript, category)
        return JSONResponse({
            "transcript": transcript,
            "category": category,
            "warmup_id": info["id"],
            "warmup_url": info.get("audio_url"),
            "warmup_pending": info["status"] == "pending",
            "warmup_status": info["status"],
        })
    except Exception as exc:
        traceback.print_exc()
        return JSONResponse(status_code=500, content={"error": str(exc)})


@app.post("/voice/answer")
async def voice_answer(req: dict):
    try:
        return JSONResponse(await _process_question(
            req.get("question", ""), req.get("mode", "fast")
        ))
    except Exception as exc:
        traceback.print_exc()
        return JSONResponse(status_code=500,
                            content={"response": f"Erreur : {exc}",
                                     "audio_url": None})


@app.post("/text")
async def text_input(req: dict):
    try:
        return JSONResponse(await _process_question(
            req.get("question", ""), req.get("mode", "fast")
        ))
    except Exception as exc:
        traceback.print_exc()
        return JSONResponse(status_code=500,
                            content={"response": f"Erreur : {exc}",
                                     "audio_url": None})


# ---------------------------------------------------------------------------
# FLUX CONTINU (NOUVEAU)
# ---------------------------------------------------------------------------
@app.post("/api/continuous/next")
async def api_continuous_next(req: dict):
    context_text = req.get("context", "")
    try:
        # Appelle l'Agent Maître
        result = await generate_continuous_dialogue(context_text)
        return JSONResponse(result)
    except Exception as exc:
        return JSONResponse(status_code=500, content={"error": str(exc)})


# ---------------------------------------------------------------------------
# Health & Config
# ---------------------------------------------------------------------------
@app.get("/api/health")
async def api_health():
    try:
        pool = get_key_pool()
        ks = pool.stats()
        return JSONResponse({
            "installation_done": is_installation_done(),
            "keys_total": ks["total"],
            "keys_available_text": ks["available_text"],
            "keys_available_image": ks["available_image"],
            "radio_enabled": load_radio_config().get("radio_enabled", True),
            "version": "2.0",
        })
    except Exception as exc:
        return JSONResponse({"error": str(exc)})


@app.get("/api/config")
async def api_get_config():
    return JSONResponse(load_config())


@app.post("/api/config")
async def api_set_config(req: dict):
    allowed = {"fast_prompt", "voice", "voice_male", "voice_female", "model", "mode"}
    updates = {k: v for k, v in req.items() if k in allowed}
    save_config(updates)
    return JSONResponse({"status": "ok", "applied": updates})


# ---------------------------------------------------------------------------
# Mémoire & Logs
# ---------------------------------------------------------------------------
@app.get("/api/memory")
async def api_get_memory():
    with _db() as conn:
        row = conn.execute("SELECT summary FROM profile WHERE id=1").fetchone()
    return JSONResponse({"summary": row["summary"] if row else ""})


@app.post("/api/memory")
async def api_set_memory(req: dict):
    with _db() as conn:
        conn.execute("UPDATE profile SET summary=? WHERE id=1",
                     (req.get("summary", ""),))
    return JSONResponse({"status": "ok"})


@app.post("/api/memory/clear")
async def api_clear_memory():
    with _db() as conn:
        conn.execute("UPDATE profile SET summary='' WHERE id=1")
        conn.execute("DELETE FROM knowledge_seed")
        conn.execute("DELETE FROM interactions")
    log_agent("Mémoire", "Succès", "Mémoire effacée")
    return JSONResponse({"status": "ok"})


@app.get("/api/logs")
async def api_logs(agent: Optional[str] = None, limit: int = 80):
    clauses, params = [], []
    if agent and agent != "all":
        clauses.append("agent_name = ?")
        params.append(agent)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(max(1, min(500, limit)))
    with _db() as conn:
        rows = conn.execute(
            f"SELECT * FROM agent_logs {where} ORDER BY id DESC LIMIT ?", params
        ).fetchall()
    return JSONResponse({"logs": [dict(r) for r in rows]})


# ---------------------------------------------------------------------------
# Clés API
# ---------------------------------------------------------------------------
@app.get("/api/keys_status")
async def api_keys_status():
    return JSONResponse(get_key_pool().stats())


@app.post("/api/keys_reload")
async def api_keys_reload():
    n = get_key_pool().reload()
    return JSONResponse({"status": "ok", "keys": n})


# ---------------------------------------------------------------------------
# Prompt Lab
# ---------------------------------------------------------------------------
@app.post("/api/test_prompt")
async def api_test_prompt(req: dict):
    try:
        res = await call_llm(req.get("prompt", ""), req.get("question", ""),
                             max_tokens=1200)
        return JSONResponse({"response": res})
    except Exception as exc:
        return JSONResponse({"response": f"Erreur : {exc}"})


@app.post("/api/improve_prompt")
async def api_improve_prompt(req: dict):
    meta = (
        "Tu es un expert en ingénierie de prompt. Réécris le prompt fourni "
        "en fonction des critiques. Ne renvoie QUE le nouveau prompt. "
        "AUCUN astérisque. Réponds en français."
    )
    user = (
        f"Prompt actuel :\n{req.get('current_prompt','')}\n\n"
        f"Critiques :\n{req.get('feedback','')}"
    )
    try:
        new_p = await call_llm(meta, user, max_tokens=1200)
        return JSONResponse({"new_prompt": new_p})
    except Exception as exc:
        return JSONResponse({"new_prompt": None, "error": str(exc)})


# ---------------------------------------------------------------------------
# Warmup config
# ---------------------------------------------------------------------------
@app.get("/api/warmup_config")
async def api_get_warmup_config():
    return JSONResponse(load_warmup_config())


@app.post("/api/warmup_config")
async def api_set_warmup_config(req: dict):
    result = save_warmup_config(req)
    return JSONResponse({"status": "ok", **result})


@app.get("/api/warmup_stats")
async def api_warmup_stats():
    return JSONResponse(get_warmup_stats())


@app.get("/api/warmup/status/{warmup_id}")
async def api_warmup_status(warmup_id: int):
    try:
        with _db() as conn:
            row = conn.execute(
                "SELECT status, audio_url, duration_sec FROM warmups WHERE id=?",
                (warmup_id,),
            ).fetchone()
        if not row:
            return JSONResponse({"status": "unknown"})
        return JSONResponse(dict(row))
    except Exception as exc:
        return JSONResponse({"status": "error", "detail": str(exc)})


# ---------------------------------------------------------------------------
# Radio config + actions
# ---------------------------------------------------------------------------
@app.get("/api/radio_config")
async def api_get_radio_config():
    return JSONResponse(load_radio_config())


@app.post("/api/radio_config")
async def api_set_radio_config(req: dict):
    return JSONResponse({"status": "ok", **save_radio_config(req)})


@app.get("/api/radio/playlist")
async def api_radio_playlist(
    mode: Optional[str] = None, category: Optional[str] = None,
    slot: Optional[str] = None, limit: int = 50, offset: int = 0,
):
    return JSONResponse({
        "items": get_playlist(
            mode=mode, category=category, slot=slot,
            limit=limit, offset=offset,
        )
    })


@app.get("/api/radio/stats")
async def api_radio_stats():
    return JSONResponse(radio_stats())


@app.get("/api/radio/next")
async def api_radio_next(slot: Optional[str] = None,
                         category: Optional[str] = None):
    nxt = get_next_audio(current_slot_name=slot,
                         prefer_category=category)
    return JSONResponse(nxt or {})


@app.post("/api/radio/mark_played")
async def api_radio_mark_played(req: dict):
    wid = int(req.get("id", 0))
    if wid > 0:
        mark_played(wid)
    return JSONResponse({"status": "ok"})


@app.post("/api/radio/force_liaison")
async def api_radio_force_liaison():
    try:
        return JSONResponse(await force_liaison())
    except Exception as exc:
        return JSONResponse(status_code=500, content={"error": str(exc)})


@app.post("/api/radio/reset_counts")
async def api_radio_reset_counts():
    return JSONResponse({"status": "ok", "reset": reset_play_counts()})


@app.post("/api/radio/cleanup")
async def api_radio_cleanup():
    return JSONResponse({"status": "ok", "removed": cleanup_old_episodes()})


# ---------------------------------------------------------------------------
# Installation
# ---------------------------------------------------------------------------
@app.get("/api/installation_config")
async def api_get_installation_config():
    return JSONResponse(load_install_config())


@app.post("/api/installation_config")
async def api_set_installation_config(req: dict):
    return JSONResponse({"status": "ok", **save_install_config(req)})


@app.get("/api/installation/state")
async def api_installation_state():
    return JSONResponse(get_installation_state())


@app.post("/api/installation/start")
async def api_installation_start(req: dict = None):
    user_info = (req or {}).get("user_info") or {}
    return JSONResponse(await start_installation(user_info=user_info))


@app.post("/api/installation/stop")
async def api_installation_stop():
    return JSONResponse(await stop_installation())


@app.post("/api/installation/replay")
async def api_installation_replay():
    return JSONResponse(await replay_installation())


@app.post("/api/installation/user_info")
async def api_installation_user_info(req: dict):
    return JSONResponse(await submit_installation_user_info(req))


@app.post("/api/installation/advance")
async def api_installation_advance(req: dict):
    idx = int(req.get("index", 0))
    return JSONResponse(advance_installation_playback(idx))


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------
@app.get("/api/image_config")
async def api_get_image_config():
    return JSONResponse(load_image_config())


@app.post("/api/image_config")
async def api_set_image_config(req: dict):
    return JSONResponse({"status": "ok", **save_image_config(req)})


@app.post("/api/image/generate")
async def api_image_generate(req: dict):
    prompt = (req.get("prompt") or "").strip()
    style = req.get("style") or load_image_config()["auto_image_style"]
    count = int(req.get("count", 1))
    if not prompt:
        return JSONResponse({"error": "prompt requis"}, status_code=400)
    images = await _generate_image(prompt, style, count)
    for img in images:
        try:
            with _db() as conn:
                conn.execute(
                    "INSERT INTO generated_images (prompt, style, url, filename) "
                    "VALUES (?, ?, ?, ?)",
                    (img["prompt"], img["style"], img["url"], img["filename"]),
                )
        except Exception:
            pass
    return JSONResponse({"images": images})


@app.get("/api/images")
async def api_images(limit: int = 40):
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM generated_images ORDER BY id DESC LIMIT ?",
            (max(1, min(200, limit)),),
        ).fetchall()
    return JSONResponse({"images": [dict(r) for r in rows]})


# ---------------------------------------------------------------------------
# Plugins
# ---------------------------------------------------------------------------
@app.get("/api/plugins")
async def api_plugins():
    out = []
    for name, mod in LOADED_PLUGINS.items():
        info = mod.PLUGIN_INFO
        out.append({
            "name": name,
            "label": info.get("name", name),
            "has_router": "router" in info,
            "has_ui": "ui" in info,
        })
    return JSONResponse({"plugins": out})


@app.post("/api/plugins/reload")
async def api_plugins_reload():
    LOADED_PLUGINS.clear()
    load_plugins()
    return JSONResponse({"status": "ok", "loaded": list(LOADED_PLUGINS.keys())})


# ---------------------------------------------------------------------------
# STARTUP
# ---------------------------------------------------------------------------
@app.on_event("startup")
async def _startup():
    logger.info("HAL 9000 V2 — démarrage des workers asyncio")
    asyncio.create_task(prefetch_loop())
    asyncio.create_task(radio_liaison_loop())
    log_agent("Système", "Info", "Workers prefetch + radio démarrés")


# ===========================================================================
# HTML : UI PRINCIPALE
# ===========================================================================
def _render_main_html() -> str:
    plugin_tabs = ""
    plugin_ui = ""
    plugin_js = ""
    for name, mod in LOADED_PLUGINS.items():
        info = mod.PLUGIN_INFO
        if "ui" in info:
            plugin_tabs += (
                f'<button class="tab-btn" data-tab="tab-{name}" '
                f'onclick="showTab(\'tab-{name}\',this)">'
                f'{info.get("name", name)}</button>'
            )
            plugin_ui += (
                f'<div id="tab-{name}" class="tab-content">'
                f'<h3 style="color:#ff2020;">{info.get("name", name)}</h3>'
                f'{info["ui"]}</div>'
            )
        if "js" in info:
            plugin_js += info["js"]

    html = _MAIN_HTML
    html = html.replace("__PLUGIN_TABS__", plugin_tabs)
    html = html.replace("__PLUGIN_UI__", plugin_ui)
    html = html.replace("__PLUGIN_JS__", plugin_js)
    html = html.replace("__PRESETS_JSON__", json.dumps(PRESETS, ensure_ascii=False))
    return html


# ===========================================================================
# HTML : UI DE NAISSANCE
# ===========================================================================
def _render_install_html() -> str:
    return _INSTALL_HTML


# ===========================================================================
# Templates HTML (inline)
# ===========================================================================
_MAIN_HTML = r"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<title>HAL 9000 V2</title>
<style>
  *{box-sizing:border-box}
  body{margin:0;background:#050505;color:#e0e0e0;font-family:monospace;
       min-height:100vh;display:flex;flex-direction:column;align-items:center;
       padding:20px}
  h1{color:#ff2020;letter-spacing:8px;text-shadow:0 0 20px #f00;margin:5px 0}
  .eye{width:110px;height:110px;border-radius:50%;
       background:radial-gradient(circle,#ff3030 0%,#a00000 60%,#300000 100%);
       box-shadow:0 0 60px #f00;margin:10px auto;transition:all .3s}
  .eye.recording{animation:pulse 0.8s infinite;background:radial-gradient(circle,#ff5050 0%,#f00 60%,#500 100%)}
  .eye.thinking{animation:pulse 1.4s infinite;box-shadow:0 0 100px #f80}
  .eye.warmup_playing{animation:pulse 0.6s infinite;box-shadow:0 0 140px #f80}
  .eye.answering{animation:pulse 0.5s infinite;box-shadow:0 0 160px #f00}
  @keyframes pulse{0%,100%{transform:scale(1)}50%{transform:scale(1.06)}}
  .controls{display:flex;gap:15px;align-items:center;margin:10px;flex-wrap:wrap;justify-content:center}
  select,input[type=text]{background:#111;color:#fff;padding:10px;
       border:1px solid #444;border-radius:4px;font-family:monospace}
  button.main-btn{background:#200;color:#ff4040;border:1px solid #ff2020;
       padding:15px 40px;font-size:18px;cursor:pointer;border-radius:4px;
       letter-spacing:3px;transition:all .2s}
  button.main-btn:hover{background:#400;box-shadow:0 0 20px #f00}
  button.main-btn:disabled{opacity:.3;cursor:wait}
  button.main-btn.recording{background:#ff2020;color:#000;animation:pulse 0.8s infinite}
  .admin-btn{position:absolute;top:20px;right:20px;background:none;border:none;
       color:#555;font-size:24px;cursor:pointer}
  .admin-btn:hover{color:#ff2020}
  #banner{display:none;background:#300;border:1px solid #f00;color:#fff;
       padding:10px 20px;margin:10px;border-radius:4px;width:100%;max-width:800px;text-align:center}
  #banner button{background:#ff2020;color:#000;border:none;padding:6px 14px;
       border-radius:3px;cursor:pointer;font-weight:bold;margin-left:10px}
  #status{margin:10px;color:#aaa;font-size:16px;font-weight:bold;min-height:22px}
  #badges{display:flex;gap:10px;margin:8px;font-size:12px;color:#666;flex-wrap:wrap;justify-content:center}
  #badges span{background:#111;padding:4px 10px;border-radius:3px;border:1px solid #333}
  #output{max-width:800px;margin-top:10px;padding:15px;background:#0a0a0a;
       border-left:3px solid #ff2020;white-space:pre-wrap;line-height:1.6;
       text-align:left;color:#ffaaaa;width:100%}
  #radioText{max-width:800px;margin-top:5px;padding:10px;background:#050505;
       border-left:2px solid #f80;white-space:pre-wrap;line-height:1.4;
       text-align:left;color:#aa6600;width:100%;font-size:12px;display:none}
  #transcript{color:#666;font-style:italic;margin-top:10px;max-width:800px;text-align:left;width:100%}
  #player{display:none;margin-top:10px;width:100%;max-width:800px}
  #textInput{width:100%;max-width:800px;padding:12px;margin-top:10px;
       background:#000;color:#fff;border:1px solid #444;border-radius:4px;font-family:monospace;font-size:14px}
  #modal{display:none;position:fixed;top:0;left:0;width:100%;height:100%;
       background:rgba(0,0,0,.95);z-index:10;justify-content:center;
       align-items:flex-start;overflow-y:auto}
  .modal-content{background:#111;padding:20px;border:1px solid #ff2020;
       border-radius:8px;width:95%;max-width:960px;margin:20px}
  .tabs{display:flex;border-bottom:1px solid #333;margin-bottom:15px;flex-wrap:wrap}
  .tab-btn{background:none;border:none;color:#888;padding:8px 14px;cursor:pointer;
       font-family:monospace;font-size:13px;border-bottom:2px solid transparent}
  .tab-btn.active{color:#ff2020;border-bottom:2px solid #ff2020}
  .tab-content{display:none}
  .tab-content.active{display:block}
  label{color:#aaa;display:block;margin:8px 0 4px}
  textarea{width:100%;min-height:120px;background:#000;color:#0f0;border:1px solid #444;
       padding:10px;font-family:monospace;margin-bottom:10px;resize:vertical}
  input[type=text],input[type=number]{width:100%;padding:8px;background:#000;
       color:#fff;border:1px solid #444;margin-bottom:8px}
  .btn{background:#ff2020;color:#000;border:none;padding:8px 16px;
       cursor:pointer;font-weight:bold;border-radius:4px;margin-right:6px;margin-bottom:6px}
  .btn.secondary{background:#444;color:#fff}
  .btn.danger{background:#600;color:#fff}
  .btn:hover{opacity:.85}
  .row{display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end}
  .row > div{flex:1;min-width:180px}
  .log-box{height:280px;overflow-y:auto;background:#000;border:1px solid #333;
       padding:8px;font-size:11px;margin-bottom:10px;font-family:monospace}
  .log-item{margin-bottom:4px;border-bottom:1px solid #111;padding-bottom:2px}
  .log-time{color:#666}
  .log-agent{color:#fa0}
  .log-status{color:#0f0}
  .keys-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:8px;margin:10px 0}
  .key-card{background:#0a0a0a;border:1px solid #333;padding:8px;border-radius:4px;font-size:11px}
  .key-card.available{border-color:#0a0}
  .key-card.cooldown{border-color:#a80}
  .key-card.invalid{border-color:#a00;opacity:.6}
  .stat-row{display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid #222;font-size:12px}
  .stat-row span:last-child{color:#ff4040;font-weight:bold}
  .playlist-item{background:#0a0a0a;border:1px solid #222;padding:8px;margin-bottom:6px;
       border-radius:4px;font-size:12px;display:flex;justify-content:space-between;align-items:center;gap:8px}
  .playlist-item .meta{color:#888;font-size:11px}
  .image-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:8px;margin-top:10px}
  .image-card{background:#0a0a0a;border:1px solid #222;padding:6px;border-radius:4px;font-size:10px}
  .image-card img{width:100%;border-radius:3px;display:block}
  .image-card .prompt{color:#666;margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
</style></head><body>

<button class="admin-btn" onclick="openAdmin()" title="Admin">⚙</button>

<div id="banner">
  <strong>HAL n'est pas encore né.</strong>
  <button onclick="location.href='/install'">Lancer la naissance (5 min)</button>
</div>

<h1>HAL 9000</h1>
<div class="eye" id="eye"></div>

<div id="badges">
  <span id="badgeKeys">🔑 —/— clés</span>
  <span id="badgeRadio">📻 —</span>
  <span id="badgeImages">🖼️ —</span>
  <span id="badgeMode">🧠 rapide</span>
</div>

<div class="controls">
  <select id="mode">
    <option value="fast">Conscience Rapide</option>
    <option value="deep">Multi-Agent (Profond)</option>
  </select>
  <button id="btn" class="main-btn" onclick="toggleRecord()">PARLER</button>
  <label style="display:flex;align-items:center;gap:5px;font-size:12px;cursor:pointer;margin-left:10px;">
    <input type="checkbox" id="radioToggle" checked onchange="toggleContinuous()"> Radio Continue
  </label>
</div>

<input type="text" id="textInput" placeholder="Ou écris ta question ici (Entrée pour envoyer)…"
       onkeydown="if(event.key==='Enter'){sendText()}" />

<div id="status">Prêt.</div>
<div id="transcript"></div>
<div id="radioText"></div>
<div id="output"></div>
<audio id="player" controls></audio>

<div id="modal">
  <div class="modal-content">
    <h2 style="color:#ff2020;margin-top:0;">HAL 9000 V2 — Contrôle</h2>
    <div class="tabs">
      <button class="tab-btn active" data-tab="tab-brain" onclick="showTab('tab-brain',this)">Cerveau Central</button>
      <button class="tab-btn" data-tab="tab-voice" onclick="showTab('tab-voice',this)">Voix & Modèle</button>
      <button class="tab-btn" data-tab="tab-keys" onclick="showTab('tab-keys',this)">Clés API</button>
      <button class="tab-btn" data-tab="tab-memory" onclick="showTab('tab-memory',this)">Mémoire</button>
      <button class="tab-btn" data-tab="tab-logs" onclick="showTab('tab-logs',this)">Live Logs</button>
      <button class="tab-btn" data-tab="tab-lab" onclick="showTab('tab-lab',this)">Prompt Lab</button>
      <button class="tab-btn" data-tab="tab-warmup" onclick="showTab('tab-warmup',this)">Config Warmup</button>
      <button class="tab-btn" data-tab="tab-radio" onclick="showTab('tab-radio',this)">Config Radio</button>
      <button class="tab-btn" data-tab="tab-studio" onclick="showTab('tab-studio',this)">Radio Studio</button>
      <button class="tab-btn" data-tab="tab-install" onclick="showTab('tab-install',this)">Installation</button>
      <button class="tab-btn" data-tab="tab-images" onclick="showTab('tab-images',this)">Génération d'images</button>
      <button class="tab-btn" data-tab="tab-plugins" onclick="showTab('tab-plugins',this)">Extensions</button>
      __PLUGIN_TABS__
    </div>

    <div id="tab-brain" class="tab-content active">
      <label>Cerveau prédéfini</label>
      <select id="presetSelect" onchange="applyPreset()" style="width:100%;margin-bottom:10px;">
        <option value="">— Sélectionner —</option>
        <option value="Steiner">Georges Steiner</option>
        <option value="Asimov">Isaac Asimov</option>
        <option value="Einstein">Albert Einstein</option>
        <option value="Dostoievsky">Fiodor Dostoïevski</option>
        <option value="Nietzsche">Friedrich Nietzsche</option>
        <option value="Rimbaud">Arthur Rimbaud</option>
        <option value="Kubrick">Stanley Kubrick</option>
        <option value="Chanson Francaise">Brel, Brassens, Ferré</option>
        <option value="Jazz">Miles, Parker, Simone, Holiday</option>
        <option value="Cinema Critique">Daney & Debord</option>
        <option value="Chomsky">Noam Chomsky</option>
        <option value="Melenchon">Jean-Luc Mélenchon</option>
      </select>
      <label>Prompt système modifiable</label>
      <textarea id="adminPrompt" style="min-height:220px;"></textarea>
      <button class="btn" onclick="savePrompt()">Enregistrer</button>
      <button class="btn secondary" onclick="testWithWarmup()">Tester avec warmup</button>
      <div id="brainStatus" style="color:#fa0;font-size:12px;margin-top:8px;"></div>
    </div>

    <div id="tab-voice" class="tab-content">
      <label>Modèle LLM</label>
      <select id="modelSelect" style="width:100%;margin-bottom:10px;">
        <option value="agnes-3.0-flash">Agnes 3.0 Flash (recommandé)</option>
        <option value="agnes-2.5-flash">Agnes 2.5 Flash (fallback)</option>
      </select>
      <label>Voix principale (réponse HAL)</label>
      <select id="voiceSelect" style="width:100%;margin-bottom:10px;">
        <option value="fr-FR-DeniseNeural">Denise (femme, douce)</option>
        <option value="fr-FR-HenriNeural">Henri (homme, grave)</option>
        <option value="fr-FR-EloiseNeural">Éloïse (femme, jeune)</option>
        <option value="fr-FR-RemyMultilingualNeural">Rémy (homme, multilingue)</option>
        <option value="fr-CA-SylvieNeural">Sylvie (femme, Québec)</option>
        <option value="fr-CA-AntoineNeural">Antoine (homme, Québec)</option>
      </select>
      <label>Voix LUI (warmups)</label>
      <select id="voiceMaleSelect" style="width:100%;margin-bottom:10px;">
        <option value="fr-FR-HenriNeural">Henri</option>
        <option value="fr-FR-RemyMultilingualNeural">Rémy</option>
        <option value="fr-CA-AntoineNeural">Antoine</option>
      </select>
      <label>Voix ELLE (warmups)</label>
      <select id="voiceFemaleSelect" style="width:100%;margin-bottom:10px;">
        <option value="fr-FR-DeniseNeural">Denise</option>
        <option value="fr-FR-EloiseNeural">Éloïse</option>
        <option value="fr-CA-SylvieNeural">Sylvie</option>
      </select>
      <button class="btn" onclick="saveVoiceModel()">Enregistrer</button>
    </div>

    <div id="tab-keys" class="tab-content">
      <div id="keysStats"></div>
      <button class="btn" onclick="reloadKeys()">Recharger api_keys.txt</button>
      <button class="btn secondary" onclick="refreshKeys()">Rafraîchir</button>
      <div id="keysGrid" class="keys-grid"></div>
    </div>

    <div id="tab-memory" class="tab-content">
      <label>Profil appris (modifiable)</label>
      <textarea id="memoryProfile" style="min-height:180px;"></textarea>
      <button class="btn" onclick="saveMemory()">Enregistrer</button>
      <button class="btn danger" onclick="clearMemory()">Effacer la mémoire</button>
    </div>

    <div id="tab-logs" class="tab-content">
      <div class="row" style="margin-bottom:8px;">
        <div><label>Filtre agent</label>
          <select id="logFilter" onchange="refreshLogs()">
            <option value="all">Tous</option>
            <option value="Agent Maître">Agent Maître</option>
            <option value="Warmup">Warmup</option>
            <option value="Radio">Radio</option>
            <option value="Installation">Installation</option>
            <option value="TTS">TTS</option>
            <option value="API">API</option>
            <option value="Apprentissage">Apprentissage</option>
            <option value="Images">Images</option>
            <option value="Système">Système</option>
          </select>
        </div>
        <div><button class="btn secondary" onclick="refreshLogs()">Rafraîchir</button></div>
      </div>
      <div id="logBox" class="log-box">Chargement…</div>
    </div>

    <div id="tab-lab" class="tab-content">
      <label>1. Question de test</label>
      <input type="text" id="testQuestion" placeholder="Ex : Pourquoi les médias sont biaisés ?" />
      <button class="btn" onclick="testPrompt()">Tester le prompt</button>
      <div id="testResultBox" style="display:none;margin-top:12px;">
        <label>Réponse</label>
        <div id="testResult" style="background:#000;padding:10px;border:1px solid #333;color:#fff;white-space:pre-wrap;min-height:60px;"></div>
        <label>2. Critique (facultatif)</label>
        <textarea id="testFeedback" placeholder="Ex : trop neutre, je veux du cynisme…"></textarea>
        <button class="btn" style="background:#fa0;" onclick="improvePrompt()">Auto-améliorer</button>
        <div id="improveStatus" style="color:#fa0;font-size:12px;margin-top:6px;"></div>
      </div>
    </div>

    <div id="tab-warmup" class="tab-content">
      <div class="row">
        <div><label>Minutes cibles</label><input type="number" id="wTargetMin" min="1" max="60"></div>
        <div><label>Répliques cibles</label><input type="number" id="wTargetRep" min="4" max="200"></div>
        <div><label>Répliques live</label><input type="number" id="wLiveShort" min="4" max="50"></div>
      </div>
      <label>Voix LUI</label>
      <input type="text" id="wVoiceMale">
      <label>Voix ELLE</label>
      <input type="text" id="wVoiceFemale">
      <label>Vitesse TTS (ex : +0%, +10%)</label>
      <input type="text" id="wRate">
      <div class="row">
        <div><label>Prefetch activé</label>
          <select id="wPrefetchEnabled"><option value="true">Oui</option><option value="false">Non</option></select>
        </div>
        <div><label>Intervalle prefetch (min)</label><input type="number" id="wPrefetchInterval" min="1" max="120"></div>
        <div><label>Topics prefetch</label><input type="number" id="wPrefetchTopics" min="1" max="20"></div>
      </div>
      <button class="btn" onclick="saveWarmupConfig()">Enregistrer</button>
      <div id="warmupStatus" style="color:#fa0;font-size:12px;margin-top:8px;"></div>
    </div>

    <div id="tab-radio" class="tab-content">
      <div class="row">
        <div><label>Radio activée</label>
          <select id="rEnabled"><option value="true">Oui</option><option value="false">Non</option></select>
        </div>
        <div><label>Seuil de réutilisation</label><input type="number" id="rReuse" min="1" max="20"></div>
        <div><label>Fréquence liaisons (min)</label><input type="number" id="rLiaisonFreq" min="1" max="120"></div>
      </div>
      <div class="row">
        <div><label>Rétention (jours, 0=infini)</label><input type="number" id="rRetention" min="0" max="3650"></div>
        <div><label>Cible épisodes/catégorie</label><input type="number" id="rTarget" min="1" max="50"></div>
        <div><label>Max épisodes/catégorie</label><input type="number" id="rMax" min="1" max="9999"></div>
      </div>
      <label>Catégories (une par ligne)</label>
      <textarea id="rCategories"></textarea>
      <button class="btn" onclick="saveRadioConfig()">Enregistrer</button>
      <div id="radioCfgStatus" style="color:#fa0;font-size:12px;margin-top:8px;"></div>
    </div>

    <div id="tab-studio" class="tab-content">
      <div id="radioStatsBox"></div>
      <div class="row" style="margin:10px 0;">
        <div>
          <label>Filtre</label>
          <select id="studioFilter" onchange="loadStudio()">
            <option value="continuous">Flux continu (Agent Maître)</option>
            <option value="episode">Anciens épisodes</option>
            <option value="liaison">Liaisons</option>
          </select>
        </div>
        <div>
          <label>Catégorie</label>
          <input type="text" id="studioCategory" placeholder="(vide = toutes)" oninput="loadStudio()">
        </div>
        <div style="flex:0 0 auto;">
          <button class="btn" onclick="forceLiaison()">Forcer une liaison</button>
          <button class="btn secondary" onclick="resetCounts()">Reset compteurs</button>
        </div>
      </div>
      <div id="studioList"></div>
    </div>

    <div id="tab-install" class="tab-content">
      <p style="color:#aaa;font-size:12px;">
        La naissance dure ~5 minutes. Elle peut être relancée sans effacer la mémoire seedée.
      </p>
      <div class="row">
        <div><label>Durée (minutes)</label><input type="number" id="iDuration" min="1" max="30"></div>
        <div><label>Citations seed</label><input type="number" id="iCitations" min="0" max="100"></div>
        <div><label>Souvenirs de soi</label><input type="number" id="iSelfMem" min="0" max="100"></div>
      </div>
      <label>Topics seed (un par ligne)</label>
      <textarea id="iTopics"></textarea>
      <button class="btn" onclick="saveInstallConfig()">Enregistrer</button>
      <button class="btn" onclick="replayInstall()">Rejouer la naissance</button>
      <button class="btn danger" onclick="stopInstall()">Arrêter</button>
      <div id="installStatus" style="color:#fa0;font-size:12px;margin-top:8px;"></div>
    </div>

    <div id="tab-images" class="tab-content">
      <div class="row">
        <div><label>Auto-génération</label>
          <select id="imEnabled"><option value="true">Oui</option><option value="false">Non</option></select>
        </div>
        <div><label>Fréquence</label>
          <select id="imFreq">
            <option value="every">À chaque réponse</option>
            <option value="every_n">Toutes les N réponses</option>
            <option value="off">Désactivé</option>
          </select>
        </div>
        <div><label>N (fréquence)</label><input type="number" id="imFreqN" min="1" max="20"></div>
        <div><label>Batch (1-4)</label><input type="number" id="imBatch" min="1" max="4"></div>
      </div>
      <label>Style par défaut</label>
      <input type="text" id="imStyle" placeholder="photographique, peinture, cyberpunk…">
      <button class="btn" onclick="saveImageConfig()">Enregistrer</button>
      <hr style="border-color:#222;margin:15px 0;">
      <label>Générer maintenant</label>
      <input type="text" id="imPrompt" placeholder="Description de l'image…">
      <button class="btn" onclick="generateImageNow()">Générer</button>
      <div id="imStatus" style="color:#fa0;font-size:12px;margin-top:8px;"></div>
      <h3 style="color:#ff2020;margin-top:18px;">Galerie</h3>
      <div id="imageGrid" class="image-grid"></div>
    </div>

    <div id="tab-plugins" class="tab-content">
      <div id="pluginsList"></div>
      <button class="btn" onclick="reloadPlugins()">Recharger les plugins</button>
    </div>

    __PLUGIN_UI__

    <div style="margin-top:20px;text-align:right;">
      <button class="btn secondary" onclick="closeAdmin()">Fermer</button>
    </div>
  </div>
</div>

<script>
const PRESETS = __PRESETS_JSON__;
let recorder, chunks = [], isRecording = false;
let currentWarmupAudio = null;

// --- NOUVEAU: Logique Radio Continue ---
let continuousAudio = new Audio();
let continuousActive = true;
let isFetchingContinuous = false;
let isInterrupted = false;
let lastContext = "";

continuousAudio.onended = () => {
    if (continuousActive && !isInterrupted && !isRecording) {
        setTimeout(() => playContinuous(), 1000); // Petite pause avant le prochain
    }
};

continuousAudio.onerror = () => {
    isFetchingContinuous = false;
    if (continuousActive && !isInterrupted && !isRecording) {
        setTimeout(() => playContinuous(), 3000); 
    }
};

async function playContinuous(contextText = "") {
    if (!continuousActive || isFetchingContinuous || isInterrupted || isRecording) return;
    isFetchingContinuous = true;
    setState('warmup_playing');
    $('status').textContent = "Génération du dialogue continu...";
    
    try {
        const res = await postJSON('/api/continuous/next', {context: contextText});
        if (res.audio_url) {
            continuousAudio.src = res.audio_url;
            continuousAudio.volume = 0.8;
            continuousAudio.play();
            $('status').textContent = "Dialogue en cours...";
            
            // Affiche le texte du dialogue
            if (res.dialogue && res.dialogue.length > 0) {
                const txt = res.dialogue.map(d => `${d.speaker}: ${d.text}`).join("\n");
                $('radioText').textContent = txt;
                $('radioText').style.display = 'block';
            }
        } else {
            throw new Error("Pas d'audio retourné");
        }
    } catch (e) {
        console.error("Erreur cont:", e);
        setTimeout(() => { isFetchingContinuous = false; playContinuous(contextText); }, 5000);
    }
}

function toggleContinuous() {
    continuousActive = $('radioToggle').checked;
    if (continuousActive) {
        if (!isRecording && !isInterrupted) playContinuous();
    } else {
        continuousAudio.pause();
        setState('');
        $('status').textContent = 'Prêt.';
        $('radioText').style.display = 'none';
    }
}

function interruptContinuous() {
    isInterrupted = true;
    continuousAudio.pause();
    $('radioText').style.display = 'none';
}

function resumeContinuous(contextText) {
    isInterrupted = false;
    lastContext = contextText;
    if (continuousActive) {
        playContinuous(contextText);
    }
}

// ---------- helpers ----------
const $ = id => document.getElementById(id);
const setState = s => {
  const eye = $('eye');
  eye.className = 'eye ' + s;
};
async function getJSON(url){ const r = await fetch(url); return r.json(); }
async function postJSON(url, data){
  const r = await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify(data||{})});
  return r.json();
}
async function postForm(url, fd){
  const r = await fetch(url, {method:'POST', body: fd});
  return r.json();
}

// ---------- health / badges ----------
async function refreshHealth(){
  try {
    const h = await getJSON('/api/health');
    $('badgeKeys').textContent = `🔑 ${h.keys_available_text}/${h.keys_total} clés`;
    $('badgeRadio').textContent = h.radio_enabled ? '📻 ON' : '📻 OFF';
    if(!h.installation_done) $('banner').style.display = 'block';
    else $('banner').style.display = 'none';
    const imgs = await getJSON('/api/images?limit=1');
    const imgCount = (imgs.images && imgs.images.length) ? '…' : '0';
    $('badgeImages').textContent = `🖼️ ${imgCount}`;
  } catch(e){}
}
setInterval(refreshHealth, 15000);
setTimeout(refreshHealth, 500);

// ---------- mode ----------
$('mode').addEventListener('change', e => {
  $('badgeMode').textContent = e.target.value === 'deep' ? '🧠 profond' : '🧠 rapide';
});

// ---------- voix ----------
async function toggleRecord(){
  if(!isRecording){
    interruptContinuous();
    try{
      const stream = await navigator.mediaDevices.getUserMedia({audio:true});
      recorder = new MediaRecorder(stream, {mimeType:'audio/webm'});
      chunks = [];
      recorder.ondataavailable = e => chunks.push(e.data);
      recorder.onstop = handleVoiceStop;
      recorder.start();
      isRecording = true;
      $('btn').textContent = 'ARRÊTER';
      $('btn').classList.add('recording');
      setState('recording');
      $('status').textContent = 'Enregistrement…';
    }catch(err){
      $('status').textContent = 'Erreur micro : ' + err.message;
      isInterrupted = false;
      if (continuousActive) playContinuous();
    }
  } else {
    if(recorder && recorder.state === 'recording') recorder.stop();
  }
}

async function handleVoiceStop(){
  if(recorder.stream) recorder.stream.getTracks().forEach(t => t.stop());
  isRecording = false;
  $('btn').textContent = 'PARLER';
  $('btn').classList.remove('recording');
  setState('thinking');
  $('status').textContent = '1/3 Transcription…';

  const blob = new Blob(chunks, {type:'audio/webm'});
  const fd = new FormData();
  fd.append('audio', blob, 'input.webm');

  try {
    const tr = await postForm('/voice/transcribe', fd);
    if(!tr.transcript){
      $('status').textContent = "Je n'ai pas compris.";
      setState('');
      resumeContinuous("");
      return;
    }
    $('transcript').textContent = '> ' + tr.transcript;
    $('output').textContent = '';
    $('status').textContent = '2/3 HAL prépare sa réponse…';

    setState('answering');
    const ans = await postJSON('/voice/answer',
      {question: tr.transcript, mode: $('mode').value});
    
    $('output').textContent = ans.response || '';
    if(ans.audio_url){
      const p = $('player');
      p.src = ans.audio_url; p.style.display='block'; 
      
      // --- LOGIQUE DE REPRISE APRES LA REPONSE ---
      p.onended = () => {
          const newCtx = `L'utilisateur vient de demander : "${tr.transcript}". Tu lui as répondu : "${ans.response}". Continue le dialogue en rebondissant sur ce sujet.`;
          resumeContinuous(newCtx);
      };
      
      p.play().catch(()=>{});
    } else {
      const newCtx = `L'utilisateur vient de demander : "${tr.transcript}". Tu lui as répondu : "${ans.response}". Continue le dialogue en rebondissant sur ce sujet.`;
      resumeContinuous(newCtx);
    }
    $('status').textContent = 'Prêt.';
    setState('');
    refreshHealth();
  } catch(e){
    $('status').textContent = 'Erreur : ' + e.message;
    setState('');
    resumeContinuous("Erreur lors de la réponse, reprends le fil de tes pensées.");
  }
}

// ---------- texte ----------
async function sendText(){
  const q = ($('textInput').value || '').trim();
  if(!q) return;
  $('textInput').value = '';
  interruptContinuous();
  
  $('transcript').textContent = '> ' + q;
  $('output').textContent = '';
  setState('answering');
  $('status').textContent = 'HAL réfléchit…';
  
  try{
    const ans = await postJSON('/text', {question:q, mode: $('mode').value});
    $('output').textContent = ans.response || '';
    if(ans.audio_url){
      const p = $('player');
      p.src = ans.audio_url; p.style.display='block';
      
      // --- LOGIQUE DE REPRISE APRES LA REPONSE ---
      p.onended = () => {
          const newCtx = `L'utilisateur vient de demander : "${q}". Tu lui as répondu : "${ans.response}". Continue le dialogue en rebondissant sur ce sujet.`;
          resumeContinuous(newCtx);
      };
      
      p.play().catch(()=>{});
    } else {
      const newCtx = `L'utilisateur vient de demander : "${q}". Tu lui as répondu : "${ans.response}". Continue le dialogue en rebondissant sur ce sujet.`;
      resumeContinuous(newCtx);
    }
    $('status').textContent = 'Prêt.';
    setState('');
    refreshHealth();
  }catch(e){
    $('status').textContent = 'Erreur : ' + e.message;
    setState('');
    resumeContinuous("Erreur lors de la réponse, reprends le fil de tes pensées.");
  }
}

// ---------- admin ----------
function openAdmin(){
  $('modal').style.display = 'flex';
  loadAdmin();
}
function closeAdmin(){ $('modal').style.display = 'none'; }
function showTab(id, btn){
  document.querySelectorAll('.tab-content').forEach(e => e.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(e => e.classList.remove('active'));
  $(id).classList.add('active');
  btn.classList.add('active');
  if(id === 'tab-logs') refreshLogs();
  if(id === 'tab-keys') refreshKeys();
  if(id === 'tab-studio') loadStudio();
  if(id === 'tab-images') loadGallery();
  if(id === 'tab-plugins') loadPlugins();
}

async function loadAdmin(){
  const cfg = await getJSON('/api/config');
  $('adminPrompt').value = cfg.fast_prompt || '';
  $('voiceSelect').value = cfg.voice || 'fr-FR-DeniseNeural';
  $('voiceMaleSelect').value = cfg.voice_male || 'fr-FR-HenriNeural';
  $('voiceFemaleSelect').value = cfg.voice_female || 'fr-FR-DeniseNeural';
  $('modelSelect').value = cfg.model || 'agnes-3.0-flash';

  const mem = await getJSON('/api/memory');
  $('memoryProfile').value = mem.summary || '';

  await refreshKeys();
  await loadWarmupConfig();
  await loadRadioConfig();
  await loadInstallConfig();
  await loadImageConfig();
}

// --- brain ---
function applyPreset(){
  const v = $('presetSelect').value;
  if(v && PRESETS[v]) $('adminPrompt').value = PRESETS[v];
}
async function savePrompt(){
  await postJSON('/api/config', {fast_prompt: $('adminPrompt').value});
  $('brainStatus').textContent = 'Prompt enregistré.';
}
async function testWithWarmup(){
  const q = $('testQuestion').value || $('adminPrompt').value.slice(0,80);
  $('brainStatus').textContent = 'Test warmup en cours…';
  try {
    const tr = await postJSON('/voice/answer', {question:q, mode:'fast'});
    $('brainStatus').textContent = 'Réponse : ' + (tr.response||'').slice(0,200);
  } catch(e){ $('brainStatus').textContent = 'Erreur : ' + e.message; }
}

// --- voice ---
async function saveVoiceModel(){
  await postJSON('/api/config', {
    voice: $('voiceSelect').value,
    voice_male: $('voiceMaleSelect').value,
    voice_female: $('voiceFemaleSelect').value,
    model: $('modelSelect').value,
  });
  alert('Voix et modèle enregistrés.');
}

// --- keys ---
async function refreshKeys(){
  const s = await getJSON('/api/keys_status');
  const stats = $('keysStats');
  stats.innerHTML = `
    <div class="stat-row"><span>Total</span><span>${s.total}</span></div>
    <div class="stat-row"><span>Comptes distincts</span><span>${s.accounts}</span></div>
    <div class="stat-row"><span>Dispo texte</span><span>${s.available_text}</span></div>
    <div class="stat-row"><span>Dispo image</span><span>${s.available_image}</span></div>
    <div class="stat-row"><span>RPM cumulé texte</span><span>${s.cumulated_text_rpm}</span></div>
    <div class="stat-row"><span>RPM cumulé image</span><span>${s.cumulated_image_rpm}</span></div>
    <div class="stat-row"><span>Cooldown</span><span>${s.cooldown}</span></div>
    <div class="stat-row"><span>Invalides</span><span>${s.invalid}</span></div>
    <div class="stat-row"><span>RPM consommé texte (60s)</span><span>${s.rpm_consumed_text}</span></div>
    <div class="stat-row"><span>RPM consommé image (60s)</span><span>${s.rpm_consumed_image}</span></div>`;
  const grid = $('keysGrid');
  grid.innerHTML = '';
  (s.masked_keys||[]).forEach(k => {
    const d = document.createElement('div');
    d.className = 'key-card ' + k.status;
    d.innerHTML = `<div><strong>${k.masked}</strong></div>
      <div class="meta">compte: ${k.account}</div>
      <div class="meta">types: ${(k.types||[]).join(', ')}</div>
      <div class="meta">${k.status}${k.cooldown_left_s>0?' ('+k.cooldown_left_s+'s)':''}</div>`;
    grid.appendChild(d);
  });
}
async function reloadKeys(){
  await postJSON('/api/keys_reload', {});
  await refreshKeys();
}

// --- memory ---
async function saveMemory(){
  await postJSON('/api/memory', {summary: $('memoryProfile').value});
  alert('Mémoire enregistrée.');
}
async function clearMemory(){
  if(!confirm('Effacer TOUTE la mémoire ? (profil, seeds, interactions)')) return;
  if(!confirm('Vraiment sûr ? Cette action est irréversible.')) return;
  await postJSON('/api/memory/clear', {});
  $('memoryProfile').value = '';
  alert('Mémoire effacée.');
}

// --- logs ---
async function refreshLogs(){
  const f = $('logFilter').value;
  const data = await getJSON('/api/logs?agent=' + encodeURIComponent(f) + '&limit=80');
  const box = $('logBox');
  if(!data.logs || !data.logs.length){ box.innerHTML = '(aucun log)'; return; }
  box.innerHTML = data.logs.map(l =>
    `<div class="log-item"><span class="log-time">[${l.timestamp}]</span>
     <span class="log-agent">${l.agent_name}</span>
     <span class="log-status">${l.status}</span> — ${l.details}</div>`
  ).join('');
}

// --- lab ---
async function testPrompt(){
  const q = $('testQuestion').value;
  if(!q) return alert('Écris une question.');
  $('testResultBox').style.display = 'block';
  $('testResult').textContent = 'Analyse en cours…';
  const data = await postJSON('/api/test_prompt',
    {prompt: $('adminPrompt').value, question: q});
  $('testResult').textContent = data.response || '';
}
async function improvePrompt(){
  const fb = $('testFeedback').value;
  if(!fb) return alert('Dis ce qui ne va pas.');
  $('improveStatus').textContent = 'Réécriture…';
  const data = await postJSON('/api/improve_prompt',
    {current_prompt: $('adminPrompt').value, feedback: fb});
  if(data.new_prompt){
    $('adminPrompt').value = data.new_prompt;
    $('improveStatus').textContent = 'Prompt mis à jour.';
    $('testFeedback').value = '';
  } else {
    $('improveStatus').textContent = 'Erreur : ' + (data.error || 'inconnue');
  }
}

// --- warmup config ---
async function loadWarmupConfig(){
  const c = await getJSON('/api/warmup_config');
  $('wTargetMin').value = c.target_minutes;
  $('wTargetRep').value = c.target_replies;
  $('wLiveShort').value = c.live_short_replies;
  $('wVoiceMale').value = c.voice_male;
  $('wVoiceFemale').value = c.voice_female;
  $('wRate').value = c.tts_rate;
  $('wPrefetchEnabled').value = String(c.prefetch_enabled);
  $('wPrefetchInterval').value = c.prefetch_interval_min;
  $('wPrefetchTopics').value = c.prefetch_topics_count;
}
async function saveWarmupConfig(){
  await postJSON('/api/warmup_config', {
    target_minutes: +$('wTargetMin').value,
    target_replies: +$('wTargetRep').value,
    live_short_replies: +$('wLiveShort').value,
    voice_male: $('wVoiceMale').value,
    voice_female: $('wVoiceFemale').value,
    tts_rate: $('wRate').value,
    prefetch_enabled: $('wPrefetchEnabled').value === 'true',
    prefetch_interval_min: +$('wPrefetchInterval').value,
    prefetch_topics_count: +$('wPrefetchTopics').value,
  });
  $('warmupStatus').textContent = 'Config warmup enregistrée.';
}

// --- radio config ---
async function loadRadioConfig(){
  const c = await getJSON('/api/radio_config');
  $('rEnabled').value = String(c.radio_enabled);
  $('rReuse').value = c.radio_reuse_threshold;
  $('rLiaisonFreq').value = c.radio_liaison_frequency_minutes;
  $('rRetention').value = c.radio_archive_retention_days;
  $('rTarget').value = c.radio_target_episodes_per_category;
  $('rMax').value = c.radio_max_episodes_per_category;
  $('rCategories').value = (c.radio_categories||[]).join('\n');
}
async function saveRadioConfig(){
  await postJSON('/api/radio_config', {
    radio_enabled: $('rEnabled').value === 'true',
    radio_reuse_threshold: +$('rReuse').value,
    radio_liaison_frequency_minutes: +$('rLiaisonFreq').value,
    radio_archive_retention_days: +$('rRetention').value,
    radio_target_episodes_per_category: +$('rTarget').value,
    radio_max_episodes_per_category: +$('rMax').value,
    radio_categories: $('rCategories').value.split('\n').map(s=>s.trim()).filter(Boolean),
  });
  $('radioCfgStatus').textContent = 'Config radio enregistrée.';
}

// --- radio studio ---
async function loadStudio(){
  const s = await getJSON('/api/radio/stats');
  $('radioStatsBox').innerHTML = `
    <div class="stat-row"><span>Épisodes</span><span>${s.total_episodes}</span></div>
    <div class="stat-row"><span>Liaisons</span><span>${s.total_liaisons}</span></div>
    <div class="stat-row"><span>Créneau courant</span><span>${s.current_slot}</span></div>
    <div class="stat-row"><span>Durée moyenne</span><span>${s.average_duration_sec}s</span></div>
    <div class="stat-row"><span>Prochaine liaison</span><span>${s.next_liaison_in_min!=null?s.next_liaison_in_min+' min':'—'}</span></div>`;
  const mode = $('studioFilter').value;
  const cat = $('studioCategory').value.trim();
  const url = `/api/radio/playlist?mode=${mode}` + (cat?`&category=${encodeURIComponent(cat)}`:'');
  const data = await getJSON(url);
  const list = $('studioList');
  if(!data.items || !data.items.length){ list.innerHTML = '(aucun épisode)'; return; }
  list.innerHTML = data.items.map(ep => `
    <div class="playlist-item">
      <div>
        <div><strong>${ep.category||'—'}</strong> — ${ep.mode} — ${ep.slot||'?'}</div>
        <div class="meta">id=${ep.id} · ${ep.duration_sec||0}s · joué ${ep.played_count||0}×</div>
      </div>
      <div>
        ${ep.audio_url?`<button class="btn secondary" onclick="new Audio('${ep.audio_url}').play()">▶</button>`:''}
        <button class="btn secondary" onclick="markPlayed(${ep.id})">✓</button>
      </div>
    </div>`).join('');
}
async function markPlayed(id){
  await postJSON('/api/radio/mark_played', {id});
  loadStudio();
}
async function forceLiaison(){
  const r = await postJSON('/api/radio/force_liaison', {});
  alert('Liaison générée : ' + (r.audio_url || 'échec'));
  loadStudio();
}
async function resetCounts(){
  if(!confirm('Reset de tous les compteurs de lecture ?')) return;
  await postJSON('/api/radio/reset_counts', {});
  loadStudio();
}

// --- install config ---
async function loadInstallConfig(){
  const c = await getJSON('/api/installation_config');
  $('iDuration').value = c.installation_duration_minutes;
  $('iCitations').value = c.seed_citations_count;
  $('iSelfMem').value = c.seed_self_memories_count;
  $('iTopics').value = (c.seed_topics||[]).join('\n');
}
async function saveInstallConfig(){
  await postJSON('/api/installation_config', {
    installation_duration_minutes: +$('iDuration').value,
    seed_citations_count: +$('iCitations').value,
    seed_self_memories_count: +$('iSelfMem').value,
    seed_topics: $('iTopics').value.split('\n').map(s=>s.trim()).filter(Boolean),
  });
  $('installStatus').textContent = 'Config installation enregistrée.';
}
async function replayInstall(){
  if(!confirm('Rejouer la naissance ? (la mémoire seedée est conservée)')) return;
  await postJSON('/api/installation/replay', {});
  $('installStatus').textContent = 'Redirection vers la naissance…';
  setTimeout(() => location.href = '/install', 800);
}
async function stopInstall(){
  await postJSON('/api/installation/stop', {});
  $('installStatus').textContent = 'Arrêt demandé.';
}

// --- images ---
async function loadImageConfig(){
  const c = await getJSON('/api/image_config');
  $('imEnabled').value = String(c.auto_image_enabled);
  $('imFreq').value = c.auto_image_frequency;
  $('imFreqN').value = c.auto_image_frequency_n;
  $('imBatch').value = c.auto_image_batch_size;
  $('imStyle').value = c.auto_image_style;
}
async function saveImageConfig(){
  await postJSON('/api/image_config', {
    auto_image_enabled: $('imEnabled').value === 'true',
    auto_image_frequency: $('imFreq').value,
    auto_image_frequency_n: +$('imFreqN').value,
    auto_image_batch_size: +$('imBatch').value,
    auto_image_style: $('imStyle').value,
  });
  $('imStatus').textContent = 'Config images enregistrée.';
}
async function generateImageNow(){
  const p = ($('imPrompt').value||'').trim();
  if(!p) return alert("Décris l'image.");
  $('imStatus').textContent = 'Génération…';
  const r = await postJSON('/api/image/generate', {prompt:p, count:1});
  if(r.images && r.images.length){
    $('imStatus').textContent = `${r.images.length} image(s) générée(s).`;
    loadGallery();
  } else {
    $('imStatus').textContent = 'Échec (voir logs).';
  }
}
async function loadGallery(){
  const d = await getJSON('/api/images?limit=30');
  const grid = $('imageGrid');
  if(!d.images || !d.images.length){ grid.innerHTML = '(aucune image)'; return; }
  grid.innerHTML = d.images.map(img =>
    `<div class="image-card">
       <img src="${img.url}" alt="">
       <div class="prompt" title="${img.prompt}">${img.prompt}</div>
     </div>`).join('');
}

// --- plugins ---
async function loadPlugins(){
  const d = await getJSON('/api/plugins');
  $('pluginsList').innerHTML = (d.plugins||[]).map(p =>
    `<div class="playlist-item"><div>
       <strong>${p.label}</strong> <span class="meta">(${p.name})</span>
       <div class="meta">router: ${p.has_router} · ui: ${p.has_ui}</div>
     </div></div>`
  ).join('') || '(aucun plugin)';
}
async function reloadPlugins(){
  await postJSON('/api/plugins/reload', {});
  loadPlugins();
}

// ---------- Démarrage auto de la radio ----------
setTimeout(() => {
    // Si l'installation est terminée, on lance le flux continu
    if ($('banner').style.display !== 'block' && continuousActive) {
        playContinuous();
    }
}, 3000);

__PLUGIN_JS__
</script></body></html>"""


_INSTALL_HTML = r"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<title>HAL 9000 — Naissance</title>
<style>
  *{box-sizing:border-box}
  html,body{margin:0;height:100%;overflow:hidden;background:#000;color:#e0e0e0;
       font-family:monospace}
  #vj{position:fixed;top:0;left:0;width:100%;height:100%;z-index:0;pointer-events:none}
  .overlay{position:relative;z-index:1;height:100%;display:flex;flex-direction:column;
       align-items:center;justify-content:center;padding:20px}
  h1{color:#ff2020;letter-spacing:10px;text-shadow:0 0 30px #f00;margin:0 0 10px}
  .eye{width:130px;height:130px;border-radius:50%;
       background:radial-gradient(circle,#ff4040 0%,#a00000 60%,#300000 100%);
       box-shadow:0 0 80px #f00;margin:10px auto;animation:pulse 1.2s infinite}
  @keyframes pulse{0%,100%{transform:scale(1);box-shadow:0 0 80px #f00}
                   50%{transform:scale(1.08);box-shadow:0 0 160px #f00}}
  #phase{color:#fa0;font-size:18px;margin:10px;min-height:26px;text-align:center}
  #progress{width:80%;max-width:640px;height:6px;background:#200;border-radius:3px;
       margin:10px;overflow:hidden}
  #progress > div{height:100%;background:linear-gradient(90deg,#f00,#fa0);width:0%;
       transition:width .3s}
  #text{max-width:700px;text-align:center;color:#ffaaaa;font-size:14px;margin:10px;
       min-height:40px;line-height:1.5}
  #form{max-width:520px;width:100%;margin-top:20px;display:flex;flex-direction:column;gap:8px}
  #form input{background:rgba(0,0,0,.6);color:#fff;border:1px solid #f00;
       padding:10px;border-radius:4px;font-family:monospace}
  #form button{background:#f00;color:#000;border:none;padding:12px;cursor:pointer;
       font-weight:bold;border-radius:4px;letter-spacing:2px}
  #form.hidden{display:none}
  #done{display:none;text-align:center}
  #done a{color:#ff2020;font-size:18px}
  .small{font-size:11px;color:#666;text-align:center;margin-top:12px}
</style></head><body>

<canvas id="vj"></canvas>

<div class="overlay">
  <h1>HAL 9000</h1>
  <div class="eye"></div>
  <div id="phase">Préparation…</div>
  <div id="progress"><div id="progressBar"></div></div>
  <div id="text"></div>

  <form id="form" onsubmit="submitInfo(event)">
    <input type="text" id="fName" placeholder="Ton nom" required>
    <input type="text" id="fTone" placeholder="Ton souhaité (ex: chaleureux, direct, poétique)">
    <input type="text" id="fInterests" placeholder="Centres d'intérêt (séparés par virgule)">
    <input type="text" id="fFree" placeholder="Un mot libre pour HAL (facultatif)">
    <button type="submit">PARLER À HAL</button>
  </form>

  <div id="done">
    <p>HAL est né.</p>
    <a href="/">Entrer →</a>
  </div>

  <div class="small">La naissance dure ~5 minutes. Tu peux soumettre tes infos à tout moment.</div>
</div>

<audio id="player"></audio>

<script>
const $ = id => document.getElementById(id);
let lastPlayed = -1, currentAudio = null;

// ---------- VJ canvas ----------
const canvas = $('vj');
const ctx = canvas.getContext('2d');
let W, H, particles = [];
function resize(){
  W = canvas.width = innerWidth;
  H = canvas.height = innerHeight;
}
resize(); addEventListener('resize', resize);
for(let i=0;i<80;i++){
  particles.push({x:Math.random()*W, y:Math.random()*H,
    r: 1+Math.random()*3, vx:(Math.random()-.5)*.6, vy:(Math.random()-.5)*.6,
    hue: 0, t: Math.random()*1000});
}
function draw(t){
  ctx.fillStyle = 'rgba(0,0,0,0.12)';
  ctx.fillRect(0,0,W,H);
  particles.forEach(p => {
    p.x += p.vx; p.y += p.vy; p.t += 1;
    if(p.x<0||p.x>W) p.vx*=-1;
    if(p.y<0||p.y>H) p.vy*=-1;
    const rad = p.r * (1 + 0.5*Math.sin(p.t*0.02));
    const g = ctx.createRadialGradient(p.x,p.y,0, p.x,p.y,rad*14);
    g.addColorStop(0, 'rgba(255,40,40,0.55)');
    g.addColorStop(1, 'rgba(255,0,0,0)');
    ctx.fillStyle = g;
    ctx.beginPath(); ctx.arc(p.x,p.y,rad*14,0,Math.PI*2); ctx.fill();
  });
  requestAnimationFrame(draw);
}
draw(0);

// ---------- naissance ----------
async function startBirth(){
  const r = await fetch('/api/installation/start', {method:'POST',
    headers:{'Content-Type':'application/json'}, body:'{}'});
  const d = await r.json();
  if(!d.ok){
    console.warn('Installation refusée :', d.reason);
  }
}

async function poll(){
  try{
    const s = await (await fetch('/api/installation/state')).json();
    $('phase').textContent = s.phase_label || s.phase || '';
    $('progressBar').style.width = (s.progress_pct||0) + '%';
    $('text').textContent = s.running ? 'Écoute…' : (s.done?'HAL est prêt.':'');

    if(s.done){
      $('done').style.display = 'block';
      $('form').classList.add('hidden');
      return;
    }

    const segs = s.segments || [];
    if(segs.length && s.current_segment_index > lastPlayed){
      const idx = s.current_segment_index;
      if(idx < segs.length){
        lastPlayed = idx;
        playSeg(segs[idx], idx);
      }
    }
  }catch(e){}
  setTimeout(poll, 900);
}

function playSeg(seg, idx){
  if(currentAudio){ try{currentAudio.pause();}catch(e){} }
  currentAudio = new Audio(seg.audio_url);
  currentAudio.volume = 0.9;
  $('text').textContent = seg.text || '';
  currentAudio.onended = async () => {
    await fetch('/api/installation/advance', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({index: idx+1})});
  };
  currentAudio.play().catch(()=>{});
}

async function submitInfo(ev){
  ev.preventDefault();
  const info = {
    name: $('fName').value.trim(),
    tone: $('fTone').value.trim(),
    interests: $('fInterests').value.split(',').map(s=>s.trim()).filter(Boolean),
    free_text: $('fFree').value.trim(),
  };
  await fetch('/api/installation/user_info', {method:'POST',
    headers:{'Content-Type':'application/json'}, body: JSON.stringify(info)});
  $('form').classList.add('hidden');
  $('text').textContent = 'HAL a reçu tes informations.';
}

startBirth().then(poll);
</script></body></html>"""


# ---------------------------------------------------------------------------
# Lancement direct
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn
    log_agent("Système", "Info", "HAL 9000 V2 démarrage sur http://127.0.0.1:8000")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")