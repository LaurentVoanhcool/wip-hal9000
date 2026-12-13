# -*- coding: utf-8 -*-
"""Probes Agnes : test des 6 capacites par cle (txt2txt, txt2code,
code2code, code2txt, txt2img, img2txt).

Un probe complet consomme du quota : il est lance a la demande via
POST /api/agnes/probe, jamais automatiquement au demarrage.
"""
from __future__ import annotations

import base64

from core.logging_setup import journal
from .agnes_pool import POOL

log = journal("voanh2027.probes")

# Petite image PNG 1x1 rouge encodee (pour tester img2txt sans fichier)
_PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
DATAURI_1PX = "data:image/png;base64," + base64.b64encode(_PNG_1PX).decode()

CAPACITES = ["txt2txt", "txt2code", "code2code", "code2txt", "txt2img", "img2txt"]


async def _probe_cle(cle) -> dict:
    """Teste les 6 capacites sur UNE cle. Retourne {capacite: ok/ko+detail}."""
    from core import db
    resultat = {}
    # txt2txt
    try:
        r = await POOL.txt2txt([{"role": "user", "content": "Reponds juste : OK"}],
                               max_tokens=10)
        resultat["txt2txt"] = {"ok": bool(POOL._contenu(r)), "detail": ""}
    except Exception as e:
        resultat["txt2txt"] = {"ok": False, "detail": str(e)[:120]}
        cle.capacites = resultat
        return resultat
    # txt2code
    try:
        code = await POOL.txt2code("Fonction python add(a,b) qui retourne a+b.")
        resultat["txt2code"] = {"ok": "def add" in code, "detail": ""}
    except Exception as e:
        resultat["txt2code"] = {"ok": False, "detail": str(e)[:120]}
    # code2code
    try:
        code2 = await POOL.code2code("def add(a,b):\n    return a+b\n",
                                     "Renomme add en addition.")
        resultat["code2code"] = {"ok": "addition" in code2, "detail": ""}
    except Exception as e:
        resultat["code2code"] = {"ok": False, "detail": str(e)[:120]}
    # code2txt
    try:
        txt = await POOL.code2txt("def f():\n    return 1", "Que fait ce code ?")
        resultat["code2txt"] = {"ok": len(txt) > 5, "detail": ""}
    except Exception as e:
        resultat["code2txt"] = {"ok": False, "detail": str(e)[:120]}
    # txt2img
    try:
        uri = await POOL.txt2img("un simple carre rouge sur fond noir")
        resultat["txt2img"] = {"ok": bool(uri), "detail": ""}
    except Exception as e:
        resultat["txt2img"] = {"ok": False, "detail": str(e)[:120]}
    # img2txt
    try:
        desc = await POOL.img2txt(DATAURI_1PX, "De quelle couleur est cette image ?")
        resultat["img2txt"] = {"ok": len(desc) > 2, "detail": ""}
    except Exception as e:
        resultat["img2txt"] = {"ok": False, "detail": str(e)[:120]}
    cle.capacites = resultat
    db.audit("agnes_probe", f"cle={cle.masque} " + " ".join(
        f"{k}={'ok' if v['ok'] else 'ko'}" for k, v in resultat.items()))
    return resultat


async def probe_tout() -> dict:
    """Lance un probe sur toutes les cles disponibles."""
    POOL.recharger()
    resultats = {}
    for c in POOL._cles:
        if not c.dispo:
            resultats[c.masque] = {"ok": False, "detail": "cle indisponible (cooldown/evitee)"}
            continue
        resultats[c.masque] = await _probe_cle(c)
    return resultats
