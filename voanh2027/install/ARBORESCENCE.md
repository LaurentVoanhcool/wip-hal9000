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
    │   ├── config.py                 <- chargement config/*.json
    │   ├── db.py                     <- SQLite data/voanh2027.db + migrations
    │   ├── logging_setup.py          <- logs/app.log + rotation
    │   ├── security.py               <- secrets, auth optionnelle, refus destructif
    │   └── main.py                   <- FastAPI + montage routes + demarrage port 2027
    ├── agents/
    │   ├── base.py                   <- AgentBase + journal des decisions
    │   ├── agent_ia.py               <- MAITRE IA : conscience + selfimprove (apply/rollback)
    │   ├── agent_user.py             <- MAITRE UTILISATEUR : profil, sessions, permissions, audit
    │   ├── agent_relation.py         <- MAITRE RELATION : combine moteurs, score, fusion
    │   └── aux_*.py                  <- Memoire / Code / Voix / Image
    ├── engines/
    │   ├── base.py                   <- class Engine + AgentState
    │   ├── claude_style.py           <- raisonnement etendu
    │   ├── react.py                  <- Reason+Act
    │   ├── reflexion.py              <- auto-critique
    │   ├── tree_of_thought.py        <- arbre + elagage
    │   ├── planner_executor.py       <- plan / execution
    │   ├── critic_oracle.py          <- generateur + critique + arbitre
    │   └── experimental_multi.py     <- orchestration + vote
    ├── memory/
    │   ├── db.py (core/)             <- memories / drawers / memory_links
    │   ├── store.py                  <- remember() + resume auto > 1500 car.
    │   ├── search.py                 <- recall() hybride BM25 + vectoriel optionnel
    │   ├── drawers.py                <- regles de routage par tiroir
    │   └── canvas.py                 <- graphe noeuds + aretes
    ├── api/
    │   ├── agnes_pool.py             <- multi-cles, cooldown, eviction, RPM reel
    │   ├── probes.py                 <- 6 capacites probees par cle
    │   ├── routes.py  <- TOUTES les routes API (chat SSE, memoire, agents,
    │   ├──     │   ├──     │   ├──     │   ├──     │   ├──     │   ├──     │   └──             selfimprove, improvise, cms, bulk, voice, config, agnes)
    ├── cms/
    │   ├── validator.py              <- ast.parse + RestrictedPython + hash
    │   ├── blocks.py                 <- CRUD + versions + data/cms/blocks/<id>.py
    │   └── hooks.py                  <- on_message / on_tool_call / on_memory_write / on_render
    ├── plugins/
    │   ├── loader.py                 <- decouverte + validation + activation
    │   └── exemple_salut/            <- plugin d'exemple (hook on_message)
    ├── ui/
    │   ├── template.html             <- TEMPLATE VISUEL v1 (maquette de reference)
    │   ├── index.html               <- APPLICATION (branchee sur le backend)
    │   ├── static/css/               <- theme. css decoupe apres validation
    │   └── static/js/                <- app.js decoupe apres validation
    ├── voice/
    │   ├── tts.py                    <- SAPI Windows -> pyttsx3 -> offline
    │   ├── stt.py                    <- faster-whisper optionnel, sinon texte
    │   └── vad : gere cote UI (MediaRecorder)
    │   └── (vad.py integre a l'UI)mains libres (VAD client)
    ├── config/
    │   ├── app.json                  <- port, theme, langue, seuils
    │   ├── agnes.json                <- cooldowns, priorites, modeles
    │   ├── memory.json               <- tiroirs + regles de routage
    │   ├── engines.json              <- activation + parametres moteurs
    │   └── prompts/                  <- agent_ia.md, agent_user.md, agent_relation.md,
    │                                        aux_memoire.md, aux_code.md, aux_voix.md, aux_image.md
    └── tests/
        ├── test_agnes_pool.py        <- present
        ├── test_memory.py            <- present
        ├── test_validator.py         <- present
        └── test_cms.py               <- present

Legende : <- present  |  <- = sera code etape par etape, un fichier
apres validation de Laurent (methode imposee).
```
