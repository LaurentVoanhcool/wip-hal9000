import time


def register(ctx):
    async def run(corps: dict):
        prompt = str(corps.get("prompt", "")).strip()
        if not prompt:
            return {"erreur": "donne un prompt"}
        key = await ctx.next_key()
        if not key:
            return {"erreur": "aucune cle disponible"}
        import httpx
        base = "https://apihub.agnes-ai.com/v1"
        async with httpx.AsyncClient(timeout=90) as cli:
            r = await cli.post(
                base + "/images/generations",
                headers={"Authorization": "Bearer " + key,
                         "Content-Type": "application/json"},
                json={"model": "agnes-image-2.5-flash", "prompt": prompt,
                      "n": 1, "size": "1024x1024"})
        if r.status_code != 200:
            return {"erreur": "image " + str(r.status_code)}
        url = r.json()["data"][0]["url"]
        nom = "img_" + str(int(time.time())) + "_outil.png"
        async with httpx.AsyncClient(timeout=90) as cli:
            r2 = await cli.get(url)
            r2.raise_for_status()
            (ctx.base() / "images").mkdir(exist_ok=True)
            (ctx.base() / "images" / nom).write_bytes(r2.content)
        ctx.memoire_add("image generee : " + prompt[:200], "image")
        return {"ok": True, "url": "/images/" + nom, "prompt": prompt}

    return {"run": run}
