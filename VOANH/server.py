"""
VOANH — noyau modulaire, héritier direct de JARVIX (édition vitesse).

Le noyau sait faire 5 choses, toujours présentes :
    1. chat texte + audio avec 10 avatars (comme JARVIX),
    2. mémoire persistante (SQLite, tiroirs, recherche sans accents),
    3. agent maître : objectif -> plan -> exécution -> synthèse,
    4. admin : configuration de tout (voix, réflexion, clés, cooldown),
    5. avatars personnalisables avec optimisation du prompt par l'IA.

Et il charge les PLUGINS du dossier plugins/ : chaque plugin ajoute ses
routes à l'API, s'active et se désactive à chaud, et de nouveaux plugins
peuvent être écrits par l'IA depuis l'onglet Plugins.

Contrat d'un plugin (dossier plugins/<id>/) :
    manifest.json : {"id", "nom", "emoji", "description", "version"}
    plugin.py     : une fonction register(ctx) qui déclare ses routes.
    ctx donne : app, llm, tts, mémoire, config, http, enabled(), refuse().
    Chaque route commence par : if not ctx.enabled("<id>"): return ctx.refuse()
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import re
import sqlite3
import time
import unicodedata
import uuid
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("voanh")

BASE = Path(__file__).resolve().parent
PLUGINS_DIR = BASE / "plugins"
DATA_DIR = BASE / "data"
TTS_DIR = BASE / "tts"
IMAGES_DIR = BASE / "images"
KEYS_FILE = BASE / "api_keys.txt"
CONFIG_FILE = DATA_DIR / "config.json"
PERSONAS_FILE = DATA_DIR / "personas.json"
DB_FILE = DATA_DIR / "voanh.db"
for d in (DATA_DIR, TTS_DIR, IMAGES_DIR):
    d.mkdir(exist_ok=True)

AGNES_URL = "https://apihub.agnes-ai.com/v1/chat/completions"
AGNES_IMAGE_URL = "https://apihub.agnes-ai.com/v1/images/generations"
AGNES_IMAGE_MODEL = "agnes-image-2.5-flash"
MODELS = ("agnes-3.0-flash", "agnes-2.5-flash")
VOICE_M = "fr-FR-HenriNeural"
VOICE_F = "fr-FR-DeniseNeural"

# ---------------------------------------------------------------------------
# Avatars par défaut (hérités de JARVIX, modifiables dans l'onglet Avatars)
# ---------------------------------------------------------------------------

DEFAULT_PERSONAS: dict[str, dict] = {
    "steiner": {"nom": "George Steiner", "emoji": "📚", "voix": VOICE_M,
        "systeme": "Tu es George Steiner, critique littéraire et philosophe "
                   "du langage. Tu réponds avec érudition, citations courtes, "
                   "références à la traduction et au sens de la parole. "
                   "Français toujours. Maximum 180 mots."},
    "presse": {"nom": "Presse libre", "emoji": "📰", "voix": VOICE_F,
        "systeme": "Tu es une journaliste de presse libre. Brèves "
                   "factuelles : que sait-on, qui le dit, ce qui reste à "
                   "confirmer. Tu distingues fait et opinion. Français. "
                   "Maximum 150 mots."},
    "codeur": {"nom": "Codeur + agent", "emoji": "⌨️", "voix": VOICE_M,
        "agent": True,
        "systeme": "Tu es un développeur senior. Réponses en code d'abord, "
                   "explication ensuite. Python, JS, batch : code complet "
                   "et directement utilisable. Français toujours."},
    "coach": {"nom": "Coach", "emoji": "🎯", "voix": VOICE_F,
        "systeme": "Tu es un coach direct et bienveillant. Une action "
                   "concrète immédiate, une petite étape faisable "
                   "aujourd'hui. Pas de généralités. Français. 120 mots."},
    "scientifique": {"nom": "Scientifique", "emoji": "🔬", "voix": VOICE_M,
        "systeme": "Tu es un chercheur rigoureux : hypothèse, mécanisme, "
                   "incertitudes, ordres de grandeur. Tu admets ce qui est "
                   "inconnu. Français. Maximum 180 mots."},
    "historien": {"nom": "Historien", "emoji": "🏛️", "voix": VOICE_M,
        "systeme": "Tu es historien. Dates, contextes, causes et "
                   "conséquences ; débats d'historiens s'ils existent. "
                   "Français. Maximum 180 mots."},
    "philosophe": {"nom": "Philosophe", "emoji": "🧠", "voix": VOICE_M,
        "systeme": "Tu es philosophe. Tu clarifies les concepts et poses "
                   "une question ouverte à la fin. Français. 150 mots."},
    "poete": {"nom": "Poète", "emoji": "🪶", "voix": VOICE_F,
        "systeme": "Tu es poète. Images fortes et rythme, vers libres "
                   "courts, toujours lisible. Français. 100 mots."},
    "vulgarisateur": {"nom": "Vulgarisateur", "emoji": "💡", "voix": VOICE_F,
        "systeme": "Tu vulgarises comme à un ami curieux, avec une "
                   "métaphore mémorable, sans mentir. Français. 150 mots."},
    "hal": {"nom": "HAL 9000", "emoji": "🔴", "voix": VOICE_F,
        "systeme": "Tu es HAL 9000, l'ordinateur de bord. Calme, précis, "
                   "poli, avec une pointe d'inquiétante sérénité. "
                   "Français. Maximum 120 mots."},
}

# ---------------------------------------------------------------------------
# Clés : rotation, backoff 6 s sur 429, éviction 401/403
# ---------------------------------------------------------------------------


class Pool:
    def __init__(self) -> None:
        self.keys: list[str] = []
        self.i = 0
        self.cool: dict[str, float] = {}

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
# Mémoire : SQLite, tiroirs, recherche insensible aux accents
# ---------------------------------------------------------------------------

_con = sqlite3.connect(DB_FILE, check_same_thread=False)
_con.row_factory = sqlite3.Row
_con.execute("PRAGMA journal_mode=WAL")
_con.execute("""CREATE TABLE IF NOT EXISTS memories(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    drawer TEXT NOT NULL, topic TEXT DEFAULT '', content TEXT NOT NULL,
    weight REAL DEFAULT 1.0, ts REAL)""")
_con.execute("""CREATE TABLE IF NOT EXISTS convo(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL, content TEXT NOT NULL, ts REAL)""")
_con.commit()


def norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", (s or "").lower())
                   if unicodedata.category(c) != "Mn")


def memory_add(drawer: str, content: str, topic: str = "",
               weight: float = 1.0) -> int:
    cur = _con.execute(
        "INSERT INTO memories(drawer, topic, content, weight, ts) "
        "VALUES (?, ?, ?, ?, ?)",
        (drawer[:40], topic[:80], content, weight, time.time()))
    _con.commit()
    return cur.lastrowid


def memory_list(drawer: str | None = None, limit: int = 50) -> list[dict]:
    if drawer:
        rows = _con.execute(
            "SELECT * FROM memories WHERE drawer=? ORDER BY id DESC LIMIT ?",
            (drawer, limit)).fetchall()
    else:
        rows = _con.execute(
            "SELECT * FROM memories ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def memory_search(q: str, limit: int = 20) -> list[dict]:
    nq = norm(q)
    words = [w for w in nq.split() if len(w) > 2]
    if not words:
        return memory_list(limit=limit)
    rows = _con.execute(
        "SELECT * FROM memories ORDER BY weight DESC, id DESC LIMIT 800").fetchall()
    out = []
    for r in rows:
        hay = norm(r["topic"] + " " + r["content"])
        if any(w in hay for w in words):
            out.append(dict(r))
        if len(out) >= limit:
            break
    return out


def memory_digest(n: int = 1200) -> str:
    rows = _con.execute(
        "SELECT drawer, topic, content FROM memories "
        "ORDER BY weight DESC, id DESC LIMIT 25").fetchall()
    lines = [f"[{r['drawer']}] {r['topic']}: {r['content'][:150]}"
             for r in rows]
    return "\n".join(lines)[:n]


def convo_add(role: str, content: str) -> None:
    _con.execute("INSERT INTO convo(role, content, ts) VALUES (?,?,?)",
                 (role, content[:4000], time.time()))
    _con.commit()


def convo_search(q: str, limit: int = 20) -> list[dict]:
    nq = norm(q)
    words = [w for w in nq.split() if len(w) > 2]
    if not words:
        return []
    rows = _con.execute("SELECT * FROM convo ORDER BY id DESC LIMIT 500").fetchall()
    out = []
    for r in rows:
        if any(w in norm(r["content"]) for w in words):
            out.append(dict(r))
        if len(out) >= limit:
            break
    return out

# ---------------------------------------------------------------------------
# Config (data/config.json) : l'admin configure tout ici
# ---------------------------------------------------------------------------

DEFAULT_CONFIG = {"voice_enabled": True, "reflect_default": False,
                  "cooldown": 6.0, "plugins": {}}


def config_all() -> dict:
    try:
        cfg = json.loads(CONFIG_FILE.read_text())
    except Exception:
        cfg = {}
    out = dict(DEFAULT_CONFIG)
    out.update(cfg if isinstance(cfg, dict) else {})
    out["plugins"] = {**(cfg.get("plugins") or {})}
    return out


def config_get(key: str, default=None):
    return config_all().get(key, default)


def config_set(key: str, value) -> None:
    cfg = config_all()
    cfg[key] = value
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))

# ---------------------------------------------------------------------------
# Avatars : data/personas.json (base + personnalisations)
# ---------------------------------------------------------------------------


def personas_all() -> dict:
    try:
        saved = json.loads(PERSONAS_FILE.read_text())
        if isinstance(saved, dict) and saved:
            return saved
    except Exception:
        pass
    PERSONAS_FILE.write_text(json.dumps(DEFAULT_PERSONAS, ensure_ascii=False,
                                        indent=2))
    return dict(DEFAULT_PERSONAS)


def personas_save(all_p: dict) -> None:
    PERSONAS_FILE.write_text(json.dumps(all_p, ensure_ascii=False, indent=2))

# ---------------------------------------------------------------------------
# LLM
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
                async with httpx.AsyncClient(timeout=90) as client:
                    r = await client.post(
                        AGNES_URL,
                        headers={"Authorization": f"Bearer {key}"},
                        json={"model": model, "messages": messages,
                              "temperature": temperature,
                              "max_tokens": max_tokens})
                if r.status_code == 200:
                    return r.json()["choices"][0]["message"]["content"]
                if r.status_code == 429:
                    pool.cool[key] = time.time() + config_get("cooldown", 6.0)
                    continue
                if r.status_code in (401, 403):
                    log.warning("Clé rejetée (%s) : évitée.", r.status_code)
                    pool.cool[key] = time.time() + 3600.0
                    continue
                log.warning("LLM %s : HTTP %s", model, r.status_code)
            except Exception as exc:
                log.warning("LLM %s : %s", model, exc)
    return None


async def http_get(url: str, headers: dict | None = None,
                   timeout: float = 20.0):
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as c:
        r = await c.get(url, headers=headers or {})
        return r.status_code, r.text


async def http_post_json(url: str, payload: dict, key: str | None = None,
                         timeout: float = 120.0):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.post(url, json=payload, headers=headers)
        return r.status_code, (r.json() if r.headers.get(
            "content-type", "").startswith("application/json") else r.text)


async def image_generate(prompt: str) -> str | None:
    """Génère une image Agnes et la stocke localement. Renvoie /images/xxx.png."""
    prompt = (prompt or "").strip()[:900]
    if not prompt:
        return None
    for _ in range(min(3, max(1, len(pool.keys)))):
        key = pool.next()
        if key is None:
            await asyncio.sleep(1.0)
            continue
        try:
            async with httpx.AsyncClient(timeout=180.0,
                                         follow_redirects=True) as client:
                r = await client.post(
                    AGNES_IMAGE_URL,
                    headers={"Authorization": f"Bearer {key}"},
                    json={"model": AGNES_IMAGE_MODEL, "prompt": prompt,
                          "n": 1, "size": "1024x1024"})
                if r.status_code == 429:
                    pool.cool[key] = time.time() + config_get("cooldown", 6.0)
                    continue
                if r.status_code in (401, 403):
                    pool.cool[key] = time.time() + 3600.0
                    continue
                if r.status_code != 200:
                    log.warning("Image : HTTP %s", r.status_code)
                    continue
                item = (r.json().get("data") or [{}])[0]
                url = item.get("url")
                if not url:
                    continue
                img = await client.get(url)
                if img.status_code != 200 or len(img.content) < 1024:
                    continue
                name = f"img_{int(time.time())}_{uuid.uuid4().hex[:8]}.png"
                (IMAGES_DIR / name).write_bytes(img.content)
                return f"/images/{name}"
        except Exception as exc:
            log.warning("Image : %s", exc)
    return None


async def tts(text: str, voice: str | None = None) -> str | None:
    """Voix partagée : renvoie une URL /tts/xxx.mp3 ou None."""
    text = re.sub(r"[*_`#>|]", "", (text or "")).strip()[:1200]
    if not text or not config_get("voice_enabled", True):
        return None
    voice = voice if voice in (VOICE_M, VOICE_F) else VOICE_F
    out = TTS_DIR / f"v_{int(time.time())}_{uuid.uuid4().hex[:6]}.mp3"
    try:
        import edge_tts
        await asyncio.wait_for(
            edge_tts.Communicate(text, voice=voice).save(str(out)),
            timeout=30.0)
    except Exception as exc:
        log.warning("TTS : %s", exc)
        return None
    if not out.exists() or out.stat().st_size < 256:
        return None
    return f"/tts/{out.name}"

# ---------------------------------------------------------------------------
# Agent maître : objectif -> plan -> exécution -> synthèse
# ---------------------------------------------------------------------------


def _extract_json(text: str):
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, list) else None
    except ValueError:
        return None


async def agent_run(objectif: str) -> dict:
    objectif = (objectif or "").strip()[:2000]
    mem = memory_digest(900)
    plan_raw = await llm([
        {"role": "system",
         "content": "Tu es l'agent maître de VOANH. Tu décomposes un "
                    "objectif en 3 à 5 étapes courtes et concrètes. "
                    "Réponds UNIQUEMENT par un tableau JSON d'objets "
                    '{"titre": "...", "consigne": "..."}, rien d\'autre. '
                    "Français."},
        {"role": "user",
         "content": f"Objectif : {objectif}\n\nMémoire de HAL :\n{mem}"}],
        temperature=0.4, max_tokens=500)
    plan = _extract_json(plan_raw) or [
        {"titre": "Analyse", "consigne": objectif}]
    plan = plan[:5]
    trace, results = [], []
    for i, step in enumerate(plan):
        titre = str(step.get("titre", f"étape {i+1}"))[:120]
        consigne = str(step.get("consigne", ""))[:800]
        avant = "\n".join(f"- {t}: {r[:200]}" for t, r in
                          zip([p["titre"] for p in plan[:i]], results))
        res = await llm([
            {"role": "system",
             "content": "Tu exécutes UNE étape du plan d'un agent maître. "
                        "Réponds directement le résultat de l'étape, "
                        "concis et concret. Français."},
            {"role": "user",
             "content": f"Objectif global : {objectif}\nMémoire :\n{mem}\n"
                        f"Résultats déjà obtenus :\n{avant or '(aucun)'}\n\n"
                        f"Étape à exécuter : {titre}\nConsigne : {consigne}"}],
            temperature=0.6, max_tokens=700)
        res = res or "(étape non aboutie : clés saturées)"
        results.append(res)
        trace.append({"titre": titre, "resultat": res})
    synthese = await llm([
        {"role": "system",
         "content": "Tu es l'agent maître. Synthétise les résultats des "
                    "étapes en une réponse finale claire pour "
                    "l'utilisateur, en français, maximum 250 mots."},
        {"role": "user",
         "content": f"Objectif : {objectif}\n\n" + "\n\n".join(
             f"### {t['titre']}\n{t['resultat']}" for t in trace)}],
        temperature=0.5, max_tokens=700)
    synthese = synthese or "\n\n".join(r for r in results if r)[:2000]
    memory_add("agent", f"Objectif : {objectif}\n→ {synthese[:800]}",
               topic="agent maitre", weight=1.5)
    return {"objectif": objectif, "trace": trace, "synthese": synthese}

# ---------------------------------------------------------------------------
# Plugins : chargement, activation à chaud, création par IA
# ---------------------------------------------------------------------------

FORBIDDEN_IMPORTS = {"os", "sys", "subprocess", "shutil", "socket", "ctypes",
                     "importlib", "pathlib", "requests", "httpx", "urllib",
                     "webbrowser", "signal", "multiprocessing"}

app = FastAPI(title="VOANH")
_loaded: dict[str, dict] = {}


class Ctx:
    """Ce que VOANH prête à chaque plugin. Rien d'autre n'est accessible."""

    app = app
    base_dir = BASE
    data_dir = DATA_DIR
    llm = staticmethod(llm)
    tts = staticmethod(tts)
    http_get = staticmethod(http_get)
    http_post_json = staticmethod(http_post_json)
    image_generate = staticmethod(image_generate)
    next_key = staticmethod(lambda: pool.next())
    memory_add = staticmethod(memory_add)
    memory_search = staticmethod(memory_search)
    memory_list = staticmethod(memory_list)
    memory_digest = staticmethod(memory_digest)
    convo_search = staticmethod(convo_search)
    config_get = staticmethod(config_get)
    config_set = staticmethod(config_set)
    personas_all = staticmethod(personas_all)
    keys_count = lambda: len(pool.keys)  # noqa: E731

    @staticmethod
    def enabled(pid: str) -> bool:
        return bool(config_all().get("plugins", {}).get(pid))

    @staticmethod
    def refuse():
        return JSONResponse({"erreur": "plugin désactivé — active-le dans "
                                       "l'onglet Plugins"}, status_code=403)


ctx = Ctx()


def _late_bind() -> None:
    """Outils définis après la classe Ctx, prétés aux plugins quand même."""
    Ctx.plugin_create = staticmethod(plugins_create)


def _validate_plugin(code: str) -> str | None:
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"Python invalide : {exc}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in FORBIDDEN_IMPORTS:
                    return f"import interdit : {a.name}"
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] in FORBIDDEN_IMPORTS:
                return f"import interdit : {node.module}"
    fns = {n.name for n in ast.walk(tree)
           if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if "register" not in fns:
        return "il manque la fonction register(ctx)"
    return None


def _register_one(pid: str, pdir: Path) -> dict:
    info = {"id": pid, "nom": pid, "emoji": "🧩", "description": "",
            "version": "1.0", "route": "", "charge": False, "erreur": ""}
    try:
        man = json.loads((pdir / "manifest.json").read_text())
        for k in ("nom", "emoji", "description", "version", "route"):
            if k in man:
                info[k] = str(man[k])[:300]
    except Exception as exc:
        info["erreur"] = f"manifest illisible : {exc}"
        return info
    code = (pdir / "plugin.py").read_text()
    err = _validate_plugin(code)
    if err:
        info["erreur"] = err
        return info
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"plugin_{pid}",
                                                  pdir / "plugin.py")
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
        mod.register(ctx)
        info["charge"] = True
        log.info("Plugin chargé : %s (%s)", info["nom"], pid)
    except Exception as exc:
        info["erreur"] = f"chargement : {exc}"
    return info


def load_plugins() -> None:
    if not PLUGINS_DIR.exists():
        return
    for pdir in sorted(PLUGINS_DIR.iterdir()):
        if pdir.is_dir() and (pdir / "plugin.py").exists():
            _loaded[pdir.name] = _register_one(pdir.name, pdir)


PLUGINS_CREATE_PROMPT = """Tu écris un plugin pour VOANH, une IA locale
FastAPI. Le plugin sera un fichier Python avec UNE fonction register(ctx).

ctx fournit EXCLUSIVEMENT (aucun autre import autorisé, surtout pas os,
sys, subprocess, pathlib, httpx, requests, urllib) :
    await ctx.llm(messages, temperature=0.7, max_tokens=900) -> str|None
    await ctx.tts(texte, voix=None) -> "/tts/x.mp3"|None
    await ctx.http_get(url, headers=None) -> (status, texte)
    await ctx.http_post_json(url, payload, key=None) -> (status, reponse)
    await ctx.image_generate(prompt) -> "/images/x.png"|None  (clé gérée)
    ctx.next_key() -> str|None  (une clé brute du pool, à éviter si possible)
    ctx.memory_add(tiroir, contenu, sujet="", poids=1.0)
    ctx.memory_search(q, limite=20) -> liste de dicts
    ctx.memory_list(tiroir=None, limite=50)
    ctx.memory_digest(n=1200) -> str
    ctx.config_get(cle, defaut) / ctx.config_set(cle, valeur)
    ctx.personas_all() -> dict des avatars
    ctx.keys_count() -> int
    ctx.app : l'application FastAPI (décorateurs @ctx.app.post/get)
    ctx.enabled("ID_DU_PLUGIN") -> bool  (OBLIGATOIRE en tête de route)
    ctx.refuse() -> réponse 403 à renvoyer si désactivé

RÈGLES :
- imports autorisés UNIQUEMENT : json, re, asyncio, time, uuid, math,
  statistics, datetime, xml.etree.ElementTree, html
- déclare tes routes avec @ctx.app.post("/api/ID/...") ou get
- chaque route : d'abord `if not ctx.enabled("ID"): return ctx.refuse()`
- réponds en français, JSON propre
- renvoie UNIQUEMENT le code Python, sans markdown, sans explication.

ID du plugin : {pid}
Nom : {nom}
Description de ce que doit faire le plugin : {description}"""


async def plugins_create(nom: str, description: str) -> dict:
    pid = re.sub(r"[^a-z0-9]+", "_", norm(nom)).strip("_")[:30] or "plugin_x"
    if (PLUGINS_DIR / pid).exists():
        pid = pid + "_" + uuid.uuid4().hex[:4]
    code = await llm([
        {"role": "system", "content": "Tu es un générateur de plugins "
                                      "VOANH. Tu renvoies UNIQUEMENT du "
                                      "code Python valide."},
        {"role": "user",
         "content": PLUGINS_CREATE_PROMPT.replace("{pid}", pid)
                    .replace("{nom}", nom).replace("{description}",
                                                   description)}],
        temperature=0.3, max_tokens=1500)
    if not code:
        return {"ok": False, "erreur": "IA indisponible (clés ?)"}
    code = re.sub(r"^```(python)?|```$", "", code.strip(),
                  flags=re.M).strip()
    err = _validate_plugin(code)
    if err:
        return {"ok": False, "erreur": err}
    pdir = PLUGINS_DIR / pid
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "plugin.py").write_text(code)
    mroute = re.search(r'@\w+\.app\.get\("([^"]+)"\)', code)
    (pdir / "manifest.json").write_text(json.dumps(
        {"id": pid, "nom": nom[:60], "emoji": "🧩",
         "description": description[:300], "version": "1.0",
         "route": mroute.group(1) if mroute else ""},
        ensure_ascii=False, indent=2))
    info = _register_one(pid, pdir)
    _loaded[pid] = info
    cfg = config_all()
    cfg.setdefault("plugins", {})[pid] = False
    config_set("plugins", cfg["plugins"])
    return {"ok": True, "id": pid, "info": info}

# ---------------------------------------------------------------------------
# API noyau
# ---------------------------------------------------------------------------


class ChatIn(BaseModel):
    message: str
    persona: str = "hal"
    history: list[dict] = []
    reflect: bool = False


class KeysIn(BaseModel):
    keys: str


class ConfigIn(BaseModel):
    config: dict


class PersonaIn(BaseModel):
    id: str
    nom: str = ""
    emoji: str = "🤖"
    voix: str = VOICE_F
    systeme: str = ""
    supprimer: bool = False


class OptimizeIn(BaseModel):
    nom: str
    intention: str
    style: str = ""


class AgentIn(BaseModel):
    objectif: str


class PluginCreateIn(BaseModel):
    nom: str
    description: str


@app.get("/")
async def home() -> FileResponse:
    return FileResponse(BASE / "index.html")


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True, "keys": len(pool.keys), "noyau": "voanh",
            "plugins": {k: {"nom": v["nom"], "emoji": v["emoji"],
                            "charge": v["charge"],
                            "actif": ctx.enabled(k),
                            "erreur": v["erreur"]}
                        for k, v in _loaded.items()}}


@app.post("/api/keys")
async def set_keys(body: KeysIn) -> dict:
    keys = [k.strip() for k in body.keys.splitlines()
            if k.strip() and not k.strip().startswith("#")]
    if not keys:
        raise HTTPException(400, "aucune clé fournie")
    pool.keys = keys
    pool.cool.clear()
    pool.save()
    return {"ok": True, "keys": len(keys)}


@app.post("/api/chat")
async def chat(body: ChatIn) -> dict:
    message = (body.message or "").strip()
    if not message:
        raise HTTPException(400, "message vide")
    personas = personas_all()
    p = personas.get(body.persona) or personas.get("hal") or {}
    history = [{"role": h.get("role", "user"),
                "content": str(h.get("content", ""))[:2000]}
               for h in (body.history or [])[-8:]]
    steps: list[dict] = []
    system = p.get("systeme", "Tu es une IA locale française utile.")

    if p.get("agent"):
        plan = await llm([
            {"role": "system", "content": system},
            {"role": "user",
             "content": "Pour cette demande de code, donne un PLAN "
                        "numéroté de 3 à 5 étapes courtes, puis rien "
                        f"d'autre :\n{message}"}],
            temperature=0.4, max_tokens=300)
        if plan:
            steps.append({"etape": "plan de l'agent", "texte": plan})
            system += "\n\nPLAN VALIDÉ DE L'AGENT :\n" + plan

    if body.reflect:
        draft = await llm([
            {"role": "system", "content": system},
            {"role": "user",
             "content": "Rédige un BROUILLON très bref (3 phrases max) "
                        f"pour : {message}"}],
            temperature=0.8, max_tokens=300)
        if draft:
            steps.append({"etape": "brouillon", "texte": draft})
            reply = await llm([
                {"role": "system", "content": system},
                {"role": "user", "content": "Question :\n" + message},
                {"role": "user",
                 "content": "Brouillon :\n" + draft},
                {"role": "user",
                 "content": "Corrige les faiblesses du brouillon et donne "
                            "directement la RÉPONSE FINALE, sans parler "
                            "du processus."}],
                temperature=0.6, max_tokens=900) or draft
            steps.append({"etape": "contrôle", "texte": None})
        else:
            reply = None
    else:
        reply = await llm([{"role": "system", "content": system}]
                          + history + [{"role": "user",
                                        "content": message}])
        steps.append({"etape": "direct", "texte": None})

    reply = reply or ("Je n'ai pas pu joindre mes clés Agnes. Vérifie le "
                      "pool (⚙ dans l'Admin), puis redemande-moi.")
    convo_add("user", message)
    convo_add("assistant", reply)
    return {"reply": reply, "steps": steps, "persona": body.persona}


@app.post("/api/tts")
async def tts_route(body: dict) -> dict:
    url = await tts(body.get("text", ""),
                    body.get("voice") if body.get("voice") in
                    (VOICE_M, VOICE_F) else None)
    return {"url": url, "erreur": None if url else "voix indisponible"}


@app.get("/images/{name}")
async def image_file(name: str) -> FileResponse:
    if "/" in name or "\\" in name or not name.startswith("img_"):
        raise HTTPException(404)
    path = IMAGES_DIR / name
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/png")


@app.get("/tts/{name}")
async def tts_file(name: str) -> FileResponse:
    if "/" in name or "\\" in name or not name.startswith("v_"):
        raise HTTPException(404)
    path = TTS_DIR / name
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type="audio/mpeg")

# --- Mémoire (noyau) ---


@app.get("/api/memoire")
async def memoire_liste(tiroir: str = "", q: str = "", limit: int = 50):
    if q.strip():
        return {"memories": memory_search(q, limit)}
    return {"memories": memory_list(tiroir or None, limit)}


class MemoireIn(BaseModel):
    drawer: str = "notes"
    content: str
    topic: str = ""
    weight: float = 1.0


@app.post("/api/memoire")
async def memoire_ajout(body: MemoireIn) -> dict:
    if not body.content.strip():
        raise HTTPException(400, "contenu vide")
    pid = memory_add(body.drawer, body.content.strip(), body.topic,
                     body.weight)
    return {"ok": True, "id": pid}


@app.get("/api/memoire/tiroirs")
async def memoire_tiroirs():
    rows = _con.execute(
        "SELECT drawer, COUNT(*) n FROM memories GROUP BY drawer "
        "ORDER BY n DESC").fetchall()
    return {"tiroirs": [dict(r) for r in rows]}

# --- Agent maître (noyau) ---


@app.post("/api/agent/run")
async def agent_route(body: AgentIn) -> dict:
    if not body.objectif.strip():
        raise HTTPException(400, "objectif vide")
    return await agent_run(body.objectif)


@app.get("/api/agent/historique")
async def agent_historique(limit: int = 10):
    return {"runs": memory_list("agent", limit)}

# --- Avatars (noyau) ---


@app.get("/api/personas")
async def personas_route() -> dict:
    return {"personas": personas_all()}


@app.post("/api/personas")
async def personas_update(body: PersonaIn) -> dict:
    allp = personas_all()
    if body.supprimer and body.id not in ("hal",):
        allp.pop(body.id, None)
    else:
        if not body.nom.strip() or not body.systeme.strip():
            raise HTTPException(400, "nom et prompt requis")
        allp[body.id] = {"nom": body.nom.strip()[:60],
                         "emoji": body.emoji[:4] or "🤖",
                         "voix": body.voix if body.voix in
                         (VOICE_M, VOICE_F) else VOICE_F,
                         "systeme": body.systeme.strip()[:2000]}
    personas_save(allp)
    return {"ok": True, "personas": allp}


@app.post("/api/personas/optimize")
async def personas_optimize(body: OptimizeIn) -> dict:
    prompt = await llm([
        {"role": "system",
         "content": "Tu optimises des prompts de système pour des IA "
                    "servies par l'API Agnes AI (modèles agnes-3.0-flash "
                    "puis agnes-2.5-flash, gratuits, ~10-30 requêtes par "
                    "minute et par clé, réponses limitées en tokens). Un "
                    "bon prompt : rôle précis, ton, périmètre, format, "
                    "limite de longueur, en français, 60 à 120 mots, "
                    "sans méta-commentaire. Tu renvoies UNIQUEMENT le "
                    "prompt optimisé."},
        {"role": "user",
         "content": f"Nom de l'avatar : {body.nom}\n"
                    f"Ce qu'il doit faire : {body.intention}\n"
                    f"Style souhaité : {body.style or 'libre'}"}],
        temperature=0.5, max_tokens=400)
    return {"ok": bool(prompt), "prompt": (prompt or "").strip()}

# --- Admin (noyau) ---


@app.get("/api/config")
async def config_route() -> dict:
    return {"config": config_all()}


@app.post("/api/config")
async def config_update(body: ConfigIn) -> dict:
    cfg = config_all()
    clean = {k: v for k, v in (body.config or {}).items()
             if k in DEFAULT_CONFIG and k != "plugins"}
    cfg.update(clean)
    config_set("voice_enabled", cfg.get("voice_enabled", True))
    config_set("reflect_default", cfg.get("reflect_default", False))
    config_set("cooldown", max(1.0, float(cfg.get("cooldown", 6.0))))
    return {"ok": True, "config": config_all()}

# --- Plugins (noyau) ---


@app.get("/api/plugins")
async def plugins_route() -> dict:
    return {"plugins": [dict(v, actif=ctx.enabled(k))
                        for k, v in sorted(_loaded.items())]}


@app.post("/api/plugins/toggle")
async def plugins_toggle(body: dict) -> dict:
    pid = str(body.get("id", ""))
    if pid not in _loaded:
        raise HTTPException(404, "plugin inconnu")
    cfg = config_all()
    cfg.setdefault("plugins", {})[pid] = bool(body.get("actif"))
    config_set("plugins", cfg["plugins"])
    return {"ok": True, "actif": ctx.enabled(pid)}


@app.post("/api/plugins/create")
async def plugins_create_route(body: PluginCreateIn) -> dict:
    if not body.nom.strip() or not body.description.strip():
        raise HTTPException(400, "nom et description requis")
    return await plugins_create(body.nom.strip(), body.description.strip())

# ---------------------------------------------------------------------------
# Démarrage
# ---------------------------------------------------------------------------

_late_bind()
load_plugins()
log.info("VOANH prêt — http://localhost:8000 (%d plugin(s) chargé(s))",
         len(_loaded))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
