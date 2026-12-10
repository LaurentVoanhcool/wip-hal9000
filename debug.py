"""
debug.py — Diagnostic complet de HAL 9000 V2.

Vérifie :
    1. Environnement Python + packages critiques
    2. Fichiers obligatoires (api_keys.txt, config.json, hall_memory.db)
    3. Répertoires audio/images/VJ
    4. Clés API : ping réel 1 texte + 1 image (RPM observés)
    5. Configs : warmup, radio, installation, racine
    6. Plugins : validation AST (imports dangereux) + PLUGIN_INFO
    7. Tâches SQLite accessibles (profile, knowledge_seed, warmups, images)

Écrit un rapport dans debug_report.txt et affiche le résumé.
Exit code = nombre d'erreurs (0 = tout va bien). Utilisé par le .bat.

Usage :
    python debug.py               # diagnostic standard
    python debug.py --no-api      # sans ping des clés (rapide, offline)
    python debug.py --quiet       # n'affiche que le résumé
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------
AGNES_BASE = "https://apihub.agnes-ai.com/v1"
AGNES_TEXT_MODEL = "agnes-3.0-flash"
AGNES_IMAGE_MODEL = "agnes-image-2.5-flash"

API_KEYS_FILE = Path("api_keys.txt")
CONFIG_FILE = Path("config.json")
DB_FILE = Path("hall_memory.db")
PLUGINS_DIR = Path("plugins")
REPORT_FILE = Path("debug_report.txt")

REQUIRED_DIRS = [
    "audio_out", "audio_warmup", "audio_radio", "audio_installation",
    "generated_images", "vj_assets", "plugins", "knowledge_seed",
]

REQUIRED_PACKAGES = [
    "fastapi", "uvicorn", "httpx", "edge_tts",
    "faster_whisper", "openai", "numpy",
]

DANGEROUS_IMPORTS = {
    "subprocess", "ctypes", "pty", "socket", "ftplib", "telnetlib",
    "pickle", "marshal", "shutil.rmtree", "os.system", "os.popen",
}
DANGEROUS_CALLS = {
    "eval", "exec", "compile", "__import__",
}

REQUIRED_DB_TABLES = {
    "profile", "interactions", "agent_logs", "knowledge_seed",
    "warmups", "installation_state", "generated_images",
}

# ---------------------------------------------------------------------------
# Rapport
# ---------------------------------------------------------------------------
class Report:
    def __init__(self, quiet: bool = False):
        self.lines: list[str] = []
        self.errors = 0
        self.warnings = 0
        self.quiet = quiet

    def title(self, text: str) -> None:
        block = f"\n=== {text} ==="
        self.lines.append(block)
        if not self.quiet:
            print(f"\n\x1b[1;31m{block}\x1b[0m")

    def info(self, text: str) -> None:
        self.lines.append(f"  [INFO]  {text}")
        if not self.quiet:
            print(f"  {text}")

    def ok(self, text: str) -> None:
        self.lines.append(f"  [OK]    {text}")
        if not self.quiet:
            print(f"  \x1b[32m[OK]\x1b[0m    {text}")

    def warn(self, text: str) -> None:
        self.warnings += 1
        self.lines.append(f"  [WARN]  {text}")
        if not self.quiet:
            print(f"  \x1b[33m[WARN]\x1b[0m  {text}")

    def error(self, text: str) -> None:
        self.errors += 1
        self.lines.append(f"  [ERROR] {text}")
        if not self.quiet:
            print(f"  \x1b[31m[ERROR]\x1b[0m {text}")

    def save(self) -> None:
        try:
            REPORT_FILE.write_text("\n".join(self.lines), encoding="utf-8")
            if not self.quiet:
                print(f"\n\x1b[36mRapport écrit : {REPORT_FILE}\x1b[0m")
        except OSError as exc:
            print(f"Écriture {REPORT_FILE} impossible : {exc}")


# ---------------------------------------------------------------------------
# 1. Environnement
# ---------------------------------------------------------------------------
def check_environment(rep: Report) -> None:
    rep.title("ENVIRONNEMENT")
    rep.info(f"Python {sys.version.split()[0]}")
    rep.info(f"CWD : {os.getcwd()}")
    rep.info(f"Plateforme : {sys.platform}")

    try:
        pip_freeze = subprocess.check_output(
            [sys.executable, "-m", "pip", "freeze"],
            text=True, stderr=subprocess.DEVNULL, timeout=20,
        )
    except Exception:
        pip_freeze = ""

    installed = {}
    for line in pip_freeze.splitlines():
        if "==" in line:
            name, ver = line.split("==", 1)
            installed[name.lower().replace("_", "-")] = ver.strip()

    for pkg in REQUIRED_PACKAGES:
        key = pkg.lower().replace("_", "-")
        if key in installed:
            rep.ok(f"{pkg} {installed[key]}")
        else:
            rep.error(f"Package manquant : {pkg}")

    # ffmpeg (optionnel mais utile)
    import shutil
    if shutil.which("ffmpeg"):
        rep.ok("ffmpeg présent (concat activée)")
    else:
        rep.warn("ffmpeg absent — concat mp3 en mode binaire (fallback)")


# ---------------------------------------------------------------------------
# 2. Fichiers
# ---------------------------------------------------------------------------
def check_files(rep: Report) -> None:
    rep.title("FICHIERS")
    if API_KEYS_FILE.exists():
        raw = API_KEYS_FILE.read_text(encoding="utf-8").splitlines()
        keys = [l.strip() for l in raw if l.strip() and not l.strip().startswith("#")]
        if keys:
            rep.ok(f"api_keys.txt : {len(keys)} clé(s)")
        else:
            rep.error("api_keys.txt vide")
    else:
        rep.error("api_keys.txt absent")

    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            rep.ok(f"config.json ({len(data)} clés racine)")
        except json.JSONDecodeError as exc:
            rep.error(f"config.json invalide : {exc}")
    else:
        rep.warn("config.json absent (sera créé au premier lancement)")

    if DB_FILE.exists():
        size_kb = DB_FILE.stat().st_size // 1024
        rep.ok(f"hall_memory.db ({size_kb} Ko)")
    else:
        rep.warn("hall_memory.db absente (sera créée au boot)")


# ---------------------------------------------------------------------------
# 3. Répertoires
# ---------------------------------------------------------------------------
def check_dirs(rep: Report) -> None:
    rep.title("RÉPERTOIRES")
    for d in REQUIRED_DIRS:
        p = Path(d)
        if p.exists() and p.is_dir():
            count = sum(1 for _ in p.glob("*"))
            rep.ok(f"{d}/ ({count} fichier(s))")
        else:
            rep.warn(f"{d}/ manquant (sera créé)")


# ---------------------------------------------------------------------------
# 4. SQLite
# ---------------------------------------------------------------------------
def check_db(rep: Report) -> None:
    rep.title("BASE DE DONNÉES")
    if not DB_FILE.exists():
        rep.warn("Pas de base — skip vérification tables")
        return

    try:
        with sqlite3.connect(str(DB_FILE), timeout=10) as conn:
            tables = {
                r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
    except sqlite3.OperationalError as exc:
        rep.error(f"Ouverture DB impossible : {exc}")
        return

    missing = REQUIRED_DB_TABLES - tables
    if missing:
        for t in sorted(missing):
            rep.warn(f"Table absente : {t} (créée au prochain boot)")
    else:
        rep.ok(f"{len(tables)} tables présentes")

    try:
        with sqlite3.connect(str(DB_FILE), timeout=10) as conn:
            n_seed = conn.execute("SELECT COUNT(*) FROM knowledge_seed").fetchone()[0]
            n_warm = conn.execute("SELECT COUNT(*) FROM warmups").fetchone()[0]
            n_inter = conn.execute("SELECT COUNT(*) FROM interactions").fetchone()[0]
            n_img = conn.execute("SELECT COUNT(*) FROM generated_images").fetchone()[0]
            row = conn.execute("SELECT summary FROM profile WHERE id=1").fetchone()
            has_profile = bool(row and row[0])
        rep.info(f"knowledge_seed  : {n_seed}")
        rep.info(f"warmups         : {n_warm}")
        rep.info(f"interactions    : {n_inter}")
        rep.info(f"generated_images: {n_img}")
        rep.info(f"profile         : {'rempli' if has_profile else 'vide'}")
    except sqlite3.OperationalError as exc:
        rep.warn(f"Lecture compteurs impossible : {exc}")


# ---------------------------------------------------------------------------
# 5. Configs
# ---------------------------------------------------------------------------
def _load_json_config() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _dump_config(rep: Report, name: str, cfg: dict, keys: list[str]) -> None:
    rep.title(f"CONFIG {name.upper()}")
    if not cfg:
        rep.warn(f"{name} : config vide")
        return
    for k in keys:
        v = cfg.get(k, "(absent)")
        if isinstance(v, (dict, list)):
            s = json.dumps(v, ensure_ascii=False)
            if len(s) > 100:
                s = s[:97] + "…"
            rep.info(f"{k} = {s}")
        else:
            rep.info(f"{k} = {v}")


def check_configs(rep: Report) -> None:
    data = _load_json_config()

    # Racine
    rep.title("CONFIG RACINE")
    for k in ("fast_prompt", "voice", "voice_male", "voice_female",
              "model", "mode"):
        v = data.get(k, "(absent)")
        if k == "fast_prompt" and isinstance(v, str) and len(v) > 80:
            v = v[:77] + "…"
        rep.info(f"{k} = {v}")

    # Warmup
    try:
        from warmup import load_warmup_config
        _dump_config(rep, "warmup", load_warmup_config(), [
            "target_minutes", "target_replies", "live_short_replies",
            "voice_male", "voice_female", "tts_rate",
            "prefetch_enabled", "prefetch_interval_min", "prefetch_topics_count",
            "max_parallel_tts",
        ])
    except Exception as exc:
        rep.warn(f"Impossible de charger warmup.py : {exc}")

    # Radio
    try:
        from radio_manager import load_radio_config
        _dump_config(rep, "radio", load_radio_config(), [
            "radio_enabled", "radio_reuse_threshold",
            "radio_liaison_frequency_minutes",
            "radio_archive_retention_days",
            "radio_target_episodes_per_category",
            "radio_max_episodes_per_category",
            "radio_categories",
        ])
    except Exception as exc:
        rep.warn(f"Impossible de charger radio_manager.py : {exc}")

    # Installation
    try:
        from installation import load_install_config
        _dump_config(rep, "installation", load_install_config(), [
            "installation_duration_minutes",
            "installation_buffer_min_segments",
            "installation_buffer_max_segments",
            "installation_max_parallel_tts",
            "seed_citations_count", "seed_self_memories_count",
            "seed_topics", "installation_done",
        ])
    except Exception as exc:
        rep.warn(f"Impossible de charger installation.py : {exc}")


# ---------------------------------------------------------------------------
# 6. Ping des clés (réel)
# ---------------------------------------------------------------------------
async def _ping_text_key(rep: Report) -> None:
    rep.title("PING CLÉ TEXTE")
    try:
        from keys import get_key_pool, KEY_TYPE_TEXT, PRIORITY_URGENT
        from keys import PRIORITY_NORMAL
        import httpx
    except Exception as exc:
        rep.error(f"Import keys.py : {exc}")
        return

    pool = get_key_pool()
    st = pool.stats()
    rep.info(f"Clés totales : {st['total']}  "
             f"dispo texte : {st['available_text']}")

    if st["available_text"] == 0:
        rep.error("Aucune clé texte disponible")
        return

    try:
        key = await pool.get(priority=PRIORITY_URGENT,
                             key_type=KEY_TYPE_TEXT, timeout=15.0)
    except Exception as exc:
        rep.error(f"get() texte : {exc}")
        return

    masked = f"{key[:6]}...{key[-4:]}" if len(key) > 10 else "***"
    t0 = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.post(
                f"{AGNES_BASE}/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": AGNES_TEXT_MODEL,
                    "messages": [{"role": "user", "content": "Dis 'OK'."}],
                    "max_tokens": 5,
                    "temperature": 0,
                },
            )
    except Exception as exc:
        rep.error(f"Requête texte : {exc}")
        return

    dt = time.monotonic() - t0
    if r.status_code == 200:
        pool.mark_ok(key)
        try:
            content = r.json()["choices"][0]["message"]["content"].strip()[:40]
        except Exception:
            content = "?"
        rep.ok(f"{masked} → 200 en {dt*1000:.0f} ms (réponse: {content!r})")
    elif r.status_code == 429:
        pool.mark_429(key)
        rep.warn(f"{masked} → 429 (rate limit) — la clé est marquée en cooldown")
    elif r.status_code in (401, 403):
        pool.mark_invalid(key, reason=str(r.status_code))
        rep.error(f"{masked} → {r.status_code} (clé invalide)")
    else:
        rep.warn(f"{masked} → {r.status_code} : {r.text[:120]}")


async def _ping_image_key(rep: Report) -> None:
    rep.title("PING CLÉ IMAGE")
    try:
        from keys import get_key_pool, KEY_TYPE_IMAGE, PRIORITY_NORMAL
        import httpx
    except Exception as exc:
        rep.error(f"Import keys.py (image) : {exc}")
        return

    pool = get_key_pool()
    st = pool.stats()
    if st["available_image"] == 0:
        rep.warn("Aucune clé image disponible — skip")
        return

    try:
        key = await pool.get(priority=PRIORITY_NORMAL,
                             key_type=KEY_TYPE_IMAGE, timeout=15.0)
    except Exception as exc:
        rep.warn(f"get() image : {exc}")
        return

    masked = f"{key[:6]}...{key[-4:]}" if len(key) > 10 else "***"
    t0 = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            r = await client.post(
                f"{AGNES_BASE}/images/generations",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": AGNES_IMAGE_MODEL,
                    "prompt": "a single red dot on black background",
                    "n": 1,
                    "size": "1024x1024",
                },
            )
    except Exception as exc:
        rep.warn(f"Requête image : {exc}")
        return

    dt = time.monotonic() - t0
    if r.status_code == 200:
        pool.mark_ok(key)
        rep.ok(f"{masked} → 200 en {dt:.1f}s (image générée)")
    elif r.status_code == 429:
        pool.mark_429(key)
        rep.warn(f"{masked} → 429 (rate limit image)")
    elif r.status_code in (401, 403):
        pool.mark_invalid(key, reason=str(r.status_code))
        rep.error(f"{masked} → {r.status_code} (clé image invalide)")
    else:
        rep.warn(f"{masked} → {r.status_code} : {r.text[:120]}")


def check_api_keys(rep: Report) -> None:
    import asyncio
    try:
        asyncio.run(_ping_text_key(rep))
        asyncio.run(_ping_image_key(rep))
    except Exception as exc:
        rep.error(f"asyncio.run : {exc}")


# ---------------------------------------------------------------------------
# 7. Plugins (AST + PLUGIN_INFO)
# ---------------------------------------------------------------------------
def _scan_ast(path: Path) -> list[str]:
    issues: list[str] = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        return [f"SyntaxError ligne {exc.lineno}: {exc.msg}"]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for n in node.names:
                if n.name.split(".")[0] in DANGEROUS_IMPORTS:
                    issues.append(f"import dangereux: {n.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.module.split(".")[0] in DANGEROUS_IMPORTS:
                issues.append(f"from {node.module} import …")
        elif isinstance(node, ast.Call):
            fn = node.func
            name = None
            if isinstance(fn, ast.Name):
                name = fn.id
            elif isinstance(fn, ast.Attribute):
                name = f"{getattr(fn.value,'id','?')}.{fn.attr}"
            if name in DANGEROUS_CALLS or name in DANGEROUS_IMPORTS:
                issues.append(f"appel dangereux: {name}")
    return issues


def check_plugins(rep: Report) -> None:
    rep.title("PLUGINS")
    if not PLUGINS_DIR.exists():
        rep.warn("plugins/ absent")
        return

    files = [f for f in PLUGINS_DIR.glob("*.py")
             if f.name != "__init__.py" and not f.name.startswith("_")]
    if not files:
        rep.info("Aucun plugin installé (normal au premier boot)")
        return

    for f in files:
        issues = _scan_ast(f)
        if issues:
            for issue in issues:
                rep.warn(f"{f.name}: {issue}")

        # PLUGIN_INFO ?
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location(f.stem, f)
            if spec is None or spec.loader is None:
                rep.error(f"{f.name}: spec invalide")
                continue
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            info = getattr(mod, "PLUGIN_INFO", None)
            if not isinstance(info, dict):
                rep.error(f"{f.name}: PLUGIN_INFO manquant ou invalide")
                continue
            name = info.get("name", f.stem)
            has_router = "router" in info
            has_ui = "ui" in info
            has_js = "js" in info
            rep.ok(f"{f.name} → {name} "
                   f"(router:{has_router}, ui:{has_ui}, js:{has_js})")
        except Exception as exc:
            rep.error(f"{f.name}: chargement échoué — {exc}")


# ---------------------------------------------------------------------------
# 8. Résumé
# ---------------------------------------------------------------------------
def summary(rep: Report) -> int:
    rep.title("RÉSUMÉ")
    if rep.errors == 0 and rep.warnings == 0:
        rep.ok("Aucune erreur, aucun avertissement.")
    elif rep.errors == 0:
        rep.warn(f"{rep.warnings} avertissement(s), 0 erreur.")
    else:
        rep.error(f"{rep.errors} erreur(s), {rep.warnings} avertissement(s).")
    return rep.errors


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="Diagnostic HAL 9000 V2")
    parser.add_argument("--no-api", action="store_true",
                        help="Skip le ping réel des clés")
    parser.add_argument("--quiet", action="store_true",
                        help="N'affiche que le résumé")
    args = parser.parse_args()

    rep = Report(quiet=args.quiet)
    rep.lines.append("=== DIAGNOSTIC HAL 9000 V2 ===")
    rep.lines.append(f"Généré le : {time.strftime('%Y-%m-%d %H:%M:%S')}")

    check_environment(rep)
    check_files(rep)
    check_dirs(rep)
    check_db(rep)
    check_configs(rep)

    if not args.no_api:
        check_api_keys(rep)
    else:
        rep.title("PING CLÉS")
        rep.info("Désactivé (--no-api)")

    check_plugins(rep)

    errs = summary(rep)
    rep.save()
    return errs


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrompu.")
        sys.exit(130)