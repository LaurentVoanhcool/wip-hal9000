# -*- coding: utf-8 -*-
"""Tests du validateur CMS (AST + liste blanche)."""
from cms.validator import valider_code

BON = '''
def on_message(texte):
    """Met en majuscules."""
    import re
    return re.sub(r"x", "y", texte.upper())
'''

def test_bloc_valide():
    v = valider_code(BON)
    assert v["ok"], v
    assert "on_message" in v["hooks"]

def test_import_interdit():
    assert not valider_code("import os\\ndef on_message(t):\\n    return t")["ok"]

def test_open_interdit():
    assert not valider_code("def on_message(t):\\n    return open('x').read()")["ok"]

def test_eval_interdit():
    assert not valider_code("def on_message(t):\\n    return eval(t)")["ok"]

def test_syntaxe_casse():
    assert not valider_code("def on_message(t)\\n  return t")["ok"]

def test_sans_hook_refuse():
    assert not valider_code("def util(t):\\n    return t")["ok"]
