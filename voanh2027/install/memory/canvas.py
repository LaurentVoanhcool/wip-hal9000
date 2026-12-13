# -*- coding: utf-8 -*-
"""Toile de souvenirs : construction du graphe memoire pour l'UI.

Reutilise memory/store.canvas() et y ajoute une mise en forme simple
(noeuds colores par tiroir, arêtes ponderees).
"""
from __future__ import annotations

from . import store

COULEURS = {
    "chat": "#00e5ff", "code": "#3ddc84", "outils": "#ffcc00",
    "selfimprove": "#ff2d40", "images": "#bb86fc",
    "utilisateur": "#00e5ff", "relation": "#3ddc84",
}

def graphe(limite: int = 120) -> dict:
    """Graphe pret pour l'affichage : noeuds + aretes + couleurs."""
    brut = store.canvas(limite)
    noeuds = [{
        "id": n["id"],
        "tiroir": n["category"],
        "apercu": n["apercu"],
        "couleur": COULEURS.get(n["category"], "#6c8496"),
    } for n in brut["nœuds"]]
    return {"noeuds": noeuds, "aretes": brut["aretes"]}
