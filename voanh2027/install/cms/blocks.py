# -*- coding: utf-8 -*-
"""Blocs actifs CMS : CRUD + cycle de vie (activate / deactivate / test).

Le code de chaque bloc vit dans data/cms/blocks/<id>.py, ses metadonnees
en base (cms_blocks). L'IA peut PROPOSER un bloc ; seul l'utilisateur
l'active. Rollback par versions archivees.
"""
from __future__ import annotations

import importlib.util
import hashlib
import time
from pathlib import Path

from core import db
from core.config import DATA
from core.security import archiver_version
from .validator import valider_code

REPERTOIRE = DATA / "cms" / "blocks"


def _chemin(bid: str) -> Path:
    REPERTOIRE.mkdir(parents=True, exist_ok=True)
    return REPERTOIRE / f"{bid}.py"


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()[:16]


def creer(bid: str, name: str, type_bloc: str, code: str) -> dict:
    """Cree un bloc (inactif par defaut, valide par AST avant stockage)."""
    bid = "".join(ch for ch in bid if ch.isalnum() or ch in "-_").lower()
    if not bid:
        return {"ok": False, "erreur": "id invalide"}
    v = valider_code(code)
    if not v["ok"]:
        return v
    chemin = _chemin(bid)
    if chemin.exists():
        archiver_version(chemin, f"remplacement bloc {bid}")
    chemin.write_text(code, encoding="utf-8")
    existant = db.q("SELECT id FROM cms_blocks WHERE id=?", (bid,))
    if existant:
        db.w("UPDATE cms_blocks SET name=?, type=?, version=version+1, "
             "ast_hash=?, horodatage=? WHERE id=?",
             (name, type_bloc, _hash(code), time.time(), bid))
    else:
        db.w("INSERT INTO cms_blocks(id, name, type, version, enabled, "
             "ast_hash, horodatage) VALUES(?,?,?,1,0,?,?)",
             (bid, name, type_bloc, _hash(code), time.time()))
    db.audit("cms_bloc_cree", bid)
    return {"ok": True, "id": bid, "hooks": v["hooks"]}


def liste() -> list:
    rows = db.q("SELECT * FROM cms_blocks ORDER BY horodatage DESC")
    for r in rows:
        c = _chemin(r["id"])
        r["existe"] = c.exists()
        r["actif"] = bool(r["enabled"])
    return rows


def lire(bid: str) -> str:
    c = _chemin(bid)
    return c.read_text(encoding="utf-8") if c.exists() else ""


def activer(bid: str, actif: bool) -> dict:
    """Active/desactive un bloc (action utilisateur explicite)."""
    v = valider_code(lire(bid))
    if actif and not v["ok"]:
        return v
    db.w("UPDATE cms_blocks SET enabled=? WHERE id=?", (1 if actif else 0, bid))
    db.audit("cms_bloc_" + ("active" if actif else "desactive"), bid)
    return {"ok": True, "id": bid, "actif": actif}


def supprimer(bid: str, confirmation: str = "") -> dict:
    """Double etape : confirmation='SUPPRIMER' requise."""
    if confirmation != "SUPPRIMER":
        return {"ok": False, "erreur": "confirmation requise : SUPPRIMER"}
    c = _chemin(bid)
    if c.exists():
        archiver_version(c, f"suppression bloc {bid}")
        c.unlink()
    db.w("DELETE FROM cms_blocks WHERE id=?", (bid,))
    db.audit("cms_bloc_supprime", bid)
    return {"ok": True}


def _hooks_charges() -> dict:
    """Charge tous les blocs ACTIFS en modules (nom -> module)."""
    actifs = [r["id"] for r in db.q(
        "SELECT id FROM cms_blocks WHERE enabled=1")]
    modules = {}
    for bid in actifs:
        c = _chemin(bid)
        if not c.exists():
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"voanh_cms_{bid}", c)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            modules[bid] = mod
        except Exception:
            continue
    return modules


# ------------------------------------------------------------ hooks globaux
def appliquer_on_message(texte: str) -> str:
    for bid, mod in _hooks_charges().items():
        fn = getattr(mod, "on_message", None)
        if fn:
            try:
                sortie = fn(texte)
                if isinstance(sortie, str):
                    texte = sortie
            except Exception:
                continue
    return texte


def widgets() -> list:
    """Rendu HTML des blocs actifs qui exposent on_render()."""
    out = []
    for bid, mod in _hooks_charges().items():
        fn = getattr(mod, "on_render", None)
        if fn:
            try:
                html_widget = fn()
                if isinstance(html_widget, str):
                    out.append({"id": bid, "html": html_widget[:4000]})
            except Exception:
                continue
    return out


def tester(bid: str, sample: str = "message de test") -> dict:
    """Teste les hooks d'un bloc sans l'activer."""
    code = lire(bid)
    v = valider_code(code)
    if not v["ok"]:
        return v
    import types
    mod = types.ModuleType("bloc_test")
    try:
        exec(compile(code, "<bloc>", "exec"), mod.__dict__)
    except Exception as e:
        return {"ok": False, "erreur": f"execution : {e}"}
    resultats = {}
    fn = getattr(mod, "on_message", None)
    if fn:
        try:
            resultats["on_message"] = str(fn(sample))[:200]
        except Exception as e:
            return {"ok": False, "erreur": f"on_message : {e}"}
    return {"ok": True, "resultats": resultats}
