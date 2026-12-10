"""
keys.py — Pool de clés API partagé pour HAL 9000 V2.

Ce module est l'unique point d'accès aux clés API. Aucun autre fichier
ne doit lire `api_keys.txt` ni gérer de RPM. Il expose un singleton
`KeyPool` via `get_key_pool()`.

Limites Agnes AI (offre gratuite, comptes séparés) :
    - Texte     : 20 RPM effectif par clé (réduit à 10 depuis sept. 2026)
    - Image 1K  : 20 RPM effectif par clé (résolution 1K)
    - Image 2K+ : ≤ 10 RPM effectif par clé
    - Les limites sont par pool de type de clé, pas par clé individuelle
      sur un même compte. Des comptes séparés cumulent leurs pools.
      → 10 comptes × 20 RPM = 200 RPM texte, 200 RPM image 1K.

Fonctionnalités :
    - File d'attente priorisée (URGENT / NORMAL / BULK).
    - Cooldown par clé sur 429, avec backoff exponentiel plafonné à 5 min.
    - `stats()` complet pour l'UI admin (jamais de fuite de clé en clair).
    - Hot-reload automatique si `api_keys.txt` change.
    - Persistance optionnelle des cooldowns entre redémarrages (diskcache),
      en temps réel (wall-clock) pour survivre au reset de l'horloge monotone.
    - Aucune dépendance Redis / Celery : asyncio pur.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger("hal.keys")

# ---------------------------------------------------------------------------
# Constantes de priorité (plus petit = plus prioritaire)
# ---------------------------------------------------------------------------
PRIORITY_URGENT = 0   # Warmup live, transition (l'utilisateur attend)
PRIORITY_NORMAL = 1   # Réponse réelle à la question
PRIORITY_BULK = 2     # Prefetch radio, seed mémoire, liaisons

PRIORITY_NAMES = {
    PRIORITY_URGENT: "URGENT",
    PRIORITY_NORMAL: "NORMAL",
    PRIORITY_BULK: "BULK",
}

# ---------------------------------------------------------------------------
# Types de clé
# ---------------------------------------------------------------------------
KEY_TYPE_TEXT = "text"
KEY_TYPE_IMAGE = "image"
KEY_TYPE_TTS = "tts"   # edge_tts ne consomme pas de clé Agnes, mais on trace

KEY_TYPES = (KEY_TYPE_TEXT, KEY_TYPE_IMAGE, KEY_TYPE_TTS)

# Intervalle par défaut entre deux appels d'une même clé (secondes)
_DEFAULT_INTERVAL = {
    KEY_TYPE_TEXT: 60.0 / 20.0,   # 20 RPM → 3 s
    KEY_TYPE_IMAGE: 60.0 / 20.0,  # 20 RPM → 3 s
    KEY_TYPE_TTS: 0.0,
}


# ---------------------------------------------------------------------------
# Modèle d'une clé
# ---------------------------------------------------------------------------
@dataclass
class ApiKey:
    """Représente une clé API avec son état de disponibilité."""

    value: str
    account_id: str = "default"
    key_types: tuple = (KEY_TYPE_TEXT, KEY_TYPE_IMAGE)
    invalid: bool = False
    cooldown_until: float = 0.0
    last_used: float = 0.0
    consecutive_429: int = 0

    @property
    def masked(self) -> str:
        """Retourne la clé masquée pour l'affichage UI."""
        if len(self.value) <= 8:
            return "***"
        return f"{self.value[:6]}...{self.value[-4:]}"

    def is_available(self, key_type: str) -> bool:
        """Vrai si la clé peut servir ce type (invalid/cooldown/type exclus)."""
        if self.invalid:
            return False
        if key_type not in self.key_types:
            return False
        return time.monotonic() >= self.cooldown_until


# ---------------------------------------------------------------------------
# Pool de clés
# ---------------------------------------------------------------------------
class KeyPool:
    """
    Pool asynchrone de clés API avec rate-limit par clé, cooldown sur 429,
    file d'attente priorisée, hot-reload et persistance optionnelle.
    """

    def __init__(
        self,
        keys_file: Path,
        text_rpm: int = 20,
        image_rpm: int = 20,
        cooldown_seconds: int = 60,
        max_retries: int = 3,
        enable_diskcache: bool = False,
        diskcache_path: Optional[Path] = None,
    ):
        self.keys_file = Path(keys_file)
        self.text_rpm = max(1, text_rpm)
        self.image_rpm = max(1, image_rpm)
        self.cooldown_seconds = max(1, cooldown_seconds)
        self.max_retries = max(1, max_retries)
        self.enable_diskcache = enable_diskcache
        self.diskcache_path = Path(diskcache_path) if diskcache_path else None

        # Intervalle minimum entre deux appels d'une même clé, par type
        self._interval = {
            KEY_TYPE_TEXT: 60.0 / self.text_rpm,
            KEY_TYPE_IMAGE: 60.0 / self.image_rpm,
            KEY_TYPE_TTS: 0.0,
        }

        # État interne
        self._keys: Dict[str, ApiKey] = {}
        self._lock = asyncio.Lock()
        self._waiters: List[dict] = []
        self._stats = {
            "total_calls": 0,
            "text_calls": 0,
            "image_calls": 0,
            "429_count": 0,
            "invalid_count": 0,
        }
        # Fenêtre glissante 60s pour le RPM consommé réel
        self._call_times: Dict[str, List[float]] = {
            KEY_TYPE_TEXT: [],
            KEY_TYPE_IMAGE: [],
        }
        # Hot-reload
        self._last_reload_check = 0.0
        self._last_mtime = 0.0

        # Cache disque optionnel (persistance des cooldowns)
        self._diskcache = None
        if self.enable_diskcache and self.diskcache_path:
            try:
                import diskcache
                self.diskcache_path.mkdir(parents=True, exist_ok=True)
                self._diskcache = diskcache.Cache(str(self.diskcache_path))
                logger.info("diskcache activé : %s", self.diskcache_path)
            except ImportError:
                logger.warning("diskcache demandé mais non installé — ignoré.")

        self.reload()

    # ------------------------------------------------------------------
    # Chargement / rechargement
    # ------------------------------------------------------------------
    def reload(self) -> int:
        """Relit api_keys.txt et reconstruit le pool. Retourne le nombre de clés."""
        if not self.keys_file.exists():
            logger.warning("Fichier de clés introuvable : %s", self.keys_file)
            self._keys = {}
            self._wake_all()
            return 0

        loaded: Dict[str, ApiKey] = {}
        try:
            lines = self.keys_file.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            logger.error("Lecture api_keys.txt impossible : %s", exc)
            return len(self._keys)

        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue

            # Formats supportés :
            #   sk-xxxx
            #   sk-xxxx  # account:acc1  types:text,image
            value = line.split("#", 1)[0].strip()
            if not value:
                continue

            account_id = "default"
            key_types = (KEY_TYPE_TEXT, KEY_TYPE_IMAGE)

            if "#" in line:
                meta = line.split("#", 1)[1]
                for part in meta.split():
                    if part.startswith("account:"):
                        account_id = part.split(":", 1)[1]
                    elif part.startswith("types:"):
                        raw_types = part.split(":", 1)[1].split(",")
                        parsed = tuple(
                            t.strip().lower() for t in raw_types
                            if t.strip().lower() in KEY_TYPES
                        )
                        if parsed:
                            key_types = parsed

            # Conserver l'état de cooldown existant si la clé n'a pas changé
            previous = self._keys.get(value)
            if previous and not previous.invalid:
                key = previous
                # Mettre à jour les métadonnées au cas où
                key.account_id = account_id
                key.key_types = key_types
            else:
                key = ApiKey(
                    value=value,
                    account_id=account_id,
                    key_types=key_types,
                )
                # Restaurer depuis diskcache si activé (wall-clock → monotonic)
                if self._diskcache is not None:
                    cached = self._diskcache.get(f"cooldown:{value}")
                    if cached and isinstance(cached, (int, float)):
                        remaining = cached - time.time()
                        if remaining > 0:
                            key.cooldown_until = time.monotonic() + remaining

            loaded[value] = key

        self._keys = loaded
        logger.info(
            "Pool rechargé : %d clé(s) — %d compte(s) distinct(s).",
            len(self._keys),
            len({k.account_id for k in self._keys.values()}),
        )
        self._wake_all()
        return len(self._keys)

    def _maybe_reload(self) -> None:
        """Hot-reload api_keys.txt si mtime a changé (vérifié au plus toutes les 5s)."""
        now = time.monotonic()
        if now - self._last_reload_check < 5.0:
            return
        self._last_reload_check = now

        if not self.keys_file.exists():
            return
        try:
            mtime = self.keys_file.stat().st_mtime
        except OSError:
            return

        if mtime != self._last_mtime:
            self._last_mtime = mtime
            logger.info("api_keys.txt modifié — rechargement à chaud.")
            self.reload()

    # ------------------------------------------------------------------
    # Obtention d'une clé (API publique principale)
    # ------------------------------------------------------------------
    async def get(
        self,
        priority: int = PRIORITY_NORMAL,
        key_type: str = KEY_TYPE_TEXT,
        timeout: Optional[float] = 300.0,
    ) -> str:
        """
        Attend qu'une clé disponible pour `key_type` soit trouvée, puis la
        réserve et la retourne. Lève asyncio.TimeoutError si `timeout` est
        atteint.

        Priorité :
            - Un appel URGENT passe devant les NORMAL/BULK en attente.
            - Un appel NORMAL passe devant les BULK.
            - À priorité égale, FIFO.
        """
        if key_type not in KEY_TYPES:
            raise ValueError(f"Type de clé inconnu : {key_type}")

        self._maybe_reload()
        start = time.monotonic()

        while True:
            if timeout is not None and (time.monotonic() - start) > timeout:
                raise asyncio.TimeoutError(
                    f"Aucune clé {key_type} disponible après {timeout}s."
                )

            async with self._lock:
                # Toutes les clés invalides → erreur immédiate
                if self._keys and all(k.invalid for k in self._keys.values()):
                    raise RuntimeError(
                        "Toutes les clés API sont invalides. "
                        "Corrige api_keys.txt et recharge le pool."
                    )

                # Y a-t-il un waiter de priorité strictement supérieure ?
                has_higher = any(
                    w["priority"] < priority
                    and w["key_type"] == key_type
                    and not w["future"].done()
                    for w in self._waiters
                )

                if not has_higher:
                    key = self._try_acquire_locked(key_type, priority)
                    if key:
                        return key

                wait_time = self._compute_wait_time_locked(key_type)

            # Attente hors du verrou
            future = asyncio.get_event_loop().create_future()
            waiter = {
                "priority": priority,
                "key_type": key_type,
                "future": future,
                "created": time.monotonic(),
            }

            async with self._lock:
                self._waiters.append(waiter)

            try:
                await asyncio.wait_for(future, timeout=min(wait_time, 2.0))
            except asyncio.TimeoutError:
                pass
            finally:
                async with self._lock:
                    if waiter in self._waiters:
                        self._waiters.remove(waiter)

            # Si un waiter a été servi avec une clé, on la retourne
            if future.done() and not future.cancelled():
                try:
                    result = future.result()
                    if isinstance(result, str):
                        return result
                except Exception:
                    pass
            # Sinon boucle : re-check

    def _try_acquire_locked(self, key_type: str, priority: int) -> Optional[str]:
        """Tente d'acquérir une clé disponible pour `key_type`. Verrou détenu."""
        now = time.monotonic()
        interval = self._interval.get(key_type, 0.0)

        candidates: List[ApiKey] = []
        for k in self._keys.values():
            if not k.is_available(key_type):
                continue
            if interval > 0 and (now - k.last_used) < interval:
                continue
            candidates.append(k)

        if not candidates:
            return None

        # LRU : la clé la moins récemment utilisée en premier
        candidates.sort(key=lambda k: k.last_used)
        key = candidates[0]
        key.last_used = now

        # Statistiques
        self._stats["total_calls"] += 1
        if key_type == KEY_TYPE_TEXT:
            self._stats["text_calls"] += 1
            self._call_times[KEY_TYPE_TEXT].append(now)
            cutoff = now - 60.0
            self._call_times[KEY_TYPE_TEXT] = [
                t for t in self._call_times[KEY_TYPE_TEXT] if t > cutoff
            ]
        elif key_type == KEY_TYPE_IMAGE:
            self._stats["image_calls"] += 1
            self._call_times[KEY_TYPE_IMAGE].append(now)
            cutoff = now - 60.0
            self._call_times[KEY_TYPE_IMAGE] = [
                t for t in self._call_times[KEY_TYPE_IMAGE] if t > cutoff
            ]

        logger.debug(
            "Clé réservée (%s, %s, compte=%s, prio=%s)",
            key.masked, key_type, key.account_id,
            PRIORITY_NAMES.get(priority, priority),
        )
        return key.value

    def _compute_wait_time_locked(self, key_type: str) -> float:
        """Temps d'attente conseillé avant un nouvel essai. Verrou détenu."""
        now = time.monotonic()
        interval = self._interval.get(key_type, 0.0)
        waits: List[float] = []

        for k in self._keys.values():
            if k.invalid or key_type not in k.key_types:
                continue
            if k.cooldown_until > now:
                waits.append(k.cooldown_until - now)
            else:
                elapsed = now - k.last_used
                if interval > 0 and elapsed < interval:
                    waits.append(interval - elapsed)

        if waits:
            return max(0.05, min(2.0, min(waits)))
        return 0.5  # pas de clé utilisable pour l'instant : petit poll

    # ------------------------------------------------------------------
    # Réveil des waiters
    # ------------------------------------------------------------------
    def _wake_next(self, key_type: Optional[str] = None) -> None:
        """Réveille le waiter de plus haute priorité (pour `key_type` ou tous)."""
        candidates = [
            w for w in self._waiters
            if not w["future"].done()
            and (key_type is None or w["key_type"] == key_type)
        ]
        if not candidates:
            return
        candidates.sort(key=lambda w: (w["priority"], w["created"]))
        best = candidates[0]
        if not best["future"].done():
            try:
                best["future"].set_result(None)  # réveille, il re-checkera
            except Exception:
                pass

    def _wake_all(self) -> None:
        """Réveille tous les waiters (après un reload par exemple)."""
        for w in list(self._waiters):
            if not w["future"].done():
                try:
                    w["future"].set_result(None)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Signalement d'erreurs / succès
    # ------------------------------------------------------------------
    def mark_429(self, key_value: str) -> None:
        """Marque une clé en cooldown après un 429 (backoff exponentiel)."""
        key = self._keys.get(key_value)
        if key is None:
            return

        key.consecutive_429 += 1
        delay = min(
            self.cooldown_seconds * (2 ** (key.consecutive_429 - 1)),
            300,
        )
        key.cooldown_until = time.monotonic() + delay
        self._stats["429_count"] += 1

        if self._diskcache is not None:
            # Persiste en wall-clock pour survivre au reset de monotonic
            try:
                self._diskcache.set(
                    f"cooldown:{key_value}", time.time() + delay
                )
            except Exception as exc:
                logger.debug("Écriture diskcache ignorée : %s", exc)

        logger.warning(
            "429 sur %s — cooldown %ds (consécutifs: %d)",
            key.masked, delay, key.consecutive_429,
        )

    def mark_invalid(self, key_value: str, reason: str = "401/403") -> None:
        """Marque une clé comme définitivement invalide (401/403)."""
        key = self._keys.get(key_value)
        if key is None:
            return
        key.invalid = True
        self._stats["invalid_count"] += 1
        logger.error("Clé %s invalidée (%s).", key.masked, reason)

    def mark_ok(self, key_value: str) -> None:
        """Réinitialise le compteur de 429 après un succès."""
        key = self._keys.get(key_value)
        if key is not None and key.consecutive_429 > 0:
            key.consecutive_429 = 0

    # ------------------------------------------------------------------
    # Statistiques (jamais de clé en clair)
    # ------------------------------------------------------------------
    def stats(self) -> dict:
        """
        État du pool pour l'UI admin. Aucune vraie clé n'est exposée.
        """
        now = time.monotonic()
        available = {KEY_TYPE_TEXT: 0, KEY_TYPE_IMAGE: 0}
        cooldown = 0
        invalid = 0

        for k in self._keys.values():
            if k.invalid:
                invalid += 1
                continue
            if k.cooldown_until > now:
                cooldown += 1
                continue
            if KEY_TYPE_TEXT in k.key_types:
                available[KEY_TYPE_TEXT] += 1
            if KEY_TYPE_IMAGE in k.key_types:
                available[KEY_TYPE_IMAGE] += 1

        rpm_text_consumed = len(self._call_times.get(KEY_TYPE_TEXT, []))
        rpm_image_consumed = len(self._call_times.get(KEY_TYPE_IMAGE, []))

        return {
            "total": len(self._keys),
            "accounts": len({k.account_id for k in self._keys.values()}),
            "available_text": available[KEY_TYPE_TEXT],
            "available_image": available[KEY_TYPE_IMAGE],
            "cooldown": cooldown,
            "invalid": invalid,
            "rpm_text_per_key": self.text_rpm,
            "rpm_image_per_key": self.image_rpm,
            "cumulated_text_rpm": available[KEY_TYPE_TEXT] * self.text_rpm,
            "cumulated_image_rpm": available[KEY_TYPE_IMAGE] * self.image_rpm,
            "rpm_consumed_text": rpm_text_consumed,
            "rpm_consumed_image": rpm_image_consumed,
            "masked_keys": [
                {
                    "masked": k.masked,
                    "account": k.account_id,
                    "types": list(k.key_types),
                    "status": (
                        "invalid" if k.invalid
                        else "cooldown" if k.cooldown_until > now
                        else "available"
                    ),
                    "cooldown_left_s": max(0, int(k.cooldown_until - now)),
                }
                for k in self._keys.values()
            ],
            "usage": dict(self._stats),
        }

    # ------------------------------------------------------------------
    # Nettoyage
    # ------------------------------------------------------------------
    def close(self) -> None:
        """Libère les ressources (diskcache). À appeler au shutdown."""
        if self._diskcache is not None:
            try:
                self._diskcache.close()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
_POOL: Optional[KeyPool] = None


def _load_pool_config() -> dict:
    """Lit config.json pour les paramètres du pool (sans dépendre de server.py)."""
    defaults = {
        "text_rpm": 20,
        "image_rpm": 20,
        "cooldown_seconds": 60,
        "max_retries": 3,
        "enable_diskcache": False,
        "diskcache_path": ".key_cache",
    }
    cfg_file = Path("config.json")
    if not cfg_file.exists():
        return defaults
    try:
        cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        for k in defaults:
            if k in cfg:
                defaults[k] = cfg[k]
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("config.json illisible (%s) — valeurs par défaut.", exc)
    return defaults


def get_key_pool() -> KeyPool:
    """Retourne le singleton KeyPool, en le créant au premier appel."""
    global _POOL
    if _POOL is None:
        cfg = _load_pool_config()
        _POOL = KeyPool(
            keys_file=Path("api_keys.txt"),
            text_rpm=cfg["text_rpm"],
            image_rpm=cfg["image_rpm"],
            cooldown_seconds=cfg["cooldown_seconds"],
            max_retries=cfg["max_retries"],
            enable_diskcache=cfg["enable_diskcache"],
            diskcache_path=Path(cfg["diskcache_path"]),
        )
    return _POOL


# ---------------------------------------------------------------------------
# Tests standalone
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import sys

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s : %(message)s",
    )

    async def _main():
        pool = get_key_pool()
        print("=== Test keys.py ===\n")

        st = pool.stats()
        print(f"Clés totales : {st['total']}  (comptes: {st['accounts']})")
        print(f"Dispo texte : {st['available_text']}  RPM cumulé: {st['cumulated_text_rpm']}")
        print(f"Dispo image : {st['available_image']}  RPM cumulé: {st['cumulated_image_rpm']}")
        print(f"Cooldown: {st['cooldown']}  Invalid: {st['invalid']}")
        print()

        print("--- Test acquisition 3 clés texte ---")
        for i in range(3):
            try:
                k = await pool.get(priority=PRIORITY_URGENT, key_type=KEY_TYPE_TEXT, timeout=10.0)
                print(f"  [{i+1}] OK — {k[:6]}...{k[-4:]}")
            except Exception as exc:
                print(f"  [{i+1}] Échec : {exc}")
        print()

        print("--- Test acquisition 2 clés image ---")
        for i in range(2):
            try:
                k = await pool.get(priority=PRIORITY_NORMAL, key_type=KEY_TYPE_IMAGE, timeout=10.0)
                print(f"  [{i+1}] OK — {k[:6]}...{k[-4:]}")
            except Exception as exc:
                print(f"  [{i+1}] Échec : {exc}")
        print()

        print("--- Simulation 429 sur la première clé ---")
        if pool._keys:
            first = next(iter(pool._keys.values()))
            pool.mark_429(first.value)
            print(f"  Clé {first.masked} en cooldown.")
        print()

        print("--- Statistiques finales ---")
        st = pool.stats()
        for k, v in st.items():
            if k == "masked_keys":
                print(f"  masked_keys ({len(v)}):")
                for mk in v:
                    print(f"    {mk['masked']} [{mk['status']}] types={mk['types']}")
            elif k == "usage":
                print(f"  usage: {v}")
            else:
                print(f"  {k}: {v}")

        pool.close()

    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        sys.exit(0)