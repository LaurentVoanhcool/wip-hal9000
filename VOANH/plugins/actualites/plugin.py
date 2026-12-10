"""Actualités — RSS Google News, cache 600 s, résumé en mémoire."""
import re
import time
import xml.etree.ElementTree as ET

RSS = ("https://news.google.com/rss/search?q=intelligence+artificielle"
       "&hl=fr&gl=FR&ceid=FR:fr")
_cache = {"ts": 0.0, "items": []}


def register(c):
    @c.app.get("/api/actualites")
    async def actus():
        if not c.enabled("actualites"):
            return c.refuse()
        if _cache["items"] and time.time() - _cache["ts"] < 600:
            return {"ok": True, "items": _cache["items"], "cache": True}
        try:
            status, texte = await c.http_get(RSS, timeout=15.0)
            if status != 200:
                raise RuntimeError("HTTP " + str(status))
            racine = ET.fromstring(
                texte.encode() if isinstance(texte, str) else texte)
            items = []
            for it in racine.iter("item"):
                titre = (it.findtext("title") or "").strip()
                lien = (it.findtext("link") or "").strip()
                if titre:
                    items.append({"titre": re.sub(r"\s+", " ", titre)[:200],
                                  "lien": lien})
                if len(items) >= 12:
                    break
            if items:
                _cache["ts"] = time.time()
                _cache["items"] = items
            return {"ok": True, "items": items or _cache["items"],
                    "cache": not items}
        except Exception as exc:
            return {"ok": True, "items": _cache["items"], "cache": True,
                    "erreur": str(exc)[:120]}

    @c.app.post("/api/actualites/digest")
    async def digest():
        if not c.enabled("actualites"):
            return c.refuse()
        titres = "\n".join("- " + i["titre"] for i in _cache["items"]) or \
                 "(cache vide)"
        resume = await c.llm([
            {"role": "system",
             "content": "Tu résumes des titres d'actualité IA en 5 points "
                        "concrets, en français, sans inventer ce qui ne "
                        "figure pas dans les titres."},
            {"role": "user", "content": titres}],
            temperature=0.3, max_tokens=400)
        if not resume:
            return {"ok": False, "erreur": "IA indisponible"}
        c.memory_add("actualites", resume, topic="résumé", weight=1.3)
        return {"ok": True, "resume": resume}
