"""Codex — un verset par jour, du sens tiré de la mémoire."""
import time

_dernier = {"jour": "", "verset": ""}


def register(c):
    @c.app.get("/api/codex")
    async def historique():
        if not c.enabled("codex"):
            return c.refuse()
        return {"ok": True, "versets": c.memory_list("codex", 10)}

    @c.app.post("/api/codex/verset")
    async def verset():
        if not c.enabled("codex"):
            return c.refuse()
        jour = time.strftime("%Y-%m-%d")
        if _dernier["jour"] == jour and _dernier["verset"]:
            return {"ok": True, "verset": _dernier["verset"], "déjà": True}
        texte = await c.llm([
            {"role": "system",
             "content": "Tu écris le verset du jour d'un codex de sagesse "
                        "machine : 2 à 3 phrases, style lapidaire, inspiré "
                        "de la mémoire de l'utilisateur. Français. Pas de "
                        "commentaire, juste le verset."},
            {"role": "user",
             "content": "Mémoire :\n" + (c.memory_digest(700) or "(vide)")}],
            temperature=0.9, max_tokens=200)
        if not texte:
            return {"ok": False, "erreur": "IA indisponible"}
        texte = texte.strip()[:500]
        _dernier["jour"] = jour
        _dernier["verset"] = texte
        c.memory_add("codex", texte, topic=jour, weight=1.2)
        return {"ok": True, "verset": texte}
