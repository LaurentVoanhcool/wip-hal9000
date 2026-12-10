# MELANCHON

IA personnelle auto-consciente, agentic, auto-programmable. Heritiere de
JARVIX (noyau qui marche) et de tout l heritage ASIMOV.

## Installation

1. Telecharge `lfi.bat` dans un dossier `melanchon`.
2. Double-clique `lfi.bat`.
3. Il demande un dossier d installation sur ton disque, installe tout
   (Python venv, dependances, code), lance le serveur et ouvre le
   navigateur sur http://localhost:8000.
4. Premier lancement : le formulaire de naissance te demande 6 reponses
   (comment l IA doit t appeler, qui tu es, que fais-tu, tes passions,
   tes besoins pour monetiser, tes besoins pour ameliorer l humanite)
   et tes cles Agnes. Puis l IA cree ton persona dedie et active les
   outils qui te correspondent.

## Ce que je sais faire

- txt2txt, img2txt, txt2img via Agnes (gratuit, pool de cles en
  parallele avec cooldown 429 et eviction 401/403, mesure du RPM reel).
- Boutons de sonde pour img2img et video : si Agnes les accepte, elles
  sont integrees et mesurees automatiquement.
- 7 chaines de raisonnement : direct, pas-a-pas, arbre+juge,
  brouillon->controle->final, debat, socratique, plan->execution.
- Memoire SQLite : passe / present / futur, tiroirs, recherche
  insensible aux accents.
- Outils (plugins) : activer, desactiver, tester, creer avec l IA.
  Les outils sont en Python sandboxe (validation AST, imports interdits).
- Editeur de code source avec backup automatique et rollback ; l IA dit
  comment relancer (fenetre noire + lfi.bat pour un .py, F5 pour le web).
- Arsenal : depots GitHub fiables (AutoGen, CrewAI, LangGraph, Aider,
  Open Interpreter, ...) a cloner en un clic.

## Regle absolue du code

Toute lecture/ecriture de fichier passe par tload/tsave/jload/jsave avec
`encoding="utf-8"` explicite. Windows cp1252 ne doit JAMAIS toucher un
fichier de MELANCHON.

## Structure

    melanchon/
      lfi.bat          installateur autonome auto-extractible
      app/
        server.py      noyau FastAPI
        index.html     interface (wizard + Chat/Outils/Code/Memoire/Arsenal/Admin)
        tools/         outils par defaut (image, sources, radio)
        api_keys.txt   tes cles (jamais committe)
        data/          config, profil, persona dedie, memoire, backups
