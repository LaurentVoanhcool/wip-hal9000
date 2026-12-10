"""
charts.py — Les graphiques que HAL choisit lui-même.

HAL est au sommet de la pyramide : il voit toutes les données (chat,
mémoire, codex, radio, images, arsenal, cerveau), choisit LE graphique
le plus pertinent du moment (type, titre, jeu de données), l'explique
en une phrase d'insight, et le propose à l'utilisateur.

Le rendu est client (Chart.js via CDN) — le serveur ne produit qu'une
spec légère et vérifiée. Aucune dépendance Python supplémentaire.
"""

from __future__ import annotations

import json
import logging
import time

import db
from llm import call_llm

logger = logging.getLogger("hal.asimov.charts")

DATASETS_DOC = (
    "- chat_par_jour : messages par jour (7 derniers jours)\n"
    "- memoire_par_tiroir : nombre de fiches par tiroir de mémoire\n"
    "- codex_par_chapitre : versets écrits par chapitre du Codex\n"
    "- codex_scores : score moyen des dernières lectures du Codex\n"
    "- radio_par_statut : épisodes radio par statut (done/failed/…)\n"
    "- images_par_jour : œuvres générées par jour\n"
    "- cerveau_par_type : entrées du journal du cerveau par type\n"
    "- arsenal_par_outil : sorties produites par outil de l'arsenal")


def _chat_par_jour() -> tuple[list, list]:
    rows = db.db().execute(
        "SELECT date(created_at, 'unixepoch', 'localtime') AS d, "
        "COUNT(*) AS n FROM chat_log WHERE created_at > ? GROUP BY d "
        "ORDER BY d", (time.time() - 7 * 86400,)).fetchall()
    return [r["d"][5:] for r in rows], [r["n"] for r in rows]


def _memoire_par_tiroir() -> tuple[list, list]:
    rows = db.db().execute(
        "SELECT drawer, COUNT(*) AS n FROM memories GROUP BY drawer "
        "ORDER BY n DESC LIMIT 8").fetchall()
    return [r["drawer"][:16] for r in rows], [r["n"] for r in rows]


def _codex_par_chapitre() -> tuple[list, list]:
    try:
        rows = db.db().execute(
            "SELECT chapter, COUNT(*) AS n FROM codex_verses GROUP BY "
            "chapter ORDER BY n DESC LIMIT 8").fetchall()
        return [r["chapter"][:16] for r in rows], [r["n"] for r in rows]
    except Exception:
        return [], []


def _codex_scores() -> tuple[list, list]:
    try:
        rows = db.db().execute(
            "SELECT lens_lbl, avg FROM codex_readings ORDER BY id DESC "
            "LIMIT 8").fetchall()
        return [r["lens_lbl"][:18] for r in rows], [r["avg"] for r in rows]
    except Exception:
        return [], []


def _radio_par_statut() -> tuple[list, list]:
    try:
        rows = db.db().execute(
            "SELECT status, COUNT(*) AS n FROM episodes GROUP BY status"
        ).fetchall()
        return [r["status"] for r in rows], [r["n"] for r in rows]
    except Exception:
        return [], []


def _images_par_jour() -> tuple[list, list]:
    try:
        rows = db.db().execute(
            "SELECT date(created_at, 'unixepoch', 'localtime') AS d, "
            "COUNT(*) AS n FROM images WHERE created_at > ? GROUP BY d "
            "ORDER BY d", (time.time() - 7 * 86400,)).fetchall()
        return [r["d"][5:] for r in rows], [r["n"] for r in rows]
    except Exception:
        return [], []


def _cerveau_par_type() -> tuple[list, list]:
    try:
        rows = db.db().execute(
            "SELECT kind, COUNT(*) AS n FROM brain_journal GROUP BY kind "
            "ORDER BY n DESC LIMIT 8").fetchall()
        return [r["kind"] for r in rows], [r["n"] for r in rows]
    except Exception:
        return [], []


def _arsenal_par_outil() -> tuple[list, list]:
    try:
        rows = db.db().execute(
            "SELECT tool, COUNT(*) AS n FROM arsenal_outputs GROUP BY tool"
        ).fetchall()
        return [r["tool"] for r in rows], [r["n"] for r in rows]
    except Exception:
        return [], []


BUILDERS = {
    "chat_par_jour": ("bar", _chat_par_jour),
    "memoire_par_tiroir": ("bar", _memoire_par_tiroir),
    "codex_par_chapitre": ("bar", _codex_par_chapitre),
    "codex_scores": ("line", _codex_scores),
    "radio_par_statut": ("pie", _radio_par_statut),
    "images_par_jour": ("line", _images_par_jour),
    "cerveau_par_type": ("bar", _cerveau_par_type),
    "arsenal_par_outil": ("bar", _arsenal_par_outil),
}


def init_tables() -> None:
    db.db().execute(
        "CREATE TABLE IF NOT EXISTS charts_log ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
        "spec TEXT NOT NULL)")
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


def quick_stats() -> str:
    parts = []
    for key, (_, builder) in BUILDERS.items():
        try:
            labels, data = builder()
            if data:
                parts.append(f"{key} : {sum(v for v in data if isinstance(v, (int, float)))} "
                             f"({len(data)} points)")
        except Exception:
            continue
    return "\n".join(parts) or "(système presque vide)"


async def chart_spec() -> dict:
    """L'IA choisit le graphique le plus pertinent et l'explique."""
    init_tables()
    raw = await call_llm(
        "Tu es HAL 9000 au sommet de la pyramide : tu vois toute "
        "l'activité de ton système et tu choisis LE graphique le plus "
        "parlant pour ton utilisateur en ce moment.\n\nJeux de données "
        "disponibles :\n" + DATASETS_DOC + "\n\nÉtat actuel :\n"
        + quick_stats() + "\n\nRends STRICTEMENT ce JSON : "
        '{"dataset": "<une des clés ci-dessus>", '
        '"type": "<bar|line|pie|radar>", '
        '"title": "<titre court et clair>", '
        '"insight": "<ce que le graphique révèle, 25 mots max>"}',
        "Choisis uniquement, JSON strict.", temperature=0.8, max_tokens=250)
    data = _parse_json(raw)
    if not data or data.get("dataset") not in BUILDERS:
        return {"ok": False, "error": "choix illisible"}
    key = data["dataset"]
    def_type, builder = BUILDERS[key]
    labels, values = builder()
    if not values:
        return {"ok": False, "error": f"pas encore de données pour {key}"}
    if key == "codex_scores":
        def_type = "line"
    spec = {
        "ok": True, "ts": time.time(),
        "type": str(data.get("type", def_type)) if key != "codex_scores"
                else "line",
        "title": str(data.get("title", key))[:80],
        "insight": str(data.get("insight", ""))[:300],
        "labels": labels, "data": values,
    }
    db.db().execute(
        "INSERT INTO charts_log (ts, spec) VALUES (?, ?)",
        (time.time(), json.dumps(spec, ensure_ascii=False)[:4000]))
    db.db().execute(
        "DELETE FROM charts_log WHERE id NOT IN (SELECT id FROM charts_log "
        "ORDER BY id DESC LIMIT 20)")
    db.db().commit()
    return spec


def history(limit: int = 10) -> list[dict]:
    init_tables()
    rows = db.db().execute(
        "SELECT ts, spec FROM charts_log ORDER BY id DESC LIMIT ?",
        (limit,)).fetchall()
    out = []
    for r in rows:
        try:
            out.append(json.loads(r["spec"]))
        except (ValueError, TypeError):
            continue
    return out
