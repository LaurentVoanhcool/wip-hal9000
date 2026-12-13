# -*- coding: utf-8 -*-
"""AgnesPool : pool de cles Agnes avec round-robin, cooldown et eviction.

- Round-robin sur les cles actives.
- HTTP 429  -> cooldown temporaire (duree configurable).
- HTTP 401/403 -> eviction definitive de la cle.
- RPM reel mesure par fenetre glissante de 60 s.
- Chaque appel est journalle (prompt tronque, duree, cle, statut).
"""
from __future__ import annotations

import asyncio
import base64
import json
import time
from collections import deque

import httpx

from core import db
from core.logging_setup import journal
from core.security import charger_secrets

URL_BASE = "https://apihub.agnes-ai.com/v1"
MODELS = ["agnes-3.0-flash", "agnes-2.5-flash"]
MODEL_IMAGE = "agnes-image-2.5-flash"

log = journal("voanh2027.agnes")


class Cle:
    """Etat d'une cle du pool."""
    def __init__(self, valeur: str):
        self.valeur = valeur
        self.masque = valeur[:6] + "..." + valeur[-4:] if len(valeur) > 12 else "***"
        self.cooldown_jusqua = 0.0
        self.evitee = False
        self.appels: deque = deque(maxlen=200)   # horodatages (fenetre RPM)
        self.capacites: dict = {}
        self.total_ok = 0
        self.total_ko = 0

    def rpm(self) -> int:
        """Nombre d'appels sur les 60 dernieres secondes."""
        seuil = time.time() - 60
        while self.appels and self.appels[0] < seuil:
            self.appels.popleft()
        return len(self.appels)

    @property
    def dispo(self) -> bool:
        return (not self.evitee) and time.time() >= self.cooldown_jusqua


class AgnesPool:
    """Pool multi-cles async (httpx). Un seul pool par processus."""

    def __init__(self, cles: list[str] | None = None, config: dict | None = None):
        cfg = config or {}
        self.cooldown_s = int(cfg.get("cooldown_s", 60))
        self.timeout_s = int(cfg.get("timeout_s", 90))
        self._cles: list[Cle] = [Cle(k.strip()) for k in (cles or []) if k.strip()]
        self._index = 0
        self._verrou = asyncio.Lock()

    # ---------------------------------------------------------- gestion cles
    def recharger(self) -> None:
        """Relit data/secrets.json (apres ajout de cles par l'utilisateur)."""
        cles = charger_secrets().get("agnes_keys", [])
        connues = {c.valeur for c in self._cles}
        for k in cles:
            if k.strip() and k.strip() not in connues:
                self._cles.append(Cle(k.strip()))

    def retirer_cle(self, valeur: str) -> None:
        self._cles = [c for c in self._cles if c.valeur != valeur]

    @property
    def cles_actives(self) -> int:
        return sum(1 for c in self._cles if c.dispo)

    def _suivante(self) -> Cle | None:
        """Round-robin parmi les cles disponibles."""
        n = len(self._cles)
        for _ in range(n):
            c = self._cles[self._index % n]
            self._index += 1
            if c.dispo:
                return c
        return None

    # ---------------------------------------------------------- appel bas
    async def _post(self, chemin: str, payload: dict, c: Cle) -> httpx.Response:
        entetes = {"Authorization": f"Bearer {c.valeur}",
                   "Content-Type": "application/json"}
        c.appels.append(time.time())
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            return await client.post(URL_BASE + chemin, json=payload,
                                     headers=entetes)

    async def appel(self, chemin: str, payload: dict) -> dict:
        """Envoie une requete Agnes avec gestion cooldown/eviction + logs.

        Retourne le JSON de la reponse ou lève RuntimeError si aucune cle
        n'est disponible ou si toutes les reponses sont en erreur.
        """
        self.recharger()
        if not self._cles:
            raise RuntimeError(
                "Aucune cle Agnes configuree. Ajoute-la dans Config > API "
                "(stockee localement dans data/secrets.json).")
        essais = 0
        derniere_erreur = ""
        while essais < len(self._cles):
            c = self._suivante()
            if c is None:
                break
            essais += 1
            debut = time.time()
            try:
                r = await self._post(chemin, payload, c)
            except Exception as e:  # reseau : petit cooldown, cle suivante
                c.total_ko += 1
                c.cooldown_jusqua = time.time() + 15
                derniere_erreur = f"reseau: {e}"
                log.warning("cle %s erreur reseau : %s", c.masque, e)
                continue
            duree = time.time() - debut
            if r.status_code in (401, 403):
                c.evitee = True
                c.total_ko += 1
                derniere_erreur = f"{r.status_code} (cle evitee)"
                log.warning("cle %s EVITEE (%s)", c.masque, r.status_code)
                continue
            if r.status_code == 429:
                c.cooldown_jusqua = time.time() + self.cooldown_s
                c.total_ko += 1
                derniere_erreur = "429 (cooldown)"
                log.info("cle %s cooldown %ss", c.masque, self.cooldown_s)
                continue
            if r.status_code >= 400:
                c.total_ko += 1
                derniere_erreur = f"HTTP {r.status_code}"
                self._log_appel(c, chemin, duree, derniere_erreur)
                continue
            c.total_ok += 1
            self._log_appel(c, chemin, duree, "ok")
            try:
                return r.json()
            except Exception:
                return {"reponse": r.text}
        raise RuntimeError(f"Echec Agnes apres {essais} cles : {derniere_erreur}")

    def _log_appel(self, c: Cle, chemin: str, duree: float, statut: str) -> None:
        try:
            db.audit("agnes_appel",
                     f"{chemin} cle={c.masque} duree={duree:.2f}s statut={statut}")
        except Exception:
            pass

    # ---------------------------------------------------------- capacites
    async def txt2txt(self, messages: list, modele: str | None = None,
                      stream: bool = False, max_tokens: int = 2048) -> dict:
        payload = {"model": modele or MODELS[0], "messages": messages,
                   "max_tokens": max_tokens, "temperature": 0.7}
        if stream:
            payload["stream"] = True
        return await self.appel("/chat/completions", payload)

    async def txt2code(self, consigne: str, contexte: str = "") -> str:
        messages = [
            {"role": "system", "content":
             "Tu es un developpeur expert. Reponds UNIQUEMENT avec du code "
             "valide, sans explication hors code, en commentaires francais."},
            {"role": "user", "content": consigne + (f"\n\nContexte :\n{contexte}" if contexte else "")},
        ]
        r = await self.txt2txt(messages, max_tokens=3000)
        return self._contenu(r)

    async def code2code(self, code: str, consigne: str) -> str:
        messages = [
            {"role": "system", "content":
             "Tu refactorises du code. Reponds UNIQUEMENT avec le code final "
             "valide (meme langage), sans texte hors code."},
            {"role": "user", "content": f"Consigne : {consigne}\n\nCode :\n{code}"},
        ]
        r = await self.txt2txt(messages, max_tokens=4000)
        return self._contenu(r)

    async def code2txt(self, code: str, question: str = "Explique ce code.") -> str:
        messages = [
            {"role": "user", "content": f"{question}\n\nCode :\n{code}"},
        ]
        r = await self.txt2txt(messages, max_tokens=1200)
        return self._contenu(r)

    async def txt2img(self, prompt: str, taille: str = "1024x1024") -> str:
        """Genere une image -> data URI (base64) ou URL selon la reponse."""
        payload = {"model": MODEL_IMAGE, "prompt": prompt, "n": 1, "size": taille}
        r = await self.appel("/images/generations", payload)
        d = (r.get("data") or [{}])[0]
        if d.get("b64_json"):
            return "data:image/png;base64," + d["b64_json"]
        return d.get("url", "")

    async def img2txt(self, datauri: str, question: str) -> str:
        """Vision : decrit une image passee en data URI."""
        messages = [{
            "role": "user",
            "content": [
                {"type": "text", "content": question} if False else
                {"type": "text", "text": question},
                {"type": "image_url",
                 "image_url": {"url": datauri}},
            ],
        }]
        r = await self.txt2txt(messages, max_tokens=800)
        return self._contenu(r)

    @staticmethod
    def _contenu(reponse: dict) -> str:
        try:
            return reponse["choices"][0]["message"]["content"] or ""
        except Exception:
            return ""

    # ---------------------------------------------------------- stream SSE
    async def stream_txt2txt(self, messages: list, modele: str | None = None):
        """Yield les fragments de texte d'une reponse en streaming SSE.

        Retourne None immediatement si le streaming echoue (le caller
        retombera sur txt2txt classique).
        """
        self.recharger()
        c = self._suivante()
        if c is None:
            raise RuntimeError("aucune cle disponible")
        payload = {"model": modele or MODELS[0], "messages": messages,
                   "stream": True, "max_tokens": 2048}
        entetes = {"Authorization": f"Bearer {c.valeur}",
                   "Content-Type": "application/json"}
        debut = time.time()
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            async with client.stream("POST", URL_BASE + "/chat/completions",
                                     json=payload, headers=entetes) as r:
                if r.status_code != 200:
                    c.total_ko += 1
                    raise RuntimeError(f"HTTP {r.status_code} en streaming")
                c.appels.append(time.time())
                c.total_ok += 1
                async for ligne in r.aiter_lines():
                    if not ligne.startswith("data:"):
                        continue
                    donnee = ligne[5:].strip()
                    if donnee == "[DONE]":
                        break
                    try:
                        morceau = json.loads(donnee)
                        delta = morceau["choices"][0].get("delta", {})
                        t = delta.get("content", "")
                        if t:
                            yield t
                    except Exception:
                        continue
        self._log_appel(c, "/chat/completions (stream)", time.time() - debut, "ok")

    # ---------------------------------------------------------- status/probe
    def status(self) -> dict:
        return {
            "cles": [{
                "masque": c.masque,
                "dispo": c.dispo,
                "evitee": c.evitee,
                "cooldown_restant_s": max(0, int(c.cooldown_jusqua - time.time())),
                "rpm": c.rpm(),
                "total_ok": c.total_ok,
                "total_ko": c.total_ko,
                "capacites": c.capacites,
            } for c in self._cles],
            "actives": self.cles_actives,
            "total": len(self._cles),
        }


# Pool global du processus (branche par core/main.py)
POOL = AgnesPool()
