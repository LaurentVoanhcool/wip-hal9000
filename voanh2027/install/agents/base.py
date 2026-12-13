# -*- coding: utf-8 -*-
"""Base des agents : prompt editable, decision journallee, ask().

Chaque agent charge son prompt depuis config/prompts/<nom>.md
(editable par l'utilisateur dans l'UI, onglet Config > Prompts).
"""
from __future__ import annotations

from pathlib import Path

from core import db
from core.config import INSTALL_DIR, CONFIG_DIR, DATA
from core.logging_setup import journal

log = journal("voanh2027.agents")


def prompt_agent(nom: str) -> str:
    """Prompt de l'agent : data/config/prompts (utilisateur) sinon config/prompts."""
    for base in (DATA / "config" / "prompts", CONFIG_DIR / "prompts"):
        f = base / f"{nom}.md"
        if f.exists():
            try:
                return f.read_text(encoding="utf-8")
            except Exception:
                pass
    return f"Tu es l'agent {nom} de VOANH 2027. Reponds en francais."


def sauver_prompt(nom: str, contenu: str) -> None:
    """Ecrit le prompt modifie dans data/config/prompts/ (jamais le depot)."""
    rep = DATA / "config" / "prompts"
    rep.mkdir(parents=True, exist_ok=True)
    (rep / f"{nom}.md").write_text(contenu, encoding="utf-8")
    db.audit("prompt_edite", nom)


class Agent:
    """Agent de base : nom, pool Agnes, journal de decisions."""
    nom = "base"
    role = ""

    def __init__(self, pool):
        self.pool = pool
        self.decisions: list = []

    def noter(self, decision: str) -> None:
        """Journalise une decision (memoire + log)."""
        self.decisions.append(decision)
        log.info("[%s] %s", self.nom, decision)

    def systeme(self) -> str:
        return prompt_agent(self.nom)

    async def ask(self, question: str, contexte: str = "") -> str:
        """L'utilisateur interroge l'agent pour ameliorer son comportement."""
        messages = [
            {"role": "system", "content": self.systeme()},
            {"role": "user", "content":
             question + (f"\n\nContexte :\n{contexte[:2000]}" if contexte else "")},
        ]
        r = await self.pool.txt2txt(messages, max_tokens=1500)
        reponse = self.pool._contenu(r)
        self.noter(f"ask : {question[:80]}")
        return reponse
