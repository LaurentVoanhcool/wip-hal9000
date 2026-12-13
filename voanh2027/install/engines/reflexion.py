# -*- coding: utf-8 -*-
"""Moteur reflexion : auto-critique + iteration.

Brouillon -> critique structurée -> version finale corrigee.
"""
from __future__ import annotations

from .base import Engine, AgentState

SYSTEME_BROUILLON = "Tu reponds en francais a la question. Brouillon direct."
SYSTEME_CRITIQUE = (
    "Tu critiques cette reponse : erreurs factuelles, ce qui manque, "
    "clarte. Liste 3 points max, pas de nouvelle reponse.")
SYSTEME_FINAL = (
    "Tu reecris la reponse en integrant la critique. Francais, final, "
    "sans mention du processus.")

class ReflexionEngine(Engine):
    name = "reflexion"
    description = "Brouillon -> auto-critique -> version corrigee."

    async def run(self, state: AgentState) -> AgentState:
        state.note("reflexion : brouillon")
        brouillon = await self.llm(self.messages_avec_contexte(state, SYSTEME_BROUILLON),
                                   max_tokens=1500)
        state.candidats.append(brouillon)
        state.note("reflexion : auto-critique")
        critique = await self.llm([
            {"role": "user", "content":
             f"Question :\n{state.message}\n\nReponse :\n{brouillon}\n\n"
             "Critique cette reponse (3 points max)."}], max_tokens=400)
        state.note("reflexion : reecriture finale")
        state.reponse = await self.llm([
            {"role": "user", "content":
             f"Question :\n{state.message}\n\nBrouillon :\n{brouillon}\n\n"
             f"Critique :\n{critique}\n\nReecris la reponse finale."}],
            max_tokens=2500)
        state.meta["moteur"] = self.name
        return state
