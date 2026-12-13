# -*- coding: utf-8 -*-
"""TTS : pyttsx3 (SAPI Windows, offline) avec repli silencieux.

Voix homme/femme detectees parmi les voix installees. Le fichier WAV
est ecrit dans data/tts/ et servi par /tts/<fichier>.
"""
from __future__ import annotations

import re
import time
import wave
from pathlib import Path

from core.config import DATA

REPERTOIRE = DATA / "tts"

_cache_moteur = None

def _moteur():
    global _cache_moteur
    if _cache_moteur is None:
        try:
            import pyttsx3
            _cache_moteur = pyttsx3.init()
        except Exception:
            _cache_moteur = False
    return _cache_moteur or None


def voix_disponibles() -> dict:
    """Liste les voix installees (id + genre heuristique)."""
    moteur = _moteur()
    if not moteur:
        return {"disponible": False, "voix": []}
    out = []
    for v in moteur.getProperty("voices"):
        ident = getattr(v, "id", "")
        nom = getattr(v, "name", ident)
        genre = "femme" if any(m in nom.lower() for m in
                               ("female", "julie", "hortense", "denise",
                                "virginie", "audrey", "zira")) else "homme"
        out.append({"id": ident, "nom": nom, "genre": genre})
    return {"disponible": True, "voix": out}


def synthetiser(texte: str, genre: str = "femme") -> str:
    """Synthetise un texte -> chemin relatif /tts/<fichier>.wav ('' si KO)."""
    moteur = _moteur()
    if not moteur or not (texte or "").strip():
        return ""
    REPERTOIRE.mkdir(parents=True, exist_ok=True)
    fichier = REPERTOIRE / f"tts-{int(time.time()*1000)}.wav"
    try:
        vocales = voix_disponibles()
        cible = None
        for v in vocales["voix"]:
            if v["genre"] == genre:
                cible = v["id"]
                break
        if cible:
            moteur.setProperty("voice", cible)
        moteur.setProperty("rate", 175)
        moteur.save_to_file(texte[:1500], str(fichier))
        moteur.runAndWait()
    except Exception:
        return ""
    if fichier.exists() and fichier.stat().st_size > 100:
        return "/tts/" + fichier.name
    return ""


def wav_valide(chemin: Path) -> bool:
    """Verifie qu'un WAV est lisible (evite de servir un fichier corrompu)."""
    try:
        with wave.open(str(chemin), "rb") as w:
            return w.getnframes() > 0
    except Exception:
        return False
