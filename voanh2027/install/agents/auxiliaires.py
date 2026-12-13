# -*- coding: utf-8 -*-
"""AGENTS AUXILIAIRES : Memoire, Code, Voix, Image.

Chaque agent est fin, specialise, et interrogeable via /api/agents/<nom>/ask.
"""
from __future__ import annotations

from .base import Agent
from memory import store


class AgentMemoire(Agent):
    nom = "aux_memoire"
    role = "Resumme, indexe et range les souvenirs dans les tiroirs."

    async def memoriser(self, categorie: str, contenu: str, meta=None) -> dict:
        res = store.remember(categorie, contenu, meta)
        if res.get("ok") and len(contenu) > 1500:
            resume = await store.resume_auto(contenu, self.pool)
            if resume:
                store.completer_resume(res["id"], resume)
        self.noter(f"memoire : nouveau souvenir dans {res.get('tiroir')}")
        return res


class AgentCode(Agent):
    nom = "aux_code"
    role = "Genere et valide les blocs actifs du CMS."
    from cms.validator import valider_code  # import tardif, voir cms/


class AgentVoix(Agent):
    nom = "aux_voix"
    role = "TTS et STT (voix de l'assistant)."

    def info_voix(self) -> dict:
        from voice import tts
        return tts.voix_disponibles()


class AgentImage(Agent):
    nom = "aux_image"
    role = "Generation d'images en bulk (txt2img)."

    async def generer(self, prompt: str, taille: str = "1024x1024") -> str:
        uri = await self.pool.txt2img(prompt, taille)
        self.noter(f"image generee : {prompt[:60]}")
        return uri
