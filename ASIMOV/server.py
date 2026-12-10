"""
server.py — Cœur de HAL 9000 ASIMOV.

Points clés :
    - Chat ultra-rapide en texte (réponse d'abord), audio sur demande avec
      un beau loader pendant que la RADIO D'ATTENTE homme/femme déroule
      un dialogue nourri par toutes les mémoires.
    - Entrées multiples : texte, voix (Whisper préchargé), documents
      (txt / pdf / docx) et images.
    - Images bulk liées au contexte pendant le chat, galerie d'art.
    - Mémoire en tiroirs + IA maîtresse, radio contextuelle, naissance /
      réveil Kubrick, recherche intelligente, espace plugins.
    - Admin étendu : tous les prompts éditables (prompts.py), réglages du
      site (cooldown des clés, mode rapide, réveil, voix, titre du site).
    - Préchargement au démarrage : Whisper, TTS, duplication fourmi.
"""

from __future__ import annotations

import asyncio
import ast
import importlib.util
import io
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import birth
import brain
import db
import imaging
import improve
import memory
import prompts
import radio
import voice
from db import (
    AUDIO_BIRTH_DIR, AUDIO_EPISODES_DIR, AUDIO_TTS_DIR, AUDIO_WAIT_DIR,
    DATA_DIR, IMAGES_DIR, PLUGINS_DIR,
)
import keys as keys_mod
from keys import PRIORITY_URGENT, get_key_pool
from llm import call_llm

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s : %(message)s",
)
logger = logging.getLogger("hal.asimov.server")

db.init_db()
memory.add_memory("soi", "Je suis HAL 9000 ASIMOV, né d'une réécriture "
                  "totale de mon code — plus rapide, plus lumineux.",
                  "identité", 2.0, "noyau")

async def _backup_loop() -> None:
    """Sauvegarde automatique de la base toutes les 6 h (5 dernières)."""
    import sqlite3
    from db import DB_FILE
    while True:
        await asyncio.sleep(6 * 3600)
        try:
            bdir = DATA_DIR / "backups"
            bdir.mkdir(exist_ok=True)
            dest = bdir / f"asimov_{time.strftime('%Y%m%d_%H%M')}.db"
            con = sqlite3.connect(DB_FILE)
            con.execute(f"VACUUM INTO '{dest.as_posix()}'")
            con.close()
            olds = sorted(bdir.glob("asimov_*.db"))
            for old in olds[:-5]:
                old.unlink(missing_ok=True)
            logger.info("Sauvegarde auto : %s", dest.name)
        except Exception as exc:
            logger.warning("Sauvegarde auto échouée : %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    brain.init_tables()
    import debuglog
    debuglog.init()
    improve.duplicate_sources()
    asyncio.create_task(radio.radio_loop())
    asyncio.create_task(voice.preflight_tts())
    asyncio.create_task(voice.preload_whisper())
    asyncio.create_task(brain.brain_loop())
    asyncio.create_task(_backup_loop())
    import importlib.util
    for _mod, _role in (("edge_tts", "la voix"), ("faster_whisper", "l'oreille")):
        if importlib.util.find_spec(_mod) is None:
            logger.warning(
                "%s absent : %s est desactivee. Tu as lance Python GLOBAL au lieu "
                "du venv — relance install_asimov.bat ou lancer_hal.bat, "
                "n'ouvre jamais server.py a la main.", _mod, _role)
    logger.info("HAL 9000 ASIMOV démarré — http://localhost:8000")
    yield


app = FastAPI(title="HAL 9000 ASIMOV", lifespan=lifespan)

for prefix, directory in (
    ("/audio_tts", AUDIO_TTS_DIR),
    ("/audio_episodes", AUDIO_EPISODES_DIR),
    ("/audio_wait", AUDIO_WAIT_DIR),
    ("/audio_birth", AUDIO_BIRTH_DIR),
    ("/images", IMAGES_DIR),
):
    app.mount(prefix, StaticFiles(directory=str(directory)), name=prefix[1:])

STATIC_DIR = Path(__file__).resolve().parent / "static"
if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# ---------------------------------------------------------------------------
# Plugins (espace conservé, validation AST, hooks on_message)
# ---------------------------------------------------------------------------

_plugins: dict[str, dict] = {}

FORBIDDEN_IMPORTS = {"os", "sys", "subprocess", "socket", "shutil",
                     "pathlib", "importlib", "ctypes", "httpx", "requests"}


def load_plugins() -> None:
    _plugins.clear()
    for path in sorted(PLUGINS_DIR.glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            _plugins[path.stem] = {"error": f"SyntaxError: {exc}"}
            continue
        bad = [n.names[0].name.split(".")[0] for n in ast.walk(tree)
               if isinstance(n, ast.Import) and n.names
               and n.names[0].name.split(".")[0] in FORBIDDEN_IMPORTS]
        bad += [n.module.split(".")[0] for n in ast.walk(tree)
                if isinstance(n, ast.ImportFrom) and n.module
                and n.module.split(".")[0] in FORBIDDEN_IMPORTS]
        if bad:
            _plugins[path.stem] = {"error": f"imports interdits : {bad}"}
            continue
        try:
            spec = importlib.util.spec_from_file_location(
                f"asimov_plugin_{path.stem}", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            info = getattr(mod, "PLUGIN_INFO", {})
            _plugins[path.stem] = {
                "module": mod, "name": info.get("name", path.stem),
                "description": info.get("description", ""),
                "hooks": [h for h in ("on_message",) if hasattr(mod, h)],
            }
        except Exception as exc:
            _plugins[path.stem] = {"error": str(exc)}
    logger.info("Plugins chargés : %s",
                {k: ("ok" if "module" in v else v)
                 for k, v in _plugins.items()})


async def run_plugin_hook(hook: str, *args) -> None:
    for entry in _plugins.values():
        mod = entry.get("module")
        if mod and hasattr(mod, hook):
            try:
                result = getattr(mod, hook)(*args)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as exc:
                logger.warning("Plugin %s hook %s : %s",
                               entry.get("name"), hook, exc)


# ---------------------------------------------------------------------------
# Réglages du site (Admin > Réglages)
# ---------------------------------------------------------------------------

SETTINGS_KEYS = ("key_cooldown", "fast_mode", "site_title", "theme")


def get_settings() -> dict:
    cfg = {
        "key_cooldown": db.get_config("key_cooldown", "6"),
        "fast_mode": db.get_config("fast_mode", "0") == "1",
        "asimov_mode": db.get_config("asimov_mode", "0") == "1",
        "site_title": db.get_config("site_title", "HAL 9000 ASIMOV"),
        "theme": db.get_config("theme", "light"),
        "wakeup_enabled": birth.load_config().get("wakeup_enabled", True),
        "voice_male": "fr-FR-HenriNeural",
        "voice_female": "fr-FR-DeniseNeural",
        "birth_voice": birth.load_config().get("voice", "fr-FR-DeniseNeural"),
        "temperature": float(db.get_json_config("chat_params", {}).get(
            "temperature", 0.85)),
        "max_tokens": int(db.get_json_config("chat_params", {}).get(
            "max_tokens", 900)),
        "brain": brain.load_config(),
        "full_bulk": bool(brain.load_config().get("full_bulk")),
        "mic": db.get_json_config("mic_config", {
            "threshold": 0.02, "silence_ms": 1200, "max_ms": 30000,
            "echo_cancel": True}),
    }
    return cfg


def save_settings(updates: dict) -> dict:
    updates = updates or {}
    if "key_cooldown" in updates:
        try:
            val = str(max(1.0, min(300.0, float(updates["key_cooldown"]))))
        except (TypeError, ValueError):
            val = "6"
        db.set_config("key_cooldown", val)
    for flag in ("fast_mode", "asimov_mode"):
        if flag in updates:
            db.set_config(flag, "1" if updates[flag] else "0")
    if "site_title" in updates and str(updates["site_title"]).strip():
        db.set_config("site_title", str(updates["site_title"]).strip()[:80])
    if "theme" in updates and updates["theme"] in ("light", "dark"):
        db.set_config("theme", updates["theme"])
    if "temperature" in updates or "max_tokens" in updates:
        params = db.get_json_config("chat_params", {})
        try:
            params["temperature"] = round(min(1.5, max(
                0.0, float(updates.get("temperature",
                                       params.get("temperature", 0.85))))), 2)
        except (TypeError, ValueError):
            pass
        try:
            params["max_tokens"] = int(min(4000, max(100, int(
                updates.get("max_tokens", params.get("max_tokens", 900))))))
        except (TypeError, ValueError):
            pass
        db.set_json_config("chat_params", params)
    if "mic" in updates and isinstance(updates["mic"], dict):
        mic = db.get_json_config("mic_config", {})
        mic.update({k: updates["mic"][k] for k in
                    ("threshold", "silence_ms", "max_ms", "echo_cancel")
                    if k in updates["mic"]})
        db.set_json_config("mic_config", mic)
    if "brain" in updates and isinstance(updates["brain"], dict):
        brain.save_config(updates["brain"])
    if "full_bulk" in updates:
        brain.save_config({"full_bulk": 1 if updates["full_bulk"] else 0})
    birth_updates = {k: updates[k] for k in ("wakeup_enabled", "voice")
                     if k in updates}
    if birth_updates:
        birth.save_config(birth_updates)
    return get_settings()


# ---------------------------------------------------------------------------
# Chat : cœur du dialogue
# ---------------------------------------------------------------------------

def _system_prompt() -> str:
    system = prompts.get_prompt(
        "chat_fast" if db.get_config("fast_mode", "0") == "1" else "chat")
    system += ("\n\nRÈGLE ABSOLUE DE PRÉSENTATION : réponds en TEXTE BRUT "
               "propre — jamais de HTML, jamais de balises, jamais de blocs "
               "de code sauf demande explicite. Structure avec des tirets "
               "et des sauts de ligne.")
    if db.get_config("asimov_mode", "0") == "1":
        system += "\n\n" + prompts.get_prompt("asimov_mode")
    if improve.get_mode() == "experimental":
        notes = db.get_config("ant_notes", "")
        system += ("\n\n" + prompts.get_prompt("experimental")
                   + "\nAMÉLIORATIONS APPLIQUÉES :\n" + (notes or "(aucune)"))
    return system


def _chat_context() -> str:
    rows = db.db().execute(
        "SELECT role, content FROM chat_log ORDER BY id DESC LIMIT 10"
    ).fetchall()
    hist = "\n".join(f"{'UTILISATEUR' if r['role'] == 'user' else 'HAL'}: "
                     f"{r['content'][:400]}" for r in reversed(rows))
    cog = brain.get_cognitive_summary()
    cog_txt = ""
    if cog:
        cog_txt = ("\n\nCONSCIENCE TEMPORELLE (passé / présent / futur) :\n"
                   f"- Passé : {cog.get('passe', '')}\n"
                   f"- Présent : {cog.get('present', '')}\n"
                   f"- Futur : {cog.get('futur', '')}")
    return (f"MÉMOIRE :\n{memory.context_digest(1800)}\n\n"
            f"HISTORIQUE :\n{hist}{cog_txt}")


def _log_chat(role: str, content: str, channel: str = "text") -> None:
    cur = db.db().execute(
        "INSERT INTO chat_log (role, content, channel, created_at) "
        "VALUES (?, ?, ?, ?)", (role, content, channel, time.time()),
    )
    db.db().commit()
    db.fts_index(ref=f"c{cur.lastrowid}", kind="chat", title=role,
                 body=content)


async def chat_reply(user_text: str, channel: str = "text") -> str:
    _log_chat("user", user_text, channel)
    await run_plugin_hook("on_message", "user", user_text)
    params = db.get_json_config("chat_params", {})
    reply = await call_llm(
        f"{_system_prompt()}\n\n{_chat_context()}",
        user_text, priority=PRIORITY_URGENT,
        temperature=float(params.get("temperature", 0.85)),
        max_tokens=int(params.get("max_tokens", 900)),
    ) or "Je suis momentanément hors ligne — mes clés respirent, réessaie."
    _log_chat("assistant", reply, channel)
    asyncio.create_task(_after_chat(user_text, reply))
    await run_plugin_hook("on_message", "assistant", reply)
    return reply


async def _after_chat(question: str, answer: str) -> None:
    try:
        await memory.learn_from_exchange(question, answer)
        cfg = imaging.load_config()
        if cfg.get("enabled", True):
            n = db.db().execute(
                "SELECT COUNT(*) AS n FROM chat_log"
            ).fetchone()["n"]
            every = max(1, int(cfg.get("every_n_messages", 2)))
            if n % every == 0:
                await imaging.generate_batch(
                    chat_context=f"{question} — {answer[:200]}")
    except Exception as exc:
        logger.warning("Après-chat : %s", exc)


# ---------------------------------------------------------------------------
# Extraction de documents (txt / pdf / docx / image)
# ---------------------------------------------------------------------------

def extract_text(filename: str, data: bytes) -> tuple[str, str]:
    suffix = Path(filename).suffix.lower()
    if suffix in (".txt", ".md", ".csv", ".json", ".log", ".yaml", ".yml",
                  ".ini", ".py", ".js", ".css"):
        return data.decode("utf-8", errors="replace")[:20000], "texte"
    if suffix in (".html", ".htm"):
        import re
        text = re.sub(r"<script.*?</script>|<style.*?</style>", " ",
                      data.decode("utf-8", errors="replace"),
                      flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        return re.sub(r"\s+", " ", text)[:20000], "html"
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join(page.extract_text() or ""
                             for page in reader.pages)
            return text[:20000], "pdf"
        except Exception as exc:
            return f"(PDF illisible : {exc})", "pdf"
    if suffix in (".docx", ".doc"):
        try:
            import docx
            document = docx.Document(io.BytesIO(data))
            text = "\n".join(p.text for p in document.paragraphs)
            return text[:20000], "document"
        except Exception as exc:
            return f"(Document illisible : {exc})", "document"
    if suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        return "(l'utilisateur a partagé une image)", "image"
    return data.decode("utf-8", errors="replace")[:5000], "fichier"


# ---------------------------------------------------------------------------
# Jobs audio (TTS sur demande + radio d'attente)
# ---------------------------------------------------------------------------

_audio_jobs: dict[str, dict] = {}


async def _audio_job_worker(job_id: str, text: str) -> None:
    job = _audio_jobs[job_id]
    path = await voice.synthesize(text, kind="tts", ref=f"job_{job_id}")
    if path is None:
        job["status"] = "failed"
    else:
        job["url"] = f"/audio_tts/{path.name}"
        job["status"] = "done"


@app.post("/api/audio/generate")
async def audio_generate(req: dict):
    text = (req.get("text") or "").strip()
    if not text:
        return JSONResponse({"error": "texte vide"}, status_code=400)
    cached = brain.get_precog(text)
    if cached:
        return {"job_id": "precog", "url": cached, "instant": True}
    job_id = uuid.uuid4().hex[:12]
    _audio_jobs[job_id] = {"status": "running", "url": None,
                           "waiting_job": job_id}
    radio.start_waiting_track(job_id, hint=text[:300])
    asyncio.create_task(_audio_job_worker(job_id, text))
    return {"job_id": job_id,
            "waiting_stream": f"/api/audio/wait/{job_id}"}


@app.get("/api/audio/job/{job_id}")
async def audio_job(job_id: str):
    job = _audio_jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job inconnu"}, status_code=404)
    return {"status": job["status"], "url": job["url"]}


@app.get("/api/audio/wait/{job_id}/next")
async def audio_wait_next(job_id: str):
    track = radio.get_waiting_track(job_id)
    if track is None:
        return {"done": True}
    seg = await track.next_segment()
    return seg


# ---------------------------------------------------------------------------
# Endpoints chat
# ---------------------------------------------------------------------------

@app.post("/api/chat")
async def api_chat(req: dict):
    text = (req.get("text") or "").strip()
    if not text:
        return JSONResponse({"error": "texte vide"}, status_code=400)
    reply = await chat_reply(text, "text")
    return {"reply": reply}


@app.post("/api/chat/voice")
async def api_chat_voice(audio: UploadFile = File(...)):
    data = await audio.read()
    try:
        transcript = await voice.transcribe(data)
    except Exception as exc:
        return JSONResponse(
            {"error": "Micro indisponible : %s. Relance install_asimov.bat "
                      "pour installer l'oreille (faster-whisper)." % exc},
            status_code=400)
    if not transcript:
        return JSONResponse({"error": "voix inaudible"}, status_code=400)
    reply = await chat_reply(transcript, "voice")
    return {"transcript": transcript, "reply": reply}


@app.post("/api/chat/file")
async def api_chat_file(file: UploadFile = File(...),
                        message: str = Form("")):
    data = await file.read()
    content, kind = extract_text(file.filename or "document", data)
    prompt = (
        f"L'utilisateur a envoyé un {kind} nommé « {file.filename} ».\n"
        f"Message accompagnateur : {message or '(aucun)'}\n\n"
        f"CONTENU :\n{content[:12000]}"
    )
    reply = await chat_reply(prompt, f"file:{kind}")
    return {"filename": file.filename, "kind": kind, "reply": reply}


# ---------------------------------------------------------------------------
# Naissance / réveil
# ---------------------------------------------------------------------------

@app.get("/api/birth/questions")
async def birth_questions():
    return {"questions": birth.BIRTH_QUESTIONS, "phases": birth.BIRTH_PHASES}


@app.post("/api/birth/start")
async def birth_start(req: dict):
    return await birth.start_birth(req)


@app.get("/api/birth/segments")
async def birth_segments(since: int = -1):
    return {"segments": birth.segments("birth", since),
            "done": birth.is_done("birth")}


@app.post("/api/birth/skip")
async def birth_skip():
    birth.skip("birth")
    return {"ok": True, "done": True}


@app.post("/api/wakeup/start")
async def wakeup_start():
    return await birth.start_wakeup()


@app.get("/api/wakeup/segments")
async def wakeup_segments(since: int = -1):
    return {"segments": birth.segments("wakeup", since),
            "done": birth.is_done("wakeup")}


@app.post("/api/wakeup/skip")
async def wakeup_skip():
    birth.skip("wakeup")
    return {"ok": True, "done": True}


@app.get("/api/birth/config")
async def birth_get_config():
    return birth.load_config()


@app.post("/api/birth/config")
async def birth_set_config(req: dict):
    return birth.save_config(req or {})


@app.post("/api/birth/replay")
async def birth_replay():
    return birth.replay_birth()


@app.get("/api/biography")
async def biography(regenerate: bool = False):
    return await birth.biography(regenerate=regenerate)


# ---------------------------------------------------------------------------
# Prompts (Admin > Prompts) — tout le site est reprogrammable
# ---------------------------------------------------------------------------

@app.get("/api/prompts")
async def prompts_list():
    return {"prompts": prompts.list_prompts()}


@app.post("/api/prompts")
async def prompts_set(req: dict):
    result = prompts.set_prompt((req or {}).get("id", ""),
                                (req or {}).get("text", ""))
    if "error" in result:
        return JSONResponse(result, status_code=400)
    return result


@app.post("/api/prompts/reset")
async def prompts_reset(req: dict):
    result = prompts.reset_prompt((req or {}).get("id", ""))
    if "error" in result:
        return JSONResponse(result, status_code=400)
    return result


# ---------------------------------------------------------------------------
# Réglages (Admin > Réglages)
# ---------------------------------------------------------------------------

@app.get("/api/settings")
async def settings_get():
    return get_settings()


@app.post("/api/settings")
async def settings_set(req: dict):
    return save_settings(req)


# ---------------------------------------------------------------------------
# Cerveau central / ISAC / kit de clonage
# ---------------------------------------------------------------------------

@app.get("/api/brain/status")
async def brain_status():
    return {"config": brain.load_config(),
            "journal": brain.get_journal(30),
            "cognitive": brain.get_cognitive_summary(),
            "proposals": brain.list_proposals(),
            "snapshot": brain.self_snapshot()}


@app.get("/api/brain/tasks")
async def brain_tasks_ep():
    return {"tasks": brain.list_tasks(),
            "tools": {k: v[0] for k, v in brain.all_tools().items()}}


@app.post("/api/brain/task")
async def brain_task_add(req: dict):
    tool = (req or {}).get("tool", "")
    if tool not in brain.BRAIN_TOOLS:
        return JSONResponse({"error": f"outil inconnu : {tool}"},
                            status_code=400)
    n = brain.queue_tasks([req])
    return {"queued": n}


@app.get("/api/brain/audit")
async def brain_audit():
    return {"blocks": await brain.audit_blocks(),
            "ronde": [{"de": src, "vers": dst}
                      for src, dst, _ in brain.RONDE]}


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Forge (repo -> outil), Google News RSS, Coach, Graphiques
# ---------------------------------------------------------------------------

@app.get("/api/forge")
async def forge_list():
    import forge
    return {"tools": forge.list_tools(), "outputs": forge.list_outputs(20)}


@app.post("/api/forge")
async def forge_create(req: dict):
    import forge
    url = str((req or {}).get("url", ""))
    if "github.com" not in url:
        return JSONResponse({"error": "URL GitHub attendue"}, status_code=400)
    asyncio.create_task(_forge_bg(url, str((req or {}).get("note", ""))))
    return {"started": url}


async def _forge_bg(url: str, note: str):
    import forge
    r = await forge.forge_tool(url, note)
    brain.journal("forge", f"{url.split('/')[-1]} → {str(r)[:140]}")


@app.get("/api/news")
async def news_ep(query: str = "intelligence artificielle"):
    import news as news_mod
    try:
        items = await asyncio.to_thread(news_mod.fetch_news, query, 10)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=502)
    return {"items": items, "query": query}


@app.get("/api/coach")
async def coach_status():
    import coach
    return coach.status()


@app.post("/api/coach")
async def coach_chat_ep(req: dict):
    import coach
    text = str((req or {}).get("text", ""))[:2000]
    if not text.strip():
        return JSONResponse({"error": "texte vide"}, status_code=400)
    reply = await coach.coach_chat(text)
    return {"reply": reply}


@app.post("/api/coach/pass")
async def coach_pass_ep():
    import coach
    asyncio.create_task(_coach_bg())
    return {"started": True}


async def _coach_bg():
    import coach
    try:
        r = await coach.coach_pass()
        brain.journal("coach", str(r)[:140])
    except Exception as exc:
        brain.journal("coach", f"échec : {exc}")


@app.get("/api/debug")
async def debug_status():
    import debuglog
    return debuglog.status()


@app.get("/api/sources")
async def sources_status():
    import sources
    return sources.status()


@app.post("/api/sources/digest")
async def sources_digest_ep():
    import sources
    asyncio.create_task(_sources_bg())
    return {"started": True}


async def _sources_bg():
    import sources
    try:
        r = await sources.auto_digest()
        brain.journal("monde", str(r)[:140])
    except Exception as exc:
        brain.journal("monde", f"échec : {exc}")


@app.get("/api/chart")
async def chart_history():
    import charts
    return {"charts": charts.history()}


@app.post("/api/chart")
async def chart_create_ep():
    import charts
    asyncio.create_task(_chart_bg())
    return {"started": True}


async def _chart_bg():
    import charts
    try:
        r = await charts.chart_spec()
        brain.journal("graphique", str(r)[:140])
    except Exception as exc:
        brain.journal("graphique", f"échec : {exc}")


# Codex (moteur g.od porté de Agn-s-g.od-motor) et Arsenal (dépôts transformés)
# ---------------------------------------------------------------------------

@app.get("/api/codex")
async def codex_status():
    import codex
    return codex.status()


@app.post("/api/codex/run")
async def codex_run(req: dict):
    import codex
    action = str((req or {}).get("action", ""))
    fns = {"bootstrap": codex.bootstrap, "write": codex.write_pass,
           "read": codex.read_pass, "evolve": codex.evolve_pass}
    if action not in fns:
        return JSONResponse({"error": f"action inconnue : {action}"},
                            status_code=400)
    asyncio.create_task(_codex_bg(action, fns[action]))
    return {"started": action}


async def _codex_bg(action: str, fn):
    try:
        r = await fn()
        brain.journal("codex", f"{action} → {str(r)[:160]}")
    except Exception as exc:
        brain.journal("codex", f"{action} en échec : {exc}")


@app.get("/api/arsenal")
async def arsenal_status():
    import arsenal
    return {"outputs": arsenal.status(),
            "tools": {k: v[0] for k, v in arsenal.TOOLS.items()},
            "artists": len(arsenal.ARTISTS),
            "agents": {k: v[0] for k, v in arsenal.AGENT_LIB.items()}}


@app.post("/api/arsenal/run")
async def arsenal_run(req: dict):
    import arsenal
    tool = str((req or {}).get("tool", ""))
    if tool not in arsenal.TOOLS:
        return JSONResponse({"error": f"outil inconnu : {tool}"},
                            status_code=400)
    args = dict((req or {}).get("args") or {})
    asyncio.create_task(_arsenal_bg(tool, args))
    return {"started": tool}


async def _arsenal_bg(tool: str, args: dict):
    import arsenal
    try:
        r = await arsenal.TOOLS[tool][1](**args)
        brain.journal("arsenal", f"{tool} → {str(r)[:160]}")
    except Exception as exc:
        brain.journal("arsenal", f"{tool} en échec : {exc}")


@app.post("/api/brain/config")
async def brain_config(req: dict):
    return brain.save_config(req or {})


@app.get("/api/brain/proposals")
async def brain_proposals():
    return {"proposals": brain.list_proposals()}


@app.post("/api/brain/apply")
async def brain_apply(req: dict):
    return brain.apply_proposal(int((req or {}).get("id", 0)))


@app.post("/api/brain/reject")
async def brain_reject(req: dict):
    return brain.reject_proposal(int((req or {}).get("id", 0)))


@app.post("/api/brain/run")
async def brain_run_now():
    return await brain.master_pass()


@app.get("/api/isac/chat")
async def isac_history_ep():
    return {"history": brain.isac_history()}


@app.post("/api/isac/chat")
async def isac_chat_ep(req: dict):
    text = (req or {}).get("text", "").strip()
    if not text:
        return JSONResponse({"error": "texte vide"}, status_code=400)
    return {"reply": await brain.isac_chat(text)}


@app.get("/api/toolkit/export")
async def toolkit_export():
    """Zip du kit complet (naissance → utilisation) pour créer son propre chat."""
    import zipfile
    root = Path(__file__).resolve().parent
    zpath = DATA_DIR / "asimov_toolkit.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
        for pattern in ("*.py", "*.bat", "*.txt", "*.md"):
            for f in root.glob(pattern):
                zf.write(f, f"ASIMOV/{f.name}")
        for f in (root / "static").glob("*"):
            zf.write(f, f"ASIMOV/static/{f.name}")
        for f in (root / "plugins").glob("*.py"):
            zf.write(f, f"ASIMOV/plugins/{f.name}")
    return FileResponse(zpath, filename="asimov_toolkit.zip",
                        media_type="application/zip")


# ---------------------------------------------------------------------------
# Radio
# ---------------------------------------------------------------------------

@app.get("/api/radio/next")
async def radio_next():
    return radio.next_episode() or {"audio_url": None}


@app.get("/api/radio/playlist")
async def radio_playlist():
    return {"episodes": radio.playlist()}


@app.get("/api/radio/stats")
async def radio_stats():
    return radio.stats()


@app.post("/api/radio/force")
async def radio_force(req: dict):
    ep_id = await radio.generate_episode((req or {}).get("topic", ""))
    return {"episode_id": ep_id}


@app.get("/api/radio/config")
async def radio_get_config():
    return radio.load_config()


@app.post("/api/radio/config")
async def radio_set_config(req: dict):
    return radio.save_config(req or {})


@app.post("/api/radio/cleanup")
async def radio_cleanup():
    return {"removed": await radio.cleanup()}


@app.post("/api/radio/retry")
async def radio_retry(req: dict):
    ok = await radio.retry_episode(int((req or {}).get("id", 0)))
    return {"ok": ok}


@app.post("/api/gallery/radio")
async def gallery_radio():
    return await radio.generate_gallery_episode() or {"episode_id": None}


# ---------------------------------------------------------------------------
# Mémoire
# ---------------------------------------------------------------------------

@app.get("/api/memory/drawers")
async def memory_drawers():
    return {"drawers": memory.list_drawers(),
            "default": memory.DEFAULT_DRAWERS,
            "custom": memory.custom_drawers()}


@app.post("/api/memory/drawer")
async def memory_create_drawer(req: dict):
    return memory.create_drawer((req or {}).get("name", ""))


@app.get("/api/master/chat")
async def master_chat_history():
    try:
        history = json.loads(db.get_config("master_chat", "[]"))
    except (ValueError, TypeError):
        history = []
    return {"history": history[-20:]}


@app.post("/api/master/chat")
async def master_chat(req: dict):
    text = (req or {}).get("text", "").strip()
    if not text:
        return JSONResponse({"error": "texte vide"}, status_code=400)
    return {"reply": await memory.master_chat(text)}


@app.get("/api/memory")
async def memory_get(drawer: str):
    return {"drawer": drawer, "items": memory.get_drawer(drawer)}


@app.post("/api/memory/add")
async def memory_add(req: dict):
    mid = memory.add_memory(req.get("drawer", "en_cours"),
                            req.get("content", ""), req.get("topic", ""),
                            float(req.get("weight", 1.0)), "manuel")
    return {"id": mid}


@app.post("/api/memory/clear")
async def memory_clear():
    memory.clear_all()
    return {"ok": True}


@app.post("/api/memory/master")
async def memory_master():
    return await memory.run_master()


@app.get("/api/memory/proposals")
async def memory_proposals():
    return memory.get_proposals()


# ---------------------------------------------------------------------------
# Images / galerie
# ---------------------------------------------------------------------------

@app.get("/api/gallery")
async def gallery():
    return {"images": imaging.gallery()}


@app.post("/api/images/generate")
async def images_generate(req: dict):
    saved = await imaging.generate_batch(
        chat_context=(req or {}).get("context", ""),
        count=int((req or {}).get("count", 2)),
        prompt_override=(req or {}).get("prompt") or None)
    return {"images": saved}


@app.get("/api/images/config")
async def images_get_config():
    return imaging.load_config()


@app.post("/api/images/config")
async def images_set_config(req: dict):
    return imaging.save_config(req or {})


# ---------------------------------------------------------------------------
# Recherche intelligente
# ---------------------------------------------------------------------------

@app.get("/api/search")
async def api_search(q: str, limit: int = 40):
    return {"results": db.search(q, limit)}


# ---------------------------------------------------------------------------
# Clés / santé / plugins
# ---------------------------------------------------------------------------

@app.get("/api/keys/status")
async def keys_status():
    return await get_key_pool().stats()


@app.post("/api/keys")
async def keys_add(req: dict):
    text = str((req or {}).get("keys", ""))
    new = [l.strip() for l in text.splitlines()
           if l.strip() and not l.strip().startswith("#")]
    if not new:
        return JSONResponse({"error": "aucune clé fournie"}, status_code=400)
    import keys as keys_mod
    existing = set()
    if keys_mod.KEYS_FILE.exists():
        existing = {l.strip() for l in keys_mod.KEYS_FILE.read_text(
            encoding="utf-8").splitlines() if l.strip()}
    added = [k for k in new if k not in existing]
    if added:
        with keys_mod.KEYS_FILE.open("a", encoding="utf-8") as fh:
            fh.write("\n" + "\n".join(added) + "\n")
    await get_key_pool().reload()
    stats = await get_key_pool().stats()
    brain.journal("clés", f"{len(added)} nouvelle(s) clé(s) ajoutée(s) — "
                          f"total {stats['total']}.")
    return {"added": len(added), "total": stats["total"]}


@app.post("/api/keys/reload")
async def keys_reload():
    await get_key_pool().reload()
    return {"ok": True}


@app.get("/api/health")
async def api_health():
    keys = await get_key_pool().stats()
    return {
        "status": "ok",
        "time": time.time(),
        "keys_total": keys["total"],
        "episodes": radio.stats(),
        "plugins": len(_plugins),
        "tts_available": voice.tts_available,
        "tts_error": voice.last_tts_error,
        "ia_mode": improve.get_mode(),
        "whisper_loaded": voice._whisper is not None,
        "cooldown": keys_mod.cooldown_sec(),
    }


@app.post("/api/ant/run")
async def ant_run(req: dict):
    return await improve.run_ant((req or {}).get("filename"))


@app.post("/api/ant/feedback")
async def ant_feedback(req: dict):
    text = str((req or {}).get("text", "")).strip()
    if not text:
        return JSONResponse({"error": "texte vide"}, status_code=400)
    improve.set_feedback(text)
    brain.journal("fourmi", "retour utilisateur enregistré pour la fourmi.")
    return {"ok": True}


@app.get("/api/ant/proposals")
async def ant_proposals():
    return {"proposals": improve.list_proposals(),
            "mode": improve.get_mode()}


@app.post("/api/ant/apply")
async def ant_apply(req: dict):
    return improve.apply_proposal(int((req or {}).get("id", 0)))


@app.post("/api/ant/mode")
async def ant_mode(req: dict):
    return improve.set_mode((req or {}).get("mode", "base"))


@app.post("/api/ant/duplicate")
async def ant_duplicate():
    return {"copied": improve.duplicate_sources()}


@app.get("/api/plugins")
async def plugins_list():
    return {"plugins": [
        {"id": k, **{kk: vv for kk, vv in v.items() if kk != "module"}}
        for k, v in _plugins.items()
    ]}


@app.post("/api/plugins/reload")
async def plugins_reload():
    load_plugins()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Frontend
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
async def index():
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/static/app.js")
async def app_js():
    return FileResponse(STATIC_DIR / "app.js", media_type="text/javascript")


@app.get("/static/style.css")
async def style_css():
    return FileResponse(STATIC_DIR / "style.css", media_type="text/css")


load_plugins()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
