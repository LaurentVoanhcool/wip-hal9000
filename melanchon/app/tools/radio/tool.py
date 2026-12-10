import json


def register(ctx):
    async def run(corps: dict):
        sujet = str(corps.get("sujet", "")).strip()
        try:
            tours = min(4, max(1, int(corps.get("tours") or 2)))
        except (TypeError, ValueError):
            tours = 2
        if not sujet:
            return {"erreur": "donne un sujet",
                    "exemple": {"sujet": "l IA et l avenir de l humanite",
                                "tours": 2}}
        emission = []
        dialogue = "Sujet d emission : " + sujet
        for i in range(tours):
            for role, consigne, voix in (
                    ("A", "Tu animes une emission radio, 3 phrases", "femme"),
                    ("B", "Tu es l invite expert, 3 phrases", "homme")):
                msg = await ctx.llm([
                    {"role": "system",
                     "content": "Emission radio sur " + sujet + ". " + consigne},
                    {"role": "user",
                     "content": "Transcription en cours :\n" + dialogue +
                                "\n\nTa replique (" + role + ") :"}])
                emission.append({"role": role, "texte": msg, "voix": voix})
                dialogue += "\n" + role + " : " + msg
        ctx.memoire_add("radio sur " + sujet + " : " + str(len(emission))
                        + " repliques", "radio")
        return {"ok": True, "sujet": sujet,
                "emission": emission}

    return {"run": run}
