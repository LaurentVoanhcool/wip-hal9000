# -*- coding: utf-8 -*-
"""Tests moteurs : registre, etat, construction des messages (sans LLM)."""
from engines import tous
from engines.base import AgentState


class FauxPool:
    """Pool factice : reponses deterministes, jamais de reseau."""

    async def txt2txt(self, messages, max_tokens=100, **kw):
        return {"choices": [{"message": {"content": "REPONSE_TEST"}}]}

    @staticmethod
    def _contenu(r):
        return r["choices"][0]["message"]["content"]


def test_registre_7_moteurs():
    moteurs = tous(FauxPool())
    attendus = {"claude-style", "react", "reflexion", "tree-of-thought",
                "planner-executor", "critic-oracle", "experimental-multi"}
    assert set(moteurs) == attendus


def test_agent_state_notes():
    s = AgentState(message="bonjour")
    s.note("etape 1")
    assert s.etapes == ["etape 1"]


def test_messages_avec_contexte():
    moteurs = tous(FauxPool())
    s = AgentState(message="q", historique=[{"role": "user", "content": "avant"}],
                   contexte_memoire=[{"tiroir": "chat", "contenu": "souvenir"}])
    msgs = moteurs["claude-style"].messages_avec_contexte(s, "SYSTEME")
    assert msgs[0]["content"] == "SYSTEME"
    assert any("souvenir" in m["content"] for m in msgs)
    assert msgs[-1]["content"] == "q"


def test_agents_instanciables():
    from agents.agent_ia import AgentIA
    from agents.agent_relation import AgentRelation
    a = AgentIA(FauxPool())
    c = a.conscience()
    assert "perception" in c and c["nb_fichiers"] > 0
