# TOTAL — inventaire des concepts forts

Tout ce qui a ete concu, ici et dans les autres depots de Laurent
(LaurentVoanhcool, LaurentVoanhofficiel-jpg), et qui est vivant dans TOTAL.
Chaque concept cite sa source et ou il se trouve dans le code.

## 1. Conscience de soi (ASIMOV brain.py, repris et approfondi ici)

- **Conscience de code en direct** : `conscience()` dans `app/server.py` lit son
  propre corps sur le disque (fichiers + nombre de lignes, routes API via
  `app.routes`, outils charges, chaines de raisonnement, memoire, cles, RPM
  reel, versions, arsenal clones) et s'injecte dans chaque reflexion
  (chat, creation d'outils, amelioration de code, passe maitre). L'IA ne
  hallucine plus son code : elle le lit.
- **Endpoint GET /api/conscience** : l'utilisateur peut voir ce que l'IA voit
  d'elle-meme, a tout instant.
- **Passe maitre** (ASIMOV brain.py, passe maitre 60s) : toutes les N minutes
  (configurable, tiroir "maitre"), l'IA prend du recul : elle relit sa
  conscience + ses souvenirs recents et produit une reflexion de fond
  archivee. `POST /api/maitre/run` pour la declencher a la main.

## 2. Auto-programmation avec filet (melanchon + ASIMOV improve.py)

- **Versions + activation** : chaque reecriture produit une version dans
  `data/versions/` (validee `ast.parse`), activee manuellement, avec backup
  `.pre-active.bak` et rollback. Rien n'est actif tout seul.
- **Auto-amelioration multi-boucles (nouveau, TOTAL)** :
  `POST /api/selfimprove/run` — boucle N fois : lire -> proposer mieux
  (conscience + but injectes) -> valider AST -> archiver -> **repartir DE la
  version produite** pour la boucle suivante. Anti-troncature, journal par
  tour, historique `GET /api/selfimprove/history` (tiroir "selfimprove").
- **Chaine "agent" (JARVIX agent_plan + TOTAL)** : plan -> execution de chaque
  etape (avec resultats precedents en contexte) -> synthese finale.
  Selectionnable dans le chat ("Agent autonome").

## 3. Puissance Agnes — pool de cles (racine V2 keys.py 667 l. + ASIMOV)

- **Pool parallele** : round-robin, cooldown 429, eviction 401/403, RPM reel
  mesure.
- **Priorites de cles (ASIMOV keys.py, nouveau dans TOTAL)** : `urgent` =
  premiere cle disponible (chat, auto-amelioration), `normal` = round-robin,
  `bulk` = cle la moins recemment utilisee (passe maitre). Parametre
  `priorite` sur `llm()`.
- **Sondes de capacites** : txt2txt, img2txt, txt2img confirmes ; img2img et
  video testables (`/api/probe/...`) avec RPM effectif ajustable — l'IA sait
  ce qu'elle peut vraiment faire et le dit dans chaque prompt.

## 4. Memoire passee / present / futur (ASIMOV brain.py)

- SQLite, tiroirs (chat, outils, code, selfimprove, maitre, naissance...),
  champs temps (present / futur), recherche insensible aux accents,
  statistiques 7 jours, **toile** (graph canvas des souvenirs relies).
- **Audiotheque** : chaque son genere (chat, radio, TTS) est archive en base
  et rejouable.

## 5. Outils = plugins vivants (VOANH + melanchon + ARTFORGE v6)

- Contrat simple et sur : `tools/<id>/tool.json` (manifest + payload de test)
  + `tool.py` avec `register(ctx)`. Imports whitelistes, validateur AST
  (interdit os/sys/subprocess..., refuse une fonction recevant `corps` sans
  etre `async def`).
- **Creation d'outils par l'IA avec auto-reparation** : prompt durci, 2 tours
  de correction avec l'erreur reelle du validateur, test de fuite a la fumee
  apres chargement, reponse gracieuse si la route echoue.
- Outils embarques : image (txt2img Agnes sert localement), radio (2 IA
  dialoguent en voix), sources (Wikipedia/HN/arXiv en parallele).
- **Formulaires d'outils (nouveau, TOTAL)** : chaque `tool.json` declare ses
  `params` (nom, type, label) ; l'onglet Outils genere le formulaire et
  execute l'outil pour de vrai (chrono, resultat riche : image affichee,
  audio rejouable, JSON en details).
- **Creation d'outil partagee** : `POST /api/tools/create` appelle la meme
  generation que la forge (`_generer_outil`) — un outil cree part le chat
  apparait immediatement dans la liste et dans le chat.

## 5bis. Chat multimodal + conversations (nouveau, TOTAL)

- **Vision dans le chat** : image jointe (upload, collage, drag-drop) ->
  description fiable par Agnes vision (`image_url` data URI) injectee dans
  le message ; l'IA "voit" reellement, et la vignette reste dans la bulle.
- **Conversations persistees (SQLite)** : colonne latrale de l'historique,
  survit au F5 et au redemarrage, titre auto, suppression, messages avec
  image et outils utilises archives.
- **Radio basee sur la memoire (nouveau, TOTAL)** : sans sujet donne, la
  radio choisit son sujet d'apres `memoire_recentes` + `profil` (sujet_auto),
  dialogue homme/femme (fr-FR-HenriNeural / fr-FR-DeniseNeural) avec une
  voix par replique, chaque replique est un fichier `/tts/` rejouable
  individuellement dans le lecteur.
- **Lecture audio du chat** : bouton "ecouter" par bulle + lecture
  automatique configurable (`audio_auto` + `tts_actif`), audiotheque remplie
  automatiquement.

## 5ter. Cerveau central evolutif + agents specialistes (nouveau, TOTAL v2)

- **Memoire d'apprentissage (learnings)** : table SQLite dediee. Apres CHAQUE
  echange, l'IA extrait 0 a 3 connaissances durables sur l'utilisateur
  (preferences, projets, contraintes) en tache de fond (priorite bulk, non
  bloquant). Dedupliquees (insight unique), renforcees (score + 1) quand
  elles reviennent. `GET /api/learnings`, `POST /api/learnings/forget`.
- **Apprentissage applique** : les 10 apprentissages les plus forts sont
  injetes dans le systeme de CHAQUE reponse du chat et de la passe maitre.
  L'IA devient litteralement meilleure avec le temps.
- **Agents specialistes** : table `agents` + 6 agents batis au premier
  lancement (Codeur senior, Analyste, Redacteur, Chercheur, Stratege,
  Architecte de soi). Chacun : systeme propre, outils autorises, voix
  propre. Selectionnables dans le chat (menu sous la saisie), editables,
  supprimables. `POST /api/agents/generate` : l'IA ecrit le cerveau d'un
  nouvel agent a partir du besoin + profil + apprentissages + conscience
  de code. La memoire d'un agent part dans le tiroir `agent:<id>`.
- **Boucle cerveau central** (`_boucle_cerveau`, config `cerveau_actif`,
  `cerveau_interval`) : toutes les N minutes, renforce les apprentissages
  confirmes par la memoire recente, et tous les 3 cycles cree un agent
  specialiste manquant deduit de la memoire (`POST /api/agents/autobuild`
  pour le declencher a la main).
- **Installateur unique** : TOTAL.bat detecte une installation existante
  (mode MISE A JOUR : cles, memoire, sons, images, arsenal, versions
  conserves, ancien noyau sauvegarde dans app/data/sauvegarde), refuse de
  demarrer si le port 8000 est deja occupe. Plus besoin de patch.bat.

## 6. Persona dedie + profil (melanchon)

- Wizard 6 champs (appel, qui, activite, passions, monetiser, humanite) ->
  l'IA cree le persona PARFAIT + active les outils utiles. 10 personas
  historiques (Steiner, presse libre, codeur+agent...).

## 7. Arsenal GitHub vivant (melanchon + Forge Engine)

- Depots fiables listes (FastAPI, AutoGen, CrewAI, LangGraph, aider,
  gpt-engineer...), clonables d'un clic, **clones automatiques legers au
  demarrage**, et **recherche assistee par IA** qui classe les depots selon la
  memoire et la conscience de code — pas un simple telechargement : l'IA
  explique quoi en faire.

## 8. Editeur de code assiste (melanchon)

- Lecture/ecriture whitelistee (api_keys.txt protege a jamais), consigne IA,
  versions, activation, rollback backup.

## 9. Concepts des autres depots (a reintroduire progressivement)

- **AGNES·Anvil** (agnes-ai-model-optimiser) : falsification de prompts,
  tests adversariaux, patchs valides avant application.
- **Genesis·Decoder** (Agn-s-g.od-motor) : pensee scientifique structurree
  façon Ancien Testament — vision coeur du projet.
- **Forge Engine** (bulk picture factory) : packs JSON installables generes
  par l'IA, validation stricte + reparation JSON tolerante (3 tentatives).
- **CINE-GENESIS** (film maker) : production etape par etape, file
  d'attente, reprise, "tiroir dans le tiroir".
- **ARTFORGE v6** (tiktok analyse) : chat createur d'outils, packs d'outils.
- **Forge IA** (creer-1000-applications) : "que voulez-vous pouvoir faire ?"
  -> application complete.
- **Correcteur Un Clic** (claude code) : correction one-click + metriques.
- **svg-chat** : avatar SVG anime.
- **ASIMOV forge.py** : URL GitHub -> plugin (transformer un depot en outil).
- **ASIMOV voice.py** : Piper -> SAPI -> edge-tts avec circuit breaker (voix
  locale instantanee, repli en cascade).
- **ASIMOV coach.py / codex.py / charts.py / news.py** : coach quotidien,
  verset du jour, graphiques, actualites RSS — retourneront comme plugins.

## 10. Regles d'or (les lecons des bugs)

- TOUTE ecriture de fichier : `encoding="utf-8"` explicite (Windows cp1252
  est l'ennemi mortel).
- Frontend : `api(chemin, corps)` — tout POST envoie au moins `{}`.
- Les cles API ne sont JAMAIS dans le depot : l'utilisateur les saisit.
- L'installateur .bat : ASCII pur, payload base64, extraction PowerShell,
  reparable au lieu de casser.
