"""Documents — dépôt texte/PDF, résumé IA, archivage mémoire."""
from fastapi import File, HTTPException, UploadFile


def register(c):
    @c.app.get("/api/documents")
    async def liste():
        if not c.enabled("documents"):
            return c.refuse()
        return {"ok": True, "documents": c.memory_list("documents", 20)}

    @c.app.post("/api/documents/envoyer")
    async def envoyer(fichier: UploadFile = File(...)):
        if not c.enabled("documents"):
            return c.refuse()
        data = await fichier.read()
        nom = fichier.filename or "document"
        if len(data) > 8_000_000:
            raise HTTPException(400, "fichier trop volumineux (max 8 Mo)")
        texte = ""
        if data[:4] == b"%PDF":
            try:
                import io
                from pypdf import PdfReader
                lecteur = PdfReader(io.BytesIO(data))
                texte = "\n".join((p.extract_text() or "")
                                  for p in lecteur.pages[:30])
            except Exception:
                return {"ok": False, "erreur":
                        "PDF illisible — installe pypdf (pip install pypdf)"}
        else:
            for enc in ("utf-8", "latin-1"):
                try:
                    texte = data.decode(enc)
                    break
                except Exception:
                    continue
        texte = texte.strip()[:8000]
        if not texte:
            return {"ok": False, "erreur": "aucun texte extrait"}
        resume = await c.llm([
            {"role": "system",
             "content": "Tu résumes un document en 6 points utiles, en "
                        "français, puis une ligne 'À retenir :'. Sois "
                        "concret, ne devine pas ce qui n'y est pas."},
            {"role": "user", "content": texte}],
            temperature=0.3, max_tokens=500)
        if not resume:
            return {"ok": False, "erreur": "IA indisponible"}
        c.memory_add("documents", "Document : " + nom + "\n" + resume,
                     topic=nom[:80], weight=1.4)
        return {"ok": True, "resume": resume}
