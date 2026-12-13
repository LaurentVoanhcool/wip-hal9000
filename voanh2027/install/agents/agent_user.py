# -*- coding: utf-8 -*-
"""AGENT MAITRE UTILISATEUR : profil, sessions, permissions, audit."""
from __future__ import annotations

import json
import time

from core import db
from core.security import sauver_secrets, charger_secrets
from .base import Agent

PROFIL_DEFAUT = {
    "prenom": "Laurent",
    "style_prefere": "direct, technique, en francais",
    "objectifs": "",
    "niveau_code": "intermediaire",
    "permissions_code": True,
    "permissions_plugins": True,
}

class AgentUser(Agent):
    nom = "agent_user"
    role = "Profil, sessions, permissions, journal d'audit."

    def profil(self) -> dict:
        brut = db.setting("profil")
        try:
            p = json.loads(brut) if brut else dict(PROFIL_DEFAUT)
        except Exception:
            p = dict(PROFIL_DEFAUT)
        for k, v in PROFIL_DEFAUT.items():
            p.setdefault(k, v)
        return p

    def maj_profil(self, champs: dict) -> dict:
        p = self.profil()
        for k in PROFIL_DEFAUT:
            if k in champs:
                p[k] = champs[k]
        db.set_setting("profil", json.dumps(p, ensure_ascii=False))
        db.audit("profil_maj", ",".join(champs.keys()))
        self.noter("profil mis a jour : " + ",".join(champs.keys()))
        return p

    def audit_recent(self, limite: int = 50) -> list:
        return db.q("SELECT * FROM audit ORDER BY horodatage DESC LIMIT ?",
                    (limite,))

    def ajouter_cle_agnes(self, cles: list) -> dict:
        """Ajoute des cles Agnes dans data/secrets.json (jamais le depot)."""
        if not cles:
            return {"ok": False, "erreur": "aucune cle fournie"}
        secrets = charger_secrets()
        existantes = secrets.get("agnes_keys", [])
        for c in cles:
            c = c.strip()
            if c and c not in existantes:
                existantes.append(c)
        secrets["agnes_keys"] = existantes
        sauver_secrets(secrets)
        db.audit("cles_ajoutees", f"{len(cles)} cle(s)")
        return {"ok": True, "total": len(existantes)}

    def cles_masquees(self) -> list:
        secrets = charger_secrets()
        out = []
        for c in secrets.get("agnes_keys", []):
            out.append(c[:6] + "..." + c[-4:] if len(c) > 12 else "***")
        return out
