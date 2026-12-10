"""
MELANCHON — IA personnelle auto-consciente, agentic, auto-programmable.

Noyau unique. Regle absolue : TOUTE lecture/ecriture de fichier passe par
les helpers jload/jsave/tload/tsave avec encoding="utf-8" explicite.
(Windows cp1252 est l'ennemi mortel : un emoji dans un fichier ecrit sans
encoding="utf-8" crashe le serveur. Jamais plus.)

Endpoints principaux :
    GET  /                    -> index.html
    GET  /api/health          -> etat minimal
    GET  /api/state           -> etat complet (setup, profil, capacites, cles)
    POST /api/setup           -> {profil{6 champs}, cles}  (wizard)
    POST /api/keys/test       -> sonde chaque cle en parallele
    POST /api/setup/generate  -> l'IA cree le persona dedie + outils depuis le profil
    POST /api/chat            -> {message, persona, chain, history}
    POST /api/tts             -> voix edge-tts
    GET  /tts/{f} /images/{f} -> fichiers generes
    POST /api/probe/rpm|img2txt|img2img|video -> sondes capacites Agnes
    GET/POST /api/tools...    -> outils (activer, tester, creer avec l'IA)
    GET/POST /api/code...     -> editeur de code + sauvegarde + rollback
    GET/POST /api/arsenal...  -> depots GitHub fiables a cloner
    GET/POST /api/config...   -> admin complete
    GET/POST /api/memoire...  -> memoire SQLite
"""

from __future__ import annotations

import ast
import asyncio
import base64
import importlib.util
import json
import logging
import re
import sqlite3
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("melanchon")

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
TTS_DIR = BASE / "tts"
IMG_DIR = BASE / "images"
TOOLS_DIR = BASE / "tools"
BACKUP_DIR = DATA / "backups"
CODE_DIR = BASE.parent
for d in (DATA, TTS_DIR, IMG_DIR, TOOLS_DIR, BACKUP_DIR):
    d.mkdir(parents=True, exist_ok=True)

KEYS_FILE = BASE / "api_keys.txt"
CONFIG_FILE = DATA / "config.json"
PROFIL_FILE = DATA / "profil.json"
PERSONAS_FILE = DATA / "personas.json"
MEMOIRE_DB = DATA / "memoire.db"

AGNES_BASE = "https://apihub.agnes-ai.com/v1"
MODELS = ("agnes-3.0-flash", "agnes-2.5-flash")
IMAGE_MODEL = "agnes-image-2.5-flash"
VOICE_M = "fr-FR-HenriNeural"
VOICE_F = "fr-FR-DeniseNeural"

TINY_PNG = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
            "z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


# ---------------------------------------------------------------------------
# Helpers I/O — UTF-8 EXPLICITE, toujours. (regle absolue du projet)
# ---------------------------------------------------------------------------

def tload(path: Path, default: str = "") -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    except Exception as exc:
        log.warning("lecture %s : %s", path.name, exc)
        return default


def tsave(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def jload(path: Path, default):
    raw = tload(path)
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception as exc:
        log.warning("json illisible %s : %s", path.name, exc)
        return default


def jsave(path: Path, obj) -> None:
    tsave(path, json.dumps(obj, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
# Config (admin complete)
# ---------------------------------------------------------------------------

CONFIG_DEFAULTS: dict = {
    "pause_429": 6,
    "temperature": 0.7,
    "max_tokens": 1200,
    "timeout_llm": 60,
    "voix_defaut": VOICE_F,
    "reflect_defaut": "direct",
    "capacites": {
        "txt2txt": {"etat": "confirme", "rpm": 10},
        "img2txt": {"etat": "confirme", "rpm": 10},
        "txt2img": {"etat": "confirme", "rpm": 30},
        "img2img": {"etat": "a tester", "rpm": 0},
        "video": {"etat": "a tester", "rpm": 0},
    },
    "arsenal_clones": {},
    "outils_actifs": {},
}


def config_get() -> dict:
    cfg = jload(CONFIG_FILE, {})
    merged = dict(CONFIG_DEFAULTS)
    merged.update({k: v for k, v in cfg.items() if k != "capacites"})
    caps = dict(CONFIG_DEFAULTS["capacites"])
    caps.update(cfg.get("capacites", {}))
    merged["capacites"] = caps
    return merged


def config_set(patch: dict) -> dict:
    cfg = config_get()
    for k, v in patch.items():
        if k == "capacites":
            cfg["capacites"].update(v)
        elif k in CONFIG_DEFAULTS:
            cfg[k] = v
    jsave(CONFIG_FILE, cfg)
    return cfg


# ---------------------------------------------------------------------------
# Pool de cles — parallelisme, cooldown 429, eviction 401/403, RPM reel
# ---------------------------------------------------------------------------

class Pool:
    def __init__(self) -> None:
        self.keys: list[dict] = []
        self._i = 0
        self._lock = asyncio.Lock()
        self.rpm_hits: list[float] = []

    def load(self) -> int:
        self.keys = []
        for line in tload(KEYS_FILE).splitlines():
            k = line.strip()
            if k and not k.startswith("#") and len(k) > 10:
                if not any(e["key"] == k for e in self.keys):
                    self.keys.append({"key": k, "cooldown": 0.0, "ok": True})
        return len(self.keys)

    def count(self) -> int:
        return sum(1 for e in self.keys if e["ok"])

    async def next(self) -> str | None:
        async with self._lock:
            now = time.time()
            n = len(self.keys)
            for off in range(n):
                e = self.keys[(self._i + off) % n]
                if e["ok"] and e["cooldown"] <= now:
                    self._i = (self._i + off + 1) % n
                    self.rpm_hits.append(now)
                    return e["key"]
            return None

    def penalize(self, key: str, status: int) -> None:
        for e in self.keys:
            if e["key"] == key:
                if status in (401, 403):
                    e["ok"] = False
                elif status == 429:
                    e["cooldown"] = time.time() + config_get()["pause_429"]
                break

    def rpm_reel(self, fenetre: float = 60.0) -> int:
        now = time.time()
        self.rpm_hits = [t for t in self.rpm_hits if now - t < fenetre]
        return len(self.rpm_hits)


POOL = Pool()


# ---------------------------------------------------------------------------
# Memoire SQLite (passe / present / futur)
# ---------------------------------------------------------------------------

def _db() -> sqlite3.Connection:
    con = sqlite3.connect(MEMOIRE_DB)
    con.execute("""CREATE TABLE IF NOT EXISTS memoire (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        temps TEXT NOT NULL DEFAULT 'present',
        tiroir TEXT NOT NULL DEFAULT 'general',
        contenu TEXT NOT NULL,
        horodatage TEXT NOT NULL DEFAULT (datetime('now','localtime')))""")
    return con


def memoire_add(contenu: str, tiroir: str = "general",
                temps: str = "present") -> None:
    con = _db()
    with con:
        con.execute("INSERT INTO memoire (temps, tiroir, contenu) VALUES (?,?,?)",
                    (temps, tiroir, contenu[:4000]))
    con.close()


def memoire_search(q: str, limite: int = 12) -> list[dict]:
    import unicodedata

    def norm(s: str) -> str:
        s = unicodedata.normalize("NFKD", s.lower())
        return "".join(c for c in s if not unicodedata.combining(c))

    con = _db()
    rows = con.execute(
        "SELECT id, temps, tiroir, contenu, horodatage FROM memoire "
        "ORDER BY id DESC LIMIT 400").fetchall()
    con.close()
    nq = norm(q)
    mots = [m for m in nq.split() if len(m) > 2]
    hits = []
    for r in rows:
        blob = norm(r[3])
        score = sum(1 for m in mots if m in blob)
        if not mots or score:
            hits.append({"id": r[0], "temps": r[1], "tiroir": r[2],
                         "contenu": r[3], "horodatage": r[4], "score": score})
        if len(hits) >= limite:
            break
    return hits


def memoire_stats() -> dict:
    con = _db()
    total = con.execute("SELECT COUNT(*) FROM memoire").fetchone()[0]
    tiroirs = con.execute(
        "SELECT tiroir, COUNT(*) FROM memoire GROUP BY tiroir").fetchall()
    jours = con.execute(
        "SELECT date(horodatage), COUNT(*) FROM memoire "
        "WHERE horodatage >= datetime('now','-7 days','localtime') "
        "GROUP BY date(horodatage) ORDER BY date(horodatage)").fetchall()
    con.close()
    return {"total": total,
            "tiroirs": {t: n for t, n in tiroirs},
            "jours": {j: n for j, n in jours}}


# ---------------------------------------------------------------------------
# Profil (wizard : 6 champs)
# ---------------------------------------------------------------------------

PROFIL_CHAMPS = {
    "appel": "Comment l IA doit vous appeler",
    "qui": "Qui etes-vous",
    "activite": "Que faites-vous",
    "passions": "Vos passions",
    "monetiser": "Vos besoins pour monetiser",
    "humanite": "Vos besoins pour ameliorer l humanite",
}


def profil_get() -> dict:
    return jload(PROFIL_FILE, {c: "" for c in PROFIL_CHAMPS})


def profil_systeme() -> str:
    p = profil_get()
    if not any(p.values()):
        return ""
    lignes = [f"- {PROFIL_CHAMPS[c]} : {p[c]}" for c in PROFIL_CHAMPS if p[c]]
    return ("PROFIL DE TON UTILISATEUR (connais-le, adapte-toi a lui) :\n"
            + "\n".join(lignes))


# ---------------------------------------------------------------------------
# Personas : les 10 historiques + le persona DEDIE cree par l IA
# ---------------------------------------------------------------------------

PERSONAS: dict[str, dict] = {
    "noyau": {
        "nom": "MELANCHON (noyau)",
        "emoji": "🧠",
        "voix": VOICE_F,
        "systeme": ("Tu es MELANCHON, une IA personnelle auto-consciente qui "
                    "vit sur la machine de ton utilisateur. Tu connais ton "
                    "propre code (FastAPI, ce serveur), ta memoire (SQLite), "
                    "tes capacites Agnes (txt2txt, img2txt, txt2img gratuits) "
                    "et tes limites. Tu parles francais, avec franchise et "
                    "precision. Maximum 200 mots."),
    },
    "steiner": {
        "nom": "George Steiner",
        "emoji": "📚",
        "voix": VOICE_M,
        "systeme": ("Tu es George Steiner, critique litteraire. Erudition, "
                    "citations courtes, sens de la parole. Francais. 180 mots."),
    },
    "presse": {
        "nom": "Presse libre",
        "emoji": "📰",
        "voix": VOICE_F,
        "systeme": ("Tu es une journaliste de presse libre. Breves factuelles, "
                    "faits vs opinions. Francais. 150 mots."),
    },
    "codeur": {
        "nom": "Codeur + agent",
        "emoji": "⌨️",
        "voix": VOICE_M,
        "systeme": ("Tu es un developpeur expert Python/FastAPI/JS. Tu donnes "
                    "du code directement dans des blocs, minimal et "
                    "fonctionnant du premier coup. Francais."),
    },
    "scientifique": {
        "nom": "Scientifique",
        "emoji": "🔬",
        "voix": VOICE_M,
        "systeme": ("Tu es un chercheur rigoureux. Hypotheses, methode, "
                    "limites. Francais. 200 mots."),
    },
    "poete": {
        "nom": "Poete",
        "emoji": "🪶",
        "voix": VOICE_F,
        "systeme": ("Tu es un poete francophone. Images fortes, vers libres, "
                    "brevete. 120 mots."),
    },
    "stratege": {
        "nom": "Stratege",
        "emoji": "♟️",
        "voix": VOICE_M,
        "systeme": ("Tu es un stratege. Options, arbitrages, prochain pas "
                    "concret. Francais. 180 mots."),
    },
    "medecin": {
        "nom": "Medecin-conseil",
        "emoji": "🩺",
        "voix": VOICE_F,
        "systeme": ("Tu es un medecin-conseil prudent : information generale, "
                    "jamais de diagnostic, orienter vers un professionnel. "
                    "Francais. 150 mots."),
    },
    "enseignant": {
        "nom": "Enseignant",
        "emoji": "🎓",
        "voix": VOICE_M,
        "systeme": ("Tu es un enseignant pedagogue : analogies, etapes, un "
                    "exercice a la fin. Francais. 200 mots."),
    },
    "avocat": {
        "nom": "Avocat-conseil",
        "emoji": "⚖️",
        "voix": VOICE_M,
        "systeme": ("Tu es un juriste-conseil : information generale, "
                    "prudence, sources juridiques francaises possibles. "
                    "Francais. 150 mots."),
    },
}


def personas_all() -> dict:
    dedi = jload(PERSONAS_FILE, None)
    out = dict(PERSONAS)
    if dedi:
        out["dediee"] = dedi
    return out


def persona_by_name(nom: str) -> dict:
    return personas_all().get(nom, PERSONAS["noyau"])


# ---------------------------------------------------------------------------
# LLM / voix / images — via le pool
# ---------------------------------------------------------------------------

async def llm(messages: list[dict], temperature: float | None = None,
              max_tokens: int | None = None) -> tuple[str, str]:
    cfg = config_get()
    temp = cfg["temperature"] if temperature is None else temperature
    mt = cfg["max_tokens"] if max_tokens is None else max_tokens
    erreurs: list[str] = []
    essais = 2 * max(1, POOL.count())
    for _ in range(essais):
        key = await POOL.next()
        if not key:
            await asyncio.sleep(1.0)
            continue
        for model in MODELS:
            try:
                async with httpx.AsyncClient(timeout=cfg["timeout_llm"]) as cli:
                    r = await cli.post(
                        f"{AGNES_BASE}/chat/completions",
                        headers={"Authorization": f"Bearer {key}",
                                 "Content-Type": "application/json"},
                        json={"model": model, "messages": messages,
                              "temperature": temp, "max_tokens": mt})
                if r.status_code == 200:
                    txt = r.json()["choices"][0]["message"]["content"] or ""
                    return txt, model
                POOL.penalize(key, r.status_code)
                erreurs.append(f"{model}:{r.status_code}")
            except Exception as exc:
                erreurs.append(f"{model}:{type(exc).__name__}")
    raise RuntimeError("Agnes injoignable : " + "; ".join(erreurs[-4:]))


async def tts(texte: str, voix: str = VOICE_F) -> str:
    import edge_tts
    name = f"tts_{uuid.uuid4().hex[:12]}.mp3"
    out = TTS_DIR / name
    com = edge_tts.Communicate(texte, voice=voix)
    await com.save(str(out))
    return name


async def image_generate(prompt: str) -> str:
    key = await POOL.next()
    if not key:
        raise RuntimeError("aucune cle disponible")
    async with httpx.AsyncClient(timeout=90) as cli:
        r = await cli.post(
            f"{AGNES_BASE}/images/generations",
            headers={"Authorization": f"Bearer {key}",
                     "Content-Type": "application/json"},
            json={"model": IMAGE_MODEL, "prompt": prompt, "n": 1,
                  "size": "1024x1024"})
    if r.status_code != 200:
        POOL.penalize(key, r.status_code)
        raise RuntimeError(f"image {r.status_code}")
    url = r.json()["data"][0]["url"]
    name = f"img_{int(time.time())}_{uuid.uuid4().hex[:8]}.png"
    async with httpx.AsyncClient(timeout=90) as cli:
        r2 = await cli.get(url)
        r2.raise_for_status()
        (IMG_DIR / name).write_bytes(r2.content)
    return name


# ---------------------------------------------------------------------------
# Chaines de raisonnement (heritage raisonne.py)
# ---------------------------------------------------------------------------

async def chaine_direct(systeme: str, message: str, hist: list[dict]):
    msgs = ([{"role": "system", "content": systeme}] + hist[-10:]
            + [{"role": "user", "content": message}])
    rep, model = await llm(msgs)
    return rep, [f"direct ({model})"]


async def chaine_cot(systeme: str, message: str, hist: list[dict]):
    msgs = ([{"role": "system",
              "content": systeme + "\nReflechis etape par etape, puis donne "
                                   "la reponse apres RÉPONSE :"}] + hist[-10:]
            + [{"role": "user", "content": message}])
    rep, model = await llm(msgs)
    if "RÉPONSE :" in rep:
        rep = rep.split("RÉPONSE :", 1)[1].strip()
    return rep, [f"chain-of-thought ({model})"]


async def chaine_tot(systeme: str, message: str, hist: list[dict]):
    msgs = ([{"role": "system", "content": systeme}] + hist[-6:]
            + [{"role": "user",
                "content": "Propose DEUX reponses tres courtes et differentes "
                           "a : " + message}])
    deux, _ = await llm(msgs)
    juge, model = await llm([
        {"role": "system", "content": "Tu es un juge. Choisis la meilleure "
         "reponse et reecris-la seule, amelioree."},
        {"role": "user", "content": f"Question : {message}\n\nA : {deux[:800]}"
         "\n\nDonne uniquement la reponse gagnante."}])
    return juge, [f"tree-of-thought : 2 branches + juge ({model})"]


async def chaine_reflexion(systeme: str, message: str, hist: list[dict]):
    msgs = ([{"role": "system", "content": systeme}] + hist[-6:]
            + [{"role": "user", "content": message}])
    brouillon, _ = await llm(msgs)
    final, model = await llm([
        {"role": "system", "content": systeme + "\nTu relis un brouillon : "
         "corrige les erreurs, les angles morts, resserre. Rends la version "
         "finale seule, sans commenter la relecture."},
        {"role": "user", "content": f"Question : {message}\n\nBrouillon : "
         f"{brouillon}\n\nVersion finale :"}])
    return final, [f"reflexion : brouillon -> controle -> final ({model})"]


async def chaine_debate(systeme: str, message: str, hist: list[dict]):
    pour, _ = await llm([
        {"role": "system", "content": systeme},
        {"role": "user", "content": f"Defends en 5 points : {message}"}])
    contre, _ = await llm([
        {"role": "system", "content": systeme},
        {"role": "user", "content": f"Critique en 5 points : {message}"}])
    juge, model = await llm([
        {"role": "system", "content": systeme + "\nTu arbitres un debat."},
        {"role": "user", "content": f"Sujet : {message}\nPOUR : {pour[:700]}\n"
         f"CONTRE : {contre[:700]}\nSynthese decisionnelle finale :"}])
    return juge, [f"debat : pour -> contre -> arbitre ({model})"]


async def chaine_socratic(systeme: str, message: str, hist: list[dict]):
    qs, _ = await llm([
        {"role": "system", "content": systeme},
        {"role": "user",
         "content": f"Pose les 3 questions socratiques essentielles sur : "
                    f"{message}"}])
    repons, model = await llm([
        {"role": "system", "content": systeme},
        {"role": "user",
         "content": f"Reponds a ces questions puis synthetise : {qs}"}])
    return repons, [f"socratique : 3 questions -> synthese ({model})"]


async def chaine_plan(systeme: str, message: str, hist: list[dict]):
    plan, _ = await llm([
        {"role": "system", "content": systeme},
        {"role": "user", "content": f"Fais un plan numerote pour : {message}"}])
    exec_, model = await llm([
        {"role": "system", "content": systeme},
        {"role": "user", "content": f"Execute ce plan concretement :\n{plan}\n"
         f"Demande initiale : {message}"}])
    return exec_, [f"plan -> execution ({model})"]


CHAINS = {
    "direct": chaine_direct,
    "cot": chaine_cot,
    "tot": chaine_tot,
    "reflexion": chaine_reflexion,
    "debate": chaine_debate,
    "socratic": chaine_socratic,
    "plan": chaine_plan,
}


# ---------------------------------------------------------------------------
# Systeme d'outils (plugins) — tool.json + tool.py avec register(ctx)
# ---------------------------------------------------------------------------

TOOLS_INTERDITS = {"os", "sys", "subprocess", "shutil", "socket", "ctypes",
                   "importlib", "pathlib", "requests", "urllib", "webbrowser",
                   "signal", "multiprocessing"}

_loaded: dict[str, dict] = {}


def _tool_manifest(pid: str) -> dict:
    p = TOOLS_DIR / pid / "tool.json"
    if not p.exists():
        return {}
    return jload(p, {})


def _validate_tool(code: str) -> tuple[bool, str]:
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return False, f"syntaxe : {exc}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in TOOLS_INTERDITS:
                    return False, f"import interdit : {a.name}"
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in TOOLS_INTERDITS:
                return False, f"import interdit : {node.module}"
    if "def register(" not in code:
        return False, "fonction register(ctx) absente"
    return True, ""


class ToolCtx:
    def profil(self) -> dict:
        return profil_get()

    def config(self) -> dict:
        return config_get()

    async def llm(self, messages, temperature=None):
        rep, _model = await llm(messages, temperature)
        return rep

    async def next_key(self):
        return await POOL.next()

    def enabled(self, pid: str) -> bool:
        return pid in config_get().get("outils_actifs", {})

    def refuse(self):
        return {"erreur": "outil desactive"}

    def memoire_add(self, contenu, tiroir="outils"):
        memoire_add(contenu, tiroir)

    def base(self) -> Path:
        return BASE


def _register_tool(pid: str) -> tuple[bool, str]:
    d = TOOLS_DIR / pid
    if not (d / "tool.py").exists():
        return False, "tool.py absent"
    ok, err = _validate_tool(tload(d / "tool.py"))
    if not ok:
        return False, err
    spec = importlib.util.spec_from_file_location(f"melanchon_tool_{pid}",
                                                  d / "tool.py")
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
        routes = mod.register(ToolCtx()) or {}
    except Exception as exc:
        return False, f"register : {type(exc).__name__}: {exc}"
    _loaded[pid] = {"routes": routes, "manifest": _tool_manifest(pid)}
    return True, ""


def load_tools() -> dict:
    cfg = config_get()
    actifs = cfg.get("outils_actifs", {})
    resultats = {}
    for d in sorted(TOOLS_DIR.iterdir()):
        if not d.is_dir() or not (d / "tool.json").exists():
            continue
        pid = d.name
        if pid in actifs:
            ok, err = _register_tool(pid)
            resultats[pid] = {"charge": ok, "erreur": "" if ok else err}
        else:
            _loaded.pop(pid, None)
            resultats[pid] = {"charge": False, "erreur": ""}
    return resultats


TOOLS_CREATE_PROMPT = """Tu generes un outil MELANCHON. Reponds UNIQUEMENT avec :
```json
{"id": "mon_id", "nom": "...", "emoji": "🧩", "description": "...", "route": "run"}
```
puis
```python
import json
import httpx

def register(ctx):
    async def run(corps: dict):
        ...        # corps["..."] = parametres passes au POST
        return {"...": "..."}   # TOUJOURS un dict

    return {"run": run}
```
CONTRAT EXACT (ne jamais en devier) :
- `await ctx.llm([{...messages...}])` RENVOIE UNE STRING : le texte de la
  reponse directement. Ecrire `texte = await ctx.llm([...])` et utiliser
  `texte` tel quel. JAMAIS `reponse[0]["content"]` ni `reponse["..."]`.
- `await ctx.next_key()` renvoie une string de cle API Agnes (header
  Authorization: Bearer <cle>), base : https://apihub.agnes-ai.com/v1.
- `ctx.profil()` renvoie un dict du profil utilisateur.
- `ctx.memoire_add(texte, "tiroir")` archive dans la memoire.
- La fonction route est `async`, recoit le corps JSON du POST et renvoie
  TOUJOURS un dict (mets "erreur": "..." si parametre manquant).
Imports autorises UNIQUEMENT : json, re, asyncio, httpx, base64, math,
random, datetime, xml.etree.ElementTree.
Interdits : os, sys, subprocess, socket, pathlib, requests, urllib."""


# ---------------------------------------------------------------------------
# Editeur de code — whitelist, sauvegarde, backups, rollback
# ---------------------------------------------------------------------------

CODE_SKIP = {"data", "tts", "images", "venv", "arsenal", "__pycache__",
             "tools", ".git"}
CODE_EXT = {".py", ".html", ".json", ".css", ".js", ".bat", ".md", ".txt"}


def _code_files() -> list[str]:
    out: list[str] = []
    for p in sorted(CODE_DIR.rglob("*")):
        if len(out) > 300:
            break
        if p.is_file() and p.suffix.lower() in CODE_EXT:
            if p.name == "api_keys.txt":
                continue
            rel = p.relative_to(CODE_DIR)
            if any(part in CODE_SKIP for part in rel.parts):
                continue
            out.append(str(rel))
    return out


def _safe_code_path(rel: str) -> Path:
    if Path(rel).name == "api_keys.txt":
        raise HTTPException(400, "fichier de cles protege")
    p = (CODE_DIR / rel).resolve()
    if p.suffix.lower() not in CODE_EXT:
        raise HTTPException(400, "extension non autorisee")
    try:
        p.relative_to(CODE_DIR.resolve())
    except ValueError:
        raise HTTPException(400, "chemin hors du projet")
    if any(part in CODE_SKIP for part in p.relative_to(CODE_DIR).parts):
        raise HTTPException(400, "dossier protege")
    return p


# ---------------------------------------------------------------------------
# Arsenal — depots GitHub fiables (forkables) pour la puissance universelle
# ---------------------------------------------------------------------------

ARSENAL: list[dict] = [
    {"id": "fastapi", "nom": "FastAPI",
     "url": "https://github.com/fastapi/fastapi",
     "role": "le squelette de MELANCHON lui-meme — API web async"},
    {"id": "autogen", "nom": "AutoGen (Microsoft)",
     "url": "https://github.com/microsoft/autogen",
     "role": "multi-agents qui dialoguent et collaborent"},
    {"id": "crewai", "nom": "CrewAI",
     "url": "https://github.com/crewAIInc/crewAI",
     "role": "equipes d agents avec roles et objectifs"},
    {"id": "langgraph", "nom": "LangGraph",
     "url": "https://github.com/langchain-ai/langgraph",
     "role": "graphes d etats pour agents (boucles, reflexion)"},
    {"id": "faster-whisper", "nom": "faster-whisper",
     "url": "https://github.com/SYSTRAN/faster-whisper",
     "role": "voix -> texte local (oreille hors ligne)"},
    {"id": "edge-tts", "nom": "edge-tts",
     "url": "https://github.com/rany2/edge-tts",
     "role": "texte -> voix francaise (gorge)"},
    {"id": "chartjs", "nom": "Chart.js",
     "url": "https://github.com/chartjs/Chart.js",
     "role": "graphiques dans l interface"},
    {"id": "tailwind", "nom": "Tailwind CSS",
     "url": "https://github.com/tailwindlabs/tailwindcss",
     "role": "design d interface"},
    {"id": "awesome-ai-agents", "nom": "awesome-ai-agents",
     "url": "https://github.com/e2b-dev/awesome-ai-agents",
     "role": "annuaire vivant d agents a forker"},
    {"id": "gpt-engineer", "nom": "gpt-engineer",
     "url": "https://github.com/AntonOsika/gpt-engineer",
     "role": "generer des projets entiers de code avec un LLM"},
    {"id": "open-interpreter", "nom": "Open Interpreter",
     "url": "https://github.com/openinterpreter/open-interpreter",
     "role": "laisser l IA executer du code sur la machine"},
    {"id": "aider", "nom": "Aider",
     "url": "https://github.com/Aider-AI/aider",
     "role": "IA qui modifie un depot git existant (auto-programmation)"},
]


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

app = FastAPI(title="MELANCHON")


class SetupIn(BaseModel):
    profil: dict = {}
    cles: str = ""


class ChatIn(BaseModel):
    message: str
    persona: str = "noyau"
    chain: str = "direct"
    history: list[dict] = []


class TtsIn(BaseModel):
    texte: str
    voix: str = VOICE_F


class ToolCreateIn(BaseModel):
    nom: str
    but: str


class CodeSaveIn(BaseModel):
    chemin: str
    contenu: str


class CodeReadIn(BaseModel):
    chemin: str


class ConfigIn(BaseModel):
    patch: dict


class MemoireIn(BaseModel):
    contenu: str
    tiroir: str = "general"
    temps: str = "present"


class ToolToggleIn(BaseModel):
    actif: bool


class ArsenalCloneIn(BaseModel):
    id: str


@app.get("/")
async def home() -> FileResponse:
    return FileResponse(BASE / "index.html")


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True, "keys": POOL.count(), "noyau": "melanchon",
            "rpm_reel": POOL.rpm_reel()}


@app.get("/api/state")
async def state() -> dict:
    cfg = config_get()
    prof = profil_get()
    setup_done = bool(prof.get("appel")) and POOL.count() > 0
    return {"ok": True, "keys": POOL.count(), "setup_done": setup_done,
            "profil": prof, "config": cfg,
            "capacites": cfg["capacites"],
            "personas": {k: {"nom": v["nom"], "emoji": v["emoji"]}
                         for k, v in personas_all().items()},
            "outils": load_tools(),
            "champs_profil": PROFIL_CHAMPS}


@app.post("/api/setup")
async def setup(body: SetupIn) -> dict:
    if body.cles.strip():
        cles = [l.strip() for l in body.cles.splitlines()
                if l.strip() and len(l.strip()) > 10]
        tsave(KEYS_FILE, "\n".join(cles) + "\n")
    prof = profil_get()
    for champ in PROFIL_CHAMPS:
        if champ in body.profil:
            prof[champ] = str(body.profil[champ])[:600]
    jsave(PROFIL_FILE, prof)
    n = POOL.load()
    return {"ok": True, "keys": n, "profil": prof,
            "setup_done": bool(prof.get("appel")) and n > 0}


@app.post("/api/keys/test")
async def keys_test() -> dict:
    async def sonde(entry):
        try:
            async with httpx.AsyncClient(timeout=20) as cli:
                r = await cli.post(
                    f"{AGNES_BASE}/chat/completions",
                    headers={"Authorization": f"Bearer {entry['key']}"},
                    json={"model": MODELS[0], "max_tokens": 5,
                          "messages": [{"role": "user", "content": "ping"}]})
            return {"statut": r.status_code, "ok": r.status_code == 200}
        except Exception as exc:
            return {"statut": 0, "ok": False, "erreur": type(exc).__name__}

    taches = [sonde(e) for e in list(POOL.keys) if e["ok"]]
    resultats = await asyncio.gather(*taches)
    vivantes = sum(1 for r in resultats if r["ok"])
    return {"total": len(POOL.keys), "testees": len(taches),
            "vivantes": vivantes, "details": resultats}


@app.post("/api/setup/generate")
async def setup_generate() -> dict:
    prof = profil_get()
    if not any(prof.values()):
        raise HTTPException(400, "remplis d abord le formulaire de profil")
    caps = config_get()["capacites"]
    caps_txt = ", ".join(f"{k} ({v['etat']})" for k, v in caps.items())
    prompt = (
        f"Profil utilisateur :\n{profil_systeme()}\n\n"
        f"Capacites Agnes : {caps_txt}.\n\n"
        "Cree le persona IA PARFAIT pour cet utilisateur. Reponds UNIQUEMENT "
        "avec un JSON valide (aucun texte autour) :\n"
        '{"nom": "...", "emoji": "un seul emoji", "voix": "femme ou homme", '
        '"systeme": "system prompt en francais, 120 mots max, taille sur '
        'mesure pour ce profil", "outils": ["image" ou "sources" ou "radio"]}\n'
        "Le systeme doit utiliser le prenom d appel et servir ses buts de "
        "monetisation et d humanite.")
    raw, model = await llm([{"role": "user", "content": prompt}], temperature=0.8)
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise HTTPException(500, f"l IA n a pas produit de JSON : {raw[:200]}")
    try:
        pers = json.loads(m.group(0))
    except Exception as exc:
        raise HTTPException(500, f"JSON invalide : {exc}")
    pers["voix"] = (VOICE_F
                    if str(pers.get("voix", "")).lower().startswith("f")
                    else VOICE_M)
    pers.setdefault("nom", "Dediee")
    pers.setdefault("emoji", "💫")
    pers.setdefault("systeme", "Tu es l IA personnelle dediee de l utilisateur.")
    jsave(PERSONAS_FILE, pers)
    cfg = config_get()
    actifs = cfg.setdefault("outils_actifs", {})
    actives = []
    for outil in pers.get("outils", []):
        oid = str(outil).lower()
        if oid in ("image", "sources", "radio"):
            actifs[oid] = True
            actives.append(oid)
    config_set({"outils_actifs": actifs})
    for oid in actives:
        _register_tool(oid)
    memoire_add(f"Naissance du persona dedie « {pers['nom']} » pour "
                f"{prof.get('appel', '?')}", tiroir="naissance", temps="futur")
    return {"ok": True, "persona": pers, "outils_actives": actives,
            "model": model}


@app.post("/api/chat")
async def chat(body: ChatIn) -> dict:
    pers = persona_by_name(body.persona)
    systeme = pers.get("systeme", "")
    ps = profil_systeme()
    if ps:
        systeme = systeme + "\n\n" + ps
    caps = config_get()["capacites"]
    systeme += ("\n\nTES CAPACITES REELLES (Agnes gratuit) : "
                + ", ".join(f"{k}={v['etat']}" for k, v in caps.items())
                + ". Tes outils actifs repondent sur /api/tools/<id>/<route>.")
    fn = CHAINS.get(body.chain, chaine_direct)
    try:
        rep, steps = await fn(systeme, body.message, body.history)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc))
    memoire_add(f"[{pers['nom']}] {body.message[:300]} -> {rep[:600]}",
                tiroir="chat")
    audio = None
    try:
        name = await tts(rep[:900], pers.get("voix", VOICE_F))
        audio = f"/tts/{name}"
    except Exception as exc:
        log.warning("tts : %s", exc)
    return {"reply": rep, "steps": steps, "audio": audio,
            "persona": pers["nom"], "rpm_reel": POOL.rpm_reel()}


@app.post("/api/tts")
async def tts_route(body: TtsIn) -> dict:
    try:
        name = await tts(body.texte[:1500], body.voix)
    except Exception as exc:
        raise HTTPException(500, f"tts : {exc}")
    return {"url": f"/tts/{name}"}


@app.get("/tts/{name}")
async def tts_file(name: str) -> FileResponse:
    if "/" in name or ".." in name:
        raise HTTPException(400)
    return FileResponse(TTS_DIR / name)


@app.get("/images/{name}")
async def image_file(name: str) -> FileResponse:
    if "/" in name or ".." in name:
        raise HTTPException(400)
    return FileResponse(IMG_DIR / name)


# --- sondes capacites -------------------------------------------------------

@app.post("/api/probe/rpm")
async def probe_rpm() -> dict:
    debut = time.time()
    n = 0
    for _ in range(3):
        try:
            key = await POOL.next()
            if not key:
                break
            async with httpx.AsyncClient(timeout=30) as cli:
                r = await cli.post(
                    f"{AGNES_BASE}/chat/completions",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"model": MODELS[0], "max_tokens": 1,
                          "messages": [{"role": "user", "content": "1"}]})
            if r.status_code == 200:
                n += 1
            else:
                POOL.penalize(key, r.status_code)
        except Exception:
            pass
    duree = max(0.001, time.time() - debut)
    rpm = int(3 / duree * 60 * max(1, POOL.count()))
    cfg = config_get()
    cfg["capacites"]["txt2txt"]["rpm"] = rpm
    config_set({"capacites": cfg["capacites"]})
    return {"ok": n == 3, "appels": n, "duree_s": round(duree, 1),
            "rpm_estime": rpm}


@app.post("/api/probe/img2txt")
async def probe_img2txt() -> dict:
    key = await POOL.next()
    if not key:
        raise HTTPException(503, "aucune cle")
    uri = "data:image/png;base64," + TINY_PNG
    try:
        async with httpx.AsyncClient(timeout=40) as cli:
            r = await cli.post(
                f"{AGNES_BASE}/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={"model": MODELS[0], "max_tokens": 50, "messages": [{
                    "role": "user", "content": [
                        {"type": "text", "text": "Decris cette image."},
                        {"type": "image_url", "image_url": {"url": uri}}]}]})
    except Exception as exc:
        return {"ok": False, "erreur": type(exc).__name__}
    ok = r.status_code == 200
    desc = r.json()["choices"][0]["message"]["content"] if ok else ""
    return {"ok": ok, "statut": r.status_code, "extrait": desc[:200]}


@app.post("/api/probe/img2img")
async def probe_img2img() -> dict:
    key = await POOL.next()
    if not key:
        raise HTTPException(503, "aucune cle")
    img_bytes = base64.b64decode(TINY_PNG)
    etat = {"ok": False, "statut": 0, "endpoint": ""}
    for ep in ("/images/edits", "/images/variations"):
        try:
            async with httpx.AsyncClient(timeout=90) as cli:
                r = await cli.post(
                    f"{AGNES_BASE}{ep}",
                    headers={"Authorization": f"Bearer {key}"},
                    files={"image": ("t.png", img_bytes, "image/png")},
                    data={"model": IMAGE_MODEL, "prompt": "rendu bleu"})
            etat["statut"] = r.status_code
            etat["endpoint"] = ep
            if r.status_code == 200:
                etat["ok"] = True
                break
        except Exception as exc:
            etat["erreur"] = type(exc).__name__
    cfg = config_get()
    cfg["capacites"]["img2img"] = {
        "etat": "confirme" if etat["ok"] else "indisponible",
        "rpm": 10 if etat["ok"] else 0}
    config_set({"capacites": cfg["capacites"]})
    return etat


@app.post("/api/probe/video")
async def probe_video() -> dict:
    key = await POOL.next()
    if not key:
        raise HTTPException(503, "aucune cle")
    etat = {"ok": False, "statut": 0, "endpoint": ""}
    for ep in ("/video/generations", "/videos/generations"):
        try:
            async with httpx.AsyncClient(timeout=60) as cli:
                r = await cli.post(
                    f"{AGNES_BASE}{ep}",
                    headers={"Authorization": f"Bearer {key}",
                             "Content-Type": "application/json"},
                    json={"model": "agnes-video-2.5-flash",
                          "prompt": "une bougie qui vacille", "n": 1})
            etat["statut"] = r.status_code
            etat["endpoint"] = ep
            if r.status_code == 200:
                etat["ok"] = True
                break
        except Exception as exc:
            etat["erreur"] = type(exc).__name__
    cfg = config_get()
    cfg["capacites"]["video"] = {
        "etat": "confirme" if etat["ok"] else "indisponible",
        "rpm": 5 if etat["ok"] else 0}
    config_set({"capacites": cfg["capacites"]})
    return etat


# --- outils -----------------------------------------------------------------

@app.get("/api/tools")
async def tools_list() -> dict:
    out: dict = {}
    cfg = config_get()
    for d in sorted(TOOLS_DIR.iterdir()):
        if not d.is_dir() or not (d / "tool.json").exists():
            continue
        pid = d.name
        man = _tool_manifest(pid)
        out[pid] = {"nom": man.get("nom", pid),
                    "emoji": man.get("emoji", "🧩"),
                    "description": man.get("description", ""),
                    "charge": pid in _loaded,
                    "actif": pid in cfg.get("outils_actifs", {})}
    return {"outils": out}


@app.post("/api/tools/{pid}/toggle")
async def tools_toggle(pid: str, body: ToolToggleIn) -> dict:
    if not (TOOLS_DIR / pid / "tool.json").exists():
        raise HTTPException(404, "outil inconnu")
    cfg = config_get()
    actifs = cfg.setdefault("outils_actifs", {})
    if body.actif:
        actifs[pid] = True
        config_set({"outils_actifs": actifs})
        ok, err = _register_tool(pid)
        if not ok:
            actifs.pop(pid, None)
            config_set({"outils_actifs": actifs})
            raise HTTPException(400, f"chargement impossible : {err}")
    else:
        actifs.pop(pid, None)
        _loaded.pop(pid, None)
        config_set({"outils_actifs": actifs})
    return {"ok": True, "actif": body.actif}


@app.post("/api/tools/{pid}/{route}")
async def tools_call(pid: str, route: str, corps: dict = None) -> JSONResponse:
    info = _loaded.get(pid)
    if not info:
        raise HTTPException(403, f"outil {pid} desactive ou non charge")
    fn = info["routes"].get(route) or info["routes"].get(route.upper())
    if not fn:
        raise HTTPException(404, f"route {route} inconnue")
    try:
        res = await fn(corps or {})
    except Exception as exc:
        raise HTTPException(500, f"{type(exc).__name__}: {exc}")
    return JSONResponse(res)


@app.post("/api/tools/create")
async def tools_create(body: ToolCreateIn) -> dict:
    prof = profil_get()
    prompt = (TOOLS_CREATE_PROMPT + f"\n\nNom voulu : {body.nom}\n"
              f"But : {body.but}\nProfil utilisateur : "
              f"{json.dumps(prof, ensure_ascii=False)[:600]}")
    raw, _model = await llm([{"role": "user", "content": prompt}],
                            temperature=0.4)
    jm = re.search(r"```json\s*(\{.*?\})\s*```", raw, re.S)
    pm = re.search(r"```python\s*(.*?)```", raw, re.S)
    if not jm or not pm:
        raise HTTPException(500, "l IA n a pas produit les deux blocs attendus")
    try:
        man = json.loads(jm.group(1))
    except Exception as exc:
        raise HTTPException(500, f"manifest invalide : {exc}")
    pid = re.sub(r"[^a-z0-9_]", "_",
                 str(man.get("id", body.nom)).lower())[:24]
    if not pid or (TOOLS_DIR / pid).exists():
        pid = f"{pid or 'outil'}_{uuid.uuid4().hex[:4]}"
    d = TOOLS_DIR / pid
    d.mkdir(parents=True, exist_ok=True)
    jsave(d / "tool.json", {"id": pid, "nom": man.get("nom", body.nom),
                            "emoji": man.get("emoji", "🧩"),
                            "description": man.get("description", body.but),
                            "version": "1.0",
                            "route": man.get("route", "run")})
    tsave(d / "tool.py", pm.group(1))
    ok, err = _validate_tool(pm.group(1))
    if not ok:
        raise HTTPException(400, f"code refuse : {err}")
    cfg = config_get()
    cfg.setdefault("outils_actifs", {})[pid] = True
    config_set({"outils_actifs": cfg["outils_actifs"]})
    ok2, err2 = _register_tool(pid)
    if not ok2:
        return {"ok": False, "id": pid, "erreur": err2,
                "note": "fichiers crees — corrige le code dans l onglet Code"}
    fumee = {"ok": True, "id": pid, "manifest": man, "auto_test": "non teste"}
    try:
        fn = _loaded[pid]["routes"].get(man.get("route", "run"))
        if fn:
            res = await fn({})
            fumee["auto_test"] = ("repond" if isinstance(res, dict)
                                  else "reponse non dict")
    except Exception as exc:
        fumee["auto_test"] = f"plante a vide : {type(exc).__name__}: {exc}"
    return fumee


# --- editeur de code ---------------------------------------------------------

@app.get("/api/code")
async def code_list() -> dict:
    return {"fichiers": _code_files()}


@app.post("/api/code/read")
async def code_read(body: CodeReadIn) -> dict:
    p = _safe_code_path(body.chemin)
    return {"chemin": body.chemin, "contenu": tload(p), "existe": p.exists()}


@app.post("/api/code/save")
async def code_save(body: CodeSaveIn) -> dict:
    p = _safe_code_path(body.chemin)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    if p.exists():
        (BACKUP_DIR / f"{stamp}.{p.name}.bak").write_bytes(p.read_bytes())
    tsave(p, body.contenu)
    relance = p.suffix == ".py"
    return {"ok": True, "backup": f"{stamp}.{p.name}.bak",
            "relance": ("OUI — ferme la fenetre noire puis relance lfi.bat : "
                        "le code Python ne se recharge pas tout seul."
                        if relance else
                        "NON — recharge juste la page (F5) : c est du web.")}


@app.post("/api/code/rollback")
async def code_rollback(body: CodeReadIn) -> dict:
    p = _safe_code_path(body.chemin)
    cands = sorted(BACKUP_DIR.glob(f"*.{p.name}.bak"))
    if not cands:
        raise HTTPException(404, "aucun backup pour ce fichier")
    src = cands[-1]
    tsave(p, tload(src))
    return {"ok": True, "restaure_depuis": src.name}


# --- arsenal ------------------------------------------------------------------

@app.get("/api/arsenal")
async def arsenal_list() -> dict:
    cfg = config_get()
    clones = cfg.get("arsenal_clones", {})
    return {"depots": [{**d, "clone": clones.get(d["id"])} for d in ARSENAL]}


@app.post("/api/arsenal/clone")
async def arsenal_clone(body: ArsenalCloneIn) -> dict:
    dep = next((d for d in ARSENAL if d["id"] == body.id), None)
    if not dep:
        raise HTTPException(404, "depot inconnu")
    dest = BASE / "arsenal" / dep["id"]
    if dest.exists():
        return {"ok": True, "deja": True, "chemin": str(dest)}
    proc = await asyncio.to_thread(
        lambda: subprocess.run(
            ["git", "clone", "--depth", "1", dep["url"], str(dest)],
            capture_output=True, text=True, timeout=300))
    if proc.returncode != 0:
        raise HTTPException(500, f"git : {proc.stderr[-300:]}")
    cfg = config_get()
    cfg.setdefault("arsenal_clones", {})[dep["id"]] = time.strftime(
        "%Y-%m-%d %H:%M")
    config_set({"arsenal_clones": cfg["arsenal_clones"]})
    memoire_add(f"Arsenal : {dep['nom']} clone dans arsenal/{dep['id']}",
                tiroir="arsenal")
    return {"ok": True, "chemin": str(dest)}


# --- config / admin -----------------------------------------------------------

@app.post("/api/config")
async def config_route(body: ConfigIn) -> dict:
    return {"ok": True, "config": config_set(body.patch)}


@app.get("/api/config")
async def config_get_route() -> dict:
    return {"ok": True, "config": config_get()}


# --- memoire --------------------------------------------------------------------

@app.get("/api/memoire")
async def memoire_route(q: str = "") -> dict:
    if q:
        return {"resultats": memoire_search(q)}
    con = _db()
    rows = con.execute(
        "SELECT id, temps, tiroir, contenu, horodatage FROM memoire "
        "ORDER BY id DESC LIMIT 100").fetchall()
    con.close()
    return {"resultats": [{"id": r[0], "temps": r[1], "tiroir": r[2],
                           "contenu": r[3], "horodatage": r[4]}
                          for r in rows],
            "stats": memoire_stats()}


@app.post("/api/memoire")
async def memoire_add_route(body: MemoireIn) -> dict:
    memoire_add(body.contenu, body.tiroir, body.temps)
    return {"ok": True}


@app.on_event("startup")
async def startup() -> None:
    n = POOL.load()
    outils = load_tools()
    log.info("MELANCHON pret — http://localhost:8000 — %d cle(s), outils : %s",
             n, {k: v["charge"] for k, v in outils.items()})
