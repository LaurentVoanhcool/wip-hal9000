# -*- coding: utf-8 -*-
"""Moteur critic-oracle : generateur + critique + arbitre.

Deux candidats generes differemment, un critique les compare, l'arbitre
fusionne le meilleur de chacun en reponse finale.
"""
from __future__ import annotations

from .base import Engine, AgentState

SYSTEME_A = ("Tu reponds en francais, style direct et operationnel.")
SYSTEME_B = ("Tu reponds en francais, style explique et detaille, avec exemples.")
SYSTEME_CRITIQUE = (
    "Tu compares deux reponses a la meme question. Dis ce que A fait mieux, "
    "ce que B fait mieux, et quelle information manque aux deux. 5 lignes max.")
SYSTEME_ORACLE = (
    "Tu es l'arbitre. Fusionne le meilleur de A et de B en UNE reponse "
    "finale en francais, complete et fiable. Pas de mention de A ou B.")

class CriticOracleEngine(Engine):
    name = "critic-oracle"
    description = "2 candidats, critique comparative, fusion par arbitre."

    async def run(self, state: AgentState) -> AgentState:
        state.note("critic-oracle : generation de 2 candidats")
        a = await self.llm(self.messages_avec_contexte(state, SYSTEME_A), max_tokens=1600)
        b = await self.llm(self.messages_avec_contexte(state, SYSTEME_B), max_tokens=1600)
        state.candidats += [a, b]
        state.note("critic-oracle : critique comparative")
        critique = await self.llm([
            {"role": "user", "content":
             f"Question :\n{state.message}\n\nReponse A :\n{a}\n\nReponse B :\n{b}\n\n"
             "Compare-les."}], max_tokens=400)
        state.note("critic-oracle : fusion (arbitre)")
        state.reponse = await self.llm([
            {"role": "user", "content":
             f"Question :\n{state.message}\n\nA :\n{a}\n\nB :\n{b}\n\n"
             f"Critique :\n{critique}\n\nFusionne en une reponse finale."}],
            max_tokens=2500)
        state.meta["moteur"] = self.name
        return state
