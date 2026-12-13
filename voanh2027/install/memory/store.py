# -*- coding: utf-8 -*-
"""Magasin de memoire : remember / recall / drawer / liens / canvas.

- remember() : stocke, resume si > seuil (via Agnes si dispo), range
  dans le tiroir de la categorie.
- recall() : recherche hybride (BM25 + fraicheur + importance).
- resume_auto() : appel LLM async non bloquant pour la memoire.
"""
from __future__ import annotations

import time

from core import db
from core.logging_setup import journal
from .search import Rechercheur, normaliser

log = journal("voanh2027.memoire")

SEUIL_RESUME = 1500   # caracteres (configurable via config/memory.json)


async def resume_auto(contenu: str, pool=None) -> str:
    """Resume un long texte via Agnes (retourne '' si indisponible)."""
    if pool is None:
        return ""
    try:
        r = await pool.txt2txt([
            {"role": "system", "content":
             "Tu resumes en francais, en 3 phrases maximum, sans commentaire."},
            {"role": "user", "content": contenu[:8000]},
        ], max_tokens=200)
        return pool._contenu(r)[:1000]
    except Exception as e:
        log.info("resume auto indisponible : %s", e)
        return ""


def remember(category: str, content: str, meta: dict | None = None,
             pool=None) -> dict:
    """Stocke un souvenir dans son tiroir (synchrone, jamais bloquant)."""
    meta = meta or {}
    seuil = int((db.setting("seuil_resume") or SEUIL_RESUME))
    resume = ""
    # Le resume LLM est fait par l'appelant (async) ; ici on garde brut.
    content = (content or "").strip()
    if not content:
        return {"ok": False, "erreur": "contenu vide"}
    mid = db.uid()
    # routage tiroir : la categorie EST le tiroir (les regles fines sont
    # dans config/memory.json -> regles : sous-chaine -> tiroir)
    from core.config import get
    regles = (get("memory") or {}).get("regles", {})
    tiroir = category
    for sous_chaine, t in regles.items():
        if normaliser(sous_chaine) in normaliser(content)[:300]:
            tiroir = t
            break
    db.w("INSERT INTO memories(id, category, subcategory, content, summary, "
         "created_at, future_at, source, importance) VALUES(?,?,?,?,?,?,?,?,?)",
         (mid, tiroir, meta.get("subcategory", ""), content, resume,
          time.time(), meta.get("future_at"), meta.get("source", "chat"),
          float(meta.get("importance", 0.5))))
    return {"ok": True, "id": mid, "tiroir": tiroir,
            "resume_requis": len(content) > seuil}


def completer_resume(mid: str, resume: str) -> None:
    """Ecrit le resume LLM apres coup (appelle par la boucle de fond)."""
    db.w("UPDATE memories SET summary=? WHERE id=?", (resume, mid))


def souvenirs_a_resumer(seuil: int = SEUIL_RESUME) -> list:
    """Souvenirs longs sans resume (pour la boucle de fond)."""
    return db.q("SELECT id, content FROM memories "
                "WHERE (summary IS NULL OR summary='') AND length(content)>? "
                "LIMIT 5", (seuil,))


def recall(query: str, k: int = 6, categories: list | None = None) -> list:
    """Recherche hybride : BM25 + bonus fraicheur + importance."""
    if not (query or "").strip():
        return []
    sql = "SELECT id, category, content, summary, created_at, importance, source FROM memories"
    args: tuple = ()
    if categories:
        sql += " WHERE category IN (%s)" % ",".join("?" * len(categories))
        args = tuple(categories)
    rows = db.q(sql, args)
    if not rows:
        return []
    docs = [{"id": r["id"], "texte": (r["summary"] or "") + " " + r["content"]}
            for r in rows]
    rech = Rechercheur(docs)
    paires = dict(rech.chercher(query, k=max(k * 3, 12)))
    maintenant = time.time()
    resultats = []
    for r in rows:
        if r["id"] not in paires:
            continue
        age_h = max(0.0, (maintenant - (r["created_at"] or maintenant)) / 3600.0)
        bonus_fraicheur = 1.0 / (1.0 + age_h / 24.0)
        score = paires[r["id"]] + bonus_fraicheur * 0.5 + (r["importance"] or 0.5)
        resultats.append((score, r))
    resultats.sort(key=lambda x: -x[0])
    return [{
        "id": r["id"], "tiroir": r["category"], "contenu": r["content"],
        "resume": r["summary"], "quand": r["created_at"],
        "importance": r["importance"], "score": round(s, 3),
    } for s, r in resultats[:k]]


def drawer(categorie: str, limite: int = 100) -> list:
    """Tous les souvenirs d'un tiroir."""
    return db.q("SELECT id, subcategory, content, summary, created_at, "
                "importance, source FROM memories WHERE category=? "
                "ORDER BY created_at DESC LIMIT ?", (categorie, limite))


def lier(from_id: str, to_id: str, poids: float = 1.0) -> None:
    """Cree un lien entre deux souvenirs (toile / canvas)."""
    if from_id == to_id:
        return
    db.w("INSERT OR REPLACE INTO memory_links(from_id, to_id, weight) "
         "VALUES(?,?,?)", (from_id, to_id, poids))


def canvas(limite: int = 120) -> dict:
    """Graphe des derniers souvenirs + liens (pour l'UI)."""
    nœuds = db.q("SELECT id, category, substr(content,1,60) AS apercu, "
                 "created_at FROM memories ORDER BY created_at DESC LIMIT ?",
                 (limite,))
    ids = {n["id"] for n in nœuds}
    aretes = [a for a in db.q(
        "SELECT from_id, to_id, weight FROM memory_links LIMIT 500")
        if a["from_id"] in ids and a["to_id"] in ids]
    return {"nœuds": nœuds, "aretes": aretes}


def stats() -> dict:
    """Compteurs par tiroir (pour le panneau droit de l'UI)."""
    rows = db.q("SELECT category AS tiroir, COUNT(*) AS n FROM memories "
                "GROUP BY category ORDER BY n DESC")
    total = db.q("SELECT COUNT(*) AS n FROM memories")[0]["n"]
    return {"total": total, "tiroirs": rows}
