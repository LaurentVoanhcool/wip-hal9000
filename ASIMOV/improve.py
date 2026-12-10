"""
improve.py — La fourmi : auto-amélioration du code de HAL 9000 R1.

Principe demandé :
    - le code source est DUPLIQUÉ dans data/experimental/,
    - une clé API (l'IA « petite fourmi ») relit un fichier à la fois et
      INVENTE des options et des améliorations : le fichier amélioré est
      écrit dans la copie expérimentale (jamais directement en live),
    - chaque amélioration devient une « proposition » avec un résumé,
    - l'utilisateur peut SWAPPER à tout moment entre l'IA de base et
      l'IA expérimentale (`set_mode`), et appliquer un fichier
      expérimental en live (`apply` — avec sauvegarde automatique du
      fichier d'origine dans data/backups/).

Sécurité : tout code proposé est validé par `ast.parse` avant d'être
accepté ; l'application est manuelle (bouton) et réversible (backups).
"""

from __future__ import annotations

import ast
import json
import logging
import shutil
import time
from pathlib import Path

import prompts
import db
from keys import PRIORITY_BULK
from llm import call_llm

logger = logging.getLogger("hal.asimov.improve")

BASE_DIR = Path(__file__).resolve().parent
EXPERIMENTAL_DIR = BASE_DIR / "data" / "experimental"
BACKUP_DIR = BASE_DIR / "data" / "backups"

SOURCE_FILES = ["server.py", "keys.py", "llm.py", "db.py", "memory.py",
                "radio.py", "imaging.py", "birth.py", "voice.py"]

def ant_system() -> str:
    return prompts.get_prompt("ant")


def duplicate_sources() -> list[str]:
    EXPERIMENTAL_DIR.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in SOURCE_FILES:
        src = BASE_DIR / name
        if src.exists():
            shutil.copy2(src, EXPERIMENTAL_DIR / name)
            copied.append(name)
    return copied


def experimental_version(filename: str) -> str | None:
    path = EXPERIMENTAL_DIR / filename
    if path.exists():
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return None
    return None


def set_mode(mode: str) -> dict:
    if mode not in ("base", "experimental"):
        return {"error": "mode invalide (base|experimental)"}
    db.set_config("ia_mode", mode)
    return {"mode": mode}


def get_mode() -> str:
    return db.get_config("ia_mode", "base")


def list_proposals(limit: int = 30) -> list[dict]:
    rows = db.db().execute(
        "SELECT id, filename, summary, code_path, status, created_at "
        "FROM code_proposals ORDER BY id DESC LIMIT ?", (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


async def run_ant(filename: str | None = None) -> dict:
    """Une passe de la fourmi : améliore un fichier (dupliqué).

    La fourmi apprend de ses échecs : le prompt contient les incidents
    récents (debug.log) et les retours de l'utilisateur, pour ne plus
    reproposer la même chose en boucle.
    """
    if not EXPERIMENTAL_DIR.exists() or \
            not any(EXPERIMENTAL_DIR.glob("*.py")):
        duplicate_sources()
    filename = filename or SOURCE_FILES[int(time.time()) % len(SOURCE_FILES)]
    live = (BASE_DIR / filename).read_text(encoding="utf-8")
    notes = db.get_config("ant_notes", "")
    feedback = db.get_config("ant_feedback", "")
    try:
        import debuglog
        errors = "\n".join(debuglog.errors_recent(30)[-8:])
    except Exception:
        errors = ""
    prompt = (
        f"FICHIER : {filename}\n\n"
        f"NOTES DES AMÉLIORATIONS PRÉCÉDENTES :\n{notes or '(aucune)'}\n\n"
        f"RETOURS DE L'UTILISATEUR (problèmes à corriger en PRIORITÉ, "
        f"ne les ignore pas) :\n{feedback or '(aucun)'}\n\n"
        f"INCIDENTS RÉCENTS DU SYSTÈME (debug.log) :\n{errors or '(aucun)'}\n\n"
        f"CODE ACTUEL :\n```python\n{live}\n```"
    )
    raw = await call_llm(ant_system(), prompt, priority=PRIORITY_BULK,
                         temperature=0.8, max_tokens=4000)
    if not raw:
        return {"error": "pas de clé ou réponse vide"}
    try:
        start, end = raw.find("{"), raw.rfind("}")
        data = json.loads(raw[start:end + 1])
        summary, code = data.get("summary", ""), data.get("code", "")
    except (ValueError, TypeError):
        return {"error": "réponse fourmi illisible"}
    if not code.strip():
        return {"error": "code vide"}
    try:
        ast.parse(code)
    except SyntaxError as exc:
        return {"error": f"code proposé invalide : {exc}"}
    code_path = EXPERIMENTAL_DIR / filename
    code_path.write_text(code, encoding="utf-8")
    ok, test = quick_import_test(code_path)
    status = "proposed" if ok else "auto_rejected"
    cur = db.db().execute(
        "INSERT INTO code_proposals (filename, summary, code_path, status, "
        "created_at) VALUES (?, ?, ?, ?, ?)",
        (filename, summary, str(code_path), status, time.time()),
    )
    db.db().commit()
    db.set_config("ant_notes", (notes + f"\n- {filename}: {summary}").strip()
                  [-2000:])
    if not ok:
        code_path.unlink(missing_ok=True)
        try:
            import debuglog
            debuglog.record("fourmi",
                            f"proposition auto-rejetée ({filename}) : {test}")
        except Exception:
            pass
        return {"error": f"proposition auto-rejetée — test à chaud échoué : {test}"}
    return {"proposal_id": cur.lastrowid, "filename": filename,
            "summary": summary, "test": test}


def quick_import_test(path: Path) -> tuple[bool, str]:
    """Test à chaud : le code proposé se compile ET s'importe sans erreur."""
    try:
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
    except SyntaxError as exc:
        return False, f"SyntaxError : {exc}"
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            f"ant_test_{path.stem}_{int(time.time())}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return True, "import OK"
    except Exception as exc:
        return False, f"import échoué : {str(exc)[:200]}"


def set_feedback(text: str) -> None:
    """L'utilisateur raconte un problème → la fourmi en tient compte."""
    db.set_config("ant_feedback", str(text)[:2000])


def apply_proposal(proposal_id: int) -> dict:
    row = db.db().execute(
        "SELECT filename, code_path FROM code_proposals WHERE id = ?",
        (proposal_id,),
    ).fetchone()
    if row is None:
        return {"error": "proposition inconnue"}
    code_path = Path(row["code_path"])
    if not code_path.exists():
        return {"error": "fichier expérimental absent"}
    live = BASE_DIR / row["filename"]
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backup = BACKUP_DIR / f"{row['filename']}.{int(time.time())}.bak"
    shutil.copy2(live, backup)
    shutil.copy2(code_path, live)
    db.db().execute(
        "UPDATE code_proposals SET status='applied' WHERE id = ?",
        (proposal_id,),
    )
    db.db().commit()
    return {"applied": row["filename"], "backup": str(backup),
            "note": "redémarre le serveur pour charger le fichier appliqué"}
