# -*- coding: utf-8 -*-
"""Recherche memoire : BM25 (rank-bm25) avec repli purement Python.

La recherche est insensible aux accents et a la casse : on normalise
les textes et la requete avant l'indexation.
"""
from __future__ import annotations

import math
import re
import unicodedata

try:
    from rank_bm25 import BM25Okapi
    _BM25_DISPONIBLE = True
except Exception:            # repli si rank-bm25 absent
    _BM25_DISPONIBLE = False


def normaliser(texte: str) -> str:
    """Minuscule + suppression des accents (comparaison stable)."""
    t = unicodedata.normalize("NFKD", texte or "")
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return t.lower()


def tokens(texte: str) -> list:
    """Tokenisation simple mots+chiffres (apres normalisation)."""
    return re.findall(r"[a-z0-9]{2,}", normaliser(texte))


class Rechercheur:
    """Index BM25 en memoire, reconstruit a la demande (volume modeste)."""

    def __init__(self, documents: list):
        """documents : liste de dicts {id, texte}."""
        self.ids = [d["id"] for d in documents]
        corpus = [tokens(d["texte"]) for d in documents]
        self.index = None
        if _BM25_DISPONIBLE and corpus and any(corpus):
            try:
                self.index = BM25Okapi(corpus)
            except Exception:
                self.index = None
        self.corpus = corpus

    def chercher(self, requete: str, k: int = 5) -> list:
        """Retourne [(id, score)] tries par pertinence decroissante."""
        jt = tokens(requete)
        if not self.ids:
            return []
        if self.index is not None:
            try:
                scores = self.index.get_scores(jt)
            except Exception:
                scores = self._scores_naifs(jt)
        else:
            scores = self._scores_naifs(jt)
        paires = sorted(zip(self.ids, scores), key=lambda x: -x[1])
        paires = [(i, s) for i, s in paires if s > 0]
        return paires[:k]

    def _scores_naifs(self, jt: list) -> list:
        """Repli sans rank-bm25 : score TF-IDF simplifie."""
        n = len(self.corpus) or 1
        scores = []
        for doc in self.corpus:
            if not doc or not jt:
                scores.append(0.0)
                continue
            s = 0.0
            for t in jt:
                tf = doc.count(t)
                if tf:
                    df = sum(1 for d in self.corpus if t in d)
                    s += tf * math.log(1 + n / (1 + df))
            scores.append(s)
        return scores
