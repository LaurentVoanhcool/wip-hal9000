# -*- coding: utf-8 -*-
"""Moteur react : boucle Reason + Act classique.

Chaque tour : Pense (raisonnement court) puis Agis (action possible).
Actions disponibles : memoire (chercher un souvenir) / fin (repondre).
Pas d'outils externes ici : la boucle reste sure et rapide.
"""
from __future__ import annotations

import json

from .base import Engine, AgentState
from memory import store

SYSTEME = (
    "Tu es un agent Reason+Act. A chaque tour, reponds UNIQUEMENT en JSON : "
    '{"pensee": "...", "action": "memoire|fin", "argument": "..."}. '
    "action=memoire : cherche un souvenir (argument = requete). "
    "action=fin : argument = ta reponse finale complete en francais.")

MAX_TOURS = 4

class ReactEngine(Engine):
    name = "react"
    description = "Boucle Reason+Act : raisonne, cherche en memoire, repond."

    async def run(self, state: AgentState) -> AgentState:
        for tour in range(MAX_TOURS):
            state.note(f"react : tour {tour + 1}/{MAX_TOURS}")
            messages = self.messages_avec_contexte(state, SYSTEME)
            brut = await self.llm(messages, max_tokens=700)
            try:
                j = json.loads(brut[brut.find("{"): brut.rfind("}") + 1])
            except Exception:
                state.reponse = brut
                state.meta["moteur"] = self.name
                return state
            state.note(f"react pensee : {str(j.get('pensee',''))[:120]}")
            if j.get("action") == "fin":
                state.reponse = j.get("argument", brut)
                break
            # action = memoire : chercher et reinjecter
            trouvailles = store.recall(j.get("argument", state.message), k=3)
            for t in trouvailles:
                state.contexte_memoire.append(t)
            state.note(f"react : {len(trouvailles)} souvenirs ajoutes")
        else:
            if not state.reponse:
                state.reponse = await self.llm(self.messages_avec_contexte(
                    state, "Reponds en francais a la question de l'utilisateur."),
                    max_tokens=2000)
        state.meta["moteur"] = self.name
        return state
