# -*- coding: utf-8 -*-
"""Securite de voanh2027 : secrets locaux, chemins surs, double-step.

- Les cles Agnes ne vivent JAMAIS dans le depot : data/secrets.json local.
- Les chemins de code accessibles en ecriture sont filtres (_chemin_code).
- Aucune suppression destructive sans confirmation (double etape).
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from .config import DATA, INSTALL_DIR

# Extensions et dossiers autorises pour la lecture du code par l'agent IA
CODE_EXT = {".py", ".html", ".json", ".css", ".js", ".md", ".txt", ".bat", ".ps1"}
CODE_SKIP = {"data", "logs", ".venv", "__pycache__", ".git", "node_modules",
             "arsenal", "tts", "images", "uploads", "bulk", "versions"}
# Fichiers jamais lisibles ni modifiables
INTERDITS = {"secrets.json", "api_keys.txt", "voanh2027.db", "voanh2027.db-wal",
             "voanh2027.db-shm", "app.log"}

def charger_secrets() -> dict:
    """Lit data/secrets.json (cles Agnes de l'utilisateur)."""
    f = DATA / "secrets.json"
    if not f.exists():
        return {"agnes_keys": []}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return {"agnes_keys": []}

def sauver_secrets(secrets: dict) -> None:
    """Ecrit data/secrets.json avec permissions restreintes (Windows/POSIX)."""
    DATA.mkdir(parents=True, exist_ok=True)
    f = DATA / "secrets.json"
    f.write_text(json.dumps(secrets, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    try:
        os.chmod(f, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:
        pass

def _chemin_code(relatif: str) -> Path:
    """Resolve un chemin relatif a install/ et refuse tout ce qui est sensible.

    Leve ValueError si le chemin sort d'install/ ou touche un fichier interdit.
    """
    p = (INSTALL_DIR / relatif).resolve()
    racine = INSTALL_DIR.resolve()
    if not str(p).startswith(str(racine)):
        raise ValueError("chemin hors du projet")
    if p.name.lower() in INTERDITS:
        raise ValueError(f"fichier interdit : {p.name}")
    for part in p.parts:
        if part in CODE_SKIP:
            raise ValueError(f"dossier protege : {part}")
    return p

def arbre_code(max_fichiers: int = 400) -> list:
    """Liste les fichiers de code du projet (pour la conscience de l'IA)."""
    fichiers = []
    for p in sorted(INSTALL_DIR.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in CODE_EXT:
            continue
        try:
            rel = p.relative_to(INSTALL_DIR).as_posix()
            if any(part in CODE_SKIP for part in p.parts):
                continue
            if p.name.lower() in INTERDITS:
                continue
        except ValueError:
            continue
        try:
            loc = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
        except Exception:
            loc = 0
        fichiers.append({"chemin": rel, "lignes": loc})
        if len(fichiers) >= max_fichiers:
            break
    return fichiers

def archiver_version(chemin: Path, note: str = "") -> Path:
    """Copie un fichier vers data/versions/ avant toute modification."""
    import time
    rep = DATA / "versions"
    rep.mkdir(parents=True, exist_ok=True)
    horo = time.strftime("%Y%m%d-%H%M%S")
    dest = rep / f"{chemin.stem}-{horo}{chemin.suffix}"
    i = 2
    while dest.exists():
        dest = rep / f"{chemin.stem}-{horo}-{i}{chemi_suffix(chemin)}"  # noqa
        i += 1
    dest.write_bytes(chemin.read_bytes())
    from . import db
    db.w("INSERT INTO versions(cible, chemin, note, horodatage) VALUES(?,?,?,?)",
         (chemin.name, str(dest), note, time.time()))
    return dest

def chemi_suffix(p: Path) -> str:
    return p.suffix
