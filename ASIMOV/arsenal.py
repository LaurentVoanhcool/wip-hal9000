"""
arsenal.py — L'Arsenal : les dépôts PHP/HTML de Laurent transformés en outils.

Chaque outil est le portage fidèle d'un dépôt existant :

    - AI-bulk-txt-optimizer + programme-LFI-optimizer
        → pipeline multi-agents : ANALYSTE (diagnostic + équipe), bibliothèque
          d'agents (rigueur, stratégie, argumentation, poésie, humanisme,
          écologie), ACCÉLÉRATEUR, VÉRIFICATEUR, SYNTHÉTISEUR, SUPERVISEUR.
    - agnes-mega-style-and-bulk
        → styles visuels + storyboard en bulk (texte puis images).
    - 4000-artistes-by-agnes / 200-artistes-agnes
        → bibliothèque d'artistes injectée dans les prompts d'images.
    - agnes-ai-tiktok-video-2-svg-diaporama
        → diaporama SVG scénarisé (scènes générées, rendu SVG local).
    - creer-1000-applications-texte-et-image-avec-agnes-ai
        → usine à mini-apps (specs système + image par app).
    - tiktok-analyse-video-llm
        → analyse d'une transcription vidéo (thèmes, hooks, idées).

Chaque sortie est stockée dans arsenal_outputs (consultable dans l'onglet
Arsenal) et les outils sont enregistrés dans le cerveau (BRAIN_TOOLS).
"""

from __future__ import annotations

import json
import logging
import random
import time

import db
from llm import call_llm

logger = logging.getLogger("hal.asimov.arsenal")


def _fmt(tpl: str, **kw) -> str:
    out = tpl
    for k, v in kw.items():
        out = out.replace("{" + k + "}", str(v))
    return out

AGENT_LIB = {
    "rigueur": ("Vérificateur de rigueur",
                "Tu es vérificateur de rigueur. N'ajoute aucune information. "
                "Neutralise les formulations partisanes, corrige les faits "
                "vérifiables, signale ce qui ne peut pas l'être."),
    "strategie": ("Stratège de communication",
                  "Tu es un stratège de communication populaire. Rends le "
                  "texte plus puissant : clair, percutant, mémorable."),
    "argumentation": ("Spécialiste de l'argumentation",
                      "Tu es un spécialiste de l'argumentation. Renforce la "
                      "logique : thèse nette, objections traitées, "
                      "conclusion solide."),
    "poesie": ("Poète-orfèvre",
               "Tu es un poète-orfèvre. Travaille la musicalité, le rythme, "
               "les images justes, sans jamais déformer le sens."),
    "humanisme": ("Philosophe humaniste",
                  "Tu es un philosophe humaniste. Rends ce texte plus "
                  "humaniste : chaleureux, profond, respectueux des personnes."),
    "ecologie": ("Penseur de l'écologie intégrale",
                 "Tu es un penseur de l'écologie intégrale. Réécris pour que "
                 "le texte soit en harmonie avec le vivant, sobre et durable."),
}

ANALYST_PROMPT = (
    "Tu es l'AGENT ANALYSTE d'une plateforme professionnelle d'amélioration "
    "de textes. À partir du texte source et des souhaits de l'utilisateur, tu "
    "diagnostiques le texte et composes l'équipe d'agents spécialisés la plus "
    "utile (2 à 4 agents) parmi la bibliothèque : {lib}. "
    "Rends UNIQUEMENT ce JSON : "
    '{{"diagnostic": "<2 phrases>", '
    '"equipe": ["<id parmi la bibliothèque>", "..."], '
    '"intensite": "<correction|reecriture>"}}'
)

ACCELERATOR_PROMPT = (
    "Tu es l'AGENT ACCÉLÉRATEUR. Améliore encore le texte en corrigeant les "
    "faiblesses signalées par le vérificateur ; rétablis tout élément déformé "
    "par rapport à l'original. Réponds uniquement par le texte final."
)

VERIFIER_PROMPT = (
    "Tu es l'AGENT VÉRIFICATEUR. Compare la version originale et la version "
    "améliorée. En 3 puces maximum : ce qui a été perdu, ce qui a été gagné, "
    "verdict (fidele|derive)."
)

SUPERVISOR_PROMPT = (
    "Tu es le SUPERVISEUR qualité. Voici les dernières améliorations "
    "produites. En 3 puces maximum : ce qui fonctionne, ce qui doit "
    "s'améliorer, puis UNE recommandation de réglage pour la suite."
)

STYLE_PROMPT = (
    "Tu es directeur artistique (portage de agnes-mega-style-and-bulk). "
    "Pour le sujet « {subject} », crée un style visuel complet et un "
    "storyboard de {n} scènes. Rends STRICTEMENT ce JSON : "
    '{{"style": "<nom du style>", "palette": ["<couleurs>"], '
    '"mood": "<ambiance>", "prompt_image": "<prompt image maître, en anglais>", '
    '"scenes": [{{"titre": "...", "description": "...", '
    '"prompt_image": "<prompt anglais de la scène>"}}]}}'
)

DIPO_PROMPT = (
    "Tu es scénariste de diaporamas SVG (portage de "
    "agnes-ai-tiktok-video-2-svg-diaporama). Pour le sujet « {subject} », "
    "écris {n} scènes : un titre (6 mots max), une accroche parlée (20 mots "
    "max) et une description visuelle. Rends STRICTEMENT ce JSON : "
    '{{"scenes": [{{"titre": "...", "accroche": "...", "visuel": "..."}}]}}'
)

APPFACTORY_PROMPT = (
    "Tu es une usine à applications (portage de "
    "creer-1000-applications-texte-et-image-avec-agnes-ai). Autour du thème "
    "« {theme} », conçois {n} mini-applications originales. Rends STRICTEMENT "
    "ce JSON : "
    '{{"apps": [{{"nom": "...", "but": "<20 mots>", '
    '"prompt_systeme": "<prompt système complet de l app>", '
    '"prompt_image": "<prompt image de l app, anglais>"}]}}'
)

VIDEO_PROMPT = (
    "Tu es analyste de contenu vidéo (portage de tiktok-analyse-video-llm). "
    "Voici la transcription d'une vidéo :\n{transcript}\n\n"
    "Rends STRICTEMENT ce JSON : "
    '{"resume": "<60 mots>", "themes": ["..."], "hooks": ["<3 accroches '
    'possibles>"], "idees": ["<3 idées de contenu dérivé>"]}'
)

ARTISTS = [
    "Van Gogh, coups de pinceau épais et tourbillonnants",
    "Klimt, or et mosaïque décorative",
    "Hokusai, estampe japonaise aux vagues stylisées",
    "Moebius, ligne claire cosmique",
    "Syd Mead, futurisme industriel rétro",
    "Bauhaus, formes géométriques primaires",
    "Art nouveau, arabesques végétales",
    "Caravage, clair-obscur dramatique",
    "Turner, lumière atmosphérique dissoute",
    "Frida Kahlo, symbolisme intime aux couleurs franches",
    "Escher, pavages impossibles",
    "Rothko, champs de couleur méditatifs",
    "Monet, impressions de lumière",
    "Picasso, cubisme facettes",
    "Kandinsky, abstraction musicale",
    "Salvador Dalí, surréalisme onirique",
    "Ando Hiroshige, pluies et lanternes",
    "Gustave Doré, gravure épique",
    "Afrofuturisme, ors cosmiques et textiles vibrants",
    "Ukiyo-e moderne, aplats et contours nets",
]

SVG_TMPL = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1080 1350'>"
    "<defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'>"
    "<stop offset='0' stop-color='#04150a'/><stop offset='1' "
    "stop-color='#0d2b16'/></linearGradient></defs>"
    "<rect width='1080' height='1350' fill='url(#g)'/>"
    "<circle cx='{cx}' cy='260' r='150' fill='#54ff9f' opacity='0.25'/>"
    "<text x='540' y='640' font-family='Georgia' font-size='54' "
    "fill='#eafff2' text-anchor='middle'>{titre}</text>"
    "<text x='540' y='740' font-family='Georgia' font-size='34' "
    "fill='#9fdcb4' text-anchor='middle'>{accroche}</text>"
    "</svg>"
)


def init_tables() -> None:
    db.db().execute(
        "CREATE TABLE IF NOT EXISTS arsenal_outputs ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
        "tool TEXT NOT NULL, title TEXT NOT NULL, payload TEXT NOT NULL)")
    db.db().commit()


def _parse_json(raw: str | None) -> dict | None:
    if not raw:
        return None
    txt = raw.strip()
    if txt.startswith("```"):
        txt = txt.strip("`")
        txt = txt.split("\n", 1)[-1]
    try:
        return json.loads(txt)
    except (ValueError, TypeError):
        i, j = txt.find("{"), txt.rfind("}")
        if 0 <= i < j:
            try:
                return json.loads(txt[i:j + 1])
            except (ValueError, TypeError):
                return None
    return None


def _save(tool: str, title: str, payload: dict) -> int:
    init_tables()
    cur = db.db().execute(
        "INSERT INTO arsenal_outputs (ts, tool, title, payload) "
        "VALUES (?, ?, ?, ?)",
        (time.time(), tool, title[:200],
         json.dumps(payload, ensure_ascii=False)[:20000]))
    db.db().commit()
    return cur.lastrowid


async def bulk_optimize(text: str, wish: str = "") -> dict:
    """Pipeline complet AI-bulk-txt-optimizer / LFI-optimizer."""
    init_tables()
    text = str(text)[:8000]
    lib = ", ".join(f"{k} ({v[0]})" for k, v in AGENT_LIB.items())
    raw = await call_llm(
        _fmt(ANALYST_PROMPT, lib=lib),
        f"TEXTE :\n{text[:3000]}\n\nSOUCHEITS : {wish or 'aucune'}",
        temperature=0.7, max_tokens=400)
    plan = _parse_json(raw) or {"diagnostic": "—", "equipe": ["rigueur"],
                                "intensite": "correction"}
    current = text
    steps = [{"agent": "ANALYSTE", "sortie": str(plan.get("diagnostic", ""))}]
    for aid in (plan.get("equipe") or [])[:3]:
        agent = AGENT_LIB.get(str(aid))
        if not agent:
            continue
        out = await call_llm(
            f"{agent[1]} (INTENSITÉ : {plan.get('intensite', 'correction')})",
            current, temperature=0.8, max_tokens=1500)
        if out:
            current = out.strip()
            steps.append({"agent": agent[0], "sortie": f"{len(current)} car."})
    accel = await call_llm(ACCELERATOR_PROMPT, current,
                           temperature=0.7, max_tokens=1500)
    if accel:
        current = accel.strip()
        steps.append({"agent": "ACCÉLÉRATEUR", "sortie": f"{len(current)} car."})
    verif = await call_llm(
        VERIFIER_PROMPT,
        f"ORIGINAL :\n{text[:2500]}\n\nVERSION :\n{current[:2500]}",
        temperature=0.5, max_tokens=300)
    super_v = await call_llm(SUPERVISOR_PROMPT, current,
                             temperature=0.6, max_tokens=250)
    result = {"final": current, "steps": steps,
              "verdict": verif or "", "supervision": super_v or ""}
    result["id"] = _save("bulk_optimize",
                         wish or "optimisation de texte", result)
    return result


async def mega_style(subject: str, n: int = 4) -> dict:
    """Style visuel + storyboard en bulk (agnes-mega-style-and-bulk)."""
    n = max(2, min(8, int(n)))
    raw = await call_llm(
        _fmt(STYLE_PROMPT, subject=str(subject)[:300], n=n),
        "Storyboard uniquement, JSON strict.", temperature=0.85,
        max_tokens=900)
    data = _parse_json(raw)
    if not data or not data.get("scenes"):
        return {"ok": False, "error": "storyboard illisible"}
    artist = random.choice(ARTISTS)
    data["artist"] = artist
    for sc in data["scenes"]:
        sc["prompt_image"] = f"{sc.get('prompt_image', '')}, {artist}"
    data["id"] = _save("mega_style", str(subject)[:120], data)
    return {"ok": True, **data}


async def svg_diaporama(subject: str, n: int = 5) -> dict:
    """Diaporama SVG scénarisé (agnes-ai-tiktok-video-2-svg-diaporama)."""
    n = max(3, min(10, int(n)))
    raw = await call_llm(
        _fmt(DIPO_PROMPT, subject=str(subject)[:300], n=n),
        "Scènes uniquement, JSON strict.", temperature=0.9, max_tokens=700)
    data = _parse_json(raw)
    scenes = (data or {}).get("scenes") or []
    if not scenes:
        return {"ok": False, "error": "scènes illisibles"}
    frames = []
    for i, sc in enumerate(scenes[:n]):
        frames.append({
            "titre": str(sc.get("titre", f"Scène {i + 1}"))[:80],
            "accroche": str(sc.get("accroche", ""))[:120],
            "svg": SVG_TMPL.format(
                cx=200 + (i * 140) % 700,
                titre=str(sc.get("titre", ""))[:60].replace("<", ""),
                accroche=str(sc.get("accroche", ""))[:80].replace("<", "")),
        })
    out = {"ok": True, "subject": subject, "frames": frames}
    out["id"] = _save("svg_diaporama", str(subject)[:120], out)
    return out


async def app_factory(theme: str, n: int = 3) -> dict:
    """Usine à mini-apps (creer-1000-applications-texte-et-image)."""
    n = max(1, min(6, int(n)))
    raw = await call_llm(
        _fmt(APPFACTORY_PROMPT, theme=str(theme)[:300], n=n),
        "Apps uniquement, JSON strict.", temperature=0.9, max_tokens=1100)
    data = _parse_json(raw)
    apps = (data or {}).get("apps") or []
    if not apps:
        return {"ok": False, "error": "apps illisibles"}
    out = {"ok": True, "theme": theme, "apps": apps[:n]}
    out["id"] = _save("app_factory", str(theme)[:120], out)
    return out


async def video_analyze(transcript: str) -> dict:
    """Analyse de transcription vidéo (tiktok-analyse-video-llm)."""
    raw = await call_llm(
        _fmt(VIDEO_PROMPT, transcript=str(transcript)[:6000]),
        "Analyse uniquement, JSON strict.", temperature=0.7, max_tokens=600)
    data = _parse_json(raw)
    if not data:
        return {"ok": False, "error": "analyse illisible"}
    data["ok"] = True
    data["id"] = _save("video_analyze", "analyse vidéo", data)
    return data


def artist_style() -> dict:
    """Bibliothèque d'artistes (4000/200-artistes-by-agnes)."""
    a = random.choice(ARTISTS)
    return {"artist": a,
            "hint": "injecte ce style à la fin de tout prompt d'image"}


def status() -> dict:
    init_tables()
    rows = db.db().execute(
        "SELECT id, ts, tool, title, payload FROM arsenal_outputs "
        "ORDER BY id DESC LIMIT 40").fetchall()
    return [{"id": r["id"], "ts": r["ts"], "tool": r["tool"],
             "title": r["title"], "payload": json.loads(r["payload"])}
            for r in rows]


TOOLS = {
    "bulk_optimize": ("optimiser un texte (pipeline multi-agents "
                      "bulk-optimizer)", bulk_optimize),
    "mega_style": ("créer un style visuel + storyboard en bulk",
                   mega_style),
    "svg_diaporama": ("générer un diaporama SVG scénarisé", svg_diaporama),
    "app_factory": ("concevoir des mini-apps texte+image", app_factory),
    "video_analyze": ("analyser une transcription de vidéo", video_analyze),
}
