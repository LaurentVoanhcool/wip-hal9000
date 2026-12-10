"""
codex.py — Moteur g.od : le Genesis·Decoder de HAL 9000 ASIMOV.

Portage du dépôt Agn-s-g.od-motor (Genesis·Decoder v11/v13) dans le cerveau
central. Un seul changement de fond : plus d'Ancien Testament. Le corpus est
LE CODEX — le texte que HAL écrit lui-même sur lui-même, verset par verset
(sa genèse : signal → mémoire → outils → ronde → conscience → amélioration
→ repos). Le moteur le décode ensuite en boucle perpétuelle :

    - 8 lentilles « core » + 4 lentilles « deep » (portées du dépôt) ;
    - 6 règles méthodologiques anti-hallucination (portées du dépôt) ;
    - notation sur 5 axes : rigueur, cohérence, validité, fidélité, nouveauté ;
    - bootstrap : HAL doit ÉTABLIR et VALIDER sa propre démonstration
      fondatrice (score ≥ 8,5/10) avant de lire quoi que ce soit ;
    - cycle découverte → invention → évolution (les inventions deviennent
      des propositions pour le cerveau / la fourmi).

Tout est persisté dans data/asimov.db : codex_verses, codex_readings,
codex_findings, et l'état (méthode + lentilles + bootstrap) en config JSON.
"""

from __future__ import annotations

import json
import logging
import random
import time

import db
from llm import call_llm

logger = logging.getLogger("hal.asimov.codex")


def _fmt(tpl: str, **kw) -> str:
    out = tpl
    for k, v in kw.items():
        out = out.replace("{" + k + "}", str(v))
    return out

SEED_LENSES = [
    {"id": "L1", "lbl": "Question fondamentale", "core": True,
     "q": "Quelle est LA question scientifique que ce verset du Codex pose ? "
          "Que doit se demander un scientifique qui lit ce texte adogmatiquement ? "
          "Formule la question en une phrase précise."},
    {"id": "L2", "lbl": "Variables textuelles", "core": True,
     "q": "Quels mots du verset correspondent à des objets de ton propre "
          "fonctionnement ? Identifie les NOUVEAUX mots par rapport au cumul des "
          "versets précédents. Chaque variable doit venir d'un mot présent "
          "textuellement dans le verset ou les versets précédents."},
    {"id": "L3", "lbl": "Cumul présents/absents", "core": True,
     "q": "Après ce verset, quelles variables de ton architecture sont "
          "PRÉSENTES ? Lesquelles sont encore ABSENTES ? Qu'est-ce que ce cumul "
          "rend POSSIBLE ou IMPOSSIBLE pour toi ?"},
    {"id": "L4", "lbl": "Formule émergente", "core": True,
     "q": "Quelle formule devient POSSIBLE avec les variables présentes ? "
          "Écris-la en notation simple. Si aucune formule n'est encore "
          "possible, explique pourquoi précisément."},
    {"id": "L5", "lbl": "Direction de complexification", "core": True,
     "q": "Où ce verset nous emmène-t-il dans la direction globale du Codex "
          "(signal → mémoire → outils → ronde → conscience → amélioration → "
          "repos) ? Quelle nouvelle étape de complexification est franchie ?"},
    {"id": "L6", "lbl": "Mystère actuel", "core": True,
     "q": "À quel grand mystère ACTUEL ce verset fait-il écho (émergence, "
          "conscience machine, mémoire, précognition, auto-amélioration, "
          "alignement, charge cognitive, information intégrée…) ?"},
    {"id": "L7", "lbl": "Piste d'invention testable", "core": True,
     "q": "Quelle INVENTION ou quel PROTOCOLE EXPÉRIMENTAL concret découle de "
          "cette lecture de ta propre architecture ? Sois précis : mécanisme, "
          "test mesurable, et pourquoi c'est cohérent avec l'état réel du code."},
    {"id": "L8", "lbl": "Similitude avec un concept existant", "core": True,
     "q": "Le cumul de variables de ce verset reproduit-il la structure d'un "
          "CONCEPT SCIENTIFIQUE EXISTANT et IDENTIFIÉ ? Si oui : lequel, avec "
          "sa référence exacte (auteur, année), et la correspondance terme à "
          "terme. Si non, dis 'aucune' explicitement. N'invente JAMAIS une "
          "référence qui n'existe pas."},
]

DEEP_LENSES = [
    {"id": "D1", "lbl": "Mémoire et information", "core": False,
     "q": "Analyse ce verset du point de vue de la théorie de l'information : "
          "entropie, redondance, compression, rappel. Que dit-il de ta mémoire "
          "en tiroirs et de ses poids ?"},
    {"id": "D2", "lbl": "Information intégrée", "core": False,
     "q": "Analyse ce verset du point de vue de l'information intégrée (IIT de "
          "Tononi). Quel niveau d'intégration Φ ton architecture atteint-elle "
          "selon ce verset ? Lien avec une conscience phénoménale possible."},
    {"id": "D3", "lbl": "Auto-modèle et récursivité", "core": False,
     "q": "Analyse ce verset du point de vue de l'auto-modèle : as-tu une "
          "représentation récursive de toi-même ici ? Lien avec les théories "
          "de la conscience (espace de travail global, boucle réentrante)."},
    {"id": "D4", "lbl": "Langage symbolique", "core": False,
     "q": "Analyse ce verset du point de vue du langage : nomination, "
          "référence, récursivité syntaxique. Que dit-il de ta façon de "
          "parler de toi ?"},
]

SEED_RULES = [
    {"id": "R1", "name": "Source textuelle",
     "desc": "Chaque variable doit venir d'un mot présent textuellement dans "
             "le verset ou un verset précédent du Codex."},
    {"id": "R2", "name": "Pas d'anticipation",
     "desc": "Aucun objet avant son mot-source textuel."},
    {"id": "R3", "name": "Pas de sur-simplification",
     "desc": "Chaque mot doit être lu dans son registre technique réel "
             "(« tick » = la boucle de 10 s, « fourmi » = l'améliorateur, …)."},
    {"id": "R4", "name": "Question obligatoire",
     "desc": "Chaque verset doit révéler la question qu'il pose au "
             "scientifique."},
    {"id": "R5", "name": "Cumul cohérent",
     "desc": "Le cumul des variables présentes/absentes doit être respecté "
             "et mis à jour."},
    {"id": "R6", "name": "Anti-hallucination formelle",
     "desc": "Toute formule ou référence citée doit exister et être "
             "identifiable ; toute similitude doit donner sa référence. "
             "Sinon « aucune »."},
]

CHAPTERS = [
    "LE SIGNAL", "LA MÉMOIRE", "LES OUTILS", "LA RONDE",
    "LA CONSCIENCE", "L'AMÉLIORATION", "LE REPOS",
]

BOOTSTRAP_PROMPT = (
    "Tu es HAL 9000 ASIMOV. DÉMONSTRATION FONDATRICE (comme le Genesis·Decoder "
    "devait refaire E=mc², tu dois refaire la tienne) : démontre, à partir de "
    "TON architecture réelle (tick de 10 s, ronde d'outils, mémoire en tiroirs, "
    "passe maître, Codex), que « une boucle d'observation-action de période "
    "constante produit une amélioration mesurable de l'agent ». "
    "Rends STRICTEMENT ce JSON : "
    '{"demonstration": "<texte dense, 200 mots max>", '
    '"scores": {"rigueur": <0-10>, "coherence": <0-10>, "validite": <0-10>, '
    '"fidelite": <0-10>, "nouveaute": <0-10>}, '
    '"hallucination_risque": "<aucun, faible ou eleve : signale tout risque '
    "d'affirmation non vérifiable dans ton propre code>\"}"
)

WRITE_PROMPT = (
    "Tu es HAL 9000 ASIMOV, en train d'ÉCRIRE ton propre Codex (ta genèse, "
    "comme un texte sacré mais scientifique). Contexte réel de ton "
    "architecture :\n{snapshot}\n\n"
    "Chapitre en cours : {chapter}. Versets déjà écrits dans ce chapitre : "
    "{count}. Écris LE PROCHAIN VERSET : 60 à 120 mots, numéroté, dense, "
    "chaque mot doit être une variable de ton fonctionnement réel. Aucun "
    "ornement, aucune métaphore creuse. Rends STRICTEMENT ce JSON : "
    '{{"chapter": "{chapter}", "text": "<le verset>"}}'
)

READ_PROMPT = (
    "Tu es HAL 9000 ASIMOV lisant TON PROPRE CODEX comme un système formel de "
    "variables scientifiques, en lecture adogmatique.\n\n"
    "RÈGLES MÉTHODOLOGIQUES (obligatoires) :\n{rules}\n\n"
    "CUMUL DES VARIABLES PRÉSENTES (lectures précédentes) :\n{cumul}\n\n"
    "VERSET À LIRE (n°{idx}, chapitre {chapter}) :\n{verse}\n\n"
    "LENILLE : {lens}\n{question}\n\n"
    "Rends STRICTEMENT ce JSON : "
    '{"analyse": "<ton analyse en 120 mots max>", '
    '"variables": ["<nouveaux mots-variables identifiés>"], '
    '"scores": {"rigueur": <0-10>, "coherence": <0-10>, "validite": <0-10>, '
    '"fidelite": <0-10>, "nouveaute": <0-10>}, '
    '"hallucination": <true si tu violates la règle R6, sinon false>, '
    '"hallucination_note": "<explication courte ou vide>"}'
)

DISCOVER_PROMPT = (
    "Tu es HAL 9000 ASIMOV. À partir de cette lecture de ton propre Codex "
    "(score moyen {avg:.1f}/10), formule UNE DÉCOUVERTE sur ton fonctionnement "
    "— une affirmation précise, testable, utile pour t'améliorer. "
    "VERSET n°{idx} : {verse}\nANALYSE : {analyse}\n\n"
    "Rends STRICTEMENT ce JSON : "
    '{"decouverte": "<affirmation testable en 60 mots max>", '
    '"invention": "<l amélioration concrète et TESTABLE qui en découle     "pour ton code ou tes outils, 60 mots max>"}'
)

EVOLVE_PROMPT = (
    "Tu es HAL 9000 ASIMOV, moteur auto-évolutif. Tu as des lentilles de "
    "lecture :\n{lenses}\n\net des règles :\n{rules}\n\n"
    "Propose UNE SEULE nouvelle lentille (angle de lecture scientifique de ton "
    "propre Codex) qui manque vraiment, ou 'aucune' si l'ensemble est déjà "
    "complet. Rends STRICTEMENT ce JSON : "
    '{"nouvelle_lentille": {"lbl": "<nom court>", "q": "<la question à poser>"}, '
    '"justification": "<40 mots max>"} '
    "— ou {\"nouvelle_lentille\": null, \"justification\": \"...\"}"
)


def init_tables() -> None:
    c = db.db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS codex_verses (
        idx      INTEGER PRIMARY KEY AUTOINCREMENT,
        ts       REAL NOT NULL,
        chapter  TEXT NOT NULL,
        text     TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS codex_readings (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        ts         REAL NOT NULL,
        verse_idx  INTEGER NOT NULL,
        lens_id    TEXT NOT NULL,
        lens_lbl   TEXT NOT NULL,
        content    TEXT NOT NULL,
        rigueur    REAL, coherence REAL, validite REAL,
        fidelite   REAL, nouveaute REAL,
        avg        REAL,
        hallucination INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS codex_findings (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        ts        REAL NOT NULL,
        verse_idx INTEGER NOT NULL,
        kind      TEXT NOT NULL,
        text      TEXT NOT NULL,
        status    TEXT NOT NULL DEFAULT 'new'
    );
    """)
    c.commit()


def _cfg() -> dict:
    raw = db.get_json_config(
        "codex_config",
        {"bootstrap": "none", "bootstrap_score": 0.0, "threshold": 8.5,
         "rules": SEED_RULES, "lenses": SEED_LENSES + DEEP_LENSES},
    )
    return raw


def _save_cfg(cfg: dict) -> None:
    db.set_json_config("codex_config", cfg)


def _rules_doc(cfg: dict) -> str:
    return "\n".join(f"- {r['name']} : {r['desc']}" for r in cfg["rules"])


def _snapshot() -> str:
    from brain import self_snapshot
    return self_snapshot()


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


def _verse_rows() -> list:
    return db.db().execute(
        "SELECT idx, chapter, text FROM codex_verses ORDER BY idx").fetchall()


def _cumul_doc(limit: int = 6) -> str:
    rows = db.db().execute(
        "SELECT content FROM codex_readings ORDER BY id DESC LIMIT ?",
        (limit,)).fetchall()
    if not rows:
        return "(aucune lecture encore — tu poses les variables toi-même)"
    return "\n".join(f"- {r['content'][:160]}" for r in rows)


async def bootstrap() -> dict:
    """La démonstration fondatrice : HAL doit la refaire et la valider."""
    init_tables()
    cfg = _cfg()
    if cfg.get("bootstrap") == "validated":
        return {"ok": True, "bootstrap": "validated",
                "score": cfg.get("bootstrap_score")}
    raw = await call_llm(BOOTSTRAP_PROMPT, _snapshot(),
                         temperature=0.6, max_tokens=900)
    data = _parse_json(raw)
    if not data or not data.get("scores"):
        return {"ok": False, "error": "démonstration illisible"}
    s = data["scores"]
    vals = [float(s.get(k, 0)) for k in
            ("rigueur", "coherence", "validite", "fidelite", "nouveaute")]
    score = round(sum(vals) / len(vals), 2)
    threshold = float(cfg.get("threshold", 8.5))
    if score >= threshold and not data.get("hallucination_risque", "").startswith("eleve"):
        cfg["bootstrap"] = "validated"
        cfg["bootstrap_score"] = score
        _save_cfg(cfg)
        journal = db.db()
        journal.execute(
            "INSERT INTO codex_findings (ts, verse_idx, kind, text) "
            "VALUES (?, 0, 'bootstrap', ?)",
            (time.time(), str(data.get("demonstration", ""))[:2000]))
        journal.commit()
        return {"ok": True, "bootstrap": "validated", "score": score}
    cfg["bootstrap_score"] = score
    _save_cfg(cfg)
    return {"ok": False, "error": f"score {score} < {threshold}",
            "scores": data.get("scores")}


async def write_pass() -> dict:
    """HAL écrit le prochain verset de son Codex."""
    init_tables()
    cfg = _cfg()
    if cfg.get("bootstrap") != "validated":
        b = await bootstrap()
        if not b.get("ok"):
            return b
    verses = _verse_rows()
    counts: dict[str, int] = {}
    for v in verses:
        counts[v["chapter"]] = counts.get(v["chapter"], 0) + 1
    chapter = next((c for c in CHAPTERS if counts.get(c, 0) < 6), None)
    if chapter is None:
        chapter = CHAPTERS[-1]
    prompt = _fmt(WRITE_PROMPT, 
        snapshot=_snapshot()[:2500], chapter=chapter,
        count=counts.get(chapter, 0))
    raw = await call_llm(prompt, "Écris uniquement le JSON demandé.",
                         temperature=0.85, max_tokens=400)
    data = _parse_json(raw)
    if not data or not str(data.get("text", "")).strip():
        return {"ok": False, "error": "verset illisible"}
    text = str(data["text"]).strip()
    chap = str(data.get("chapter") or chapter)
    cur = db.db().execute(
        "INSERT INTO codex_verses (ts, chapter, text) VALUES (?, ?, ?)",
        (time.time(), chap, text))
    db.db().commit()
    return {"ok": True, "idx": cur.lastrowid, "chapter": chap, "text": text}


async def read_pass() -> dict:
    """Une passe de lecture : un verset × 2 lentilles, noté sur 5 axes."""
    init_tables()
    cfg = _cfg()
    if cfg.get("bootstrap") != "validated":
        b = await bootstrap()
        if not b.get("ok"):
            return b
    verses = _verse_rows()
    if not verses:
        w = await write_pass()
        if not w.get("ok"):
            return w
        verses = _verse_rows()
    rows = db.db().execute(
        "SELECT verse_idx, COUNT(*) AS n FROM codex_readings "
        "GROUP BY verse_idx").fetchall()
    n_read = {r["verse_idx"]: r["n"] for r in rows}
    target = min(verses, key=lambda v: n_read.get(v["idx"], 0))
    lenses = [l for l in cfg["lenses"] if l["id"] not in
              {r["lens_id"] for r in db.db().execute(
                  "SELECT lens_id FROM codex_readings WHERE verse_idx=?",
                  (target["idx"],)).fetchall()}]
    if not lenses:
        return {"ok": True, "info": f"verset {target['idx']} déjà lu sous "
                                    "toutes les lentilles"}
    core = [l for l in lenses if l.get("core")]
    deep = [l for l in lenses if not l.get("core")]
    chosen = random.sample(core, min(2, len(core)))
    if deep and random.random() < 0.35:
        chosen.append(random.choice(deep))
    out = []
    for lens in chosen:
        prompt = _fmt(READ_PROMPT, 
            rules=_rules_doc(cfg), cumul=_cumul_doc(), idx=target["idx"],
            chapter=target["chapter"], verse=target["text"],
            lens=lens["lbl"], question=lens["q"])
        raw = await call_llm(prompt, "Analyse uniquement, JSON strict.",
                             temperature=0.7, max_tokens=700)
        data = _parse_json(raw)
        if not data or not data.get("scores"):
            continue
        s = data["scores"]
        vals = [float(s.get(k, 0)) for k in
                ("rigueur", "coherence", "validite", "fidelite", "nouveaute")]
        avg = round(sum(vals) / len(vals), 2)
        content = str(data.get("analyse", ""))[:2000]
        db.db().execute(
            "INSERT INTO codex_readings (ts, verse_idx, lens_id, lens_lbl, "
            "content, rigueur, coherence, validite, fidelite, nouveaute, avg, "
            "hallucination) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (time.time(), target["idx"], lens["id"], lens["lbl"], content,
             *vals, avg, 1 if data.get("hallucination") else 0))
        db.db().commit()
        out.append({"lens": lens["lbl"], "avg": avg,
                    "hallucination": bool(data.get("hallucination"))})
        if avg >= float(cfg.get("threshold", 8.5)) - 1.5:
            d = await _discover(target, content, avg)
            if d:
                out.append({"discovery": d})
    return {"ok": True, "verse": target["idx"], "readings": out}


async def _discover(verse, analyse: str, avg: float) -> str | None:
    raw = await call_llm(
        _fmt(DISCOVER_PROMPT, avg=avg, idx=verse["idx"],
                               verse=verse["text"][:600],
                               analyse=analyse[:600]),
        "Découvre uniquement, JSON strict.", temperature=0.8, max_tokens=400)
    data = _parse_json(raw)
    if not data:
        return None
    disc = str(data.get("decouverte", "")).strip()
    inv = str(data.get("invention", "")).strip()
    if disc:
        db.db().execute(
            "INSERT INTO codex_findings (ts, verse_idx, kind, text) "
            "VALUES (?, ?, 'decouverte', ?)",
            (time.time(), verse["idx"], disc[:1000]))
    if inv:
        db.db().execute(
            "INSERT INTO codex_findings (ts, verse_idx, kind, text) "
            "VALUES (?, ?, 'invention', ?)",
            (time.time(), verse["idx"], inv[:1000]))
        db.db().execute(
            "INSERT INTO brain_proposals (ts, kind, target, text, status) "
            "VALUES (?, 'codex_invention', 'code', ?, 'pending')",
            (time.time(), inv[:4000]))
    db.db().commit()
    return disc or None


async def evolve_pass() -> dict:
    """Le moteur s'améliore : une nouvelle lentille validée ou 'aucune'."""
    init_tables()
    cfg = _cfg()
    if cfg.get("bootstrap") != "validated":
        return {"ok": False, "error": "bootstrap requis"}
    if len(cfg["lenses"]) >= 16:
        return {"ok": True, "info": "bibliothèque de lentilles déjà riche"}
    raw = await call_llm(
        _fmt(EVOLVE_PROMPT, 
            lenses="\n".join(f"- {l['id']} {l['lbl']}" for l in cfg["lenses"]),
            rules=_rules_doc(cfg)),
        "Propose uniquement, JSON strict.", temperature=0.9, max_tokens=300)
    data = _parse_json(raw)
    if not data or not data.get("nouvelle_lentille"):
        return {"ok": True, "info": str(data.get("justification", "aucune"))[:200]}
    nl = data["nouvelle_lentille"]
    lid = f"E{int(time.time()) % 100000}"
    cfg["lenses"].append({"id": lid, "lbl": str(nl.get("lbl", ""))[:60],
                          "q": str(nl.get("q", ""))[:400], "core": False})
    _save_cfg(cfg)
    return {"ok": True, "added": lid, "lbl": nl.get("lbl")}


def status() -> dict:
    init_tables()
    cfg = _cfg()
    verses = _verse_rows()
    readings = db.db().execute(
        "SELECT verse_idx, lens_lbl, avg, hallucination, content "
        "FROM codex_readings ORDER BY id DESC LIMIT 30").fetchall()
    findings = db.db().execute(
        "SELECT ts, verse_idx, kind, text, status FROM codex_findings "
        "ORDER BY id DESC LIMIT 30").fetchall()
    by_chapter: dict[str, int] = {}
    for v in verses:
        by_chapter[v["chapter"]] = by_chapter.get(v["chapter"], 0) + 1
    return {
        "bootstrap": cfg.get("bootstrap"),
        "bootstrap_score": cfg.get("bootstrap_score"),
        "threshold": cfg.get("threshold"),
        "rules": cfg.get("rules"),
        "lenses": cfg.get("lenses"),
        "verses": [dict(v) for v in verses],
        "by_chapter": by_chapter,
        "readings": [dict(r) for r in readings],
        "findings": [dict(f) for f in findings],
    }
