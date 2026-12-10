"""Archive — recherche globale mémoire + conversations."""


def register(c):
    @c.app.get("/api/archive")
    async def archive(q: str = ""):
        if not c.enabled("archive"):
            return c.refuse()
        q = q.strip()[:120]
        if not q:
            return {"ok": True, "memories": [], "convo": [],
                    "info": "donne un ?q= pour chercher"}
        return {"ok": True, "q": q,
                "memories": c.memory_search(q, 20),
                "convo": c.convo_search(q, 20)}
