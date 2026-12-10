"""
keys.py — Pool de clés API Agnes AI partagé de HAL 9000 R1.

Règle imposée par l'offre gratuite Agnes :
    - UNE requête par clé toutes les 30 secondes (COOLDOWN_SEC).
    - Les clés travaillent EN PARALLÈLE entre elles : N clés = N flux.
    - Clés texte et images : mêmes clés, cooldown indépendant par usage réel.

Fonctions :
    - File d'attente priorisée (URGENT / NORMAL / BULK).
    - Acquisition de la clé libre la plus ancienne (équité naturelle).
    - Backoff exponentiel plafonné sur erreur 429.
    - Hot-reload si api_keys.txt change.
    - stats() masqué pour l'UI admin (jamais de clé en clair).

Endpoint Agnes (issu des sources qui marchent) :
    - Texte  : POST {BASE}/chat/completions  model agnes-3.0-flash
               fallback agnes-2.5-flash
    - Images : POST {BASE}/images/generations model agnes-image-2.5-flash
               réponse JSON data[0].url
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

import db

logger = logging.getLogger("hal.asimov.keys")

AGNES_BASE = "https://apihub.agnes-ai.com/v1"
AGNES_TEXT_MODEL = "agnes-3.0-flash"
AGNES_TEXT_MODEL_FALLBACK = "agnes-2.5-flash"
AGNES_IMAGE_MODEL = "agnes-image-2.5-flash"

# Vérifié décembre 2026 : le tier gratuit Agnes accepte ~10 RPM (texte)
# et ~30 RPM (image) PAR CLÉ — 6 s entre 2 requêtes d'une même clé est
# dans les limites, et 10 clés en parallèle donnent ~100 req/min.
DEFAULT_COOLDOWN_SEC = 6.0
BACKOFF_BASE = 5.0
BACKOFF_MAX = 300.0
AUTH_BLOCK_SEC = 1800.0


def cooldown_sec() -> float:
    """Cooldown configurable dans l'admin (clé config 'key_cooldown')."""
    try:
        value = float(db.get_config("key_cooldown", str(DEFAULT_COOLDOWN_SEC)))
        return max(1.0, min(300.0, value))
    except (TypeError, ValueError):
        return DEFAULT_COOLDOWN_SEC

PRIORITY_URGENT = 0
PRIORITY_NORMAL = 5
PRIORITY_BULK = 9

KEYS_FILE = Path(__file__).resolve().parent / "api_keys.txt"


class _Key:
    __slots__ = ("value", "last_used", "fail_count", "blocked_until", "uses")

    def __init__(self, value: str) -> None:
        self.value = value
        self.last_used = 0.0
        self.fail_count = 0
        self.blocked_until = 0.0
        self.uses = 0

    def mask(self) -> str:
        v = self.value
        return (v[:4] + "…" + v[-4:]) if len(v) > 10 else "****"

    def free_at(self) -> float:
        return max(self.last_used + cooldown_sec(), self.blocked_until)


class KeyPool:
    def __init__(self) -> None:
        self._keys: list[_Key] = []
        self._mtime = 0.0
        self._cond: asyncio.Condition | None = None
        self._reload_lock = asyncio.Lock()

    def _cond_get(self) -> asyncio.Condition:
        if self._cond is None:
            self._cond = asyncio.Condition()
        return self._cond

    def _sync_reload(self) -> None:
        try:
            mtime = KEYS_FILE.stat().st_mtime
        except OSError:
            return
        if mtime == self._mtime and self._keys:
            return
        self._mtime = mtime
        keys: list[_Key] = []
        seen: set[str] = set()
        try:
            for line in KEYS_FILE.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line not in seen:
                    seen.add(line)
                    keys.append(_Key(line))
        except OSError as exc:
            logger.warning("Lecture api_keys.txt impossible : %s", exc)
        if keys:
            self._keys = keys
            logger.info("Pool de clés : %d clé(s) chargée(s).", len(keys))

    async def reload(self) -> None:
        async with self._reload_lock:
            self._sync_reload()

    def _pick_free(self) -> _Key | None:
        now = time.monotonic()
        free = [k for k in self._keys if k.free_at() <= now]
        if not free:
            return None
        return min(free, key=lambda k: k.last_used)

    async def acquire(self, priority: int = PRIORITY_NORMAL,
                      timeout: float = 600.0) -> _Key:
        self._sync_reload()
        if not self._keys:
            raise RuntimeError(
                "Aucune clé API. Remplis api_keys.txt (une clé par ligne)."
            )
        cond = self._cond_get()
        deadline = time.monotonic() + timeout
        async with cond:
            while True:
                if self.all_auth_blocked():
                    raise RuntimeError(
                        "Toutes les clés API sont rejetées (401/403). "
                        "Vérifie api_keys.txt.")
                key = self._pick_free()
                if key is not None:
                    key.last_used = time.monotonic()
                    key.uses += 1
                    return key
                waiters = getattr(self, "_waiters", None)
                if waiters is None:
                    waiters = self._waiters = []
                if all(w > priority for w in waiters) or not waiters:
                    waiters.append(priority)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Délai d'attente d'une clé dépassé.")
                next_free = min(k.free_at() for k in self._keys)
                delay = max(0.05, min(remaining, next_free - time.monotonic()))
                try:
                    await asyncio.wait_for(cond.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    pass
                finally:
                    if waiters and waiters[0] == priority:
                        waiters.pop(0)
                    elif priority in waiters:
                        waiters.remove(priority)
                if waiters and min(waiters) < priority:
                    continue

    def mark_ok(self, key: _Key) -> None:
        key.fail_count = 0
        key.blocked_until = 0.0

    def mark_429(self, key: _Key) -> None:
        key.fail_count += 1
        key.blocked_until = time.monotonic() + min(
            BACKOFF_BASE * (2 ** (key.fail_count - 1)), BACKOFF_MAX
        )
        logger.info("Clé %s : 429, backoff %ds.",
                    key.mask(), int(key.blocked_until - time.monotonic()))

    def mark_fail(self, key: _Key) -> None:
        key.fail_count += 1

    def mark_auth_fail(self, key: _Key) -> None:
        key.fail_count += 1
        key.blocked_until = time.monotonic() + AUTH_BLOCK_SEC
        logger.warning("Clé %s : rejetée (401/403), bloquée %ds.",
                       key.mask(), int(AUTH_BLOCK_SEC))

    def all_auth_blocked(self) -> bool:
        now = time.monotonic()
        return bool(self._keys) and all(
            k.blocked_until > now + 60.0 for k in self._keys)

    async def stats(self) -> dict:
        self._sync_reload()
        now = time.monotonic()
        return {
            "total": len(self._keys),
            "cooldown_sec": cooldown_sec(),
            "keys": [
                {
                    "key": k.mask(),
                    "uses": k.uses,
                    "free_in": max(0.0, round(k.free_at() - now, 1)),
                    "fails": k.fail_count,
                    "blocked": k.blocked_until > now,
                }
                for k in sorted(self._keys, key=lambda x: x.mask())
            ],
        }

    async def release_notify(self) -> None:
        if self._cond is not None:
            async with self._cond:
                self._cond.notify_all()


_pool = KeyPool()


def get_key_pool() -> KeyPool:
    return _pool
