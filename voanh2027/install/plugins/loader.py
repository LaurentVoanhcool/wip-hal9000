# -*- coding: utf-8 -*-
"""Chargement des plugins (hook on_message) avec validation AST.

Un plugin = plugins/<nom>/plugin.py definissant on_message(texte) -> texte.
Meme liste blanche que le CMS : un plugin ne peut rien de dangereux.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

from core.config import INSTALL_DIR
from cms.validator import valider_code

REPERTOIRE = INSTALL_DIR / "plugins"


def _modules_valides() -> dict:
    modules = {}
    if not REPERTOIRE.exists():
        return modules
    for f in sorted(REPERTOIRE.glob("*/plugin.py")):
        code = f.read_text(encoding="utf-8")
        v = valider_code(code)
        if not v["ok"]:
            continue
        try:
            spec = importlib.util.spec_from_file_location(
                f"voanh_plugin_{f.parent.name}", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if hasattr(mod, "on_message"):
                modules[f.parent.name] = mod
        except Exception:
            continue
    return modules


def liste() -> list:
    """Plugins detects + etat de leur hook."""
    out = []
    if not REPERTOIRE.exists():
        return out
    valides = _modules_valides()
    for f in sorted(REPERTOIRE.glob("*/plugin.py")):
        out.append({"nom": f.parent.name, "charge": f.parent.name in valides})
    return out


def appliquer_on_message(texte: str) -> str:
    """Passe le message dans tous les plugins valides (chaine de hooks)."""
    for nom, mod in _modules_valides().items():
        try:
            sortie = mod.on_message(texte)
            if isinstance(sortie, str):
                texte = sortie
        except Exception:
            continue
    return texte
