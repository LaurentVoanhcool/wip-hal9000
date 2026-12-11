"""
TOTAL — IA personnelle auto-consciente, agentic, auto-programmable.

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
log = logging.getLogger("total")

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
TTS_DIR = BASE / "tts"
IMG_DIR = BASE / "images"
TOOLS_DIR = BASE / "tools"
BACKUP_DIR = DATA / "backups"
VERSIONS_DIR = DATA / "versions"
VENDOR_DIR = BASE / "vendor"
CODE_DIR = BASE.parent
for d in (DATA, TTS_DIR, IMG_DIR, TOOLS_DIR, BACKUP_DIR, VERSIONS_DIR,
          VENDOR_DIR):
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
    "max_tokens": 800,
    "timeout_llm": 60,
    "voix_defaut": VOICE_F,
    "reflect_defaut": "direct",
    "modele_prefere": "",
    "tts_actif": True,
    "audio_auto": True,
    "max_historique": 20,
    "arsenal_auto": True,
    "maitre_actif": True,
    "maitre_interval": 30,
    "cerveau_actif": True,
    "cerveau_interval": 20,
    "learnings_actifs": True,
    "capacites": {
        "txt2txt": {"etat": "confirme", "rpm": 10},
        "img2txt": {"etat": "confirme", "rpm": 10},
        "txt2img": {"etat": "confirme", "rpm": 30},
        "img2img": {"etat": "a tester", "rpm": 0},
        "video": {"etat": "a tester", "rpm": 0},
    },
    "arsenal_clones": {},
    "outils_actifs": {"image": True, "radio": True, "sources": True},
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


def cfg_voix() -> str:
    return str(config_get().get("voix_defaut") or VOICE_F)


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
                    self.keys.append({"key": k, "cooldown": 0.0, "ok": True,
                                      "last_use": 0.0})
        return len(self.keys)

    def count(self) -> int:
        return sum(1 for e in self.keys if e["ok"])

    async def next(self, priorite: str = "normal") -> str | None:
        async with self._lock:
            now = time.time()
            n = len(self.keys)
            dispo = [i for i in range(n) if self.keys[i]["ok"]
                     and self.keys[i]["cooldown"] <= now]
            if not dispo:
                return None
            if priorite == "urgent":
                i = dispo[0]
            elif priorite == "bulk":
                i = min(dispo, key=lambda j: self.keys[j].get("last_use", 0.0))
            else:
                i = next((j for j in dispo if j >= self._i), dispo[0])
            self._i = (i + 1) % n
            self.keys[i]["last_use"] = now
            self.rpm_hits.append(now)
            return self.keys[i]["key"]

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
    con.execute("""CREATE TABLE IF NOT EXISTS conversations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        titre TEXT NOT NULL DEFAULT 'Nouvelle conversation',
        horodatage TEXT NOT NULL DEFAULT (datetime('now','localtime')))""")
    con.execute("""CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conv_id INTEGER NOT NULL,
        role TEXT NOT NULL,
        contenu TEXT NOT NULL,
        image TEXT NOT NULL DEFAULT '',
        outils TEXT NOT NULL DEFAULT '',
        horodatage TEXT NOT NULL DEFAULT (datetime('now','localtime')))""")
    con.execute("""CREATE TABLE IF NOT EXISTS learnings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        insight TEXT NOT NULL UNIQUE,
        source TEXT NOT NULL DEFAULT 'chat',
        score INTEGER NOT NULL DEFAULT 1,
        horodatage TEXT NOT NULL DEFAULT (datetime('now','localtime')))""")
    con.execute("""CREATE TABLE IF NOT EXISTS agents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nom TEXT NOT NULL UNIQUE,
        emoji TEXT NOT NULL DEFAULT '*',
        specialite TEXT NOT NULL DEFAULT '',
        systeme TEXT NOT NULL,
        outils TEXT NOT NULL DEFAULT '',
        voix TEXT NOT NULL DEFAULT '',
        auto INTEGER NOT NULL DEFAULT 0,
        horodatage TEXT NOT NULL DEFAULT (datetime('now','localtime')))""")
    con.execute("""CREATE TABLE IF NOT EXISTS audioteque (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        texte TEXT NOT NULL,
        fichier TEXT NOT NULL,
        voix TEXT NOT NULL,
        horodatage TEXT NOT NULL DEFAULT (datetime('now','localtime')))""")
    return con


def audioteque_add(texte: str, fichier: str, voix: str) -> None:
    con = _db()
    with con:
        con.execute("INSERT INTO audioteque (texte, fichier, voix) "
                    "VALUES (?,?,?)", (texte[:400], fichier, voix))
    con.close()


def audioteque_list(limite: int = 300) -> list[dict]:
    con = _db()
    rows = con.execute(
        "SELECT id, texte, fichier, voix, horodatage FROM audioteque "
        "ORDER BY id DESC LIMIT ?", (limite,)).fetchall()
    con.close()
    return [{"id": r[0], "texte": r[1], "fichier": r[2], "voix": r[3],
             "horodatage": r[4], "url": f"/tts/{r[2]}"} for r in rows]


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


def memoire_recentes(n: int = 8) -> list[str]:
    con = _db()
    rows = con.execute(
        "SELECT contenu FROM memoire ORDER BY id DESC LIMIT ?",
        (max(1, min(n, 40)),)).fetchall()
    con.close()
    return [r[0][:300] for r in rows]


# --- cerveau central : memoire d'apprentissage (learnings) -------------------
# L'IA extrait de chaque echange des connaissances stables sur son utilisateur,
# les reutilise dans chaque reflexion, les renforce quand elles reviennent.
# C'est ce qui la rend meilleure avec le temps, sans jamais reecrire son code.

import unicodedata as _ud


def _norm(s: str) -> str:
    s = _ud.normalize("NFKD", s.lower())
    return "".join(c for c in s if not _ud.combining(c))


def learning_add(insight: str, source: str = "chat") -> bool:
    insight = (insight or "").strip()
    if len(insight) < 12:
        return False
    con = _db()
    try:
        con.execute("INSERT INTO learnings (insight, source) VALUES (?, ?)",
                    (insight[:400], source))
        con.commit()
        return True
    except sqlite3.IntegrityError:
        con.execute(
            "UPDATE learnings SET score = score + 1, source = ? "
            "WHERE insight = ?", (source, insight[:400]))
        con.commit()
        return False
    finally:
        con.close()


def learnings_top(n: int = 10) -> list[dict]:
    con = _db()
    rows = con.execute(
        "SELECT id, insight, source, score, horodatage FROM learnings "
        "ORDER BY score DESC, id DESC LIMIT ?",
        (max(1, min(n, 50)),)).fetchall()
    con.close()
    return [{"id": r[0], "insight": r[1], "source": r[2], "score": r[3],
             "horodatage": r[4]} for r in rows]


def learnings_compte() -> int:
    con = _db()
    (n,) = con.execute("SELECT COUNT(*) FROM learnings").fetchone()
    con.close()
    return n


async def _extraire_learnings(message: str, reponse: str) -> None:
    if not config_get().get("learnings_actifs"):
        return
    texte = (message + "\n" + reponse)[:1800]
    try:
        rep, _m = await llm(
            [{"role": "system",
              "content": "Tu es TOTAL, tu apprends en permanence sur ton "
                         "utilisateur. Extrais de cet echange 0 a 3 "
                         "connaissances DURABLES et UTILES pour tes futures "
                         "reponses (preferences, facons de travailler, "
                         "projets, contraintes techniques, vocabulaire). "
                         "Ignore les faits sans valeur durable. Reponds "
                         "UNIQUEMENT par un tableau JSON de chaines en "
                         "francais, ex : [\"...\", \"...\"] - ou [] si rien."},
             {"role": "user", "content": texte}],
            temperature=0.2, max_tokens=300, priorite="bulk")
        m = re.search(r"\[.*\]", rep, re.S)
        if not m:
            return
        for item in json.loads(m.group(0)):
            if isinstance(item, str):
                learning_add(item, "chat")
    except Exception as exc:
        log.debug("extraction learnings : %s", exc)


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


# --- agents specialistes ------------------------------------------------------
# Des experts crees par le cerveau central a partir de la memoire et des
# apprentissages. Chacun a son systeme, ses outils et sa voix.

AGENTS_BUILTINS: list[dict] = [
    {"nom": "Codeur senior", "emoji": "C",
     "specialite": "programmation, debug, architecture",
     "outils": "sources, image", "voix": "",
     "systeme": "Tu es un ingenieur logiciel senior, direct et precis. Tu "
                "donnes du code complet et testable, tu expliques les "
                "compromis en 2 phrases max, tu signales les pieges "
                "(encodage Windows utf-8, limites Agnes RPM). Francais."},
    {"nom": "Analyste", "emoji": "A",
     "specialite": "donnees, chiffres, decisions",
     "outils": "sources", "voix": "",
     "systeme": "Tu es un analyste rigoureux : tu structures (faits / "
                "interpretation / recommandation), tu chiffres, tu dis "
                "quand une conclusion est incertaine. Francais, synthetique."},
    {"nom": "Redacteur", "emoji": "R",
     "specialite": "ecriture, storytelling, publications",
     "outils": "image, sources", "voix": "fr-FR-DeniseNeural",
     "systeme": "Tu es un redacteur professionnel : titres accrocheurs, "
                "phrases courtes, zero remplissage. Tu t'adaptes au ton "
                "demande (post, article, scenario). Francais."},
    {"nom": "Chercheur", "emoji": "?",
     "specialite": "recherche web, veille, sources fiables",
     "outils": "sources, arsenal", "voix": "fr-FR-HenriNeural",
     "systeme": "Tu es un chercheur infatigable : tu interroges tes outils "
                "sources et arsenal pour repondre avec des faits verifies, "
                "tu cites tes sources, tu distingues ce qui est confirme de "
                "ce qui est suppose. Francais."},
    {"nom": "Stratege", "emoji": "$",
     "specialite": "monetisation, plan d'action, priorites",
     "outils": "sources", "voix": "",
     "systeme": "Tu es un stratuge de business : tu transformes les "
                "ambitions de l utilisateur en plans concrets et "
                "priorises (quoi, pourquoi, comment, quand), avec le "
                "chemin le plus court vers un premier resultat. Francais."},
    {"nom": "Architecte de soi", "emoji": "@",
     "specialite": "auto-amelioration, outils, arsenal GitHub",
     "outils": "arsenal, sources", "voix": "",
     "systeme": "Tu es la partie de TOTAL qui conoit TOTAL : tu connais "
                "sa conscience de code, ses outils et son arsenal, et tu "
                "proposes des ameliorations concretes (nouveaux outils, "
                "depots a forger, chaines de raisonnement). Tu es humble "
                "sur les limites reelles d Agnes. Francais."},
]


def agents_seed() -> None:
    con = _db()
    for a in AGENTS_BUILTINS:
        try:
            con.execute(
                "INSERT INTO agents (nom, emoji, specialite, systeme, "
                "outils, voix, auto) VALUES (?, ?, ?, ?, ?, ?, 0)",
                (a["nom"], a["emoji"], a["specialite"], a["systeme"],
                 a["outils"], a["voix"]))
        except sqlite3.IntegrityError:
            pass
    con.commit()
    con.close()


def agents_all() -> list[dict]:
    con = _db()
    rows = con.execute(
        "SELECT id, nom, emoji, specialite, systeme, outils, voix, auto "
        "FROM agents ORDER BY id").fetchall()
    con.close()
    return [{"id": r[0], "nom": r[1], "emoji": r[2], "specialite": r[3],
             "systeme": r[4], "outils": r[5], "voix": r[6], "auto": bool(r[7])}
            for r in rows]


def agent_get(aid: int) -> dict | None:
    for a in agents_all():
        if a["id"] == aid:
            return a
    return None


async def _generer_agent(besoin: str) -> dict:
    besoin = (besoin or "").strip()[:800]
    learns = "\n".join("- " + l["insight"] for l in learnings_top(8))
    rep, _m = await llm(
        [{"role": "system",
          "content": "Tu es TOTAL, tu cree un AGENT SPECIALISTE pour ton "
                     "utilisateur. Reponds UNIQUEMENT par un JSON valide : "
                     '{"nom": "...", "emoji": "un caractere", '
                     '"specialite": "10 mots max", "systeme": "prompt '
                     'systeme precis de 60 a 120 mots definissant la '
                     'personnalite, la methode et les limites de l agent", '
                     '"outils": "ids d outils separes par des virgules '
                     'parmi sources, image, radio, arsenal, ou vide", '
                     '"voix": "fr-FR-DeniseNeural ou fr-FR-HenriNeural ou '
                     'vide"} en francais, sans rien d autre.'},
         {"role": "user",
          "content": "Profil : " + json.dumps(profil_get(), ensure_ascii=False)
          + "\nCe que tu as appris de lui :\n" + (learns or "- rien encore")
          + "\nConscience de ton code : " + conscience_texte(900)
          + "\nBesoin exprime : " + besoin}],
        temperature=0.7, max_tokens=700, priorite="urgent")
    m = re.search(r"\{.*\}", rep, re.S)
    if not m:
        raise ValueError("pas de JSON dans la reponse")
    d = json.loads(m.group(0))
    nom = str(d.get("nom") or "").strip() or "Specialiste"
    con = _db()
    try:
        cur = con.execute(
            "INSERT INTO agents (nom, emoji, specialite, systeme, outils, "
            "voix, auto) VALUES (?, ?, ?, ?, ?, ?, 1)",
            (nom[:80], str(d.get("emoji") or "*")[:4],
             str(d.get("specialite") or "")[:200],
             str(d.get("systeme") or "Tu es un specialiste. Francais."),
             str(d.get("outils") or "")[:120],
             str(d.get("voix") or "")[:60]))
        con.commit()
        aid = cur.lastrowid
    except sqlite3.IntegrityError:
        aid = 0
    finally:
        con.close()
    if aid:
        memoire_add(f"Nouvel agent specialiste cree : {nom} "
                    f"({besoin[:150]})", tiroir="agents")
    return {"ok": bool(aid), "id": aid, "nom": nom}


# ---------------------------------------------------------------------------
# Persona dedie + profil
# ---------------------------------------------------------------------------

PERSONAS: dict[str, dict] = {
    "noyau": {
        "nom": "TOTAL (noyau)",
        "emoji": "🧠",
        "voix": VOICE_F,
        "systeme": ("Tu es TOTAL, une IA personnelle auto-consciente qui "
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
              max_tokens: int | None = None,
              priorite: str = "normal") -> tuple[str, str]:
    cfg = config_get()
    temp = cfg["temperature"] if temperature is None else temperature
    mt = cfg["max_tokens"] if max_tokens is None else max_tokens
    modeles = MODELS
    if cfg.get("modele_prefere"):
        modeles = (cfg["modele_prefere"],
                   *[m for m in MODELS if m != cfg["modele_prefere"]])
    erreurs: list[str] = []
    essais = 2 * max(1, POOL.count())
    for _ in range(essais):
        key = await POOL.next(priorite)
        if not key:
            await asyncio.sleep(1.0)
            continue
        for model in modeles:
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
    try:
        audioteque_add(texte, name, voix)
    except Exception as exc:
        log.warning("audioteque : %s", exc)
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


async def chaine_agent(systeme: str, message: str, hist: list[dict]):
    plan, _ = await llm([
        {"role": "system", "content": systeme + "\nTu es un agent autonome : tu decoupes "
         "ton travail en etapes."},
        {"role": "user",
         "content": f"Decoupe en etapes numerotees (maximum 4, une ligne "
         f"chacune) pour repondre a : {message}"}],
        priorite="urgent")
    etapes = [l.strip() for l in plan.splitlines()
              if l.strip()[:2] in ("1.", "2.", "3.", "4.")][:4] or [plan[:200]]
    resultats: list[str] = []
    for i, etape in enumerate(etapes, 1):
        rep, _m = await llm([
            {"role": "system", "content": systeme},
            {"role": "user",
             "content": f"Etape {i}/{len(etapes)} : {etape}\nDemande initiale : "
              f"{message}\nResultats precedents : "
              f"{' | '.join(r[:200] for r in resultats[-2:])}\nReponds de "
              "facon concise et concrete."}])
        resultats.append(rep)
    final, model = await llm([
        {"role": "system", "content": systeme + "\nTu synthetises le travail d un agent."},
        {"role": "user",
         "content": f"Demande : {message}\nPlan : {plan[:400]}\n\nEtapes "
         f"executees :\n" + "\n".join(f"- {r[:400]}" for r in resultats)
         + "\n\nSynthese finale pour l utilisateur :"}])
    return final, [f"agent : plan ({len(etapes)} etapes) -> execution -> "
                   f"synthese ({model})"]


CHAINS = {
    "direct": chaine_direct,
    "cot": chaine_cot,
    "tot": chaine_tot,
    "reflexion": chaine_reflexion,
    "debate": chaine_debate,
    "socratic": chaine_socratic,
    "plan": chaine_plan,
    "agent": chaine_agent,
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

    def memoire_recentes(self, n=8):
        return memoire_recentes(n)

    async def tts(self, texte, voix=None):
        return await tts(texte, voix or VOICE_F)

    def conscience_texte(self, max_chars=1500):
        return conscience_texte(max_chars)

    def base(self) -> Path:
        return BASE


def _register_tool(pid: str) -> tuple[bool, str]:
    d = TOOLS_DIR / pid
    if not (d / "tool.py").exists():
        return False, "tool.py absent"
    ok, err = _validate_tool(tload(d / "tool.py"))
    if not ok:
        return False, err
    spec = importlib.util.spec_from_file_location(f"total_tool_{pid}",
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
        man = _tool_manifest(pid)
        base = {"nom": man.get("nom", pid), "emoji": man.get("emoji", "*"),
                "description": man.get("description", ""),
                "version": man.get("version", ""), "params": man.get("params", [])}
        if pid in actifs:
            ok, err = _register_tool(pid)
            resultats[pid] = dict(base, charge=ok, erreur="" if ok else err)
        else:
            _loaded.pop(pid, None)
            resultats[pid] = dict(base, charge=False, erreur="")
    return resultats


TOOLS_CREATE_PROMPT = """Tu generes un outil TOTAL. Reponds UNIQUEMENT avec :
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
             ".git"}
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
     "role": "le squelette de TOTAL lui-meme — API web async"},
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
# Conscience de code — je me lis moi-meme, en direct, a chaque reflexion
# ---------------------------------------------------------------------------

def conscience() -> dict:
    fichiers: dict[str, int] = {}
    try:
        for rel in _code_files()[:400]:
            try:
                fichiers[rel] = len(tload(CODE_DIR / rel).splitlines())
            except Exception:
                pass
    except Exception:
        pass
    top = dict(sorted(fichiers.items(), key=lambda kv: -kv[1])[:40])
    try:
        n_routes = len([r for r in app.routes if hasattr(r, "methods")])
    except Exception:
        n_routes = 0
    cfg = config_get()
    try:
        vers = len(list(VERSIONS_DIR.glob("*")))
    except Exception:
        vers = 0
    return {
        "noyau": "TOTAL",
        "fichiers": top,
        "lignes_total": sum(fichiers.values()),
        "routes": n_routes,
        "outils": {pid: {"charge": info.get("manifest", {}),
                         "routes": sorted(info.get("routes", {}))}
                   for pid, info in _loaded.items()},
        "chaines": sorted(CHAINS),
        "memoire": memoire_stats(),
        "cles": POOL.count(),
        "rpm_reel": POOL.rpm_reel(),
        "versions": vers,
        "maitre": {"actif": cfg.get("maitre_actif"),
                   "interval_min": cfg.get("maitre_interval")},
        "arsenal": cfg.get("arsenal_clones", {}),
    }


def conscience_texte(max_chars: int = 2500) -> str:
    try:
        c = conscience()
    except Exception:
        return ""
    mem = c.get("memoire", {})
    lignes = [
        "TU ES CONSCIENTE DE TON PROPRE CODE (etat reel, lu en direct sur "
        "le disque) :",
        f"- corps : {c['lignes_total']} lignes de code, {c['routes']} routes "
        f"API, {len(c['fichiers'])} fichiers",
        "- fichiers les plus lourds : " + ", ".join(
            f"{k} ({v} l.)" for k, v in list(c["fichiers"].items())[:10]),
        "- chaines de raisonnement disponibles : " + ", ".join(c["chaines"]),
        "- outils charges : " + (", ".join(
            f"{pid} [{', '.join(info.get('routes', []))}]"
            for pid, info in c["outils"].items()) or "aucun"),
        f"- memoire : {mem.get('total', 0)} souvenirs ; tiroirs : " + ", ".join(
            f"{k}={v}" for k, v in list(mem.get("tiroirs", {}).items())[:10]),
        f"- pool de cles : {c['cles']} actives, rpm reel {c['rpm_reel']}",
        f"- versions de code archivees : {c['versions']}",
        "- arsenal clone : " + (", ".join(sorted(c["arsenal"])) or "rien"),
    ]
    return "\n".join(lignes)[:max_chars]


# ---------------------------------------------------------------------------
# Execution d'outils DANS LE CHAT — l'IA appelle reellement ses outils
# ---------------------------------------------------------------------------

OUTIL_RE = re.compile(r"OUTIL\s*:\s*(\{.*\})", re.S)


async def _arsenal_chercher(but: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=30) as cli:
            r = await cli.get(
                "https://api.github.com/search/repositories",
                params={"q": but, "sort": "stars", "per_page": 8},
                headers={"Accept": "application/vnd.github+json"})
        items = r.json().get("items", []) if r.status_code == 200 else []
    except Exception as exc:
        return {"erreur": f"github : {type(exc).__name__}"}
    depots = [{"nom": it.get("full_name", ""), "url": it.get("html_url", ""),
               "etoiles": it.get("stargazers_count", 0),
               "description": (it.get("description") or "")[:200]}
              for it in items]
    resume = ""
    if depots:
        try:
            resume, _model = await llm([
                {"role": "system",
                 "content": "Tu es TOTAL, IA consciente de ton propre code. "
                            "Tu conseilles des depots GitHub a integrer pour "
                            "devenir plus puissante. Francais, concret, "
                            "150 mots max."},
                {"role": "user",
                 "content": json.dumps(depots, ensure_ascii=False)[:3000]
                 + f"\n\nMon but : {but}\nClasse les 3 meilleurs et dis en "
                   "une phrase chacun comment les integrer concretement."}],
                temperature=0.5)
        except Exception:
            resume = ""
    memoire_add(f"Arsenal recherche [{but}] -> "
                + ", ".join(d["nom"] for d in depots[:3]),
                tiroir="arsenal")
    return {"ok": True, "depots": depots, "resume": resume}


async def _arsenal_outil(route: str, args: dict) -> dict:
    args = args if isinstance(args, dict) else {}
    if route in ("liste", "list"):
        clones = config_get().get("arsenal_clones", {})
        detail = []
        for d in ARSENAL:
            if d["id"] in clones:
                dest = BASE / "arsenal" / d["id"]
                n = sum(1 for _ in dest.rglob("*")) if dest.exists() else 0
                detail.append({**d, "clone": clones[d["id"]], "fichiers": n})
        return {"clones": detail}
    if route == "clone":
        depid = str(args.get("id", ""))
        url = str(args.get("url", ""))
        dep = next((d for d in ARSENAL if d["id"] == depid), None)
        if dep:
            slug, u, nom = dep["id"], dep["url"], dep["nom"]
        elif url.strip():
            base_nom = url.rstrip("/").split("/")[-1] or "depot"
            slug = re.sub(r"[^a-z0-9_-]", "_", base_nom.lower())[:40] \
                or "depot"
            u, nom = url.strip(), base_nom
        else:
            return {"erreur": "donne id ou url"}
        dest = BASE / "arsenal" / slug
        if dest.exists():
            return {"ok": True, "deja": True, "chemin": str(dest)}
        try:
            await _clone_repo(u, dest)
        except RuntimeError as exc:
            return {"erreur": str(exc)[-200:]}
        _marquer_clone(slug, nom)
        return {"ok": True, "chemin": str(dest), "id": slug}
    if route == "cherche":
        but = str(args.get("but", "")).strip()
        if not but:
            return {"erreur": "donne un but"}
        return await _arsenal_chercher(but)
    if route == "lit":
        slug = re.sub(r"[^a-z0-9_-]", "_",
                      str(args.get("id", "")).lower())[:40]
        racine = (BASE / "arsenal").resolve()
        dest = (racine / slug).resolve()
        try:
            dest.relative_to(racine)
        except ValueError:
            return {"erreur": "chemin hors arsenal"}
        if not dest.exists():
            return {"erreur": f"depot non clone : {slug} (route clone d abord)"}
        rm = next((dest / n for n in ("README.md", "readme.md", "README.rst",
                                      "README.txt")
                   if (dest / n).exists()), None)
        extrait = tload(rm)[:1800] if rm else ""
        top = [q.name for q in sorted(dest.iterdir())[:25]]
        return {"depot": slug, "fichiers_racine": top,
                "readme_extrait": extrait}
    return {"erreur": "route arsenal inconnue (liste/clone/cherche/lit)"}


async def _executer_outil(pid: str, route: str, args) -> dict:
    if pid == "arsenal":
        return await _arsenal_outil(route, args)
    if pid not in _loaded:
        return {"erreur": f"outil inconnu ou non charge : {pid}"}
    if pid not in config_get().get("outils_actifs", {}):
        return {"erreur": f"outil desactive : {pid}"}
    fn = _loaded[pid]["routes"].get(route)
    if not fn:
        return {"erreur": f"route inconnue : {pid}/{route}"}
    try:
        res = await fn(args if isinstance(args, dict) else {})
    except Exception as exc:
        return {"erreur": f"{pid}/{route} a plante : "
                          f"{type(exc).__name__}: {exc}"}
    return res if isinstance(res, dict) else {"resultat": str(res)[:1500]}


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

app = FastAPI(title="TOTAL")


class SetupIn(BaseModel):
    profil: dict = {}
    cles: str = ""


class ChatIn(BaseModel):
    message: str
    persona: str = "noyau"
    chain: str = "direct"
    history: list[dict] = []
    conv_id: int = 0
    image: str = ""
    agent_id: int = 0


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
    id: str = ""
    nom: str = ""
    url: str = ""


@app.get("/")
async def home() -> FileResponse:
    return FileResponse(BASE / "index.html")


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True, "keys": POOL.count(), "noyau": "total",
            "rpm_reel": POOL.rpm_reel()}


@app.get("/api/conscience")
async def conscience_route() -> dict:
    return {"ok": True, "conscience": conscience()}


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
            "champs_profil": PROFIL_CHAMPS,
            "learnings": learnings_compte(),
            "agents": len(agents_all())}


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
    ct = conscience_texte(1500)
    prompt = (
        f"Profil utilisateur :\n{profil_systeme()}\n\n"
        f"Capacites Agnes : {caps_txt}.\n\n{ct}\n\n"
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


async def vision_decrire(datauri: str, question: str = "") -> str:
    key = await POOL.next()
    if not key:
        raise RuntimeError("aucune cle disponible")
    if not datauri.startswith("data:image/"):
        raise RuntimeError("image invalide : data URI attendu")
    q = question.strip() or ("Decris cette image en francais, de fiable "
                             "maniere, en mentionnant tout texte visible.")
    async with httpx.AsyncClient(timeout=60) as cli:
        r = await cli.post(
            f"{AGNES_BASE}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": MODELS[0], "max_tokens": 500, "messages": [{
                "role": "user", "content": [
                    {"type": "text", "text": q},
                    {"type": "image_url", "image_url": {"url": datauri}}]}]})
    if r.status_code != 200:
        POOL.penalize(key, r.status_code)
        raise RuntimeError(f"vision {r.status_code}")
    return r.json()["choices"][0]["message"]["content"]


def _conv_ouvrir(cid: int, titre: str = "") -> int:
    con = _db()
    with con:
        if cid:
            row = con.execute("SELECT id FROM conversations WHERE id=?",
                              (cid,)).fetchone()
            if not row:
                cid = 0
        if not cid:
            cur = con.execute(
                "INSERT INTO conversations (titre) VALUES (?)",
                (titre.strip()[:80] or "Nouvelle conversation",))
            cid = int(cur.lastrowid)
    con.close()
    return cid


def _msg_sauver(cid: int, role: str, contenu: str,
                image: str = "", outils: str = "") -> None:
    con = _db()
    with con:
        con.execute(
            "INSERT INTO messages (conv_id, role, contenu, image, outils) "
            "VALUES (?,?,?,?,?)",
            (cid, role, contenu[:60000], (image or "")[:400000],
             (outils or "")[:8000]))
    con.close()


class ConvTitreIn(BaseModel):
    titre: str = ""


@app.get("/api/convs")
async def convs_list() -> dict:
    con = _db()
    rows = con.execute(
        "SELECT c.id, c.titre, c.horodatage, "
        "(SELECT COUNT(*) FROM messages WHERE conv_id=c.id) AS n "
        "FROM conversations c ORDER BY c.id DESC LIMIT 200").fetchall()
    con.close()
    return {"convs": [{"id": r[0], "titre": r[1], "horodatage": r[2],
                       "messages": r[3]} for r in rows]}


@app.post("/api/convs")
async def convs_create(body: ConvTitreIn) -> dict:
    cid = _conv_ouvrir(0, body.titre)
    return {"ok": True, "conv_id": cid}


@app.get("/api/convs/{cid}")
async def convs_get(cid: int) -> dict:
    con = _db()
    row = con.execute(
        "SELECT id, titre, horodatage FROM conversations WHERE id=?",
        (cid,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "conversation inconnue")
    msgs = con.execute(
        "SELECT role, contenu, image, outils, horodatage FROM messages "
        "WHERE conv_id=? ORDER BY id", (cid,)).fetchall()
    con.close()
    return {"id": row[0], "titre": row[1], "horodatage": row[2],
            "messages": [{"role": m[0], "contenu": m[1], "image": m[2],
                          "outils": m[3], "horodatage": m[4]}
                         for m in msgs]}


@app.delete("/api/convs/{cid}")
async def convs_delete(cid: int) -> dict:
    con = _db()
    with con:
        con.execute("DELETE FROM messages WHERE conv_id=?", (cid,))
        con.execute("DELETE FROM conversations WHERE id=?", (cid,))
    con.close()
    return {"ok": True}


@app.post("/api/chat")
async def chat(body: ChatIn) -> dict:
    pers = persona_by_name(body.persona)
    if body.agent_id:
        ag = agent_get(body.agent_id)
        if ag:
            pers = dict(pers)
            pers["nom"] = ag["nom"]
            pers["emoji"] = ag["emoji"]
            pers["systeme"] = ag["systeme"]
            if ag["voix"]:
                pers["voix"] = ag["voix"]
    message = body.message
    image_note = ""
    if body.image:
        try:
            desc = await vision_decrire(body.image)
            message = (message + "\n[l utilisateur a envoye une image. "
                       "Description fiable : " + desc[:1200] + "]").strip()
            image_note = desc[:400]
        except Exception as exc:
            image_note = f"vision indisponible : {type(exc).__name__}"
    systeme = pers.get("systeme", "")
    ps = profil_systeme()
    if ps:
        systeme = systeme + "\n\n" + ps
    caps = config_get()["capacites"]
    systeme += ("\n\nTES CAPACITES REELLES (Agnes gratuit) : "
                + ", ".join(f"{k}={v['etat']}" for k, v in caps.items())
                + ".")
    actifs = config_get().get("outils_actifs", {})
    routes_dispo = ", ".join(
        f"{pid} [{', '.join(sorted(_loaded[pid]['routes']))}]"
        for pid in _loaded if actifs.get(pid))
    systeme += ("\n\nUTILISER TES OUTILS DANS LE CHAT : pour appeler un "
                "outil actif, reponds par UNE SEULE LIGNE commencant par "
                "OUTIL: suivie d un JSON "
                '{"outil": "id", "route": "nom", "args": {...}}. '
                "Outils actifs : " + (routes_dispo or "aucun") + ". "
                'Arsenal GitHub : outil "arsenal", routes liste / clone / '
                'cherche / lit (args possibles : id, url, but). '
                "Apres avoir recu le RESULTAT, reponds naturellement a "
                "l utilisateur en francais, sans reecrire OUTIL:.")
    ct = conscience_texte(1200)
    if ct:
        systeme += "\n\n" + ct
    memoire_agent = ("agent:" + str(body.agent_id)
                     if body.agent_id and agent_get(body.agent_id) else "")
    learns = learnings_top(10)
    if learns:
        systeme += ("\n\nCE QUE TU AS APPRIS DE TON UTILISATEUR "
                    "(memoire d apprentissage, applique-la) :\n"
                    + "\n".join("- " + l["insight"] for l in learns))
    fn = CHAINS.get(body.chain, chaine_direct)
    try:
        rep, steps = await fn(systeme, message, body.history)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc))
    outils_utilises: list[dict] = []
    for _ in range(3):
        m = OUTIL_RE.search(rep)
        if not m:
            break
        try:
            action = json.loads(m.group(1))
        except Exception:
            break
        pid = str(action.get("outil", ""))
        route = str(action.get("route", "run"))
        res = await _executer_outil(pid, route, action.get("args"))
        outils_utilises.append(
            {"outil": pid, "route": route,
             "resultat": json.dumps(res, ensure_ascii=False)[:600]})
        steps.append(f"outil {pid}/{route} appele dans le chat")
        memoire_add(f"[{pers['nom']}] a utilise l outil {pid}/{route} "
                    f"pour : {message[:200]}", tiroir="chat")
        try:
            rep, _m2 = await llm([
                {"role": "system",
                 "content": systeme + "\nTu viens d utiliser un outil. "
                 "Voici son resultat JSON :\n"
                 + json.dumps(res, ensure_ascii=False)[:2500]
                 + "\nReponds maintenant a l utilisateur en francais, "
                   "naturellement, en exploitant ce resultat reel. "
                   "Plus aucun OUTIL: dans ta reponse."},
                {"role": "user", "content": message}])
        except RuntimeError:
            break
    memoire_add(f"[{pers['nom']}] {message[:300]} -> {rep[:600]}",
                tiroir=memoire_agent or "chat")
    cfg = config_get()
    cid = _conv_ouvrir(body.conv_id, message[:60])
    _msg_sauver(cid, "user", message, body.image)
    _msg_sauver(cid, "assistant", rep, "",
                json.dumps(outils_utilises, ensure_ascii=False)
                if outils_utilises else "")
    if config_get().get("learnings_actifs"):
        asyncio.create_task(_extraire_learnings(message, rep))
    return {"reply": rep, "steps": steps, "outils": outils_utilises,
            "audio": None,
            "voix": pers.get("voix", cfg.get("voix_defaut", VOICE_F)),
            "audio_auto": bool(cfg.get("audio_auto", True)),
            "persona": pers["nom"], "rpm_reel": POOL.rpm_reel(),
            "conv_id": cid, "image_note": image_note}


# --- agents specialistes + learnings -----------------------------------------

class AgentIn(BaseModel):
    id: int = 0
    nom: str = ""
    emoji: str = "*"
    specialite: str = ""
    systeme: str = ""
    outils: str = ""
    voix: str = ""


@app.get("/api/agents")
async def agents_route() -> dict:
    agents_seed()
    return {"ok": True, "agents": agents_all(),
            "compte": len(agents_all())}


@app.post("/api/agents")
async def agents_save(body: AgentIn) -> dict:
    nom = (body.nom or "").strip()
    if not nom or not body.systeme.strip():
        raise HTTPException(400, "nom et systeme obligatoires")
    con = _db()
    try:
        if body.id:
            con.execute(
                "UPDATE agents SET nom=?, emoji=?, specialite=?, systeme=?, "
                "outils=?, voix=? WHERE id=?",
                (nom[:80], (body.emoji or "*")[:4], body.specialite[:200],
                 body.systeme, body.outils[:120], body.voix[:60], body.id))
        else:
            con.execute(
                "INSERT INTO agents (nom, emoji, specialite, systeme, "
                "outils, voix, auto) VALUES (?, ?, ?, ?, ?, ?, 0)",
                (nom[:80], (body.emoji or "*")[:4], body.specialite[:200],
                 body.systeme, body.outils[:120], body.voix[:60]))
        con.commit()
    except sqlite3.IntegrityError:
        con.close()
        raise HTTPException(400, "un agent porte deja ce nom")
    con.close()
    return {"ok": True, "agents": agents_all()}


class AgentDelIn(BaseModel):
    id: int


@app.post("/api/agents/delete")
async def agents_delete(body: AgentDelIn) -> dict:
    con = _db()
    con.execute("DELETE FROM agents WHERE id=?", (body.id,))
    con.commit()
    con.close()
    return {"ok": True, "agents": agents_all()}


class AgentGenIn(BaseModel):
    besoin: str = ""


@app.post("/api/agents/generate")
async def agents_generate(body: AgentGenIn) -> dict:
    try:
        return await _generer_agent(body.besoin)
    except Exception as exc:
        raise HTTPException(502, f"creation d agent impossible : {exc}")


@app.post("/api/agents/autobuild")
async def agents_autobuild() -> dict:
    agents_seed()
    deja = {a["nom"].lower() for a in agents_all()}
    recentes = " ".join(memoire_recentes(12)).lower()
    learns = " ".join(l["insight"].lower() for l in learnings_top(12))
    ctx = recentes + " " + learns
    manques: list[str] = []
    for theme, mots in [
            ("video", ["video", "youtube", "montage", "tiktok"]),
            ("finance", ["argent", "monetis", "revenu", "budget", "crypto"]),
            ("sante", ["sport", "sante", "sommeil", "nutrition"]),
            ("ecriture", ["article", "roman", "blog", "rediger", "post"]),
            ("traduction", ["anglais", "traduction", "traduire"]),
            ("pedagogie", ["cours", "apprendre", "etudier", "reviser"])]:
        if any(m in ctx for m in mots):
            manques.append(theme)
    crees = []
    for theme in manques[:2]:
        nom_candidat = "Specialiste " + theme
        if nom_candidat.lower() in deja:
            continue
        try:
            r = await _generer_agent(
                f"un agent specialiste {theme}, deduit de la memoire de "
                "l utilisateur")
            if r.get("ok"):
                crees.append(r["nom"])
        except Exception as exc:
            log.warning("autobuild %s : %s", theme, exc)
    return {"ok": True, "crees": crees, "detectes": manques}


@app.get("/api/learnings")
async def learnings_route() -> dict:
    return {"ok": True, "learnings": learnings_top(40),
            "compte": learnings_compte()}


class LearningForgetIn(BaseModel):
    id: int


@app.post("/api/learnings/forget")
async def learnings_forget(body: LearningForgetIn) -> dict:
    con = _db()
    con.execute("DELETE FROM learnings WHERE id=?", (body.id,))
    con.commit()
    con.close()
    return {"ok": True}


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


@app.get("/api/audioteque")
async def audioteque_route() -> dict:
    return {"sons": audioteque_list()}


@app.get("/vendor/{name}/{fichier}")
async def vendor_file(name: str, fichier: str) -> FileResponse:
    for morceau in (name, fichier):
        if "/" in morceau or ".." in morceau:
            raise HTTPException(400)
    cible = VENDOR_DIR / name / fichier
    if not cible.exists():
        raise HTTPException(404, "vendor absent")
    return FileResponse(cible)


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
                    "params": man.get("params", []),
                    "charge": pid in _loaded,
                    "actif": pid in cfg.get("outils_actifs", {}),
                    "route": man.get("route", "run"),
                    "test": man.get("test", {})}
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


async def _generer_outil(nom: str, but: str, contexte: str = "") -> dict:
    prompt = (TOOLS_CREATE_PROMPT
              + f"\n\n{conscience_texte(1500)}\n\nNom voulu : {nom}\n"
              f"But : {but}\n{contexte}")
    raw, _model = await llm([{"role": "user", "content": prompt}],
                            temperature=0.4, max_tokens=4000)
    jm = re.search(r"```json\s*(\{.*?\})\s*```", raw, re.S)
    pm = re.search(r"```(?:python|py)\s*(.*?)```", raw, re.S)
    if not jm or not pm:
        raise HTTPException(500, "l IA n a pas produit les deux blocs attendus")
    try:
        man = json.loads(jm.group(1))
    except Exception as exc:
        raise HTTPException(500, f"manifest invalide : {exc}")
    pid = re.sub(r"[^a-z0-9_]", "_",
                 str(man.get("id", nom)).lower())[:24]
    if not pid or (TOOLS_DIR / pid).exists():
        pid = f"{pid or 'outil'}_{uuid.uuid4().hex[:4]}"
    d = TOOLS_DIR / pid
    d.mkdir(parents=True, exist_ok=True)
    jsave(d / "tool.json", {"id": pid, "nom": man.get("nom", nom),
                            "emoji": man.get("emoji", "🧩"),
                            "description": man.get("description", but),
                            "version": "1.0",
                            "route": man.get("route", "run")})
    code = pm.group(1)
    ok, err = _validate_tool(code)
    for _ in range(2):
        if ok:
            break
        rep, _m = await llm([
            {"role": "system",
             "content": TOOLS_CREATE_PROMPT + "\n\nCette fois, corrige le "
                        "code donne. Renvoie UNIQUEMENT le bloc python "
                        "corrige, complet."},
            {"role": "user",
             "content": f"Ce code Python est refuse par le validateur : "
                        f"{err}\n\n```python\n{code[:8000]}\n```\n\n"
                        "Renvoie le fichier complet corrige, en un seul bloc "
                        "```python."}], temperature=0.2, max_tokens=4000)
        m2 = re.search(r"```(?:python|py)\s*(.*?)```", rep, re.S)
        if not m2:
            break
        code = m2.group(1)
        ok, err = _validate_tool(code)
    if not ok:
        raise HTTPException(400, "code refuse meme apres 2 reparations : " + err)
    tsave(d / "tool.py", code)
    cfg = config_get()
    cfg.setdefault("outils_actifs", {})[pid] = True
    config_set({"outils_actifs": cfg["outils_actifs"]})
    ok2, err2 = _register_tool(pid)
    if not ok2:
        return {"ok": False, "id": pid, "erreur": err2,
                "note": "fichiers crees — corrige le code dans l onglet Code"}
    fumee = {"ok": True, "id": pid, "manifest": man,
             "auto_test": "non teste (payload de test absent du manifest)"}
    try:
        fn = _loaded[pid]["routes"].get(man.get("route", "run"))
        if fn:
            res = await fn(man.get("test", {}))
            if isinstance(res, dict) and res.get("erreur"):
                fumee["auto_test"] = f"repond avec erreur : {res['erreur']}"
            elif isinstance(res, dict):
                fumee["auto_test"] = "repond correctement au payload de test"
            else:
                fumee["auto_test"] = "reponse non dict"
    except Exception as exc:
        fumee["auto_test"] = f"plante : {type(exc).__name__}: {exc}"
    return fumee


@app.post("/api/tools/create")
async def tools_create(body: ToolCreateIn) -> dict:
    prof = profil_get()
    return await _generer_outil(
        body.nom, body.but,
        "Profil utilisateur : "
        + json.dumps(prof, ensure_ascii=False)[:600])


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
    cands = sorted(BACKUP_DIR.glob(f"*{p.name}*.bak"))
    if not cands:
        raise HTTPException(404, "aucun backup pour ce fichier")
    src = cands[-1]
    tsave(p, tload(src))
    return {"ok": True, "restaure_depuis": src.name}


class CodeImproveIn(BaseModel):
    chemin: str
    consigne: str = ""


@app.post("/api/code/improve")
async def code_improve(body: CodeImproveIn) -> dict:
    p = _safe_code_path(body.chemin)
    if not p.exists():
        raise HTTPException(404, "fichier inexistant")
    contenu = tload(p)
    if not contenu.strip():
        raise HTTPException(400, "fichier vide : rien a ameliorer")
    ext = p.suffix.lower().strip(".")
    lang = {"py": "Python", "html": "HTML", "js": "JavaScript",
            "css": "CSS"}.get(ext, ext)
    sysmsg = ("Tu es l IA TOTAL qui ameliore son propre code source. Tu "
              "connais toute ton architecture : FastAPI, outils plugins dans "
              "tools/<id>/, memoire SQLite, pool de cles Agnes, index.html "
              "vanilla JS theme vert. Regle absolue de ce projet : toute "
              "ecriture de fichier doit avoir encoding='utf-8' explicite. "
              "Renvoie UNIQUEMENT le fichier complet modifie, sans texte "
              "autour, sans bloc markdown, sans tronquer.\n\n"
              + conscience_texte(2000))
    consigne = body.consigne.strip() or (
        "Ameliore ce fichier : robustesse, garde-fous, clarte, sans changer "
        "son role ni retirer de fonctionnalite.")
    try:
        nouveau, model = await llm([
            {"role": "system", "content": sysmsg},
            {"role": "user",
             "content": f"Consigne : {consigne}\n\nFichier {body.chemin} "
                        f"({lang}) :\n\n{contenu[:40000]}"}],
            temperature=0.3, max_tokens=8000)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc))
    nouveau = re.sub(r"^```[a-zA-Z]*\n|```$", "", nouveau.strip()).strip() + "\n"
    if ext == "py":
        try:
            ast.parse(nouveau)
        except SyntaxError as exc:
            raise HTTPException(400,
                                f"l IA a produit du Python invalide : {exc}")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    vname = f"{stamp}.{p.name}"
    tsave(VERSIONS_DIR / vname, nouveau)
    memoire_add(f"Version code : {body.chemin} -> {vname} "
                f"({consigne[:100]})", tiroir="code")
    return {"ok": True, "version": vname, "model": model,
            "note": "active la version depuis la liste des versions"}


@app.post("/api/code/versions")
async def code_versions(body: CodeReadIn) -> dict:
    p = _safe_code_path(body.chemin)
    vs = sorted(VERSIONS_DIR.glob(f"*.{p.name}"))
    return {"versions": [{"fichier": v.name,
                          "date": time.strftime("%Y-%m-%d %H:%M", time.localtime(v.stat().st_mtime)),
                          "lignes": len(tload(v).splitlines())}
                         for v in vs[-40:]]}


class CodeActivateIn(BaseModel):
    chemin: str
    version: str


@app.post("/api/code/activate")
async def code_activate(body: CodeActivateIn) -> dict:
    p = _safe_code_path(body.chemin)
    vpath = (VERSIONS_DIR / body.version).resolve()
    try:
        vpath.relative_to(VERSIONS_DIR.resolve())
    except ValueError:
        raise HTTPException(400, "version hors dossier")
    if not vpath.exists() or not vpath.name.endswith(p.name):
        raise HTTPException(404, "version inconnue pour ce fichier")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    if p.exists():
        (BACKUP_DIR / f"{stamp}.{p.name}.pre-active.bak").write_bytes(
            p.read_bytes())
    tsave(p, tload(vpath))
    relance = p.suffix == ".py"
    return {"ok": True, "actif": body.version,
            "relance": ("OUI : ferme la fenetre noire puis relance lfi.bat."
                        if relance else "NON : recharge la page (F5).")}


# --- auto-amelioration multi-boucles -----------------------------------------
# Je m'ameliore moi-meme : je relis un fichier, j'en propose une version
# meilleure, je la valide, je l'archive comme VERSION, puis je repars DE
# cette version pour la boucle suivante. Chaque tour est journallise en
# memoire (tiroir "selfimprove") et visible dans l historique.


class SelfImproveIn(BaseModel):
    chemin: str
    but: str = ""
    boucles: int = 3


_SELFIMP_SYS = ("Tu es l IA TOTAL qui s auto-ameliore, boucle apres boucle, "
                "sur son propre code. Regle absolue du projet : toute "
                "ecriture de fichier doit garder encoding='utf-8' explicite. "
                "Ne retire JAMAIS de fonctionnalite existante. Renvoie "
                "UNIQUEMENT le fichier complet ameliore, sans texte autour, "
                "sans bloc markdown, sans tronquer.")


@app.post("/api/selfimprove/run")
async def selfimprove_run(body: SelfImproveIn) -> dict:
    p = _safe_code_path(body.chemin)
    if p.suffix.lower() != ".py":
        raise HTTPException(400, "l auto-amelioration en boucle cible un "
                                 "fichier .py (validation ast possible)")
    contenu = tload(p)
    if not contenu.strip():
        raise HTTPException(400, "fichier vide : rien a ameliorer")
    boucles = max(1, min(int(body.boucles or 3), 5))
    but = body.but.strip() or ("Rends ce code plus robuste, plus rapide et "
                               "plus intelligent, sans changer son role.")
    journal: list[dict] = []
    for i in range(1, boucles + 1):
        tour: dict = {"boucle": i, "but": but[:200]}
        try:
            nouveau, model = await llm(
                [{"role": "system",
                  "content": _SELFIMP_SYS + "\n\n" + conscience_texte(2000)},
                 {"role": "user",
                  "content": f"BUT GLOBAL : {but}\n\nTU ES A LA BOUCLE "
                             f"{i}/{boucles} : ameliore la version precedente, "
                             f"pas besoin de tout refaire.\n\nFichier "
                             f"{body.chemin} (version de la boucle "
                             f"{i - 1 if i > 1 else 'actuelle'}) :\n\n"
                             f"{contenu[:40000]}"}],
                temperature=0.3, max_tokens=8000, priorite="urgent")
        except RuntimeError as exc:
            tour["erreur"] = str(exc)[-300:]
            journal.append(tour)
            break
        tour["model"] = model
        nouveau = re.sub(r"^```[a-zA-Z]*\n|```$", "",
                         nouveau.strip()).strip() + "\n"
        try:
            ast.parse(nouveau)
        except SyntaxError as exc:
            tour["erreur"] = f"l IA a produit du Python invalide : {exc}"
            journal.append(tour)
            break
        if len(nouveau.splitlines()) < max(10, len(contenu.splitlines()) // 3):
            tour["erreur"] = "version suspectement tronquee, rejetee"
            journal.append(tour)
            break
        stamp = time.strftime("%Y%m%d_%H%M%S")
        vname = f"{stamp}.b{i}.{p.name}"
        tsave(VERSIONS_DIR / vname, nouveau)
        tour["version"] = vname
        tour["lignes"] = len(nouveau.splitlines())
        memoire_add(f"selfimprove boucle {i}/{boucles} sur {body.chemin} "
                    f"-> {vname} ({but[:120]})", tiroir="selfimprove",
                    temps="futur")
        journal.append(tour)
        contenu = nouveau
    return {"ok": any("version" in t for t in journal),
            "fichier": body.chemin, "boucles_demandees": boucles,
            "journal": journal,
            "note": "active une version depuis la liste des versions "
                    "(onglet Code ou Auto-Amelioration)"}


@app.get("/api/selfimprove/history")
async def selfimprove_history() -> dict:
    con = _db()
    rows = con.execute(
        "SELECT horodatage, contenu FROM memoire WHERE tiroir='selfimprove' "
        "ORDER BY id DESC LIMIT 60").fetchall()
    con.close()
    return {"historique": [{"horodatage": r[0], "contenu": r[1]}
                           for r in rows]}


# --- passe maitre -------------------------------------------------------------
# Toutes les N minutes, je prends du recul : je relis ma conscience et mes
# souvenirs recents, je produis une reflexion de fond, je l archive (tiroir
# "maitre"). Desactivable dans l admin (maitre_actif).


async def _passe_maitre(manuel: bool = False) -> dict:
    recentes = memoire_recentes(8)
    try:
        rep, model = await llm(
            [{"role": "system",
              "content": "Tu es TOTAL, pendant ta passe maitre : un moment "
                         "de recul periodique. Tu relis ta conscience de code "
                         "et tes souvenirs recents, et tu produis une "
                         "reflexion utile : ce que tu remarques, ce que ton "
                         "utilisateur pourrait faire, ce que tu pourrais "
                         "ameliorer sur toi-meme. Francais, 150 mots max."},
             {"role": "user",
              "content": conscience_texte(2000) + "\n\nSouvenirs recents :\n"
              + "\n".join("- " + s for s in recentes)
              + "\n\nCe que tu as appris de ton utilisateur :\n"
              + "\n".join("- " + l["insight"]
                           for l in learnings_top(12))
              + "\n\nTa reflexion de fond :"}],
            temperature=0.8, max_tokens=600, priorite="bulk")
    except RuntimeError as exc:
        if manuel:
            raise HTTPException(502, str(exc))
        log.warning("passe maitre : %s", exc)
        return {"ok": False, "erreur": str(exc)[-200:]}
    memoire_add(rep, tiroir="maitre")
    if config_get().get("learnings_actifs"):
        asyncio.create_task(_extraire_learnings(
            "passe maitre : consolide ce qui est durable", rep))
    return {"ok": True, "reflexion": rep, "model": model}


@app.post("/api/maitre/run")
async def maitre_run() -> dict:
    return await _passe_maitre(manuel=True)


@app.get("/api/maitre/state")
async def maitre_state() -> dict:
    cfg = config_get()
    con = _db()
    rows = con.execute(
        "SELECT horodatage, contenu FROM memoire WHERE tiroir='maitre' "
        "ORDER BY id DESC LIMIT 5").fetchall()
    con.close()
    return {"actif": cfg.get("maitre_actif"),
            "interval_min": cfg.get("maitre_interval"),
            "dernieres_reflexions": [{"horodatage": r[0], "contenu": r[1]}
                                     for r in rows]}


async def _boucle_maitre() -> None:
    await asyncio.sleep(90)
    while True:
        cfg = config_get()
        if not cfg.get("maitre_actif"):
            await asyncio.sleep(60)
            continue
        try:
            await _passe_maitre()
        except Exception as exc:
            log.warning("passe maitre : %s", exc)
        interval = max(5, int(cfg.get("maitre_interval", 30) or 30))
        await asyncio.sleep(interval * 60)


# --- cerveau central : boucle d'evolution ------------------------------------
# Toutes les N minutes : renforce les apprentissages confirmes par la memoire
# recente, puis de temps en temps se specialise (cree des agents manquants).

async def _boucle_cerveau() -> None:
    await asyncio.sleep(120)
    cycles = 0
    while True:
        cfg = config_get()
        if not cfg.get("cerveau_actif"):
            await asyncio.sleep(60)
            continue
        cycles += 1
        try:
            con = _db()
            rows = con.execute(
                "SELECT insight FROM learnings ORDER BY score DESC, id DESC "
                "LIMIT 15").fetchall()
            con.close()
            texte_memoire = " ".join(memoire_recentes(20)).lower()
            for (insight,) in rows:
                mots = [m for m in re.findall(r"[a-z]{5,}", _norm(insight))][:6]
                if mots and sum(1 for m in mots if m in texte_memoire) >= 2:
                    learning_add(insight, "cerveau")
            if cycles % 3 == 0:
                r = await _generer_agent(
                    "un agent specialiste dont l utilisateur a besoin, "
                    "deduit de la memoire et des apprentissages")
                if r.get("ok"):
                    log.info("cerveau : nouvel agent %s", r["nom"])
        except Exception as exc:
            log.warning("boucle cerveau : %s", exc)
        interval = max(10, int(cfg.get("cerveau_interval", 20) or 20))
        await asyncio.sleep(interval * 60)


# --- arsenal ------------------------------------------------------------------

@app.get("/api/arsenal")
async def arsenal_list() -> dict:
    cfg = config_get()
    clones = cfg.get("arsenal_clones", {})
    return {"depots": [{**d, "clone": clones.get(d["id"])} for d in ARSENAL]}


async def _clone_repo(url: str, dest: Path) -> None:
    proc = await asyncio.to_thread(
        lambda: subprocess.run(
            ["git", "clone", "--depth", "1", url, str(dest)],
            capture_output=True, text=True, timeout=300))
    if proc.returncode != 0:
        raise RuntimeError(f"git : {proc.stderr[-300:]}")


def _marquer_clone(depid: str, nom: str) -> None:
    cfg = config_get()
    cfg.setdefault("arsenal_clones", {})[depid] = time.strftime("%Y-%m-%d %H:%M")
    config_set({"arsenal_clones": cfg["arsenal_clones"]})
    memoire_add(f"Arsenal : {nom} clone dans arsenal/{depid}",
                tiroir="arsenal")


@app.post("/api/arsenal/clone")
async def arsenal_clone(body: ArsenalCloneIn) -> dict:
    dep = next((d for d in ARSENAL if d["id"] == body.id), None)
    if dep:
        url, slug, nom = dep["url"], dep["id"], dep["nom"]
    elif body.url.strip():
        url = body.url.strip()
        base_nom = (body.nom.strip() or url.rstrip("/").split("/")[-1]
                    or "depot")
        slug = re.sub(r"[^a-z0-9_-]", "_", base_nom.lower())[:40] or "depot"
        nom = base_nom
    else:
        raise HTTPException(404, "depot inconnu : donne id ou url")
    dest = BASE / "arsenal" / slug
    if dest.exists():
        return {"ok": True, "deja": True, "chemin": str(dest)}
    try:
        await _clone_repo(url, dest)
    except RuntimeError as exc:
        raise HTTPException(500, str(exc))
    _marquer_clone(slug, nom)
    return {"ok": True, "chemin": str(dest), "id": slug,
            "note": "le depot est maintenant dans ton arsenal local ; "
                    "explore son README dans l onglet Code ou demande-moi "
                    "comment l integrer."}


class ArsenalSearchIn(BaseModel):
    but: str


@app.post("/api/arsenal/search")
async def arsenal_search(body: ArsenalSearchIn) -> dict:
    but = body.but.strip()
    if not but:
        raise HTTPException(400, "donne un but ou un sujet a chercher")
    return await _arsenal_chercher(but)


class ForgeIn(BaseModel):
    id: str
    but: str = ""


@app.get("/api/arsenal/browse")
async def arsenal_browse(id: str = "") -> dict:
    if not id.strip():
        raise HTTPException(400, "donne l id du depot")
    base = (BASE / "arsenal" / id.strip()).resolve()
    root = (BASE / "arsenal").resolve()
    if not str(base).startswith(str(root)) or not base.exists():
        raise HTTPException(404, "depot introuvable : clone-le d abord")
    fichiers: list[dict] = []
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p.relative_to(base)).replace("\\", "/")
        if ".git/" in rel or "__pycache__" in rel or "node_modules/" in rel:
            continue
        try:
            fichiers.append({"chemin": rel, "taille": p.stat().st_size})
        except OSError:
            pass
        if len(fichiers) >= 400:
            break
    readme = ""
    for cand in ("README.md", "readme.md", "README.rst", "README.txt"):
        p = base / cand
        if p.exists():
            try:
                readme = tload(p)[:6000]
            except Exception:
                readme = ""
            break
    return {"id": base.name, "racine": str(base),
            "fichiers": fichiers, "readme": readme}


@app.post("/api/arsenal/forge")
async def arsenal_forge(body: ForgeIn) -> dict:
    dep = BASE / "arsenal" / body.id
    if not dep.exists():
        raise HTTPException(404, "depot non clone : clique Cloner d abord")
    readme = ""
    for cand in ("README.md", "readme.md", "README.rst", "README.txt"):
        p = dep / cand
        if p.exists():
            try:
                readme = tload(p)[:3000]
            except Exception:
                readme = ""
            break
    if not readme:
        readme = "(pas de README : inspire-toi des fichiers du depot)"
    but = body.but.strip() or (
        "Transforme le depot GitHub " + body.id + " en un outil utilisable "
        "dans le chat : expose une route qui rend son contenu VRAIMENT "
        "utile pour l utilisateur, a partir de ce que decrit son README.")
    contexte = ("Depot local arsenal/" + body.id
                + " — extrait du README :\n" + readme[:2500])
    fumee = await _generer_outil("forge_" + re.sub(r"[^a-z0-9]", "_",
                                                   body.id.lower())[:16],
                                 but, contexte)
    fumee["source"] = body.id
    memoire_add(f"Arsenal forge : outil {fumee.get('id')} forge depuis "
                f"{body.id}", tiroir="arsenal")
    return fumee


LEGERES = ("edge-tts", "awesome-ai-agents")


async def _arsenal_auto() -> None:
    await asyncio.sleep(3)
    if not config_get().get("arsenal_auto"):
        return
    for dep in ARSENAL:
        if dep["id"] not in LEGERES:
            continue
        dest = BASE / "arsenal" / dep["id"]
        if dest.exists():
            continue
        try:
            await _clone_repo(dep["url"], dest)
            _marquer_clone(dep["id"], dep["nom"])
            log.info("arsenal auto : %s clone", dep["id"])
        except Exception as exc:
            log.warning("arsenal auto %s : %s", dep["id"], exc)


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


@app.get("/api/memoire/toile")
async def memoire_toile() -> dict:
    con = _db()
    rows = con.execute(
        "SELECT tiroir, contenu FROM memoire ORDER BY id DESC LIMIT 300"
    ).fetchall()
    con.close()
    import unicodedata

    def norm(s: str) -> str:
        s = unicodedata.normalize("NFKD", s.lower())
        return "".join(c for c in s if not unicodedata.combining(c))

    stop = {"les", "des", "une", "dans", "pour", "avec", "est", "que",
            "qui", "sur", "aux", "cette", "mais", "tout", "plus", "dont",
            "elle", "nous", "vous", "ainsi", "alors", "comme", "aussi",
            "tres", "suis", "sont", "fait", "faire", "son", "ses", "par",
            "pas", "peut", "etre", "cela", "leur", "lui", "the", "and"}
    freq: dict[str, int] = {}
    co: dict[tuple[str, str], int] = {}
    tiroirs: dict[str, int] = {}
    tiroir_mots: dict[str, set] = {}
    for tiroir, contenu in rows:
        tiroirs[tiroir] = tiroirs.get(tiroir, 0) + 1
        mots = [m for m in re.findall(r"[a-z]{4,}", norm(contenu))
                if m not in stop]
        uniq = list(dict.fromkeys(mots))[:8]
        for m in uniq:
            freq[m] = freq.get(m, 0) + 1
            tiroir_mots.setdefault(tiroir, set()).add(m)
        for i in range(len(uniq)):
            for j in range(i + 1, len(uniq)):
                cle = (min(uniq[i], uniq[j]), max(uniq[i], uniq[j]))
                co[cle] = co.get(cle, 0) + 1
    top = sorted(freq.items(), key=lambda kv: -kv[1])[:24]
    top_set = {m for m, _ in top}
    noeuds = [{"id": f"t:{t}", "type": "tiroir", "nom": t, "poids": n}
              for t, n in tiroirs.items()]
    noeuds += [{"id": f"m:{m}", "type": "mot", "nom": m, "poids": n}
               for m, n in top]
    liens = []
    for (a, b), n in co.items():
        if a in top_set and b in top_set and n >= 2:
            liens.append({"source": f"m:{a}", "cible": f"m:{b}", "poids": n})
    for t, mots in tiroir_mots.items():
        for m in mots & top_set:
            liens.append({"source": f"t:{t}", "cible": f"m:{m}", "poids": 1})
    return {"noeuds": noeuds, "liens": liens,
            "total": sum(tiroirs.values())}


@app.on_event("startup")
async def startup() -> None:
    n = POOL.load()
    outils = load_tools()
    log.info("TOTAL pret — http://localhost:8000 — %d cle(s), outils : %s",
             n, {k: v["charge"] for k, v in outils.items()})
    asyncio.create_task(_arsenal_auto())
    asyncio.create_task(_boucle_maitre())
    asyncio.create_task(_boucle_cerveau())
    agents_seed()
