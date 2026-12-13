# -*- coding: utf-8 -*-
"""Moteur tree-of-thought : arbre d'idees avec elagage.

Genere 3 branches d'approche, les note (LLM juge), developpe la meilleure.
"""
from __future__ import annotations

from .base import Engine, AgentState

SYSTEME_BRANCHES = (
    "Propose 3 approches DIFFERENTES pour repondre a la question. "
    "Format : 1. <approche> — <pourquoi>. 2 lignes par approche max.")
SYSTEME_ELAGAGE = (
    "Tu es un juge. Note chaque approche de 0 a 10 (pertinence, faisabilite). "
    "Reponds UNIQUEMENT : meilleure = <numero>.")
SYSTEME_DEVELOPPEMENT = (
    "Developpe l'approche choisie en une reponse complete en francais.")

class TreeOfThoughtEngine(Engine):
    name = "tree-of-thought"
    description = "3 branches d'idees, elagage par notation, developpement."

    async def run(self, state: AgentState) -> AgentState:
        state.note("tot : generation de 3 branches")
        branches = await self.llm(self.messages_avec_contexte(state, SYSTEME_BRANCHES),
                                  max_tokens=500)
        state.candidats.append(branches)
        state.note("tot : elagage (notation des branches)")
        juge = await self.llm([
            {"role": "user", "content":
             f"Question :\n{state.message}\n\nApproches :\n{branches}\n\n"
             "Quelle est la meilleure ?"}], max_tokens=60)
        try:
            numero = int("".join(ch for ch in juge if ch.isdigit())[:1] or 1)
        except Exception:
            numero = 1
        numero = min(max(numero, 1), 3)
        ligne = [l for l in branches.splitlines() if l.strip().startswith(f"{numero}.")]
        choix = ligne[0] if ligne else branches[:200]
        state.note(f"tot : branche {numero} retenue")
        state.reponse = await self.llm([
            *self.messages_avec_contexte(state, SYSTEME_DEVELOPPEMENT),
            {"role": "user", "content": f"Approche retenue :\n{choix}"}],
            max_tokens=2500)
        state.meta["moteur"] = self.name
        return state
