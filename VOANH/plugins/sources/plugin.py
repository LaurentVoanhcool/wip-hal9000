"""Sources — wikipédia + hackernews + arxiv + coingecko, en parallèle."""
import asyncio
import json
import re
import xml.etree.ElementTree as ET


def register(c):
    @c.app.get("/api/sources")
    async def sources(q: str = "intelligence artificielle"):
        if not c.enabled("sources"):
            return c.refuse()
        q = (q or "").strip()[:80] or "intelligence artificielle"

        async def wiki():
            try:
                status, texte = await c.http_get(
                    "https://fr.wikipedia.org/api/rest_v1/page/summary/"
                    + q.replace(" ", "_"), timeout=12.0)
                if status != 200:
                    return None
                d = json.loads(texte)
                return {"titre": d.get("title"),
                        "extrait": (d.get("extract") or "")[:500]}
            except Exception:
                return None

        async def hn():
            try:
                status, texte = await c.http_get(
                    "https://hn.algolia.com/api/v1/search?tags=story"
                    "&hitsPerPage=4&query=" + q.replace(" ", "+"),
                    timeout=12.0)
                if status != 200:
                    return None
                d = json.loads(texte)
                return [{"titre": h.get("title"), "points": h.get("points"),
                         "url": h.get("url") or
                         "https://news.ycombinator.com/item?id="
                         + str(h.get("objectID"))}
                        for h in d.get("hits", []) if h.get("title")]
            except Exception:
                return None

        async def arxiv():
            try:
                status, texte = await c.http_get(
                    "https://export.arxiv.org/api/query?max_results=3"
                    "&search_query=all:" + q.replace(" ", "+"), timeout=15.0)
                if status != 200:
                    return None
                racine = ET.fromstring(
                    texte.encode() if isinstance(texte, str) else texte)
                ns = {"a": "http://www.w3.org/2005/Atom"}
                out = []
                for e in racine.findall("a:entry", ns):
                    out.append({"titre": re.sub(
                        r"\s+", " ", e.findtext("a:title", "", ns))[:160],
                        "lien": e.findtext("a:id", "", ns)})
                return out or None
            except Exception:
                return None

        async def crypto():
            try:
                status, texte = await c.http_get(
                    "https://api.coingecko.com/api/v3/simple/price"
                    "?ids=bitcoin&vs_currencies=eur", timeout=10.0)
                if status != 200:
                    return None
                d = json.loads(texte)
                return {"bitcoin_eur": d.get("bitcoin", {}).get("eur")}
            except Exception:
                return None

        w, h, a, k = await asyncio.gather(wiki(), hn(), arxiv(), crypto())
        return {"ok": True, "question": q, "wikipedia": w,
                "hackernews": h, "arxiv": a, "crypto": k}
