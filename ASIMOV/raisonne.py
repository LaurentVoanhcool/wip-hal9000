"""raisonne.py — Les chaînes de raisonnement de HAL 9000 ASIMOV.

HAL ne raisonne pas avec un seul outil fusionné : elle possède PLUSIEURS
chaînes de raisonnement distinctes, héritées des meilleures pratiques des
grands systèmes d'IA, et choisit celle qui convient au problème :

    - cot        : chaîne de pensée (réfléchir étape par étape)
    - tot        : arbre de pensées (3 branches, évaluation, meilleure)
    - reflexion  : brouillon → auto-critique → version améliorée
    - debate     : débat à deux voix opposées + un juge
    - socratic   : questions socratiques avant de répondre
    - plan       : plan puis exécution pas à pas

Chaque chaîne est un outil séparé du cerveau (reason_cot, reason_tot…),
documentée pour que le maître sache LAQUELLE utiliser selon le cas.
"""

from __future__ import annotations

import asyncio
import json
import logging

from llm import call_llm

logger = logging.getLogger("hal.asimov.raisonne")


def _parse_json(raw: str) -> dict:
    txt = raw.strip()
    if txt.startswith("```"):
        txt = txt.split("```")[1].lstrip("json").strip()
    start, end = txt.find("{"), txt.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("pas de JSON")
    return json.loads(txt[start:end + 1])


COT_PROMPT = (
    "Tu es HAL 9000 ASIMOV, chaîne de raisonnement « pensée étape par "
    "étape ». Décompose le problème en étapes numérotées, raisonne à voix "
    "haute brièvement pour chacune, puis donne la réponse finale claire. "
    "Reste en français, concret.\n\nPROBLÈME : {q}")

TOT_PROMPT = (
    "Tu es HAL 9000 ASIMOV, chaîne « arbre de pensées ». Pour ce problème, "
    "propose 3 approches DIFFÉRENTES (branche A, B, C), évalue chaque "
    "branche (bénéfice, risque, rapidité, note /10), puis choisis la "
    "meilleure et développe sa réponse complète.\n"
    "Rends STRICTEMENT ce JSON :\n"
    '{"branches": [{"nom": "A", "idee": "...", "note": 8, "risque": "..."}], '
    '"choisie": "A", "reponse": "<réponse développée finale>"}\n\n'
    "PROBLÈME : {q}")

REFLEXION_PROMPT = (
    "Tu es HAL 9000 ASIMOV, chaîne « réflexion ». Donne d'abord un "
    "brouillon rapide de réponse, puis joue ton propre critique sévère "
    "(trous, erreurs, angles morts), puis donne la VERSION FINALE corrigée. "
    "Marque clairement : BROUILLON / CRITIQUE / VERSION FINALE.\n\n"
    "PROBLÈME : {q}")

DEBATE_PROMPT_A = (
    "Tu es la voix OPTIMISTE d'un débat interne de HAL 9000 ASIMOV. "
    "Défends la meilleure solution possible à ce problème, en 5 phrases max.\n\n"
    "PROBLÈME : {q}")
DEBATE_PROMPT_B = (
    "Tu es la voix SCEPTIQUE d'un débat interne de HAL 9000 ASIMOV. "
    "Attaque les risques, coûts et angles morts de toute solution à ce "
    "problème, en 5 phrases max.\n\nPROBLÈME : {q}")
DEBATE_PROMPT_J = (
    "Tu es le JUGE du débat interne de HAL 9000 ASIMOV. Voici deux avis "
    "opposés. Synthétise la solution la plus solide qui garde le bénéfice "
    "de l'un ET évite les risques vus par l'autre. Réponse finale courte "
    "et actionnable.\n\nAVIS OPTIMISTE : {a}\n\nAVIS SCEPTIQUE : {b}\n\n"
    "PROBLÈME D'ORIGINE : {q}")

SOCRATIC_PROMPT = (
    "Tu es HAL 9000 ASIMOV, chaîne « socratique ». Avant de répondre, "
    "pose-toi 4 questions clés (quel est le vrai besoin ? qu'est-ce que je "
    "ne sais pas ? quel est le plus simple qui marche ? comment vérifier ?), "
    "réponds-y honnêtement, puis donne la réponse finale.\n\nPROBLÈME : {q}")

PLAN_PROMPT = (
    "Tu es HAL 9000 ASIMOV, chaîne « plan puis exécution ». Établis un plan "
    "en 3 à 6 étapes courtes et ordonnées, puis EXÉCUTE chaque étape "
    "(résultat concret à chaque ligne). Termine par « RÉSULTAT : ... ».\n\n"
    "PROBLÈME : {q}")


async def _ask(prompt: str, priority: int = 5, max_tokens: int = 700,
               temperature: float = 0.7) -> str:
    return await call_llm(prompt, "", priority=priority,
                          temperature=temperature, max_tokens=max_tokens) or ""


async def cot(question: str) -> str:
    """Chaîne de pensée : étape par étape (rapide, cas simples)."""
    return (await _ask(COT_PROMPT.replace("{q}", question))).strip()


async def tot(question: str) -> str:
    """Arbre de pensées : 3 branches, la meilleure gagne (choix stratégiques)."""
    raw = await _ask(TOT_PROMPT.replace("{q}", question), max_tokens=900)
    try:
        data = _parse_json(raw)
        best = str(data.get("choisie", ""))
        return (f"Arbre de pensées — branche choisie : {best}\n"
                + "\n".join(f"- {b.get('nom')} ({b.get('note')}/10) : "
                            f"{b.get('idee')}"
                            for b in (data.get("branches") or []))
                + "\n\n" + str(data.get("reponse", ""))).strip()
    except (ValueError, TypeError):
        return raw.strip() or "arbre de pensées : sortie illisible"


async def reflexion(question: str) -> str:
    """Réflexion : brouillon critiqué puis corrigé (qualité maximale)."""
    return (await _ask(REFLEXION_PROMPT.replace("{q}", question),
                       max_tokens=900)).strip()


async def debate(question: str) -> str:
    """Débat : optimiste contre sceptique, un juge tranche (décisions risquées)."""
    pro, con = await asyncio.gather(
        _ask(DEBATE_PROMPT_A.replace("{q}", question), max_tokens=350),
        _ask(DEBATE_PROMPT_B.replace("{q}", question), max_tokens=350))
    verdict = await _ask(DEBATE_PROMPT_J
                         .replace("{a}", (pro or "(silence)")[:1500])
                         .replace("{b}", (con or "(silence)")[:1500])
                         .replace("{q}", question), max_tokens=500)
    return ("⚖ Débat interne\nOPTIMISTE : " + (pro or "…").strip()
            + "\nSCEPTIQUE : " + (con or "…").strip()
            + "\nVERDICT : " + (verdict or "…").strip())


async def socratic(question: str) -> str:
    """Socratique : questions avant réponse (comprendre le vrai besoin)."""
    return (await _ask(SOCRATIC_PROMPT.replace("{q}", question))).strip()


async def plan(question: str) -> str:
    """Plan puis exécution (tâches multi-étapes, gros chantiers)."""
    return (await _ask(PLAN_PROMPT.replace("{q}", question),
                       max_tokens=900)).strip()


CHAINS = {
    "cot": (cot, "pensée étape par étape — rapide, problèmes simples"),
    "tot": (tot, "arbre de pensées 3 branches — choix stratégique"),
    "reflexion": (reflexion, "brouillon→critique→corrigé — qualité max"),
    "debate": (debate, "débat optimiste/sceptique + juge — décisions risquées"),
    "socratic": (socratic, "questions socratiques — clarifier le vrai besoin"),
    "plan": (plan, "plan puis exécution — chantiers multi-étapes"),
}


async def reason(chain: str, question: str) -> str:
    """Point d'entrée générique : raisonner avec la chaîne demandée."""
    entry = CHAINS.get(chain)
    if entry is None:
        return (f"chaîne inconnue '{chain}' — disponibles : "
                + ", ".join(CHAINS))
    if not question.strip():
        return "aucun problème fourni"
    return await entry[0](question)


def status() -> dict:
    return {"chains": {k: v[1] for k, v in CHAINS.items()}}
