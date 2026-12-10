"""Charts — statistiques mémoire en config Chart.js + commentaire IA."""
import time
from datetime import datetime, timedelta


def register(c):
    @c.app.get("/api/charts")
    async def charts():
        if not c.enabled("charts"):
            return c.refuse()
        jours = [(datetime.now() - timedelta(days=i)).strftime("%d/%m")
                 for i in range(6, -1, -1)]
        bornes = [(datetime.now() - timedelta(days=i)).date()
                  for i in range(6, -1, -1)]
        par_jour = [0] * 7
        tiroirs = {}
        for m in c.memory_list(None, 500):
            d = datetime.fromtimestamp(m["ts"] or time.time()).date()
            if d in bornes:
                par_jour[bornes.index(d)] += 1
            tiroirs[m["drawer"]] = tiroirs.get(m["drawer"], 0) + 1
        top = sorted(tiroirs.items(), key=lambda x: -x[1])[:5]
        return {"ok": True,
                "_chartjs": {
                    "type": "bar",
                    "data": {"labels": jours,
                             "datasets": [{"label": "souvenirs / jour",
                                           "data": par_jour,
                                           "backgroundColor":
                                           "rgba(61,220,132,.6)"}]},
                    "options": {"plugins": {"legend": {"display": False}},
                                "scales": {"y": {"beginAtZero": True}}}},
                "tiroirs": top}

    @c.app.post("/api/charts/analyse")
    async def analyse():
        if not c.enabled("charts"):
            return c.refuse()
        par_jour, tiroirs = [], []
        jours = [(datetime.now() - timedelta(days=i)).strftime("%d/%m")
                 for i in range(6, -1, -1)]
        bornes = [(datetime.now() - timedelta(days=i)).date()
                  for i in range(6, -1, -1)]
        par_jour = [0] * 7
        compte = {}
        for m in c.memory_list(None, 500):
            d = datetime.fromtimestamp(m["ts"] or time.time()).date()
            if d in bornes:
                par_jour[bornes.index(d)] += 1
            compte[m["drawer"]] = compte.get(m["drawer"], 0) + 1
        tiroirs = sorted(compte.items(), key=lambda x: -x[1])[:5]
        texte = await c.llm([
            {"role": "system",
             "content": "Tu commentes des statistiques d'usage d'une "
                        "mémoire d'IA : 3 phrases claires en français, "
                        "une observation, une tendance, une suggestion."},
            {"role": "user",
             "content": "Par jour (" + ", ".join(jours) + ") : "
                        + str(par_jour) + " | Tiroirs : " + str(tiroirs)}],
            temperature=0.5, max_tokens=200)
        return {"ok": bool(texte), "analyse": texte or "IA indisponible"}
