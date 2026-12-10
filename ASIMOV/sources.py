"""
sources.py — Méta-sources ouvertes : la connaissance du monde, sans clé.

Sources libres, sans inscription, avec LEURS limites respectées :
    - arXiv          : export.arxiv.org (limite officielle : ~1 req / 3 s)
    - Wikipedia fr   : fr.wikipedia.org API (~léger, 1 req / 10 s chez nous)
    - CoinGecko      : crypto temps réel, sans clé (~10-30 req/min → 1/30 s)
    - Hacker News    : hacker-news.firebaseio.com (1/10 s chez nous)
    - DuckDuckGo     : api.duckduckgo.com instant answers (1/10 s)
    - Google News    : voir news.py (RSS)

Chaque source a MIN_INTERVAL ; si on appelle trop vite, on attend ou on
renvoie un cache. `auto_digest()` choisit les sources pertinentes à partir
des tiroirs de mémoire (crypto si l'utilisateur parle crypto, arXiv pour
la science, etc.) et mémorise un condensé.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import urllib.parse
import urllib.request

import db

logger = logging.getLogger("hal.asimov.sources")

UA = "HAL9000-ASIMOV-open-sources/1.0"
_last_call: dict[str, float] = {}

SOURCES = {
    "arxiv": {"min_interval": 3.0,
              "doc": "arXiv — articles scientifiques (1 req/3 s)"},
    "wikipedia": {"min_interval": 10.0,
                  "doc": "Wikipédia fr — encyclopédie (1 req/10 s)"},
    "coingecko": {"min_interval": 30.0,
                  "doc": "CoinGecko — crypto temps réel sans clé (1 req/30 s)"},
    "hackernews": {"min_interval": 10.0,
                   "doc": "Hacker News — tech (1 req/10 s)"},
    "duckduckgo": {"min_interval": 10.0,
                   "doc": "DuckDuckGo instant answers (1 req/10 s)"},
}

_cache: dict[str, tuple[float, object]] = {}
CACHE_TTL = 600.0


async def _throttled_get(source: str, url: str, headers: dict | None = None,
                         timeout: int = 15) -> bytes | None:
    """GET avec respect de la limite de la source + cache court."""
    now = time.time()
    last = _last_call.get(source, 0.0)
    wait = SOURCES[source]["min_interval"] - (now - last)
    if wait > 0:
        await asyncio.sleep(wait)
    _last_call[source] = time.time()
    cache_key = f"{source}:{url}"
    cached = _cache.get(cache_key)
    if cached and now - cached[0] < CACHE_TTL:
        return cached[1]
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               **(headers or {})})
    try:
        data = await asyncio.to_thread(
            lambda: urllib.request.urlopen(req, timeout=timeout).read())
    except Exception as exc:
        logger.warning("Source %s : %s", source, exc)
        return None
    _cache[cache_key] = (time.time(), data)
    return data


async def arxiv(query: str, n: int = 5) -> list[dict]:
    import xml.etree.ElementTree as ET
    q = urllib.parse.quote_plus(f'all:"{query}"')
    url = (f"http://export.arxiv.org/api/query?search_query={q}"
           f"&max_results={min(n, 10)}&sortBy=relevance")
    raw = await _throttled_get("arxiv", url)
    if not raw:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    out = []
    for e in root.findall("a:entry", ns)[:n]:
        out.append({
            "title": re.sub(r"\s+", " ", e.findtext("a:title", "", ns))[:200],
            "summary": re.sub(r"\s+", " ", e.findtext("a:summary", "", ns))[:300],
            "link": e.findtext("a:id", "", ns),
            "date": (e.findtext("a:published", "", ns) or "")[:10],
        })
    return out


async def wikipedia(query: str, n: int = 3) -> list[dict]:
    q = urllib.parse.quote_plus(query)
    url = (f"https://fr.wikipedia.org/w/api.php?action=query&list=search"
           f"&srsearch={q}&srlimit={n}&format=json&utf8=1")
    raw = await _throttled_get("wikipedia", url)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    out = []
    for r in (data.get("query", {}).get("search") or [])[:n]:
        snippet = re.sub(r"<[^>]+>", "", r.get("snippet", ""))
        out.append({"title": r.get("title", ""),
                    "summary": snippet[:300],
                    "link": "https://fr.wikipedia.org/wiki/"
                            + urllib.parse.quote(r.get("title", ""))})
    return out


async def coingecko(n: int = 7) -> list[dict]:
    url = ("https://api.coingecko.com/api/v3/coins/markets"
           "?vs_currency=usd&order=market_cap_desc&per_page="
           + str(min(n, 10)) + "&page=1&price_change_percentage=24h")
    raw = await _throttled_get("coingecko", url)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    return [{"coin": c.get("name", ""), "symbol": c.get("symbol", ""),
             "price_usd": c.get("current_price"),
             "chg_24h": c.get("price_change_percentage_24h")}
            for c in data[:n]]


async def coingecko_trending() -> list[dict]:
    raw = await _throttled_get("coingecko",
                               "https://api.coingecko.com/api/v3/search/trending")
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    return [{"coin": c.get("item", {}).get("name", ""),
             "rank": c.get("item", {}).get("market_cap_rank")}
            for c in (data.get("coins") or [])[:7]]


async def hackernews(n: int = 6) -> list[dict]:
    raw = await _throttled_get(
        "hackernews",
        "https://hacker-news.firebaseio.com/v0/topstories.json")
    if not raw:
        return []
    try:
        ids = json.loads(raw)[:n]
    except (ValueError, TypeError):
        return []
    out = []
    for i in ids:
        item = await _throttled_get(
            "hackernews",
            f"https://hacker-news.firebaseio.com/v0/item/{i}.json")
        if not item:
            continue
        try:
            d = json.loads(item)
        except (ValueError, TypeError):
            continue
        out.append({"title": d.get("title", ""),
                    "score": d.get("score", 0),
                    "link": d.get("url", "")})
    return out


async def duckduckgo(query: str) -> list[dict]:
    q = urllib.parse.quote_plus(query)
    raw = await _throttled_get(
        "duckduckgo", f"https://api.duckduckgo.com/?q={q}&format=json")
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    out = []
    if data.get("AbstractText"):
        out.append({"title": data.get("Heading", query),
                    "summary": data["AbstractText"][:300],
                    "link": data.get("AbstractURL", "")})
    for t in (data.get("RelatedTopics") or [])[:4]:
        if isinstance(t, dict) and t.get("Text"):
            out.append({"title": t["Text"][:80],
                        "summary": t["Text"][:300],
                        "link": t.get("FirstURL", "")})
    return out


FETCHERS = {
    "arxiv": lambda q, n=5: arxiv(q, n),
    "wikipedia": lambda q, n=3: wikipedia(q, n),
    "coingecko": lambda q, n=7: coingecko(n),
    "hackernews": lambda q, n=6: hackernews(n),
    "duckduckgo": lambda q, n=5: duckduckgo(q),
}


def _interest_topics() -> tuple[list[str], list[str]]:
    """Sujets d'intérêt tirés des tiroirs + mots-clés (crypto, science…)."""
    try:
        rows = db.db().execute(
            "SELECT topic, content FROM memories ORDER BY weight DESC, "
            "RANDOM() LIMIT 6").fetchall()
        texts = " ".join(r["topic"] + " " + r["content"] for r in rows).lower()
        topics = [r["topic"] for r in rows if r["topic"]][:3]
    except Exception:
        texts, topics = "", []
    crypto = any(k in texts for k in ("crypto", "bitcoin", "ethereum",
                                      "btc", "eth", "trading", "web3"))
    science = any(k in texts for k in ("science", "physique", "quantique",
                                       "recherche", "arxiv", "théorie"))
    return topics, (["coingecko"] if crypto else []) + \
        (["arxiv"] if science or not crypto else []) + \
        ["hackernews", "duckduckgo"]


async def auto_digest() -> str:
    """Condensé multi-sources choisi selon les intérêts → tiroir mémoire."""
    from llm import call_llm
    topics, chosen = _interest_topics()
    topic = topics[0] if topics else "intelligence artificielle"
    parts = []
    for src in chosen[:3]:
        try:
            items = await FETCHERS[src](topic)
            for it in items[:3]:
                title = it.get("title") or it.get("coin") or ""
                extra = (f" ({it['price_usd']} USD, {it['chg_24h']:.1f}%)"
                         if "price_usd" in it and it.get("price_usd") else "")
                parts.append(f"- [{src}] {title}{extra}")
        except Exception as exc:
            logger.warning("Digest %s : %s", src, exc)
    if not parts:
        return "aucune source ouverte accessible"
    titles = "\n".join(parts[:12])
    raw = await call_llm(
        "Tu es la veille open-data de HAL 9000 (arXiv, crypto, Hacker News, "
        "Wikipédia, DuckDuckGo). Condense ces signaux du monde en UN "
        "bulletin de 3 puces UTILES pour l'utilisateur. Réponds uniquement "
        "par les 3 puces.", titles, temperature=0.6, max_tokens=300)
    bulletin = raw or titles[:600]
    db.db().execute(
        "INSERT INTO memories (drawer, topic, content, weight, source, "
        "created_at) VALUES ('monde', ?, ?, 1.4, 'sources', ?)",
        (f"open-data {time.strftime('%d/%m %H:%M')}", bulletin[:1200],
         time.time()))
    db.db().commit()
    return f"bulletin open-data mémorisé ({len(parts)} signaux, sujet : {topic})"


def status() -> dict:
    return {"sources": {k: v["doc"] for k, v in SOURCES.items()},
            "last_call": {k: round(time.time() - v, 1)
                          for k, v in _last_call.items()},
            "cached": len(_cache)}
