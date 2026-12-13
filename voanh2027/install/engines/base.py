# -*- coding: utf-8 -*-
"""Interface commune des moteurs IA.

Chaque moteur est un plugin : une classe Engine avec name + run(state).
AgentState porte le message, le contexte memoire, les candidats et la
reponse finale. Les moteurs appellant le pool Agnes via self.pool.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class AgentState:
    """Etat partage entre les moteurs et les agents."""
    message: str = ""
    historique: list = field(default_factory=list)      # [{role, content}]
    contexte_memoire: list = field(default_factory=list) # souvenirs recall()
    candidats: list = field(default_factory=list)        # reponses candidates
    reponse: str = ""
    etapes: list = field(default_factory=list)           # trace pour l'UI
    meta: dict = field(default_factory=dict)

    def note(self, texte: str) -> None:
        """Ajoute une etape visible dans l'UI (trace du raisonnement)."""
        self.etapes.append(texte)


class Engine:
    """Classe de base : sous-classer et implementer run()."""
    name: str = "base"
    description: str = ""

    def __init__(self, pool):
        self.pool = pool

    async def run(self, state: AgentState) -> AgentState:
        raise NotImplementedError

    # --------------------------------------------------------- helpers LLM
    async def llm(self, messages: list, max_tokens: int = 2048) -> str:
        r = await self.pool.txt2txt(messages, max_tokens=max_tokens)
        return self.pool._contenu(r)

    def messages_avec_contexte(self, state: AgentState,
                               consigne_systeme: str) -> list:
        """Construit messages[] = systeme + memoire + historique + message."""
        msgs = [{"role": "system", "content": consigne_systeme}]
        if state.contexte_memoire:
            extraits = "\n---\n".join(
                f"[tiroir {m['tiroir']}] {m['contenu'][:400]}"
                for m in state.contexte_memoire[:6])
            msgs.append({"role": "system", "content":
                         "Souvenirs pertinents de l'utilisateur :\n" + extraits})
        msgs += state.historique[-10:]
        msgs.append({"role": "user", "content": state.message})
        return msgs
