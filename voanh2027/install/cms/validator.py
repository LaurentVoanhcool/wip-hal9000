# -*- coding: utf-8 -*-
"""Validation des blocs CMS : AST + liste blanche d'imports.

Un bloc est un petit module Python avec des fonctions hooks optionnelles :
on_message(texte) -> texte, on_tool_call(nom, args), on_memory_write(cat, contenu),
on_render() -> str (widget HTML).
Interdits : imports non listes, exec/eval/compile/open, dunder suspects.
"""
from __future__ import annotations

import ast

IMPORTS_AUTORISES = {
    "json", "re", "math", "random", "datetime", "time", "html",
    "string", "textwrap", "statistics", "unicodedata",
}
NOMS_INTERDITS = {"eval", "exec", "compile", "__import__", "open",
                  "getattr", "setattr", "delattr", "globals", "locals"}


def valider_code(code: str) -> dict:
    """Valide un bloc : syntaxe AST + imports + appels dangereux."""
    # 1. la syntaxe doit tenir
    try:
        arbre = ast.parse(code)
    except SyntaxError as e:
        return {"ok": False, "erreur": f"syntaxe : {e}"}
    # 2. imports : liste blanche stricte
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Import):
            for alias in noeud.names:
                racine = alias.name.split(".")[0]
                if racine not in IMPORTS_AUTORISES:
                    return {"ok": False, "erreur": f"import interdit : {alias.name}"}
        elif isinstance(noeud, ast.ImportFrom):
            racine = (noeud.module or "").split(".")[0]
            if racine not in IMPORTS_AUTORISES:
                return {"ok": False, "erreur": f"import interdit : {noeud.module}"}
        elif isinstance(noeud, ast.Call) and isinstance(noeud.func, ast.Name):
            if noeud.func.id in NOMS_INTERDITS:
                return {"ok": False, "erreur": f"appel interdit : {noeud.func.id}()"}
        elif isinstance(noeud, ast.Attribute):
            if noeud.attr.startswith("__") and noeud.attr.endswith("__"):
                return {"ok": False, "erreur": f"attribut dunder interdit : {noeud.attr}"}
    # 3. au moins un hook connu
    fonctions = {n.name for n in arbre.body if isinstance(n, ast.FunctionDef)}
    hooks = fonctions & {"on_message", "on_tool_call", "on_memory_write", "on_render"}
    if not hooks:
        return {"ok": False,
                "erreur": "aucun hook (on_message / on_render / ...)"}
    return {"ok": True, "hooks": sorted(hooks)}
