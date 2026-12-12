# VOANH 2027 — Arborescence complete du depot (livrable 1)

```
voanh2027/
├── voanh2027.bat                     <- point d'entree unique (telecharge install/, venv, lance)
└── install/                          <- tout le code source utile
    ├── install.ps1                   <- dependances + configs + secret Agnes
    ├── requirements.txt              <- dependances epinglees
    ├── README.md                     <- installation + usage
    ├── ARBORESCENCE.md               <- ce fichier
    ├── MEMOIRE.md                    <- memoire du projet maitre (decisions, lecons)
    ├── core/                         <- moteur : config, db, logging, security, main
    │   ├── README.md                 <- (a venir apres validation du template)
    │   ├── config.py                 [planifie] chargement config/*.json
    │   ├── db.py                     [planifie] SQLite data/voanh2027.db + migrations
    │   ├── logging_setup.py          [planifie] logs/app.log + rotation
    │   ├── security.py               [planifie] secrets, auth optionnelle, refus destructif
    │   └── main.py                   [planifie] FastAPI + montage routes + demarrage port 2027
    ├── agents/
    │   ├── base.py                   [planifie] AgentBase + journal des decisions
    │   ├── agent_ia.py               [planifie] MAITRE IA : conscience + selfimprove (apply/rollback)
    │   ├── agent_user.py             [planifie] MAITRE UTILISATEUR : profil, sessions, permissions, audit
    │   ├── agent_relation.py         [planifie] MAITRE RELATION : combine moteurs, score, fusion
    │   └── aux_*.py                  [planifie] Memoire / Code / Voix / Image
    ├── engines/
    │   ├── base.py                   [planifie] class Engine + AgentState
    │   ├── claude_style.py           [planifie] raisonnement etendu
    │   ├── react.py                  [planifie] Reason+Act
    │   ├── reflexion.py              [planifie] auto-critique
    │   ├── tree_of_thought.py        [planifie] arbre + elagage
    │   ├── planner_executor.py       [planifie] plan / execution
    │   ├── critic_oracle.py          [planifie] generateur + critique + arbitre
    │   └── experimental_multi.py     [planifie] orchestration + vote
    ├── memory/
    │   ├── schema.py                 [planifie] memories / drawers / memory_links
    │   ├── store.py                  [planifie] remember() + resume auto > 1500 car.
    │   ├── search.py                 [planifie] recall() hybride BM25 + vectoriel optionnel
    │   ├── drawers.py                [planifie] regles de routage par tiroir
    │   └── canvas.py                 [planifie] graphe noeuds + aretes
    ├── api/
    │   ├── agnes_pool.py             [planifie] multi-cles, cooldown, eviction, RPM reel
    │   ├── probes.py                 [planifie] 6 capacites probees par cle
    │   ├── routes_chat.py            [planifie] /api/chat SSE + fichiers
    │   ├── routes_agents.py          [planifie] /api/agents/<agent>/ask
    │   ├── routes_memory.py          [planifie] remember/recall/drawers/canvas
    │   ├── routes_selfimprove.py     [planifie] run/list/apply/rollback + conscience
    │   ├── routes_cms.py             [planifie] blocs CRUD + activate/test
    │   ├── routes_bulk.py            [planifie] txt/code/img/img2txt + jobs
    │   ├── routes_voice.py           [planifie] tts/stt
    │   └── routes_improvise.py       [planifie] /api/improvise (ameliorer partout)
    ├── cms/
    │   ├── validator.py              [planifie] ast.parse + RestrictedPython + hash
    │   ├── blocks.py                 [planifie] CRUD + versions + data/cms/blocks/<id>.py
    │   └── hooks.py                  [planifie] on_message / on_tool_call / on_memory_write / on_render
    ├── plugins/
    │   ├── loader.py                 [planifie] decouverte + validation + activation
    │   └── exemple_salut/            [planifie] plugin d'exemple (hook on_message)
    ├── ui/
    │   ├── template.html             <- TEMPLATE VISUEL v1 (a valider, donnees fictives)
    │   ├── static/css/               [planifie] theme. css decoupe apres validation
    │   └── static/js/                [planifie] app.js decoupe apres validation
    ├── voice/
    │   ├── tts.py                    [planifie] SAPI Windows -> pyttsx3 -> offline
    │   ├── stt.py                    [planifie] faster-whisper optionnel, sinon texte
    │   └── vad.py                    [planifie] mains libres (VAD client)
    ├── config/
    │   ├── app.json                  [planifie] port, theme, langue, seuils
    │   ├── agnes.json                [planifie] cooldowns, priorites, modeles
    │   ├── memory.json               [planifie] tiroirs + regles de routage
    │   ├── engines.json              [planifie] activation + parametres moteurs
    │   └── prompts/                  [planifie] agent_ia.md, agent_user.md, agent_relation.md,
    │                                        aux_memoire.md, aux_code.md, aux_voix.md, aux_image.md
    └── tests/
        ├── test_agnes_pool.py        [planifie]
        ├── test_memory.py            [planifie]
        ├── test_ast_validation.py    [planifie]
        └── test_cms_lifecycle.py     [planifie]

Legende : <- present  |  [planifie] = sera code etape par etape, un fichier
apres validation de Laurent (methode imposee).
```
