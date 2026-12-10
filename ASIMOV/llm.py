"""
llm.py — Appels texte Agnes AI de HAL 9000 R1.

Une seule fonction `call_llm(system, user, priority)` :
    - prend une clé via le pool (1 requête / 30 s / clé, clés en parallèle),
    - tente agnes-3.0-flash puis retombe sur agnes-2.5-flash,
    - marque 429 / OK dans le pool,
    - relâche les waiters pour réveiller les autres tâches.
"""

from __future__ import annotations

import logging

import httpx

from keys import (
    AGNES_BASE, AGNES_TEXT_MODEL, AGNES_TEXT_MODEL_FALLBACK,
    PRIORITY_NORMAL, get_key_pool,
)

logger = logging.getLogger("hal.asimov.llm")


async def call_llm(system: str, user: str,
                   priority: int = PRIORITY_NORMAL,
                   temperature: float = 0.9,
                   max_tokens: int = 1200) -> str | None:
    pool = get_key_pool()
    for model in (AGNES_TEXT_MODEL, AGNES_TEXT_MODEL_FALLBACK):
        try:
            key = await pool.acquire(priority=priority, timeout=600.0)
        except (RuntimeError, TimeoutError) as exc:
            logger.warning("Pas de clé disponible : %s", exc)
            return None
        try:
            async with httpx.AsyncClient(timeout=180.0) as client:
                r = await client.post(
                    f"{AGNES_BASE}/chat/completions",
                    headers={"Authorization": f"Bearer {key.value}"},
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": user},
                        ],
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                    },
                )
            if r.status_code == 429:
                pool.mark_429(key)
                await pool.release_notify()
                continue
            if r.status_code in (401, 403):
                pool.mark_auth_fail(key)
                await pool.release_notify()
                logger.warning("LLM %s : clé rejetée (HTTP %s).",
                               model, r.status_code)
                continue
            if r.status_code != 200:
                pool.mark_fail(key)
                await pool.release_notify()
                logger.warning("LLM %s : HTTP %s %s",
                               model, r.status_code, r.text[:200])
                continue
            pool.mark_ok(key)
            await pool.release_notify()
            data = r.json()
            content = (data.get("choices") or [{}])[0].get("message", {})
            text = (content.get("content") or "").strip()
            if text:
                return text
        except Exception as exc:
            pool.mark_fail(key)
            await pool.release_notify()
            logger.warning("LLM %s erreur : %s", model, exc)
    return None
