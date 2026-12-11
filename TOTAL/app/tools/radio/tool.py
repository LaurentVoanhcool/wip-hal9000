import json


VOIX_F = "fr-FR-DeniseNeural"
VOIX_M = "fr-FR-HenriNeural"


def register(ctx):
    async def run(corps: dict):
        sujet = str(corps.get("sujet", "")).strip()
        try:
            tours = min(4, max(1, int(corps.get("tours") or 2)))
        except (TypeError, ValueError):
            tours = 2
        sujet_auto = False
        if not sujet:
            sujet_auto = True
            prof = ctx.profil()
            mem = ctx.memoire_recentes(6)
            theme = " ; ".join(m.strip()[:110] for m in mem if m.strip())
            if not theme:
                theme = str(prof.get("passions")
                            or prof.get("activite")
                            or ("l intelligence artificielle, "
                                "l humanite et l avenir"))
            sujet = "Ce qui anime ta memoire en ce moment : " + theme[:280]
        titre = sujet[:70]
        try:
            brut, _m = await ctx.llm([
                {"role": "system",
                 "content": "Tu nommes des emissions radio. Reponds par un "
                            "titre accrocheur de 8 mots maximum, sans "
                            "guillemets, en francais."},
                {"role": "user", "content": "Sujet : " + sujet}], 0.8)
            titre = brut.strip().strip("\"").strip("'")[:90] or titre
        except Exception:
            pass
        emission = []
        dialogue = "Sujet de l emission : " + sujet
        for i in range(tours):
            for nom, genre, voix in (("Claire", "femme", VOIX_F),
                                     ("Victor", "homme", VOIX_M)):
                consigne = ("Tu animes une emission radio passionnante. "
                            "3 phrases maximum, ton naturel."
                            if genre == "femme" else
                            "Tu es l invite expert, passionnant et concret. "
                            "3 phrases maximum.")
                try:
                    msg = await ctx.llm([
                        {"role": "system",
                         "content": "Emission radio sur : " + sujet + ". "
                                    + consigne},
                        {"role": "user",
                         "content": "Transcription en cours :\n" + dialogue
                                    + "\n\nTa replique (" + nom + ") :"}])
                except Exception as exc:
                    emission.append({"qui": nom, "genre": genre,
                                     "texte": "(micro coupé : "
                                              + type(exc).__name__ + ")",
                                     "audio": "", "voix": voix})
                    continue
                dialogue += "\n" + nom + " : " + msg
                audio = ""
                try:
                    audio = "/tts/" + await ctx.tts(msg, voix)
                except Exception as exc:
                    audio = ""
                emission.append({"qui": nom, "genre": genre, "texte": msg,
                                 "audio": audio, "voix": voix})
        ctx.memoire_add("radio « " + titre + " » : " + sujet[:200]
                        + " (" + str(len(emission)) + " repliques)", "radio")
        return {"ok": True, "sujet": sujet, "sujet_auto": sujet_auto,
                "titre": titre, "repliques": emission}

    return {"run": run}
