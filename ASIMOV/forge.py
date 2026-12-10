"""
forge.py — La Forge à outils : une URL de dépôt devient un outil HAL.

L'utilisateur colle l'URL d'un dépôt (php / html / javascript, comme ses
propres dépôts). La Forge :
    1. télécharge l'archive du dépôt (API GitHub, tarball, sans exécution) ;
    2. lit les fichiers texte (php, html, js, md, css) dans la limite d'un
       budget de caractères — JAMAIS d'exécution de code téléchargé ;
    3. demande à l'IA d'en extraire une SPEC d'outil : nom, description,
       prompt système complet, champ d'entrée (sujet / texte / thème) ;
    4. enregistre l'outil dans forge_tools et le rend immédiatement
       disponible : cerveau maître, file de tâches, API et UI.

L'IA est consciente de ses outils forgés (self_snapshot + tools_doc du
passe maître) et peut en créer elle-même via l'outil `forge_tool`.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import tarfile
import time
import urllib.parse
import urllib.request

import db
from llm import call_llm

logger = logging.getLogger("hal.asimov.forge")

UA = "HAL9000-ASIMOV-forge/1.0"
MAX_BYTES = 90000
TEXT_EXT = (".php", ".html", ".js", ".md", ".txt", ".css", ".py", ".json")

FORGE_TOOLS: dict[str, tuple[str, object]] = {}

SPEC_PROMPT = (
    "Tu es la FORGE de HAL 9000. Voici le code source d'un dépôt "
    "(php/html/js) de l'utilisateur :\n\n{code}\n\n"
    "Transforme ce dépôt en UN outil utilisable par HAL : tu extrais sa "
    "logique, ses prompts, ses réglages et tu produis un prompt système "
    "autonome qui reproduit le comportement essentiel du dépôt (sans jamais "
    "exécuter son code). Rends STRICTEMENT ce JSON : "
    '{"nom": "<nom court ascii>", "doc": "<ce que fait l outil, 25 mots max>", '
    '"champ": "<sujet|texte|theme>", "prompt_systeme": "<le prompt système '
    "complet de l'outil, réutilise les prompts et styles trouvés dans le "
    'code>", "exemple": "<exemple d entrée>"}'
)


def parse_repo(url: str) -> tuple[str, str]:
    """'https://github.com/owner/repo/tree/main' → ('owner', 'repo')."""
    u = str(url).strip().rstrip("/")
    u = re.sub(r"^https?://(www\.)?github\.com/", "", u)
    parts = [p for p in u.split("/") if p and p not in ("tree", "blob")]
    if len(parts) < 2:
        raise ValueError(f"URL de dépôt invalide : {url}")
    return parts[0], parts[1]


def _fetch_tarball(owner: str, repo: str) -> bytes:
    url = f"https://codeload.github.com/{owner}/{repo}/tar.gz/refs/heads/main"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def _collect_code(blob: bytes) -> str:
    parts: list[str] = []
    total = 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for m in tar.getmembers():
            if not m.isfile() or m.size > 200000:
                continue
            if not m.name.lower().endswith(TEXT_EXT):
                continue
            try:
                text = tar.extractfile(m).read(m.size).decode(
                    "utf-8", errors="replace")
            except Exception:
                continue
            if total + len(text) > MAX_BYTES:
                text = text[: max(0, MAX_BYTES - total)]
            if not text:
                break
            parts.append(f"### {m.name}\n{text}")
            total += len(text)
            if total >= MAX_BYTES:
                break
    return "\n\n".join(parts)


def init_tables() -> None:
    db.db().executescript("""
    CREATE TABLE IF NOT EXISTS forge_tools (
        name TEXT PRIMARY KEY, ts REAL NOT NULL, owner TEXT NOT NULL,
        repo TEXT NOT NULL, doc TEXT NOT NULL, field TEXT NOT NULL,
        prompt TEXT NOT NULL, example TEXT NOT NULL DEFAULT '');
    CREATE TABLE IF NOT EXISTS forge_outputs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
        tool TEXT NOT NULL, input TEXT NOT NULL, output TEXT NOT NULL);
    """)
    db.db().commit()


def _parse_json(raw: str | None) -> dict | None:
    if not raw:
        return None
    txt = raw.strip()
    if txt.startswith("```"):
        txt = txt.strip("`")
        txt = txt.split("\n", 1)[-1]
    try:
        return json.loads(txt)
    except (ValueError, TypeError):
        i, j = txt.find("{"), txt.rfind("}")
        if 0 <= i < j:
            try:
                return json.loads(txt[i:j + 1])
            except (ValueError, TypeError):
                return None
    return None


def _slug(name: str, owner: str) -> str:
    s = re.sub(r"[^a-z0-9_]", "_", (name or "outil").lower())[:28]
    return f"forge_{s}_{owner[:8]}" if not s.startswith("forge_") else s


def register(spec: dict, owner: str, repo: str) -> str:
    """Enregistre un outil forgé et le rend utilisable immédiatement."""
    init_tables()
    name = _slug(spec.get("nom"), owner)
    field = str(spec.get("champ", "sujet"))
    prompt = str(spec.get("prompt_systeme", ""))[:6000]
    doc = str(spec.get("doc", ""))[:200]
    db.db().execute(
        "INSERT INTO forge_tools (name, ts, owner, repo, doc, field, prompt, "
        "example) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(name) DO UPDATE SET ts=excluded.ts, doc=excluded.doc, "
        "prompt=excluded.prompt, field=excluded.field",
        (name, time.time(), owner, repo, doc, field, prompt,
         str(spec.get("exemple", ""))[:200]))
    db.db().commit()
    FORGE_TOOLS[name] = (f"{doc} [forgé de {owner}/{repo}]", _make_fn(name, field, prompt))
    return name


def _make_fn(name: str, field: str, prompt: str):
    async def fn(args: dict) -> str:
        entry = str(args.get(field) or args.get("subject")
                    or args.get("text") or args.get("theme") or "")[:6000]
        if not entry:
            return f"{name} : aucun texte d'entrée fourni"
        out = await call_llm(prompt, entry, temperature=0.85, max_tokens=1500)
        if not out:
            return f"{name} : sortie vide (clé ?)"
        init_tables()
        db.db().execute(
            "INSERT INTO forge_outputs (ts, tool, input, output) "
            "VALUES (?, ?, ?, ?)",
            (time.time(), name, entry[:500], out[:8000]))
        db.db().commit()
        return f"{name} → sortie enregistrée ({len(out)} car.)"
    return fn


async def forge_tool(url: str, note: str = "") -> dict:
    """Forge un outil depuis une URL de dépôt GitHub."""
    try:
        owner, repo = parse_repo(url)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        blob = await asyncio.to_thread(_fetch_tarball, owner, repo)
    except Exception as exc:
        return {"ok": False, "error": f"téléchargement impossible : {exc}"}
    code = _collect_code(blob)
    if len(code) < 40:
        return {"ok": False, "error": "aucun fichier texte lisible"}
    raw = await call_llm(
        SPEC_PROMPT.replace("{code}", code[:8000]),
        f"Note de l'utilisateur : {note or 'aucune'}",
        temperature=0.7, max_tokens=1300)
    spec = _parse_json(raw)
    if not spec or not spec.get("prompt_systeme"):
        return {"ok": False, "error": "spécification illisible"}
    name = register(spec, owner, repo)
    return {"ok": True, "name": name, "doc": spec.get("doc"),
            "champ": spec.get("champ")}


def list_tools() -> list[dict]:
    init_tables()
    rows = db.db().execute(
        "SELECT name, ts, owner, repo, doc, field, example FROM forge_tools "
        "ORDER BY ts DESC").fetchall()
    return [dict(r) for r in rows]


def list_outputs(limit: int = 30) -> list[dict]:
    init_tables()
    rows = db.db().execute(
        "SELECT ts, tool, input, output FROM forge_outputs "
        "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def load_registry() -> int:
    """Au démarrage : tous les outils forgés redeviennent utilisables."""
    init_tables()
    n = 0
    for r in db.db().execute(
            "SELECT name, doc, field, prompt, owner, repo FROM forge_tools"):
        FORGE_TOOLS[r["name"]] = (
            f"{r['doc']} [forgé de {r['owner']}/{r['repo']}]",
            _make_fn(r["name"], r["field"], r["prompt"]))
        n += 1
    if n:
        logger.info("Forge : %d outil(s) chargé(s).", n)
    return n
