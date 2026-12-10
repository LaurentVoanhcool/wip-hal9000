"""ISAC — conscience éthique du système."""


def register(c):
    SYSTEME = (
        "Tu es ISAC, le conseiller éthique de VOANH. Tu t'appuies sur les "
        "trois lois d'Asimov, sur l'écologie du code (sobriété, lisibilité, "
        "dette technique) et sur la psychologie (charge mentale, rythme). "
        "Tu réponds en français, 200 mots max. Si une demande est "
        "dangereuse ou malhonnête, tu refuses clairement, tu expliques "
        "pourquoi, puis tu proposes une alternative sûre.")

    @c.app.post("/api/isac/chat")
    async def chat(body: dict):
        if not c.enabled("isac"):
            return c.refuse()
        message = str(body.get("message", "")).strip()[:2000]
        if not message:
            from fastapi import HTTPException
            raise HTTPException(400, "message vide")
        reply = await c.llm([
            {"role": "system", "content": SYSTEME},
            {"role": "user", "content": message}],
            temperature=0.5, max_tokens=500)
        if not reply:
            return {"ok": False, "erreur": "IA indisponible"}
        c.memory_add("isac", "Q: " + message[:300] + "\nA: " + reply[:600],
                     topic="éthique", weight=1.1)
        return {"ok": True, "reply": reply}
