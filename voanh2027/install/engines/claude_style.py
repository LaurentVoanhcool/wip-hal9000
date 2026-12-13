# -*- coding: utf-8 -*-
"""Moteur claude-style : raisonnement etendu, preference pour la nuance.

Un premier passage interieur (analyse silencieuse) nourrit une reponse
finale nuancee, avec les incertitudes assumees.
"""
from __future__ import annotations

from .base import Engine, AgentState

SYSTEME_ANALYSE = (
    "Tu analyses en silence la question de l'utilisateur : enjeux, angles "
    "morts, ce qui n'est pas dit. Liste 3 points max. Pas de reponse finale.")
SYSTEME_FINAL = (
    "Tu reponds en francais, avec nuance et precision. Tu distingues ce qui "
    "est sur de ce qui est probable. Style clair, structure, sans flatterie.")

class ClaudeStyleEngine(Engine):
    name = "claude-style"
    description = "Raisonnement etendu, reponse nuancee, incertitudes assumees."

    async def run(self, state: AgentState) -> AgentState:
        state.note("claude-style : analyse silencieuse de la question")
        analyse = await self.llm(self.messages_avec_contexte(state, SYSTEME_ANALYSE),
                                 max_tokens=400)
        state.note("claude-style : redaction de la reponse nuancee")
        messages = self.messages_avec_contexte(state, SYSTEME_FINAL)
        messages.append({"role": "user", "content":
                         "Ton analyse interieure (ne la recopie pas telle "
                         "quelle, sert-t'en) :\n" + analyse[:1500]})
        state.reponse = await self.llm(messages, max_tokens=2500)
        state.meta["moteur"] = self.name
        return state
