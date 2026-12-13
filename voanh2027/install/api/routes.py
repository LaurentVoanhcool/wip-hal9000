# -*- coding: utf-8 -*-
"""Toutes les routes API de voanh2027 (FastAPI routers).

Groupes : systeme, chat (SSE), memoire, engines, agents, selfimprove,
improvise, cms, plugins, bulk, voice, config, agnes.
"""
from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from core import db
from core.config import get, sauver, DATA
from core.logging_setup import journal
from core import security
from api.agnes_pool import POOL
from api import probes
from memory import store, drawers, canvas as memoire_canvas
from agents.base import prompt_agent, sauver_prompt
from agents.agent_ia import AgentIA
from agents.agent_user import AgentUser
from agents.agent_relation import AgentRelation
from agents.auxiliaires import AgentMemoire, AgentCode, AgentVoix, AgentImage
from engines import tous as moteurs_tous
from cms import blocks as cms_blocks
from plugins import loader as plugins_loader
from voice import tts, stt

log = journal("voanh2027.api")

# ------------------------------------------------------------------ etat
MOTEURS: dict = {}
AGENTS: dict = {}

def init_services() -> None:
    """Instancie moteurs et agents (appele au demarrage)."""
    MOTEURS.clear()
    MOTEURS.update(moteurs_tous(POOL))
    AGENTS.clear()
    AGENTS.update({
        a.nom: a(POOL) for a in (
            AgentIA, AgentUser, AgentRelation,
            AgentMemoire, AgentCode, AgentVoix, AgentImage)})

class ChatIn(BaseModel):
    message: str
    moteur: str = ""
    conv_id: int = 0
    image: str = ""

class ProfilIn(BaseModel):
    champs: dict = {}

class ClesIn(BaseModel):
    cles: list[str] = []

class RememberIn(BaseModel):
    category: str
    content: str
    meta: dict = {}

class RecallIn(BaseModel):
    query: str
    k: int = 6

class MoteurActifIn(BaseModel):
    nom: str

class BlocIn(BaseModel):
    id: str
    name: str = ""
    type: str = "widget"
    code: str

class ActivationIn(BaseModel):
    actif: bool

class SuppressionIn(BaseModel):
    confirmation: str = ""

class ImproviseIn(BaseModel):
    target_type: str
    target_id: str = ""
    question: str

class AskIn(BaseModel):
    question: str
    contexte: str = ""

class ConfigIn(BaseModel):
    valeur: dict

class BulkIn(BaseModel):
    items: list[str]

class TtsIn(BaseModel):
    texte: str
    genre: str = "femme"

class PromptIn(BaseModel):
    contenu: str

class SelfImproveIn(BaseModel):
    cible: str = ""
    focus: str = ""

class ApplyIn(BaseModel):
    id: str

# ==================================================================
# SYSTEME
# ==================================================================
r_systeme = APIRouter(prefix="/api")

@r_systeme.get("/health")
async def health():
    return {"ok": True, "service": "voanh2027", "port": 2027,
            "t0": db.setting("demarrage")}

@r_systeme.get("/conscience")
async def conscience():
    return AGENTS["agent_ia"].conscience()

# ==================================================================
# CHAT (SSE)
# ==================================================================
r_chat = APIRouter(prefix="/api")

def _conv_ouvrir(cid: int, titre: str, moteur: str) -> int:
    if cid:
        return cid
    return db.w("INSERT INTO conversations(titre, moteur, horodatage) "
                "VALUES(?,?,?)", (titre[:80], moteur, time.time()))

def _msg_sauver(cid: int, role: str, contenu: str, image: str = "",
                outils: str = "") -> None:
    db.w("INSERT INTO messages(conv_id, role, contenu, image, outils, "
         "horodatage) VALUES(?,?,?,?,?,?)",
         (cid, role, contenu, image[:2_000_000], outils, time.time()))

@r_chat.post("/chat")
async def chat(body: ChatIn):
    """Chat principal : SSE (event: etape / fragment / final)."""
    moteur_nom = body.moteur or db.setting("moteur_actif") or "critic-oracle"
    conv_id = _conv_ouvrir(body.conv_id, body.message, moteur_nom)

    # message sauvegarde + image (vision) si fournie
    message_effectif = body.message
    image_note = ""
    if body.image:
        try:
            desc = await POOL.img2txt(body.image,
                                      "Decris cette image de fiable façon "
                                      "dense (francais).")
            image_note = desc
            message_effectif += (f"\n[l'utilisateur a envoye une image. "
                                 f"Description fiable : {desc}]")
        except Exception as e:
            image_note = f"(vision indisponible : {e})"
    _msg_sauver(conv_id, "user", body.message, body.image)

    # historique de la conversation
    hist_rows = db.q("SELECT role, contenu FROM messages WHERE conv_id=? "
                     "ORDER BY id DESC LIMIT 12", (conv_id,))
    historique = [{"role": r["role"], "content": r["contenu"][:1500]}
                  for r in reversed(hist_rows)][:-1]

    state_cls = None
    from engines.base import AgentState
    state = AgentState(message=message_effectif, historique=historique)

    async def generateur():
        yield f"event: meta\ndata: {json.dumps({'conv_id': conv_id})}\n\n"
        relation: AgentRelation = AGENTS["agent_relation"]
        resultat = await relation.repondre(
            state, MOTEURS, moteur_nom,
            cms=cms_blocks, plugins=plugins_loader)
        # streaming simulé du final (les moteurs travaillent en bloc) :
        # on envoie les etapes puis la reponse en fragments.
        for etape in resultat.get("etapes", []):
            yield f"event: etape\ndata: {json.dumps(etape, ensure_ascii=False)}\n\n"
        reponse = resultat.get("reponse", "")
        morceau = ""
        for ch in reponse:
            morceau += ch
            if len(morceau) >= 24:
                yield f"event: fragment\ndata: {json.dumps(morceau, ensure_ascii=False)}\n\n"
                morceau = ""
        if morceau:
            yield f"event: fragment\ndata: {json.dumps(morceau, ensure_ascii=False)}\n\n"
        # sauvegarde + memoire + tts eventuel
        _msg_sauver(conv_id, "assistant", reponse, "", moteur_nom)
        try:
            AGENTS["aux_memoire"].noter("chat memorise")
            store.remember("chat", f"Q: {body.message}\nR: {reponse[:1200]}",
                           {"source": "chat"})
        except Exception:
            pass
        final = {"conv_id": conv_id, "moteur": resultat.get("moteur", ""),
                 "souvenirs": resultat.get("souvenirs", []),
                 "image_note": image_note}
        yield f"event: final\ndata: {json.dumps(final, ensure_ascii=False)}\n\n"
        yield "event: done\ndata: {}\n\n"

    return StreamingResponse(generateur(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})

@r_chat.get("/convs")
async def convs():
    return db.q("SELECT id, titre, moteur, horodatage FROM conversations "
                "ORDER BY id DESC LIMIT 100")

@r_chat.get("/convs/{cid}")
async def conv_detail(cid: int):
    conv = db.q("SELECT * FROM conversations WHERE id=?", (cid,))
    if not conv:
        raise HTTPException(404, "conversation inconnue")
    msgs = db.q("SELECT id, role, contenu, image, outils, horodatage FROM "
                "messages WHERE conv_id=? ORDER BY id", (cid,))
    return {"conversation": conv[0], "messages": msgs}

@r_chat.delete("/convs/{cid}")
async def conv_supprimer(cid: int, confirmation: str = ""):
    if confirmation != "SUPPRIMER":
        raise HTTPException(400, "confirmation requise : ?confirmation=SUPPRIMER")
    db.w("DELETE FROM messages WHERE conv_id=?", (cid,))
    db.w("DELETE FROM conversations WHERE id=?", (cid,))
    return {"ok": True}

@r_chat.post("/voice/tts")
async def voice_tts(body: TtsIn):
    fichier = tts.synthetiser(body.texte, body.genre)
    return {"ok": bool(fichier), "audio": fichier,
            "disponible": tts.voix_disponibles()["disponible"]}

@r_chat.post("/voice/stt")
async def voice_stt(fichier: UploadFile = File(...), langue: str = Form("fr")):
    DATA.joinpath("uploads").mkdir(parents=True, exist_ok=True)
    chemin = DATA / "uploads" / f"stt-{int(time.time()*1000)}-{fichier.filename}"
    chemin.write_bytes(await fichier.read())
    return stt.transcrire(chemin, langue)

# ==================================================================
# MEMOIRE
# ==================================================================
r_memoire = APIRouter(prefix="/api/memory")

@r_memoire.post("/remember")
async def memory_remember(body: RememberIn):
    res = store.remember(body.category, body.content, body.meta, POOL)
    if res.get("ok") and len(body.content) > 1500:
        resume = await store.resume_auto(body.content, POOL)
        if resume:
            store.completer_resume(res["id"], resume)
            res["resume"] = resume
    return res

@r_memoire.post("/recall")
async def memory_recall(body: RecallIn):
    return store.recall(body.query, body.k)

@r_memoire.get("/drawers")
async def memory_drawers():
    return drawers.liste()

@r_memoire.post("/drawers")
async def memory_drawer_creer(nom: str, description: str = ""):
    return drawers.creer(nom, description)

@r_memoire.delete("/drawers/{nom}")
async def memory_drawer_supprimer(nom: str):
    return drawers.supprimer(nom)

@r_memoire.get("/drawer/{categorie}")
async def memory_drawer(categorie: str):
    return store.drawer(categorie)

@r_memoire.get("/canvas")
async def memory_canvas():
    return memoire_canvas.graphe()

@r_memoire.get("/stats")
async def memory_stats():
    return store.stats()

# ==================================================================
# MOTEURS
# ==================================================================
r_moteurs = APIRouter(prefix="/api/engines")

@r_moteurs.get("")
async def engines_liste():
    actif = db.setting("moteur_actif") or "critic-oracle"
    return [{"nom": m.name, "description": m.description,
             "actif": m.name == actif} for m in MOTEURS.values()]

@r_moteurs.post("/active")
async def engines_active(body: MoteurActifIn):
    if body.nom not in MOTEURS:
        raise HTTPException(404, f"moteur inconnu : {body.nom}")
    db.set_setting("moteur_actif", body.nom)
    return {"ok": True, "actif": body.nom}

# ==================================================================
# AGENTS
# ==================================================================
r_agents = APIRouter(prefix="/api/agents")

@r_agents.get("")
async def agents_liste():
    return [{"nom": a.nom, "role": a.role,
             "prompt": prompt_agent(a.nom)[:200]} for a in AGENTS.values()]

@r_agents.post("/{nom}/ask")
async def agents_ask(nom: str, body: AskIn):
    agent = AGENTS.get(nom)
    if not agent:
        raise HTTPException(404, f"agent inconnu : {nom}")
    try:
        return {"ok": True, "reponse": await agent.ask(body.question, body.contexte)}
    except Exception as e:
        return {"ok": False, "erreur": str(e)[:200]}

@r_agents.get("/{nom}/prompt")
async def agent_prompt(nom: str):
    if nom not in AGENTS:
        raise HTTPException(404, "agent inconnu")
    return {"nom": nom, "contenu": prompt_agent(nom)}

@r_agents.post("/{nom}/prompt")
async def agent_prompt_set(nom: str, body: PromptIn):
    if nom not in AGENTS:
        raise HTTPException(404, "agent inconnu")
    sauver_prompt(nom, body.contenu)
    return {"ok": True}

# ==================================================================
# SELF-IMPROVE (agent IA)
# ==================================================================
r_self = APIRouter(prefix="/api/selfimprove")

@r_self.post("/run")
async def selfimprove_run(body: SelfImproveIn):
    return await AGENTS["agent_ia"].proposer_amelioration(body.cible, body.focus)

@r_self.get("/list")
async def selfimprove_list():
    return AGENTS["agent_ia"].liste_propositions()

@r_self.post("/apply")
async def selfimprove_apply(body: ApplyIn):
    return AGENTS["agent_ia"].appliquer(body.id)

@r_self.post("/rollback")
async def selfimprove_rollback(body: ApplyIn):
    return AGENTS["agent_ia"].annuler(body.id)

# ==================================================================
# IMPROVISE (questionner partout)
# ==================================================================
@r_systeme.post("/improvise")
async def improvise(body: ImproviseIn):
    """Questionner l'IA sur N'IMPORTE QUEL element de l'UI."""
    cible_desc = f"{body.target_type}:{body.target_id}" if body.target_id \
        else body.target_type
    contexte = ""
    # enrichit avec le code/config actuel de l'element vise
    if body.target_type == "prompt":
        contexte = prompt_agent(body.target_id)
    elif body.target_type == "engine":
        contexte = next((m.description for m in MOTEURS.values()
                         if m.name == body.target_id), "")
    elif body.target_type == "config":
        contexte = json.dumps(get(body.target_id, {}), ensure_ascii=False)[:2000]
    elif body.target_type == "memory_drawer":
        contexte = "\n".join(m["content"][:200] for m in
                             store.drawer(body.target_id, 10))
    try:
        reponse = await AGENTS["agent_ia"].ask(
            f"[{cible_desc}] {body.question}", contexte)
        return {"ok": True, "reponse": reponse, "cible": cible_desc}
    except Exception as e:
        return {"ok": False, "erreur": str(e)[:200], "cible": cible_desc}

# ==================================================================
# CMS + PLUGINS
# ==================================================================
r_cms = APIRouter(prefix="/api/cms")

@r_cms.get("/blocks")
async def cms_liste():
    return cms_blocks.liste()

@r_cms.post("/blocks")
async def cms_creer(body: BlocIn):
    return cms_blocks.creer(body.id, body.name, body.type, body.code)

@r_cms.get("/blocks/{bid}")
async def cms_lire(bid: str):
    return {"id": bid, "code": cms_blocks.lire(bid)}

@r_cms.post("/blocks/{bid}/activate")
async def cms_activer(bid: str, body: ActivationIn):
    return cms_blocks.activer(bid, body.actif)

@r_cms.post("/blocks/{bid}/test")
async def cms_tester(bid: str):
    return cms_blocks.tester(bid)

@r_cms.delete("/blocks/{bid}")
async def cms_supprimer(bid: str, body: SuppressionIn):
    return cms_blocks.supprimer(bid, body.confirmation)

@r_cms.get("/widgets")
async def cms_widgets():
    return cms_blocks.widgets()

@r_systeme.get("/plugins")
async def plugins_liste():
    return plugins_loader.liste()

# ==================================================================
# AGNES
# ==================================================================
r_agnes = APIRouter(prefix="/api/agnes")

@r_agnes.get("/status")
async def agnes_status():
    POOL.recharger()
    return POOL.status()

@r_agnes.post("/probe")
async def agnes_probe():
    return await probes.probe_tout()

# ==================================================================
# CONFIG
# ==================================================================
r_config = APIRouter(prefix="/api/config")

@r_config.get("/{nom}")
async def config_lire(nom: str):
    return get(nom, {})

@r_config.post("/{nom}")
async def config_ecrire(nom: str, body: ConfigIn):
    sauver(nom, body.valeur)
    db.audit("config_editee", nom)
    return {"ok": True}

@r_config.get("")
async def config_noms():
    rep = (__import__("pathlib").Path(__import__("core.config", fromlist=["CONFIG_DIR"]).CONFIG_DIR))
    return sorted(p.stem for p in rep.glob("*.json"))

# ==================================================================
# CLES AGNES (via agent utilisateur, jamais dans le depot)
# ==================================================================
@r_systeme.post("/secrets/cles")
async def secrets_cles(body: ClesIn):
    return AGENTS["agent_user"].ajouter_cle_agnes(body.cles)

@r_systeme.get("/secrets/cles")
async def secrets_cles_liste():
    return {"cles_masquees": AGENTS["agent_user"].cles_masquees()}

# ==================================================================
# PROFIL + AUDIT
# ==================================================================
@r_systeme.get("/profil")
async def profil():
    return AGENTS["agent_user"].profil()

@r_systeme.post("/profil")
async def profil_set(body: ProfilIn):
    return AGENTS["agent_user"].maj_profil(body.champs)

@r_systeme.get("/audit")
async def audit():
    return AGENTS["agent_user"].audit_recent()

# ==================================================================
# BULK
# ==================================================================
r_bulk = APIRouter(prefix="/api/bulk")

JOBS: dict = {}

@r_bulk.post("/txt")
async def bulk_txt(body: BulkIn):
    return await _bulk_lancer("txt", body.items, _bulk_item_txt)

@r_bulk.post("/code")
async def bulk_code(body: BulkIn):
    return await _bulk_lancer("code", body.items, _bulk_item_code)

@r_bulk.post("/img")
async def bulk_img(body: BulkIn):
    return await _bulk_lancer("img", body.items, _bulk_item_img)

@r_bulk.get("/jobs/{jid}")
async def bulk_job(jid: str):
    return JOBS.get(jid, {"erreur": "job inconnu"})

@r_bulk.post("/jobs/{jid}/cancel")
async def bulk_cancel(jid: str):
    if jid in JOBS:
        JOBS[jid]["annule"] = True
        JOBS[jid]["statut"] = "annule"
    return {"ok": jid in JOBS}

async def _bulk_item_txt(item: str) -> str:
    r = await POOL.txt2txt([{"role": "user", "content": item}], max_tokens=1500)
    return POOL._contenu(r)

async def _bulk_item_code(item: str) -> str:
    return await POOL.txt2code(item)

async def _bulk_item_img(item: str) -> str:
    return await POOL.txt2img(item)

async def _bulk_lancer(kind: str, items: list, handler) -> dict:
    """Lance un job bulk en tache de fond, retourne son id immediatement."""
    jid = db.uid()
    rep = DATA / "bulk" / jid
    rep.mkdir(parents=True, exist_ok=True)
    job = {"id": jid, "kind": kind, "total": len(items), "fait": 0,
           "statut": "en_cours", "annule": False, "resultats": []}
    JOBS[jid] = job

    async def tache():
        manifest = []
        for i, item in enumerate(items):
            if job["annule"]:
                break
            try:
                sortie = await handler(item)
                if kind == "img" and sortie.startswith("data:"):
                    (rep / f"img-{i:03d}.png").write_bytes(
                        __import__("base64").b64decode(sortie.split(",", 1)[1]))
                    manifest.append({"i": i, "prompt": item, "fichier": f"img-{i:03d}.png"})
                else:
                    (rep / f"resultat-{i:03d}.{ 'py' if kind=='code' else 'txt'}"
                     ).write_text(str(sortie), encoding="utf-8")
                    manifest.append({"i": i, "entree": item[:200],
                                     "apercu": str(sortie)[:200]})
                store.remember("outils", f"bulk {kind} #{i} : {item[:200]}",
                               {"source": "bulk"})
            except Exception as e:
                manifest.append({"i": i, "erreur": str(e)[:200]})
            job["fait"] = i + 1
        job["statut"] = "annule" if job["annule"] else "termine"
        (rep / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    asyncio.create_task(tache())
    return {"ok": True, "job": jid, "total": len(items)}
