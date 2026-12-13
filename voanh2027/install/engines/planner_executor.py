# -*- coding: utf-8 -*-
"""Moteur planner-executor : plan separe de l'execution.

1. LLM planifie (etapes numerotees). 2. LLM execute en suivant le plan.
"""
from __future__ import annotations

from .base import Engine, AgentState

SYSTEME_PLAN = (
    "Tu planifies sans repondre : liste les etapes numerotees pour repondre "
    "a la question (max 5 etapes, une ligne chacune).")
SYSTEME_EXEC = (
    "Tu executes le plan etapes par etapes et donnes la reponse finale "
    "en francais. N'affiche pas le plan.")

class PlannerExecutorEngine(Engine):
    name = "planner-executor"
    description = "Plan explicite puis execution suivie."

    async def run(self, state: AgentState) -> AgentState:
        state.note("planner : elaboration du plan")
        plan = await self.llm(self.messages_avec_contexte(state, SYSTEME_PLAN),
                              max_tokens=400)
        state.meta["plan"] = plan
        for l in plan.splitlines()[:5]:
            if l.strip():
                state.note("plan : " + l.strip()[:100])
        state.note("executor : execution du plan")
        messages = self.messages_avec_contexte(state, SYSTEME_EXEC)
        messages.append({"role": "user", "content": f"Plan a suivre :\n{plan}"})
        state.reponse = await self.llm(messages, max_tokens=2500)
        state.meta["moteur"] = self.name
        return state
