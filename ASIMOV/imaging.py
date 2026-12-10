"""
imaging.py — Décor visuel généré par l'IA de HAL 9000 R1.

Pendant que l'utilisateur discute, les clés IMAGE produisent en BULK des
images liées au contexte global ET précis du chat : la décoration du site
évolue avec l'activité. L'utilisateur garde un "prompt maître" (style,
ambiance, réglages) éditable dans l'admin.

Endpoint Agnes (issu des sources qui marchent) :
    POST {AGNES_BASE}/images/generations
    {"model": "agnes-image-2.5-flash", "prompt": "...", "n": 1,
     "size": "1024x1024"}
    → JSON data[0].url (téléchargée localement dans data/images/).
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid

import httpx

import prompts
import db
from db import IMAGES_DIR, get_json_config
from keys import AGNES_BASE, AGNES_IMAGE_MODEL, PRIORITY_BULK, \
    PRIORITY_NORMAL, get_key_pool
from memory import context_digest
from llm import call_llm

logger = logging.getLogger("hal.asimov.imaging")

DEFAULT_CONFIG = {
    "master_prompt": (
        "ambiance cinématographique 2001 Odyssée de l'espace, lumière "
        "douce, tons verts et noirs profonds, élégant, minimal, symétrie "
        "parfaite et couleurs pastel dans le style de Wes Anderson"
    ),
    "style": "photographique",
    "batch_size": 2,
    "every_n_messages": 2,
    "enabled": True,
}


def load_config() -> dict:
    return get_json_config("image_config", DEFAULT_CONFIG)


def save_config(updates: dict) -> dict:
    cfg = load_config()
    for k in DEFAULT_CONFIG:
        if k in updates:
            cfg[k] = updates[k]
    db.set_json_config("image_config", cfg)
    return cfg


async def _generate_one(prompt: str) -> dict | None:
    pool = get_key_pool()
    try:
        key = await pool.acquire(priority=PRIORITY_NORMAL, timeout=300.0)
    except (RuntimeError, TimeoutError) as exc:
        logger.warning("Image : pas de clé (%s)", exc)
        return None
    try:
        async with httpx.AsyncClient(timeout=180.0) as client:
            r = await client.post(
                f"{AGNES_BASE}/images/generations",
                headers={"Authorization": f"Bearer {key.value}"},
                json={
                    "model": AGNES_IMAGE_MODEL,
                    "prompt": prompt,
                    "n": 1,
                    "size": "1024x1024",
                },
            )
            if r.status_code == 429:
                pool.mark_429(key)
                await pool.release_notify()
                return None
            if r.status_code in (401, 403):
                pool.mark_auth_fail(key)
                await pool.release_notify()
                logger.warning("Image : clé rejetée (HTTP %s).", r.status_code)
                return None
            if r.status_code != 200:
                pool.mark_fail(key)
                await pool.release_notify()
                logger.warning("Image : HTTP %s %s", r.status_code,
                               r.text[:200])
                return None
            pool.mark_ok(key)
            await pool.release_notify()
            item = (r.json().get("data") or [{}])[0]
            url = item.get("url")
            if not url:
                return None
            img = await client.get(url)
            if img.status_code != 200:
                return None
            filename = f"img_{int(time.time())}_{uuid.uuid4().hex[:8]}.png"
            (IMAGES_DIR / filename).write_bytes(img.content)
            return {"filename": filename, "url": f"/images/{filename}",
                    "prompt": prompt}
    except Exception as exc:
        pool.mark_fail(key)
        await pool.release_notify()
        logger.warning("Image : erreur %s", exc)
        return None


async def build_context_prompt(chat_context: str = "",
                               extra: str = "") -> str:
    """Compose le prompt image : prompt maître + contexte mémoire + chat."""
    cfg = load_config()
    parts = [cfg.get("master_prompt", ""), cfg.get("style", "")]
    digest = context_digest(1200)
    if digest.strip() != "(mémoire vide)":
        parts.append(f"thèmes : {digest[:600]}")
    if chat_context:
        parts.append(f"sujet précis : {chat_context[:400]}")
    if extra:
        parts.append(extra)
    return ". ".join(p for p in parts if p)


async def generate_batch(chat_context: str = "", count: int | None = None,
                         priority_bulk: bool = True,
                         prompt_override: str | None = None) -> list[dict]:
    cfg = load_config()
    if not cfg.get("enabled", True):
        return []
    count = max(1, min(8, count or cfg.get("batch_size", 2)))
    if prompt_override:
        prompt = prompt_override
    else:
        prompt = await build_context_prompt(chat_context)
    if not prompt:
        return []
    sem = asyncio.Semaphore(count)
    results = await asyncio.gather(
        *[_one_with_sem(sem, prompt) for _ in range(count)]
    )
    saved = [r for r in results if r]
    for img in saved:
        db.db().execute(
            "INSERT INTO images (filename, url, prompt, style, context, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (img["filename"], img["url"], img["prompt"],
             cfg.get("style", ""), chat_context[:300], time.time()),
        )
    db.db().commit()
    for img in saved:
        db.fts_index(ref=img["url"], kind="image", title="image",
                     body=img["prompt"])
    return saved


async def _one_with_sem(sem: asyncio.Semaphore, prompt: str) -> dict | None:
    async with sem:
        return await _generate_one(prompt)


async def generate_from_theme(theme: str) -> list[dict]:
    """L'IA maîtresse transforme un thème en prompt visuel puis génère."""
    raw = await call_llm(
        prompts.get_prompt("image_theme"),
        theme, priority=PRIORITY_BULK, max_tokens=120,
    )
    prompt = (raw or theme).strip().strip('"')
    return await generate_batch(chat_context=prompt, count=1)


def gallery(limit: int = 60) -> list[dict]:
    rows = db.db().execute(
        "SELECT id, url, prompt, style, context, created_at FROM images "
        "ORDER BY id DESC LIMIT ?", (limit,),
    ).fetchall()
    out = []
    purged = []
    for r in rows:
        d = dict(r)
        name = (d.get("url") or "").rsplit("/", 1)[-1]
        if name and not (IMAGES_DIR / name).exists():
            purged.append((d["id"],))
            continue
        out.append(d)
    if purged:
        db.db().executemany("DELETE FROM images WHERE id = ?", purged)
        db.db().commit()
        logger.info("Galerie : %d image(s) fantome(s) purgee(s)", len(purged))
    return out
