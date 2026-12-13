# -*- coding: utf-8 -*-
"""STT : faster-whisper si installe, sinon message de repli clair.

Le module lourd est OPTIONNEL (voir requirements.txt / README) : sans lui,
le bouton micro explique comment l'activer au lieu de planter.
"""
from __future__ import annotations

from core.config import DATA

_dispo: dict = {}

def disponible() -> bool:
    """True si faster-whisper (ou whisper) est importable."""
    if "ok" not in _dispo:
        try:
            import faster_whisper  # noqa
            _dispo["ok"] = True
            _dispo["lib"] = "faster-whisper"
        except Exception:
            try:
                import whisper  # noqa
                _dispo["ok"] = True
                _dispo["lib"] = "whisper"
            except Exception:
                _dispo["ok"] = False
                _dispo["lib"] = ""
    return _dispo["ok"]


def bibliotheque() -> str:
    disponible()
    return _dispo.get("lib", "")


def transcrire(chemin_audio, langue: str = "fr") -> dict:
    """Transcrit un fichier audio -> {texte}. Necessite whisper."""
    if not disponible():
        return {"ok": False, "erreur":
                "STT indisponible : installe faster-whisper (pip install "
                "faster-whisper) puis relance."}
    try:
        from faster_whisper import WhisperModel
        modele = WhisperModel("base", device="cpu", compute_type="int8")
        segments, _ = modele.transcribe(str(chemin_audio), language=langue)
        texte = " ".join(s.text.strip() for s in segments)
        return {"ok": True, "texte": texte}
    except Exception as e:
        return {"ok": False, "erreur": str(e)[:200]}
