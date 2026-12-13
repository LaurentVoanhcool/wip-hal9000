# -*- coding: utf-8 -*-
"""Point d'entree de VOANH 2027 : python -m core.main (port 2027).

- initialise data/, logs/, la base SQLite, le pool Agnes, les moteurs,
  les agents, les plugins ;
- sert l'UI a http://localhost:2027/ et l'API sous /api/* ;
- lance une boucle de fond : resume automatique des longs souvenirs.
"""
from __future__ import annotations

import asyncio
import time

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from core.config import dossiers, DATA, INSTALL_DIR
from core import db
from core.logging_setup import setup, journal
from core.security import charger_secrets
from api.agnes_pool import POOL
from api import routes

log = setup("voanh2027")

app = FastAPI(title="VOANH 2027", version="1.0.0",
              description="Multi Modal AI Chat Bot CMS — Laurent Vo Anh")

# ---------------------------------------------------------------- routes
app.include_router(routes.r_systeme)
app.include_router(routes.r_chat)
app.include_router(routes.r_memoire)
app.include_router(routes.r_moteurs)
app.include_router(routes.r_agents)
app.include_router(routes.r_self)
app.include_router(routes.r_cms)
app.include_router(routes.r_agnes)
app.include_router(routes.r_config)
app.include_router(routes.r_bulk)

# ---------------------------------------------------------------- static
if (DATA / "tts").exists():
    app.mount("/tts", StaticFiles(directory=DATA / "tts"), name="tts")

@app.on_event("startup")
async def demarrage():
    """Tout l'initialisation est idempotent (re-run = reprise)."""
    dossiers()
    db.init()
    db.set_setting("demarrage", str(time.time()))
    # cles Agnes depuis data/secrets.json (jamais dans le depot)
    POOL.recharger()
    routes.init_services()
    app.mount("/tts", StaticFiles(directory=DATA / "tts"), name="tts")
    asyncio.create_task(_boucle_memoire())
    log.info("VOANH 2027 demarre : %d cle(s) Agnes, %d moteurs, %d agents",
             POOL.cles_actives, len(routes.MOTEURS), len(routes.AGENTS))

async def _boucle_memoire():
    """Boucle de fond : resume auto des souvenirs longs (> seuil)."""
    from memory import store
    while True:
        try:
            for s in store.souvenirs_a_resumer():
                resume = await store.resume_auto(s["content"], POOL)
                if resume:
                    store.completer_resume(s["id"], resume)
        except Exception as e:
            log.info("boucle memoire : %s", e)
        await asyncio.sleep(120)

# ---------------------------------------------------------------- UI
@app.get("/")
async def index():
    """Interface principale (ui/index.html)."""
    chemin = INSTALL_DIR / "ui" / "index.html"
    if not chemin.exists():
        raise HTTPException(500, "ui/index.html manquant")
    return FileResponse(chemin, media_type="text/html")

@app.get("/favicon.ico")
async def favicon():
    return FileResponse(INSTALL_DIR / "ui" / "static" / "favicon.svg",
                        media_type="image/svg+xml") if (
        INSTALL_DIR / "ui" / "static" / "favicon.svg").exists() \
        else JSONResponse({}, status_code=204)

@app.exception_handler(Exception)
async def erreur_globale(request, exc):
    log.exception("erreur non gérée : %s", exc)
    return JSONResponse(status_code=500, content={
        "erreur": str(exc)[:300],
        "note": "voir logs/app.log pour le detail"})


def main() -> None:
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=2027, log_level="info")


if __name__ == "__main__":
    main()
