# -*- coding: utf-8 -*-
"""Moteur experimental-multi : orchestre 3 sous-moteurs et vote.

Fait tourner reflexion, planner-executor et claude-style sur le meme
message, puis un vote LLM designe la meilleure reponse (par position,
pour eviter les biais de contenu).
"""
from __future__ import annotations

from .base import Engine, AgentState
from .reflexion import ReflexionEngine
from .planner_executor import PlannerExecutorEngine
from .claude_style import ClaudeStyleEngine

SYSTEME_VOTE = (
    "Tu es un jury. Trois reponses (1, 2, 3) a la meme question. "
    "Reponds UNIQUEMENT : gagnant = <numero>. Justification interdite.")

class ExperimentalMultiEngine(Engine):
    name = "experimental-multi"
    description = "3 moteurs en parallele, vote du jury LLM."

    async def run(self, state: AgentState) -> AgentState:
        state.note("multi : lancement de 3 sous-moteurs")
        sous = [ReflexionEngine(self.pool), PlannerExecutorEngine(self.pool),
                ClaudeStyleEngine(self.pool)]
        import asyncio
        resultats = await asyncio.gather(*(e.run(state) for e in sous),
                                         return_exceptions=True)
        candidats = []
        for r in resultats:
            if isinstance(r, Exception):
                state.note(f"multi : sous-moteur en echec ({r})")
            elif r.reponse:
                candidats.append(r.reponse)
        if not candidats:
            state.reponse = "Les trois sous-moteurs ont echoue (cles Agnes ?)."
            state.meta["moteur"] = self.name
            return state
        if len(candidats) == 1:
            state.reponse = candidats[0]
        else:
            blocs = "\n\n".join(f"--- Reponse {i+1} ---\n{c[:1500]}"
                                for i, c in enumerate(candidats))
            vote = await self.llm([
                {"role": "user", "content":
                 f"Question :\n{state.message}\n\n{blocs}\n\nQui gagne ?"}],
                max_tokens=30)
            try:
                g = int("".join(ch for ch in vote if ch.isdigit())[:1] or 1)
            except Exception:
                g = 1
            g = min(max(g, 1), len(candidats))
            state.note(f"multi : vote -> reponse {g}")
            state.reponse = candidats[g - 1]
        state.meta["moteur"] = self.name
        return state
