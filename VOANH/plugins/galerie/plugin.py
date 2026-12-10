"""Galerie — génération d'images Agnes via le noyau (clé gérée par ctx)."""


def register(c):
    @c.app.get("/api/galerie")
    async def liste():
        if not c.enabled("galerie"):
            return c.refuse()
        images = [{"prompt": m["content"], "url": m["topic"], "ts": m["ts"]}
                  for m in c.memory_list("galerie", 30) if m["topic"]]
        return {"ok": True, "images": images}

    @c.app.post("/api/galerie/generer")
    async def generer(body: dict):
        if not c.enabled("galerie"):
            return c.refuse()
        prompt = str(body.get("prompt", "")).strip()[:500]
        if not prompt:
            from fastapi import HTTPException
            raise HTTPException(400, "prompt vide")
        url = await c.image_generate(
            prompt + ", ambiance cinématographique, lumière douce, "
                     "tons verts et noirs, élégant, minimal")
        if not url:
            return {"ok": False, "erreur": "génération impossible (clés ?)"}
        c.memory_add("galerie", prompt, topic=url, weight=1.0)
        return {"ok": True, "url": url}
