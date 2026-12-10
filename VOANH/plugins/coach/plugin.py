"""Coach — plan du jour à partir de la mémoire."""


def register(c):
    @c.app.get("/api/coach")
    async def historique():
        if not c.enabled("coach"):
            return c.refuse()
        return {"ok": True, "plans": c.memory_list("coach", 10)}

    @c.app.post("/api/coach/plan")
    async def plan():
        if not c.enabled("coach"):
            return c.refuse()
        memo = c.memory_digest(900)
        texte = await c.llm([
            {"role": "system",
             "content": "Tu es un coach direct et bienveillant. À partir de "
                        "la mémoire de l'utilisateur, propose 3 actions "
                        "concrètes pour aujourd'hui : une facile, une utile, "
                        "une ambitieuse. Français, 120 mots max, puces "
                        "courtes."},
            {"role": "user", "content": "Mémoire :\n" + (memo or "(vide)")}],
            temperature=0.6, max_tokens=350)
        if not texte:
            return {"ok": False, "erreur": "IA indisponible"}
        c.memory_add("coach", texte, topic="plan du jour", weight=1.3)
        return {"ok": True, "plan": texte}
