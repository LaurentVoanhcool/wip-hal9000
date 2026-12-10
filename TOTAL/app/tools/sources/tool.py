import asyncio
import json
import re
import logging
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger("TOTAL.tools.sources")


def register(ctx):
    UA = {"User-Agent": "melanchon/1.0 (usage personnel)"}
    TIMEOUT_S = 15.0
    MAX_QUESTION_LEN = 500
    MAX_RESUME_LEN = 500
    MAX_LIST_LEN = 3

    async def _safe_get_json(
        cli: httpx.AsyncClient,
        url: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Effectue un GET et renvoie le JSON, avec gestion stricte des erreurs réseau/parse."""
        try:
            r = await cli.get(url, params=params or {})
            r.raise_for_status()
            return r.json()
        except httpx.HTTPStatusError as exc:
            logger.warning("sources: HTTP %s sur %s", exc.response.status_code, url)
            raise
        except httpx.TimeoutException:
            logger.warning("sources: timeout sur %s (timeout=%.1fs)", url, TIMEOUT_S)
            raise
        except httpx.RequestError as exc:
            logger.warning("sources: erreur requête %s: %s", url, exc)
            raise
        except json.JSONDecodeError as exc:
            logger.warning("sources: réponse non-JSON sur %s: %s", url, exc)
            raise
        except Exception as exc:
            logger.exception("sources: erreur inattendue sur %s", url)
            raise

    async def wiki(q: str) -> list:
        if not q:
            return []
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_S, headers=UA) as cli:
                data = await _safe_get_json(
                    cli,
                    "https://fr.wikipedia.org/w/api.php",
                    {"action": "query", "list": "search", "srsearch": q,
                     "format": "json", "srlimit": MAX_LIST_LEN},
                )
            results = data.get("query", {}).get("search", []) if isinstance(data, dict) else []
            snippets = [str(item.get("snippet", "")) for item in results if isinstance(item, dict)]
            return snippets
        except Exception as exc:
            logger.exception("wiki: échec")
            return ["wiki : " + type(exc).__name__]

    async def hn(q: str) -> list:
        if not q:
            return []
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_S, headers=UA) as cli:
                data = await _safe_get_json(
                    cli,
                    "https://hn.algolia.com/api/v1/search",
                    {"query": q, "hitsPerPage": MAX_LIST_LEN},
                )
            results = data.get("hits", []) if isinstance(data, dict) else []
            titles = [str(item.get("title", "")) for item in results if isinstance(item, dict)]
            return titles
        except Exception as exc:
            logger.exception("hn: échec")
            return ["hn : " + type(exc).__name__]

    def _validate_question(raw: Any) -> Optional[str]:
        if raw is None:
            return None
        if not isinstance(raw, str):
            logger.warning("sources: question non-str convertie: %s", type(raw))
        q = str(raw).strip()
        if not q:
            return None
        q = re.sub(r"[^a-zA-Z0-9àâçéèêëîïôûüÿñÑœŸ&?!@#%,.\-_\s]", "", q)
        q = re.sub(r"\s+", " ", q).strip()
        if not q:
            return None
        q = q[:MAX_QUESTION_LEN]
        if not q:
            return None
        return q

    async def run(corps: dict) -> dict:
        if not isinstance(corps, dict):
            return {"erreur": "corps doit être un dictionnaire"}

        q = _validate_question(corps.get("question", ""))
        if q is None:
            return {"erreur": "donne une question non vide"}

        w, h = await asyncio.gather(wiki(q), hn(q), return_exceptions=False)

        brut = "WIKIPEDIA :\n" + json.dumps(w, ensure_ascii=False) \
             + "\nHACKER NEWS :\n" + json.dumps(h, ensure_ascii=False)

        try:
            resume = await ctx.llm([
                {"role": "system",
                 "content": "Tu resumes ces sources en 5 points factuels, en "
                            "français, en citant la source de chaque point."},
                {"role": "user", "content": "Question : " + q + "\n\n" + brut}])
        except Exception as exc:
            logger.exception("llm: échec lors de la génération du résumé")
            return {
                "question": q,
                "wikipedia": w,
                "hackernews": h,
                "resume": None,
                "erreur": "llm : " + type(exc).__name__,
            }

        if not isinstance(resume, str):
            resume = str(resume)

        ctx.memoire_add("sources " + q + " -> " + resume[:MAX_RESUME_LEN], "sources")
        return {"question": q, "wikipedia": w, "hackernews": h,
                "resume": resume}

    return {"run": run}
