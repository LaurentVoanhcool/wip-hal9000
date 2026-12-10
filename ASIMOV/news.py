"""
news.py — Google News RSS : le monde réel nourrit la mémoire de HAL.

Portage simple et robuste (stdlib uniquement) :
    - fetch_news(query) : interroge le flux RSS Google News (fr),
    - digest_for_brain() : choisit des sujets à partir des tiroirs de
      mémoire et de la config 'news_topics' (éditable dans l'admin),
      récupère les dépêches et les condense en bulletin mémorisé.

Le digest alimente le tiroir « actualités » : la radio, le Codex et le
chat peuvent ainsi réagir au monde en temps réel.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import db

logger = logging.getLogger("hal.asimov.news")

RSS_URL = ("https://news.google.com/rss/search?q={q}"
           "&hl=fr&gl=FR&ceid=FR:fr")
UA = "Mozilla/5.0 (compatible; HAL9000-ASIMOV/1.0)"


def _clean(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html or "").strip()


_news_cache: dict[str, tuple[float, list[dict]]] = {}
_NEWS_TTL = 600.0


def fetch_news(query: str, n: int = 8) -> list[dict]:
    """Dépêches Google News pour une requête (fr). Stdlib, sans clé.

    Cache 10 min par sujet ; en cas de 429 (Google râle), on sert le
    cache même périmé plutôt que d'échouer.
    """
    key = f"{query}|{n}"
    cached = _news_cache.get(key)
    if cached and time.time() - cached[0] < _NEWS_TTL:
        return cached[1]
    q = urllib.parse.quote_plus(str(query)[:200])
    req = urllib.request.Request(
        RSS_URL.format(q=q), headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            root = ET.fromstring(r.read())
    except Exception as exc:
        if cached:
            logger.warning("News %s : %s — cache servi", query, exc)
            return cached[1]
        raise
    items = []
    for it in root.iter("item"):
        title = _clean(it.findtext("title", ""))
        link = (it.findtext("link") or "").strip()
        src = it.find("source")
        source = _clean(src.text) if src is not None else ""
        items.append({"title": title, "link": link, "source": source,
                      "query": query})
        if len(items) >= n:
            break
    _news_cache[key] = (time.time(), items)
    return items


def _topics() -> list[str]:
    cfg = json.loads(db.get_config("news_topics", '["intelligence artificielle"]')
                     or '["intelligence artificielle"]')
    topics = [t for t in (cfg if isinstance(cfg, list) else [cfg]) if t]
    try:
        rows = db.db().execute(
            "SELECT topic, COUNT(*) AS n FROM memories GROUP BY topic "
            "ORDER BY n DESC LIMIT 3").fetchall()
        topics += [r["topic"] for r in rows if r["topic"]]
    except Exception:
        pass
    seen, out = set(), []
    for t in topics[:5]:
        t = str(t)[:60]
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out or ["intelligence artificielle"]


async def digest_for_brain() -> str:
    """Bulletin d'actualités lié aux intérêts de l'utilisateur → mémoire."""
    from llm import call_llm
    topics = _topics()
    items: list[dict] = []
    for t in topics[:3]:
        try:
            got = await asyncio.to_thread(fetch_news, t, 5)
            items.extend(got)
        except Exception as exc:
            logger.warning("News %s : %s", t, exc)
    if not items:
        return "aucune dépêche récupérée"
    titles = "\n".join(f"- [{i['source'] or '?'}] {i['title']}"
                       for i in items[:15])
    raw = await call_llm(
        "Tu es la veille de HAL 9000. Condense ces dépêches en UN bulletin de "
        "3 puces (1 ligne chacune), orienté vers ce qui est UTILE pour "
        "l'utilisateur. Réponds uniquement par les 3 puces.",
        titles, temperature=0.6, max_tokens=300)
    bulletin = raw or titles[:600]
    db.db().execute(
        "INSERT INTO memories (drawer, topic, content, weight, created_at) "
        "VALUES ('actualités', ?, ?, 1.5, ?)",
        (f"veille {time.strftime('%d/%m %H:%M')}", bulletin[:1200],
         time.time()))
    db.db().commit()
    return f"bulletin mémorisé ({len(items)} dépêches, sujets : {', '.join(topics[:3])})"
