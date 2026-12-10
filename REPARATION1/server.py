"""
server.py — Cœur de HAL 9000 R1.

Points clés :
    - Chat ultra-rapide en texte (réponse d'abord), audio sur demande avec
      un beau loader pendant que la RADIO D'ATTENTE homme/femme déroule
      un dialogue nourri par toutes les mémoires.
    - Entrées multiples : texte, voix (Whisper), documents (txt / pdf /
      docx) et images.
    - Images bulk liées au contexte pendant le chat, galerie d'art.
    - Mémoire en tiroirs + IA maîtresse, radio contextuelle, naissance /
      réveil Kubrick, recherche intelligente, espace plugins.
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
from pathlib import Path

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import birth
import db
import imaging
import improve
import memory
import radio
import voice
from db import (
    AUDIO_BIRTH_DIR, AUDIO_EPISODES_DIR, AUDIO_TTS_DIR, AUDIO_WAIT_DIR,
    IMAGES_DIR, PLUGINS_DIR,
)
from keys import PRIORITY_URGENT, get_key_pool
from llm import call_llm

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s : %(message)s",
)
logger = logging.getLogger("hal.r1.server")

db.init_db()
memory.add_memory("soi", "Je suis HAL 9000 R1, né d'une réécriture.",
                  "identité", 2.0, "noyau")

app = FastAPI(title="HAL 9000 R1")

for prefix, directory in (
    ("/audio_tts", AUDIO_TTS_DIR),
    ("/audio_episodes", AUDIO_EPISODES_DIR),
    ("/audio_wait", AUDIO_WAIT_DIR),
    ("/audio_birth", AUDIO_BIRTH_DIR),
    ("/images", IMAGES_DIR),
):
    app.mount(prefix, StaticFiles(directory=str(directory)), name=prefix[1:])

STATIC_DIR = Path(__file__).resolve().parent / "static"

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
                f"hal_plugin_{path.stem}", path)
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
# Chat : cœur du dialogue
# ---------------------------------------------------------------------------

CHAT_SYSTEM = (
    "Tu es HAL 9000 R1, une intelligence calme, lumineuse, précise et "
    "attachante. Tu connais intimement l'utilisateur grâce à ta mémoire en "
    "tiroirs. Tu réponds en français, de façon vivante et utile, sans "
    "metadiscours. Si la mémoire contient des éléments pertinents, "
    "utilise-les."
)


def _system_prompt() -> str:
    system = CHAT_SYSTEM
    if improve.get_mode() == "experimental":
        notes = db.get_config("ant_notes", "")
        system += (
            "\n\nMODE EXPÉRIMENTAL : tu es la version améliorée par la "
            "petite fourmi. Sois plus proactif : propose des idées, des "
            "annexes, des créations croisées.\nAMÉLIORATIONS APPLIQUÉES :\n"
            + (notes or "(aucune)")
        )
    return system


def _chat_context() -> str:
    rows = db.db().execute(
        "SELECT role, content FROM chat_log ORDER BY id DESC LIMIT 10"
    ).fetchall()
    hist = "\n".join(f"{'UTILISATEUR' if r['role'] == 'user' else 'HAL'}: "
                     f"{r['content'][:400]}" for r in reversed(rows))
    return f"MÉMOIRE :\n{memory.context_digest(1800)}\n\nHISTORIQUE :\n{hist}"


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
    reply = await call_llm(
        f"{_system_prompt()}\n\n{_chat_context()}",
        user_text, priority=PRIORITY_URGENT, temperature=0.85,
        max_tokens=900,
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
    if suffix in (".txt", ".md", ".csv", ".json", ".log"):
        return data.decode("utf-8", errors="replace")[:20000], "texte"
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
    transcript = await voice.transcribe(data)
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
    return {"questions": birth.BIRTH_QUESTIONS}


@app.post("/api/birth/start")
async def birth_start(req: dict):
    return await birth.start_birth(req)


@app.get("/api/birth/segments")
async def birth_segments(since: int = -1):
    return {"segments": birth.segments("birth", since),
            "done": birth.is_done("birth")}


@app.post("/api/wakeup/start")
async def wakeup_start():
    return await birth.start_wakeup()


@app.get("/api/wakeup/segments")
async def wakeup_segments(since: int = -1):
    return {"segments": birth.segments("wakeup", since),
            "done": birth.is_done("wakeup")}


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
        count=int((req or {}).get("count", 2)))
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
    }


@app.post("/api/ant/run")
async def ant_run(req: dict):
    return await improve.run_ant((req or {}).get("filename"))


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


@app.on_event("startup")
async def startup() -> None:
    improve.duplicate_sources()
    asyncio.create_task(radio.radio_loop())
    asyncio.create_task(voice.preflight_tts())
    logger.info("HAL 9000 R1 démarré — http://127.0.0.1:8000")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
