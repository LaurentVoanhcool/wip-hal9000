"""Forge — un dépôt GitHub devient un plugin VOANH."""
import json
import re


def register(c):
    @c.app.post("/api/forge/forger")
    async def forger(body: dict):
        if not c.enabled("forge"):
            return c.refuse()
        url = str(body.get("url", "")).strip()
        m = re.search(r"github\.com/([^/]+)/([^/#?]+)", url)
        if not m:
            from fastapi import HTTPException
            raise HTTPException(400, "URL GitHub invalide")
        owner, repo = m.group(1), m.group(2).rstrip(".")
        readme = ""
        for branche in ("main", "master"):
            status, texte = await c.http_get(
                "https://raw.githubusercontent.com/" + owner + "/" + repo +
                "/" + branche + "/README.md", timeout=15.0)
            if status == 200 and texte.strip():
                readme = texte[:4000]
                break
        if not readme:
            return {"ok": False,
                    "erreur": "README introuvable sur GitHub (dépôt privé ?)"}
        brut = await c.llm([
            {"role": "system",
             "content": "Tu lis le README d'un projet GitHub et tu proposes "
                        "UN plugin pour VOANH, une IA locale FastAPI dont "
                        "les plugins utilisent uniquement ctx.llm, ctx.tts, "
                        "ctx.http_get, ctx.memory_* et ctx.app. Réponds "
                        "UNIQUEMENT par un JSON "
                        '{"nom": "...", "description": "ce que fait le '
                        'plugin, en français, 2 phrases"}. Nom court, '
                        "minuscules."},
            {"role": "user",
             "content": "Dépôt " + owner + "/" + repo + "\n\n" + readme}],
            temperature=0.5, max_tokens=300)
        mm = re.search(r"\{.*\}", brut or "", re.S)
        if not mm:
            return {"ok": False, "erreur": "l'IA n'a pas proposé de plugin"}
        try:
            idee = json.loads(mm.group(0))
        except ValueError:
            return {"ok": False, "erreur": "réponse IA illisible"}
        res = await c.plugin_create(str(idee.get("nom", repo))[:40],
                                    str(idee.get("description", ""))[:300])
        if res.get("ok"):
            c.memory_add("forge", "Forge " + owner + "/" + repo +
                         " → plugin " + res["id"], topic="forge", weight=1.2)
        return res
