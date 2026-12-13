# -*- coding: utf-8 -*-
"""Configuration centrale de voanh2027.

Toute la config vit dans config/*.json (valeurs par defaut, versionnees)
et est surchargee par data/config/*.json (modifs de l'utilisateur, jamais
versionnees). Un endpoint /api/config/* permet de la lire/ecrire.
"""
from __future__ import annotations

import json
import copy
from pathlib import Path

# INSTALL = dossier install/ ; BASE = dossier projet (parent de install/)
INSTALL_DIR = Path(__file__).resolve().parents[1]
BASE = INSTALL_DIR.parent
DATA = BASE / "data"
LOGS = BASE / "logs"

CONFIG_DIR = INSTALL_DIR / "config"
DATA_CONFIG = DATA / "config"

# ---------------------------------------------------------------- chemins
def dossiers() -> None:
    """Cree l'arborescence de donnees si absente (idempotent)."""
    for p in (
        DATA, DATA_CONFIG, LOGS,
        DATA / "secrets.json".replace("secrets.json", ""),  # data/
        DATA / "cms" / "blocks",
        DATA / "bulk",
        DATA / "versions",
        DATA / "tts",
        DATA / "uploads",
    ):
        if p.suffix == "" and not p.exists():
            p.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------- lecture
def _lire_json(chemin: Path, defaut):
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except Exception:
        return defaut

def charger(nom: str, defaut=None):
    """Charge config/<nom>.json surcharge par data/config/<nom>.json."""
    if defaut is None:
        defaut = {}
    base = _lire_json(CONFIG_DIR / f"{nom}.json", defaut)
    surch = _lire_json(DATA_CONFIG / f"{nom}.json", None)
    if isinstance(base, dict) and isinstance(surch, dict):
        base = {**base, **surch}
    return base

def sauver(nom: str, valeur) -> None:
    """Ecrit la surcharge utilisateur dans data/config/<nom>.json."""
    DATA_CONFIG.mkdir(parents=True, exist_ok=True)
    (DATA_CONFIG / f"{nom}.json").write_text(
        json.dumps(valeur, ensure_ascii=False, indent=2), encoding="utf-8")

_CACHE: dict = {}

def get(nom: str, defaut=None):
    """Config cachee (rechargee si le fichier a change)."""
    chemin = DATA_CONFIG / f"{nom}.json"
    cle = nom
    mtime = chemin.stat().st_mtime if chemin.exists() else 0.0
    if _CACHE.get(cle, (None, None))[0] != mtime:
        _CACHE[cle] = (mtime, charger(nom, defaut))
    return _CACHE[cle][1]
