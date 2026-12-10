# MELANCHON

IA personnelle auto-consciente, agentic, auto-programmable. Heritiere de
JARVIX (noyau qui marche) et de tout l heritage ASIMOV.

## Installation

1. Telecharge `lfi.bat` et place-le dans le dossier OU TU VEUX installer
   (il installe dans le dossier courant, plus dans un sous-dossier).
2. Double-clique `lfi.bat`. Il extrait le noyau, cree le venv, installe
   les dependances, telecharge le lecteur audio Plyr, lance le serveur
   et ouvre le navigateur sur http://localhost:8000.
3. Relancer `lfi.bat` plus tard MET AU JOUR le noyau sans toucher a tes
   donnees, cles et memoire.
4. Mise a jour sans redemarrer le serveur : `update.bat` (a placer dans
   le dossier d installation). Il met a jour le code et garde tes donnees.
5. Premier lancement : le formulaire te demande 6 reponses (comment l IA
   doit t appeler, qui tu es, que fais-tu, tes passions, tes besoins pour
   monetiser, tes besoins pour ameliorer l humanite) et tes cles Agnes.
   Puis l IA cree ton persona dedie et active les outils qui te
   correspondent.

## Ce que je sais faire

- txt2txt, img2txt, txt2img via Agnes (gratuit, pool de cles en
  parallele avec cooldown 429 et eviction 401/403, mesure du RPM reel).
- Boutons de sonde pour img2img et video : si Agnes les accepte, elles
  sont integrees et mesurees automatiquement.
- 7 chaines de raisonnement : direct, pas-a-pas, arbre+juge,
  brouillon->controle->final, debat, socratique, plan->execution.
- Chat instantane : le texte arrive tout de suite, la voix est generee
  a part (auto ou sur clic, reglable dans l Admin) — elle ne bloque
  plus jamais la reponse.
- Audiotheque : tous les sons generes (chat, outils, radio) sont
  archives dans SQLite et rejouables depuis l onglet Audiotheque.
- Memoire SQLite : passe / present / futur, tiroirs, recherche
  insensible aux accents, graphiques (7 jours + tiroirs) et TOILE
  interactive (souvenirs relies par co-occurrence, canvas).
- Outils (plugins) : activer, desactiver, tester POUR DE VRAI (chaque
  outil a un payload de test officiel dans son manifest — le bouton
  Tester l utilise, plus jamais l erreur "parametres manquants" d un
  test a vide). Creation par l IA avec auto-reparation du code (2
  tentatives) et test automatique via le payload du manifest. Les 3
  outils de base (image, sources, radio) sont actifs des l installation.
- Code : editeur avec backup automatique et rollback. L IA peut
  REEcrire un fichier : une VERSION est creee dans data/versions, tu
  l actives ou pas depuis la liste. Rien n est actif sans ton accord.
  Pour relancer un .py : ferme la fenetre noire puis relance lfi.bat.
- Arsenal GitHub : depots fiables (AutoGen, CrewAI, LangGraph, Aider,
  Open Interpreter, ...). Clonage en un clic, clone personnalise par
  URL, auto-clone des depots legers au demarrage, et MOTEUR DE
  RECHERCHE GitHub assiste par l IA : decris un but, elle classe les
  meilleurs depots selon sa memoire et la conscience de son propre
  code, et te dit comment les integrer.
- Admin : tout est parametrable (pause 429, temperature, max_tokens,
  timeout, modele prefere, voix, chaine de reflexion par defaut,
  activation de la voix, lecture auto du son, historique, arsenal
  auto...), gestion et test des cles en parallele.

## Regle absolue du code

Toute lecture/ecriture de fichier passe par tload/tsave/jload/jsave avec
`encoding="utf-8"` explicite. Windows cp1252 ne doit JAMAIS toucher un
fichier de MELANCHON.

## Structure

    melanchon/
      lfi.bat          installateur / mise a jour autonome auto-extractible
      update.bat       mise a jour sans redemarrer (garde tes donnees)
      app/
        server.py      noyau FastAPI
        index.html     interface (Chat/Outils/Code/Memoire/Audiotheque/Arsenal/Admin)
        tools/         outils par defaut (image, sources, radio)
        vendor/        lecteur audio Plyr (telecharge a l installation)
        api_keys.txt   tes cles (jamais committe)
        data/          config, profil, persona dedie, memoire, backups, versions
