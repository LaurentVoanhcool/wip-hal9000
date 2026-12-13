# -*- coding: utf-8 -*-
"""Tiroirs de memoire : CRUD des tiroirs et de leurs regles de routage."""
from __future__ import annotations

import json

from core import db

def liste() -> list:
    """Tous les tiroirs avec leur nombre de souvenirs."""
    rows = db.q("SELECT d.id, d.name, d.description, d.rule_json, "
                "COUNT(m.id) AS n FROM drawers d "
                "LEFT JOIN memories m ON m.category = d.name "
                "GROUP BY d.id ORDER BY d.id")
    return rows

def creer(nom: str, description: str = "", regles: dict | None = None) -> dict:
    """Cree un tiroir (le nom devient une categorie de memories)."""
    if not nom.strip():
        return {"ok": False, "erreur": "nom vide"}
    try:
        db.w("INSERT INTO drawers(name, description, rule_json) VALUES(?,?,?)",
             (nom.strip(), description, json.dumps(regles or {}, ensure_ascii=False)))
        return {"ok": True, "tiroir": nom.strip()}
    except Exception as e:
        return {"ok": False, "erreur": str(e)[:150]}

def regles(nom: str) -> dict:
    """Regles de routage JSON d'un tiroir."""
    r = db.q("SELECT rule_json FROM drawers WHERE name=?", (nom,))
    try:
        return json.loads(r[0]["rule_json"] or "{}") if r else {}
    except Exception:
        return {}

def supprimer(nom: str) -> dict:
    """Supprime un tiroir vide uniquement (pas de destruction de souvenirs)."""
    n = db.q("SELECT COUNT(*) AS n FROM memories WHERE category=?", (nom,))[0]["n"]
    if n:
        return {"ok": False, "erreur": f"tiroir non vide ({n} souvenirs)"}
    db.w("DELETE FROM drawers WHERE name=?", (nom,))
    return {"ok": True}
