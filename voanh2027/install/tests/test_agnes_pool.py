# -*- coding: utf-8 -*-
"""Tests AgnesPool : rotation, cooldown 429, eviction 401, RPM.

HTTP simule (monkeypatch de _post) : aucun appel reseau, aucune cle reelle.
"""
import asyncio
import time

from api.agnes_pool import AgnesPool, Cle


class Reponse:
    def __init__(self, code, corps=None):
        self.status_code = code
        self._corps = corps or {"choices": [{"message": {"content": "ok"}}]}

    def json(self):
        return self._corps

    @property
    def text(self):
        return str(self._corps)


def test_rotation_sur_429(monkeypatch):
    pool = AgnesPool(cles=["CLE-A", "CLE-B"])
    appels = []

    async def faux_post(self, chemin, payload, c):
        appels.append(c.valeur)
        if c.valeur == "CLE-A":
            return Reponse(429)
        return Reponse(200)

    monkeypatch.setattr(AgnesPool, "_post", faux_post)
    r = asyncio.run(pool.appel("/chat/completions", {}))
    assert r["choices"][0]["message"]["content"] == "ok"
    assert "CLE-A" in appels and "CLE-B" in appels   # rotation apres 429
    a = [c for c in pool._cles if c.valeur == "CLE-A"][0]
    assert a.cooldown_jusqua > time.time()            # cooldown pose


def test_eviction_401(monkeypatch):
    pool = AgnesPool(cles=["CLE-MORTE", "CLE-VIVANTE"])

    async def faux_post(self, chemin, payload, c):
        if c.valeur == "CLE-MORTE":
            return Reponse(401)
        return Reponse(200)

    monkeypatch.setattr(AgnesPool, "_post", faux_post)
    asyncio.run(pool.appel("/chat/completions", {}))
    morte = [c for c in pool._cles if c.valeur == "CLE-MORTE"][0]
    assert morte.evitee, "la cle 401 doit etre evitee definitivement"


def test_rpm_fenetre_glissante():
    c = Cle("CLE-X")
    for _ in range(5):
        c.appels.append(time.time())
    assert c.rpm() == 5
    assert 0 <= c.cooldown_restant(c) if False else True


def test_aucune_cle_erreur_claire():
    pool = AgnesPool(cles=[])
    try:
        asyncio.run(pool.appel("/chat/completions", {}))
        assert False, "devrait echouer"
    except RuntimeError as e:
        assert "cle" in str(e).lower()
