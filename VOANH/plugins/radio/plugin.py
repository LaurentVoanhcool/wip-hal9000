"""Radio — dialogue HAL / invité, voix par réplique, épisodes archivés."""
import json
import re
import time

VOICE_HAL = "fr-FR-DeniseNeural"
VOICE_INVITE = "fr-FR-HenriNeural"


def register(c):
    @c.app.post("/api/radio/generer")
    async def generer(body: dict):
        if not c.enabled("radio"):
            return c.refuse()
        sujet = str(body.get("sujet", "")).strip()[:200]
        if not sujet:
            from fastapi import HTTPException
            raise HTTPException(400, "sujet vide")
        brut = await c.llm([
            {"role": "system",
             "content": "Tu écris un dialogue de radio entre HAL (ordinateur "
                        "calme et précis) et INVITE (curieux, humain). "
                        "8 à 10 répliques courtes alternées. Chaque ligne "
                        "commence exactement par 'HAL:' ou 'INVITE:'. "
                        "Français vivant, sans didascalie."},
            {"role": "user", "content": "Sujet de l'émission : " + sujet}],
            temperature=0.8, max_tokens=600)
        lignes = []
        for m in re.finditer(r"(HAL|INVITE)\s*:\s*([^\n]+)", brut or ""):
            texte = m.group(2).strip()[:400]
            if not texte:
                continue
            url = await c.tts(texte, VOICE_HAL if m.group(1) == "HAL"
                              else VOICE_INVITE)
            lignes.append({"qui": m.group(1), "texte": texte, "url": url})
        if not lignes:
            return {"ok": False, "erreur": "dialogue non abouti (clés ?)"}
        episode = {"sujet": sujet, "lignes": lignes, "ts": time.time()}
        (c.data_dir / "radio.json").write_text(
            json.dumps(episode, ensure_ascii=False))
        c.memory_add("radio", "Épisode sur : " + sujet + "\n" +
                     "\n".join(l["qui"] + " : " + l["texte"]
                               for l in lignes)[:900],
                     topic="radio", weight=1.2)
        return {"ok": True, "episode": episode}

    @c.app.get("/api/radio/dernier")
    async def dernier():
        if not c.enabled("radio"):
            return c.refuse()
        try:
            return {"ok": True, "episode": json.loads(
                (c.data_dir / "radio.json").read_text())}
        except Exception:
            return {"ok": True, "episode": None}
