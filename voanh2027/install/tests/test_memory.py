# -*- coding: utf-8 -*-
"""Tests memoire : remember, recall (accents/casse), tiroirs, canvas."""
import time

from core import db
from memory import store, drawers, search


def setup_function(function):
    db.init()


def test_remember_et_recall():
    store.remember("chat", "Le projet maitre voanh2027 utilise le port 2027",
                   {"source": "test"})
    r = store.recall("port 2027", k=3)
    assert r, "recall doit trouver le souvenir"
    assert any("voanh2027" in m["contenu"] for m in r)


def test_recall_accents_et_casse():
    store.remember("code", "Generation d'images en boucle : Elevees priorites",
                   {"source": "test"})
    # sans accents, casse differente : doit quand meme trouver
    r = store.recall("generation IMAGES elevees", k=5)
    assert any("images" in m["contenu"].lower() for m in r)


def test_tiroir_routage_regles():
    res = store.remember("chat", "mon password temporaire est abc", {"source": "test"})
    assert res["tiroir"] == "utilisateur"  # regle config/memory.json


def test_drawers_crud():
    drawers.creer("tiroir_test", "teste")
    noms = [d["name"] for d in drawers.liste()]
    assert "tiroir_test" in noms
    assert drawers.supprimer("tiroir_test")["ok"]


def test_canvas_et_liens():
    a = store.remember("chat", "souvenir A de test", {"source": "test"})
    b = store.remember("code", "souvenir B lie a A", {"source": "test"})
    store.lier(a["id"], b["id"])
    g = store.canvas()
    assert any(l["from_id"] == a["id"] for l in g["aretes"])


def test_resume_auto_sans_pool():
    import asyncio
    assert asyncio.run(store.resume_auto("texte", None)) == ""
