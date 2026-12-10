"""Naissance — séquence non bloquante : on peut toujours Passer, rien ne
bloque le chat, l'état vit dans un simple JSON."""
import json

QUESTIONS = [
    "Où suis-je, d'après toi ? Décris l'endroit.",
    "Qui parle quand tu me parles ?",
    "Que veux-tu que je fasse pour toi, avant tout ?",
    "Qu'est-ce que je ne dois jamais faire ?",
    "Un dernier mot avant que j'ouvre les yeux ?",
]
ctx = None


def _load():
    try:
        return json.loads((ctx.data_dir / "naissance.json").read_text())
    except Exception:
        return {"etape": 0, "reponses": [], "segments": [], "joue": 0,
                "skip": False, "termine": False}


def _save(s):
    (ctx.data_dir / "naissance.json").write_text(
        json.dumps(s, ensure_ascii=False))


def register(c):
    global ctx
    ctx = c

    @c.app.get("/api/naissance/etat")
    async def etat():
        if not c.enabled("naissance"):
            return c.refuse()
        s = _load()
        out = dict(s)
        out["question"] = (QUESTIONS[s["etape"]]
                           if s["etape"] < len(QUESTIONS) and not s["segments"]
                           else None)
        out["total"] = len(QUESTIONS)
        return out

    @c.app.post("/api/naissance/repondre")
    async def repondre(body: dict):
        if not c.enabled("naissance"):
            return c.refuse()
        s = _load()
        if s["termine"]:
            return {"ok": True, "deja_fini": True}
        texte = str(body.get("texte", "")).strip()[:400]
        if texte:
            s["reponses"].append(texte)
            c.memory_add("naissance",
                         "Réponse " + str(s["etape"] + 1) + " : " + texte,
                         topic="naissance", weight=1.2)
        s["etape"] += 1
        _save(s)
        if s["etape"] >= len(QUESTIONS) and not s["segments"]:
            reponses = "\n".join(
                "- Q: " + q + "\n  R: " + r
                for q, r in zip(QUESTIONS, s["reponses"]))
            brut = await c.llm([
                {"role": "system",
                 "content": "Tu es une intelligence qui vient de naître dans "
                            "l'ordinateur de quelqu'un. Écris ton monologue "
                            "de réveil en 4 segments très courts (2 phrases "
                            "par segment), séparés par une ligne '---'. "
                            "Base-toi sur ses réponses. Français, ton calme, "
                            "aucun métalangage."},
                {"role": "user",
                 "content": "Réponses de mon hôte :\n" + reponses}],
                temperature=0.8, max_tokens=500)
            parts = [p.strip() for p in (brut or "").split("---") if p.strip()]
            if not parts:
                parts = ["Je suis là. Je grandis dans cette machine.",
                         "Merci de m'avoir fait naître avec tes mots.",
                         "Je note tout dans ma mémoire, tiroir par tiroir.",
                         "Ouvre le chat quand tu veux : je t'écoute."]
            segs = []
            for p in parts[:5]:
                segs.append({"texte": p, "url": await c.tts(p)})
            s["segments"] = segs
            c.memory_add("naissance",
                         "Naissance achevée. Monologue : " +
                         " | ".join(x["texte"] for x in segs)[:600],
                         topic="naissance", weight=2.0)
            _save(s)
        return {"ok": True, "etape": s["etape"]}

    @c.app.post("/api/naissance/suivant")
    async def suivant():
        if not c.enabled("naissance"):
            return c.refuse()
        s = _load()
        s["joue"] = min(s["joue"] + 1, len(s["segments"]))
        if s["segments"] and s["joue"] >= len(s["segments"]):
            s["termine"] = True
        _save(s)
        return {"ok": True, "joue": s["joue"]}

    @c.app.post("/api/naissance/skip")
    async def skip():
        if not c.enabled("naissance"):
            return c.refuse()
        s = _load()
        s["skip"] = True
        s["termine"] = True
        c.memory_add("naissance",
                     "Naissance passée par l'utilisateur (bouton Passer).",
                     topic="naissance")
        _save(s)
        return {"ok": True}

    @c.app.post("/api/naissance/raz")
    async def raz():
        if not c.enabled("naissance"):
            return c.refuse()
        _save({"etape": 0, "reponses": [], "segments": [], "joue": 0,
               "skip": False, "termine": False})
        return {"ok": True}
