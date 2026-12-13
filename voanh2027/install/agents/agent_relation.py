# -*- coding: utf-8 -*-
"""AGENT MAITRE RELATION : produit la reponse la plus satisfaisante.

Combine : memoire en tiroirs (contexte) + moteur IA choisi (ou vote) +
hooks CMS (on_message) + reecriture finale. Peut demander clarification
si le message est trop ambigu.
"""
from __future__ import annotations

from core import db
from core.config import get
from memory import store
from .base import Agent

class AgentRelation(Agent):
    nom = "agent_relation"
    role = "Satisfaction optimale : memoire + moteur + reecriture."

    async def repondre(self, state, moteurs: dict, nom_moteur: str = "",
                       cms=None, plugins=None) -> dict:
        """Boucle principale du chat : etat -> moteur -> hooks -> reponse."""
        # 1. memoire : contexte pertinent
        souvenirs = store.recall(state.message, k=6)
        state.contexte_memoire = souvenirs
        state.note(f"memoire : {len(souvenirs)} souvenirs pertinents")
        # 2. clarification si vraiment trop court
        if len(state.message.strip()) < 3:
            state.reponse = "Peux-tu preciser ta question ?"
            state.meta["moteur"] = "relation"
            return self._pack(state)
        # 3. hooks plugins (avant moteur)
        message_effectif = state.message
        if plugins is not None:
            message_effectif = plugins.appliquer_on_message(message_effectif)
        state.message = message_effectif
        # 4. moteur actif (config) ou choisi
        nom = nom_moteur or db.setting("moteur_actif") or "critic-oracle"
        if nom not in moteurs:
            nom = next(iter(moteurs), "claude-style")
        moteur = moteurs[nom]
        state.note(f"moteur actif : {nom}")
        try:
            await moteur.run(state)
        except Exception as e:
            state.reponse = (f"Le moteur {nom} a echoue : {e}. "
                             "Verifie tes cles Agnes dans Config > API.")
        # 5. hooks CMS on_message (post-traitement)
        if cms is not None:
            state.reponse = cms.appliquer_on_message(state.reponse)
        state.meta["moteur"] = nom
        return self._pack(state)

    def _pack(self, state) -> dict:
        return {
            "reponse": state.reponse,
            "moteur": state.meta.get("moteur", ""),
            "etapes": state.etapes,
            "souvenirs": [
                {"tiroir": s["tiroir"], "apercu": s["contenu"][:120]}
                for s in state.contexte_memoire[:6]],
        }
