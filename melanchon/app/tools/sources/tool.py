import asyncio
import json
import re

import httpx


def register(ctx):
    UA = {"User-Agent": "melanchon/1.0 (usage personnel)"}

    async def wiki(q: str):
        try:
            async with httpx.AsyncClient(timeout=15, headers=UA) as cli:
                r = await cli.get(
                    "https://fr.wikipedia.org/w/api.php",
                    params={"action": "query", "list": "search", "srsearch": q,
                            "format": "json", "srlimit": 3})
            return [x["snippet"] for x in r.json().get("query", {})
                    .get("search", [])]
        except Exception as exc:
            return ["wiki : " + type(exc).__name__]

    async def hn(q: str):
        try:
            async with httpx.AsyncClient(timeout=15, headers=UA) as cli:
                r = await cli.get(
                    "https://hn.algolia.com/api/v1/search",
                    params={"query": q, "hitsPerPage": 3})
            return [h.get("title", "") for h in r.json().get("hits", [])]
        except Exception as exc:
            return ["hn : " + type(exc).__name__]

    async def run(corps: dict):
        q = str(corps.get("question", "")).strip()
        if not q:
            return {"erreur": "donne une question"}
        w, h = await asyncio.gather(wiki(q), hn(q))
        brut = "WIKIPEDIA :\n" + json.dumps(w, ensure_ascii=False) \
             + "\nHACKER NEWS :\n" + json.dumps(h, ensure_ascii=False)
        resume = await ctx.llm([
            {"role": "system",
             "content": "Tu resumes ces sources en 5 points factuels, en "
                        "français, en citant la source de chaque point."},
            {"role": "user", "content": "Question : " + q + "\n\n" + brut}])
        ctx.memoire_add("sources " + q + " -> " + resume[:500], "sources")
        return {"question": q, "wikipedia": w, "hackernews": h,
                "resume": resume}

    return {"run": run}
