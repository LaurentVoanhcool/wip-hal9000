"""debuglog.py — Mémoire des incidents de HAL 9000 ASIMOV.

Tout ce qui se passe (erreurs, warnings, diagnostic d'installation) finit
dans data/debug/debug.log. HAL en a conscience : un outil du cerveau
(read_debug_log) lui permet de relire ses incidents et de proposer une
solution, et l'étape de ronde conscience→vigilance surveille le fichier.

Le fichier data/debug/prompt_repare.txt contient un prompt prêt à coller
(dans le chat de HAL, ou chez une autre IA) qui explique l'erreur et
demande un correctif pas à pas.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

logger = logging.getLogger("hal.asimov.debuglog")

DEBUG_DIR = Path(__file__).resolve().parent / "data" / "debug"
DEBUG_LOG = DEBUG_DIR / "debug.log"
INSTALL_REPORT = DEBUG_DIR / "install_report.txt"
PROMPT_REPARE = DEBUG_DIR / "prompt_repare.txt"

_MAX_BYTES = 400_000
_inited = False


def init() -> None:
    """Branche un handler fichier sur les loggers hal.* (une seule fois)."""
    global _inited
    if _inited:
        return
    try:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        if DEBUG_LOG.exists() and DEBUG_LOG.stat().st_size > _MAX_BYTES:
            DEBUG_LOG.unlink()
        handler = logging.FileHandler(DEBUG_LOG, encoding="utf-8")
        handler.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s : %(message)s"))
        root = logging.getLogger("hal")
        root.addHandler(handler)
        root.setLevel(logging.INFO)
        _inited = True
    except OSError as exc:
        logger.warning("debuglog indisponible : %s", exc)


def record(source: str, text: str) -> None:
    """Écrit une ligne horodatée dans debug.log (incidents, décisions)."""
    init()
    try:
        with DEBUG_LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{source}] "
                     f"{str(text)[:500]}\n")
    except OSError:
        pass


def tail(n: int = 40) -> list[str]:
    """Les n dernières lignes du debug (pour l'IA et l'UI)."""
    try:
        lines = DEBUG_LOG.read_text(encoding="utf-8", errors="replace")\
            .splitlines()
        return lines[-n:]
    except OSError:
        return ["(pas encore de fichier debug)"]


def errors_recent(n: int = 60) -> list[str]:
    """Les lignes ERROR/WARNING/échec récentes, pour la vigilance."""
    lines = tail(n)
    return [l for l in lines
            if "[ERROR]" in l or "[WARNING]" in l or "échec" in l.lower()
            or "[PROBLEME]" in l]


def write_prompt_repare(problem: str, report: str = "") -> Path:
    """Génère/rafraîchit le prompt « répare » avec le problème expliqué."""
    init()
    try:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        PROMPT_REPARE.write_text(
            "PROMPT RÉPARE — HAL 9000 ASIMOV\n"
            "================================\n\n"
            "Tu es HAL 9000 ASIMOV, ma propre IA locale. Voici un problème\n"
            "survenu sur mon installation. Analyse-le PAS À PAS :\n"
            "1) explique la cause probable en une phrase simple ;\n"
            "2) donne la solution exacte (commande .bat, pip, clic) ;\n"
            "3) si le fichier debug.log en bas contient des indices, cite-les ;\n"
            "4) dis-moi comment VÉRIFIER que c'est réparé.\n"
            "Réponds en français, court et concret.\n\n"
            f"PROBLÈME : {problem}\n\n"
            "RAPPORT D'INSTALLATION :\n" + (report or "(voir install_report.txt)")
            + "\n\nFIN DE DEBUG.LOG (extrait) :\n" + "\n".join(tail(30)),
            encoding="utf-8")
    except OSError:
        pass
    return PROMPT_REPARE


def status() -> dict:
    try:
        size = DEBUG_LOG.stat().st_size
    except OSError:
        size = 0
    return {"log": str(DEBUG_LOG), "tail": tail(25),
            "errors_recent": errors_recent(25)[-10:],
            "prompt_repare": str(PROMPT_REPARE)
            if PROMPT_REPARE.exists() else None,
            "size": size}
