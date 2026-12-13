# -*- coding: utf-8 -*-
"""AGENT MAITRE IA : auto-amelioration du systeme.

- /api/conscience       : ce que l'IA percoit d'elle-meme.
- /api/selfimprove/run  : detecte une faiblesse, propose un patch.
- /api/selfimprove/list : propositions archivees.
- /api/selfimprove/apply|rollback : application AVEC validation utilisateur.

Regle gravée : JAMAIS d'application automatique. Chaque patch passe par
ast.parse, archive en data/versions/, et attend le feu vert de Laurent.
"""
from __future__ import annotations

import ast
import json
import time
from pathlib import Path

from core import db
from core.config import INSTALL_DIR
from core.security import _chemin_code, arbre_code, archiver_version
from .base import Agent, prompt_agent

class AgentIA(Agent):
    nom = "agent_ia"
    role = "Auto-amelioration : lit son code, propose des patchs valides par AST."

    # ---------------------------------------------------------- conscience
    def conscience(self) -> dict:
        """Auto-perception : fichiers, LOC, routes, tiroirs, config."""
        fichiers = arbre_code()
        loc_total = sum(f["lignes"] for f in fichiers)
        from core.config import get
        return {
            "quand": time.time(),
            "fichiers": fichiers[:200],
            "nb_fichiers": len(fichiers),
            "loc_totales": loc_total,
            "tiroirs": db.q("SELECT name FROM drawers"),
            "souvenirs": db.q("SELECT COUNT(*) AS n FROM memories")[0]["n"],
            "moteurs": list((get("engines") or {}).get("actifs", [])),
            "perception": (
                f"Je suis VOANH 2027, {len(fichiers)} fichiers, {loc_total} lignes. "
                f"Je porte {db.q('SELECT COUNT(*) AS n FROM memories')[0]['n']} "
                "souvenirs. Je ne modifie jamais mon code sans validation "
                "humaine."),
        }

    # ---------------------------------------------------------- selfimprove
    async def proposer_amelioration(self, cible: str = "", focus: str = "") -> dict:
        """Un cycle : lit le code cible, demande un patch a Agnes, valide AST.

        Retourne la proposition archivee (jamais appliquee).
        """
        # 1. choisir la cible
        if cible:
            chemin = _chemin_code(cible)
        else:
            fichiers = [f for f in arbre_code() if f["chemin"].endswith(".py")]
            if not fichiers:
                return {"ok": False, "erreur": "aucun fichier de code"}
            chemin = _chemin_code(fichiers[-1]["chemin"])
        code_avant = chemin.read_text(encoding="utf-8", errors="replace")
        # 2. demander un patch a Agnes (code2code)
        consigne = (
            "Tu améliores ce module Python du projet VOANH 2027. "
            "Concentre-toi sur : " + (focus or "robustesse, clarte, "
            "gestion d'erreurs, performance evident. ") +
            "Garde le meme style (commentaires francais). Reponds UNIQUEMENT "
            "avec le fichier complet modifie.")
        try:
            code_apres = await self.pool.code2code(code_avant[:12000], consigne)
        except Exception as e:
            return {"ok": False, "erreur": f"Agnes indisponible : {e}"}
        # nettoyage : retirer d'eventuels fences markdown
        if code_apres.strip().startswith("```"):
            lignes = [l for l in code_apres.splitlines()
                      if not l.strip().startswith("```")]
            code_apres = "\n".join(lignes)
        # 3. filet : ast.parse obligatoire
        try:
            ast.parse(code_apres)
        except SyntaxError as e:
            return {"ok": False, "erreur": f"patch refuse par AST : {e}"}
        if "```" in code_apres:
            return {"ok": False, "erreur": "patch refuse : fences residuelles"}
        # 4. archiver la proposition (fichier + db) — PAS d'application
        versions_dir = INSTALL_DIR.parent / "data" / "versions"
        versions_dir.mkdir(parents=True, exist_ok=True)
        pid = db.uid()
        prop_path = versions_dir / f"proposition-{pid}.py"
        prop_path.write_text(code_apres, encoding="utf-8")
        db.w("INSERT INTO versions(cible, chemin, note, horodatage) "
             "VALUES(?,?,?,?)",
             (str(chemin.relative_to(INSTALL_DIR)), str(prop_path),
              f"proposition {pid} (non appliquee)", time.time()))
        self.noter(f"proposition {pid} pour {chemin.name} (archivee)")
        db.audit("selfimprove_propose", f"{pid} cible={chemin.name}")
        return {"ok": True, "id": pid, "cible": chemin.name,
                "fichier": str(prop_path), "apercu_avant": code_avant[:300],
                "apercu_apres": code_apres[:300]}

    def liste_propositions(self, limite: int = 30) -> list:
        return db.q("SELECT * FROM versions WHERE note LIKE 'proposition%' "
                    "ORDER BY horodatage DESC LIMIT ?", (limite,))

    def appliquer(self, pid: str) -> dict:
        """Applique une proposition ARCHIVEE (validation utilisateur requise)."""
        rows = db.q("SELECT cible, chemin FROM versions WHERE note=?",
                    (f"proposition {pid} (non appliquee)",))
        if not rows:
            return {"ok": False, "erreur": "proposition inconnue"}
        cible = _chemin_code(rows[0]["cible"])
        prop = Path(rows[0]["chemin"])
        if not prop.exists():
            return {"ok": False, "erreur": "fichier proposition disparu"}
        code = prop.read_text(encoding="utf-8")
        try:
            ast.parse(code)
        except SyntaxError as e:
            return {"ok": False, "erreur": f"AST refuse : {e}"}
        archiver_version(cible, f"avant application {pid}")
        cible.write_text(code, encoding="utf-8")
        db.w("UPDATE versions SET note=? WHERE note=?",
             (f"proposition {pid} APPLIQUEE", f"proposition {pid} (non appliquee)"))
        db.audit("selfimprove_applique", f"{pid} -> {cible.name}")
        self.noter(f"patch {pid} applique sur {cible.name} (apres validation)")
        return {"ok": True, "cible": cible.name,
                "note": "relance le serveur pour charger le nouveau code"}

    def annuler(self, pid: str) -> dict:
        """Retour arriere : restaure la version archivee avant application."""
        rows = db.q("SELECT cible, chemin FROM versions WHERE note LIKE ? "
                    "ORDER BY horodatage DESC",
                    (f"avant application {pid}%",))
        if not rows:
            return {"ok": False, "erreur": "pas de version a restaurer"}
        cible = _chemin_code(rows[0]["cible"])
        sauvegarde = Path(rows[0]["chemin"])
        cible.write_bytes(sauvegarde.read_bytes())
        db.audit("selfimprove_rollback", f"{pid} <- {sauvegarde.name}")
        return {"ok": True, "cible": cible.name}
