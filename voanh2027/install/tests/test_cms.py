# -*- coding: utf-8 -*-
"""Tests du cycle de vie CMS : creer / activer / tester / supprimer."""
from cms import blocks

BLOC = '''
def on_message(texte):
    """Prefixe HAL."""
    return "[HAL] " + texte
'''

def test_cycle_complet():
    r = blocks.creer("bloc-test-cycle", "Bloc de test", "widget", BLOC)
    assert r["ok"], r
    # inactif a la creation
    row = [b for b in blocks.liste() if b["id"] == "bloc-test-cycle"][0]
    assert not row["actif"]
    # test sans activation
    t = blocks.tester("bloc-test-cycle", "bonjour")
    assert t["ok"] and "bonjour" in t["resultats"]["on_message"]
    # activation puis hook global
    assert blocks.activer("bloc-test-cycle", True)["ok"]
    assert blocks.appliquer_on_message("x").startswith("[HAL]")
    # desactivation
    blocks.activer("bloc-test-cycle", False)
    # suppression : double etape
    assert not blocks.supprimer("bloc-test-cycle", "")["ok"]
    assert blocks.supprimer("bloc-test-cycle", "SUPPRIMER")["ok"]

def test_bloc_dangereux_refuse():
    r = blocks.creer("bloc-evil", "evil", "widget",
                     "import os\\ndef on_message(t):\\n    return os.listdir('.')")
    assert not r["ok"]
