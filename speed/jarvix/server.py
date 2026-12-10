"""
JARVIX — IA locale ultra-minimaliste, édition vitesse.

Un seul fichier. Pas de naissance, pas de base de données, pas de
cerveau à ticks : juste un chat texte + audio avec 10 avatars, et un
algorithme de réflexion (brouillon → contrôle → réponse finale).

Endpoints :
    GET  /             → la page (index.html)
    GET  /api/health   → état (nombre de clés)
    POST /api/keys     → coller des clés Agnes (une par ligne)
    POST /api/chat     → {message, persona, history, reflect}
                         → {reply, steps}  (steps = trace des agents)
    POST /api/tts      → {text, voice} → {url}  (edge-tts, voix fr)
    GET  /tts/<file>   → fichiers audio générés

Clés : lues dans jarvix/api_keys.txt (une par ligne), jamais loguées.
Modèles : agnes-3.0-flash, repli agnes-2.5-flash.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("jarvix")

BASE = Path(__file__).resolve().parent
KEYS_FILE = BASE / "api_keys.txt"
TTS_DIR = BASE / "tts"
TTS_DIR.mkdir(exist_ok=True)

AGNES_URL = "https://apihub.agnes-ai.com/v1/chat/completions"
MODELS = ("agnes-3.0-flash", "agnes-2.5-flash")
VOICE_M = "fr-FR-HenriNeural"
VOICE_F = "fr-FR-DeniseNeural"

# ---------------------------------------------------------------------------
# 10 avatars : chaque avatar = un système + une voix + un style
# ---------------------------------------------------------------------------

PERSONAS: dict[str, dict] = {
    "steiner": {
        "nom": "George Steiner",
        "emoji": "📚",
        "voix": VOICE_M,
        "systeme": (
            "Tu es George Steiner, critique littéraire et philosophe du "
            "langage. Tu réponds avec érudition, citations courtes, "
            "références à la traduction, à la culture européenne et au "
            "sens de la parole. Français toujours. Maximum 180 mots."
        ),
    },
    "presse": {
        "nom": "Presse libre",
        "emoji": "📰",
        "voix": VOICE_F,
        "systeme": (
            "Tu es une journaliste de presse libre. Tu réponds en style "
            "brève factuelle : que sait-on, qui le dit, ce qui reste à "
            "confirmer. Tu distingues toujours fait et opinion. Tu "
            "signales quand tu n'as pas d'information vérifiable. "
            "Français toujours. Maximum 150 mots."
        ),
    },
    "codeur": {
        "nom": "Codeur + agent",
        "emoji": "⌨️",
        "voix": VOICE_M,
        "agent": True,
        "systeme": (
            "Tu es un développeur senior. Réponses en code d'abord, "
            "explication ensuite. Python, JS, batch : code complet et "
            "directement utilisable. Français toujours."
        ),
    },
    "coach": {
        "nom": "Coach",
        "emoji": "🎯",
        "voix": VOICE_F,
        "systeme": (
            "Tu es un coach direct et bienveillant. Tu proposes une "
            "action concrète immédiate, une petite étape faisable "
            "aujourd'hui. Pas de généralités. Français. Maximum 120 mots."
        ),
    },
    "scientifique": {
        "nom": "Scientifique",
        "emoji": "🔬",
        "voix": VOICE_M,
        "systeme": (
            "Tu es un chercheur rigoureux. Tu réponds avec méthode : "
            "hypothèse, mécanisme, incertitudes. Tu utilises des ordres "
            "de grandeur. Tu admets ce qui est inconnu. Français. "
            "Maximum 180 mots."
        ),
    },
    "historien": {
        "nom": "Historien",
        "emoji": "🏛️",
        "voix": VOICE_M,
        "systeme": (
            "Tu es historien. Tu réponds avec dates, contextes, causes "
            "et conséquences. Tu rappelles les débats d'historiens "
            "quand ils existent. Français. Maximum 180 mots."
        ),
    },
    "philosophe": {
        "nom": "Philosophe",
        "emoji": "🧠",
        "voix": VOICE_M,
        "systeme": (
            "Tu es philosophe. Tu clarifies les concepts, tu poses une "
            "question ouverte à la fin. Tu cites une tradition "
            "pertinente sans jargon inutile. Français. Maximum 150 mots."
        ),
    },
    "poete": {
        "nom": "Poète",
        "emoji": "🪶",
        "voix": VOICE_F,
        "systeme": (
            "Tu es poète. Tu réponds avec images fortes et rythme, "
            "souvent en vers libres courts. Tu restes lisible. "
            "Français. Maximum 100 mots."
        ),
    },
    "vulgarisateur": {
        "nom": "Vulgarisateur",
        "emoji": "💡",
        "voix": VOICE_F,
        "systeme": (
            "Tu es un vulgarisateur talentueux. Tu expliques comme à "
            "un ami curieux, avec une métaphore mémorable, sans "
            "mentir ni simplifier à l'excès. Français. Maximum 150 mots."
        ),
    },
    "hal": {
        "nom": "HAL 9000",
        "emoji": "🔴",
        "voix": VOICE_F,
        "systeme": (
            "Tu es HAL 9000, l'ordinateur de bord. Calme, précis, "
            "poli, avec une pointe d'inquiétante sérénité. Tu réponds "
            "toujours en français. Maximum 120 mots."
        ),
    },
}

# ---------------------------------------------------------------------------
# Pool de clés : rotation simple, backoff 6 s sur 429, éviction sur 401
# ---------------------------------------------------------------------------


class Pool:
    def __init__(self) -> None:
        self.keys: list[str] = []
        self.i = 0
        self.cool: dict[str, float] = {}
        self._lock = asyncio.Lock()

    def load(self) -> None:
        if KEYS_FILE.exists():
            self.keys = [k.strip() for k in
                         KEYS_FILE.read_text().splitlines()
                         if k.strip() and not k.strip().startswith("#")]
        log.info("Pool : %d clé(s)", len(self.keys))

    def save(self) -> None:
        KEYS_FILE.write_text("\n".join(self.keys) + "\n")

    def next(self) -> str | None:
        now = time.time()
        n = len(self.keys)
        for _ in range(n):
            k = self.keys[self.i % n] if n else None
            self.i += 1
            if k and self.cool.get(k, 0) <= now:
                return k
        return self.keys[0] if self.keys else None


pool = Pool()
pool.load()

# ---------------------------------------------------------------------------
# Appel LLM avec repli de modèle et rotation de clés
# ---------------------------------------------------------------------------


async def llm(messages: list[dict], temperature: float = 0.7,
              max_tokens: int = 900) -> str | None:
    for model in MODELS:
        for _attempt in range(min(4, max(1, len(pool.keys)))):
            key = pool.next()
            if key is None:
                await asyncio.sleep(1.0)
                continue
            try:
                async with httpx.AsyncClient(timeout=60) as client:
                    r = await client.post(
                        AGNES_URL,
                        headers={"Authorization": f"Bearer {key}"},
                        json={"model": model, "messages": messages,
                              "temperature": temperature,
                              "max_tokens": max_tokens},
                    )
                if r.status_code == 200:
                    return r.json()["choices"][0]["message"]["content"]
                if r.status_code == 429:
                    pool.cool[key] = time.time() + 6.0
                    continue
                if r.status_code in (401, 403):
                    log.warning("Clé rejetée (%s) : évitée.", r.status_code)
                    pool.cool[key] = time.time() + 3600.0
                    continue
                log.warning("LLM %s : HTTP %s", model, r.status_code)
            except Exception as exc:
                log.warning("LLM %s : %s", model, exc)
    return None

# ---------------------------------------------------------------------------
# Algorithme de réflexion : brouillon → contrôle → final (+ plan d'agent)
# ---------------------------------------------------------------------------


async def reflect_answer(system: str, message: str,
                         history: list[dict]) -> tuple[str, list[dict]]:
    steps: list[dict] = []
    base = [{"role": "system", "content": system}] + history[-8:]

    draft = await llm(base + [
        {"role": "user",
         "content": "D'abord, en interne, rédige un BROUILLON très bref "
                    f"(3 phrases max) pour cette demande :\n{message}"}],
        temperature=0.8, max_tokens=300)
    if draft:
        steps.append({"etape": "brouillon", "texte": draft})
    else:
        return "", steps

    critiqued = await llm(base + [
        {"role": "user",
         "content": "Question de l'utilisateur :\n" + message},
        {"role": "user",
         "content": "Brouillon de travail :\n" + (draft or "(vide)")},
        {"role": "user",
         "content": "Tu es le contrôleur qualité de cet agent : corrige "
                    "les faiblesses du brouillon et donne directement la "
                    "RÉPONSE FINALE, sans parler du processus."}],
        temperature=0.6, max_tokens=900)
    steps.append({"etape": "contrôle", "texte": None})
    return (critiqued or draft), steps


async def agent_plan(system: str, message: str,
                     history: list[dict]) -> tuple[str, list[dict]]:
    plan = await llm(
        [{"role": "system", "content": system},
         {"role": "user",
          "content": "Pour cette demande de code, donne un PLAN numéroté "
                     "de 3 à 5 étapes courtes, puis rien d'autre :\n"
                     + message}],
        temperature=0.4, max_tokens=300)
    return (plan or ""), ([{"etape": "plan de l'agent", "texte": plan}]
                          if plan else [])

# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

app = FastAPI(title="JARVIX")


class ChatIn(BaseModel):
    message: str
    persona: str = "hal"
    history: list[dict] = []
    reflect: bool = False


class KeysIn(BaseModel):
    keys: str


class TtsIn(BaseModel):
    text: str
    voice: str | None = None


@app.get("/")
async def home() -> FileResponse:
    return FileResponse(BASE / "index.html")


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True, "keys": len(pool.keys),
            "personas": {k: {"nom": v["nom"], "emoji": v["emoji"],
                             "agent": v.get("agent", False),
                             "voix": v["voix"]}
                         for k, v in PERSONAS.items()}}


@app.post("/api/keys")
async def set_keys(body: KeysIn) -> dict:
    keys = [k.strip() for k in body.keys.splitlines()
            if k.strip() and not k.strip().startswith("#")]
    if not keys:
        raise HTTPException(400, "aucune clé fournie")
    pool.keys = keys
    pool.cool.clear()
    pool.save()
    log.info("Pool mis à jour : %d clé(s)", len(keys))
    return {"ok": True, "keys": len(keys)}


@app.post("/api/chat")
async def chat(body: ChatIn) -> dict:
    message = (body.message or "").strip()
    if not message:
        raise HTTPException(400, "message vide")
    p = PERSONAS.get(body.persona, PERSONAS["hal"])
    history = [{"role": h.get("role", "user"),
                "content": str(h.get("content", ""))[:2000]}
               for h in (body.history or [])[-8:]]
    steps: list[dict] = []
    system = p["systeme"]

    if p.get("agent"):
        plan, s1 = await agent_plan(system, message, history)
        steps += s1
        if plan:
            system = system + "\n\nPLAN VALIDÉ DE L'AGENT :\n" + plan

    if body.reflect:
        reply, s2 = await reflect_answer(system, message, history)
        steps += s2
    else:
        reply = await llm([{"role": "system", "content": system}]
                          + history
                          + [{"role": "user", "content": message}])
        steps.append({"etape": "direct", "texte": None})

    if not reply:
        reply = ("Je n'ai pas pu joindre mes clés Agnes. Vérifie le pool "
                 "de clés (bouton ⚙ en haut), puis redemande-moi.")
    return {"reply": reply, "steps": steps, "persona": body.persona}


@app.post("/api/tts")
async def tts(body: TtsIn) -> dict:
    text = (body.text or "").strip()[:1200]
    if not text:
        raise HTTPException(400, "texte vide")
    voice = body.voice if body.voice in (VOICE_M, VOICE_F) else VOICE_F
    out = TTS_DIR / f"jx_{int(time.time())}_{uuid.uuid4().hex[:6]}.mp3"
    try:
        import edge_tts
        await asyncio.wait_for(
            edge_tts.Communicate(text, voice=voice).save(str(out)),
            timeout=30.0)
    except Exception as exc:
        log.warning("TTS : %s", exc)
        return {"url": None, "erreur": "voix indisponible (edge-tts)"}
    if not out.exists() or out.stat().st_size < 256:
        return {"url": None, "erreur": "audio vide"}
    return {"url": f"/tts/{out.name}"}


@app.get("/tts/{name}")
async def tts_file(name: str) -> FileResponse:
    if "/" in name or "\\" in name or not name.startswith("jx_"):
        raise HTTPException(404)
    path = TTS_DIR / name
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type="audio/mpeg")


if __name__ == "__main__":
    import uvicorn
    log.info("JARVIX démarré — http://localhost:8000")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
