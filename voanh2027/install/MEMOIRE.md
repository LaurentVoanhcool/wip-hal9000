# VOANH 2027 — MEMOIRE DU PROJET MAITRE

> Ce fichier est la memoire officielle du projet. Toute decision, toute
> lecon, toute reference y est consignee. Il est mis a jour a chaque etape.
> Derniere mise a jour : creation du projet (phase TEMPLATE).

## 1. Identite

- **Nom** : Laurent Vo Anh 2027 — Multi Modal AI Chat Bot CMS
- **Identifiant technique** : `voanh2027`
- **Statut** : PROJET MAITRE (remplace TOTAL / wip-hal9000 comme base de travail)
- **Proprietaire** : Laurent (Windows 10, Python 3.14, Laragon, port 2027)
- **Delivrance** : PR GitHub que Laurent fusionne lui-meme.

## 2. Lecons gravées dans le marbre (heritees de wip-hal9000)

1. **Une fonctionnalite n'existe que si Laurent l'a utilisee et validee.**
   Un test automatique vert n'est pas une definition de « marche ».
2. **Petites boucles** : un fichier -> validation Laurent -> fichier suivant.
   Jamais de PR de 2800 lignes.
3. **Ne JAMAIS merger avant confirmation explicite du developpeur.**
   (4 fusions prematurees dans l'ancien projet.)
4. **Design AVANT code** : Laurent valide la maquette visuelle, ensuite
   seulement on code les branches logiques.
5. **Windows est l'environnement reel** : encodage UTF-8 explicite partout,
   CRLF pour les .bat, ASCII pur dans les payloads, port deja occupe a gerer.
6. **Les cles API ne sont JAMAIS dans le depot.** `data/secrets.json` local
   ou variables d'environnement. Laurent les saisit.

## 3. Langage visuel (d'apres les 3 images de reference de Laurent)

- **Image 1 (dashboard neon)** : panneaux sombres aux bordures lumineuses,
  jauges circulaires, barres de progression degradees, multi-panneaux.
- **Image 2 (HUD cyberpunk)** : fond noir profond, accents cyan (#00e5ff)
  et rouge (#ff2d40), cercles concentriques, reticules, graphiques fins,
  typographie monospace. -> langage principal retenu (facon HAL 9000).
- **Image 3 (landing ARIIA)** : structure produit : hero + panneaux de
  fonctions + panneau terminal + panneau chat + roadmap. Inspire la
  page d'accueil et la hierarchie de l'UI.

## 4. Templates de reference trouves (meme niveau d'exigence)

| Reference | URL | Ce qu'on en retient |
|---|---|---|
| LobeChat | github.com/lobehub/lobe-chat | Le chat IA le plus poli : sidebar, panneau droit, animations sobres |
| Open WebUI | github.com/open-webui/open-webui | Pragmatisme : chat + fichiers + config complete |
| Cybercore CSS | github.com/sebyx07/cybercore-css | Panneaux a coins coupes + brackets HUD, neon pur CSS |
| hud-cyber-theme | github.com/spiritclawd/hud-cyber-theme | Palette cockpit : fond indigo profond + cyan electrique + typographie mono |
| Cyber Terminal UI Kit | kerembolek.itch.io/cyber-terminal-ui-kit | Terminal sci-fi sans dependance, HTML/CSS/JS purs |

## 5. Decisions d'architecture (figees)

- Backend : Python 3.10+ / FastAPI / Uvicorn, port **2027**.
- Frontend : HTML + JS vanilla + CSS custom (pas de framework lourd).
- DB : SQLite `./data/voanh2027.db` + `data/versions/` + `data/cms/blocks/`.
- Memoire : tiroirs SQLite (categories) + recherche hybride BM25
  (vectorielle optionnelle si sentence-transformers present).
- Voix : TTS SAPI Windows offline (pyttsx3 en repli), STT Whisper
  (optionnel, fallback texte).
- Pool Agnes : round-robin + cooldown 429 + eviction 401/403 + RPM reel
  + probing des 6 capacites (txt2txt, txt2code, code2code, code2txt,
  txt2img, img2txt).
- 3 agents maitres (IA, Utilisateur, Relation) + 4 auxiliaires
  (Memoire, Code, Voix, Image). Prompts editables dans `config/prompts/`.
- 7 moteurs : claude-style, react, reflexion, tree-of-thought,
  planner-executor, critic-oracle, experimental-multi.
- CMS : blocs actifs valides (AST + RestrictedPython), hooks
  on_message / on_tool_call / on_memory_write / on_render.
- « Questionner partout » : icone « Ameliorer » sur chaque element d'UI,
  endpoint `/api/improvise`.
- Bulk : txt / code / img / img2txt avec progression et annulation.

## 6. Journal des etapes

| Etape | Statut | Contenu |
|---|---|---|
| 0. Analyse des 3 images + recherche templates | FAIT | voir sections 3 et 4 |
| 1. Template UI (`install/ui/template.html`) | VALIDE (base de l'UI) | maquette complete |
| 1b. Fix saisie chat (bug « corps gele ») | LIVRE (PR #33) | `#saisie-zone` epillee en bas hors du defilement, `#fil-scroll` dedie |
| 2. voanh2027.bat + install.ps1 + requirements | LIVRES avec le template | points d'entree |
| 3. core/ (config, db, logging, security, main) | LIVRE | init idempotent, WAL, logs tournants |
| 4. api/ (agnes_pool, probes, routes) | LIVRE | round-robin, cooldown 429, eviction 401, RPM ; 24/24 routes live |
| 5. memory/ (store, search, drawers, canvas) | LIVRE | BM25 + repli, accents ignores, resume auto > 1500 car. |
| 6. agents/ (3 maitres + 4 auxiliaires) | LIVRE | selfimprove jamais auto, audit, prompts editables |
| 7. engines/ (7 moteurs) | LIVRE | interface Engine.run(state), multi + vote |
| 8. cms/ + plugins/ | LIVRE | AST + liste blanche, hooks, double-step suppression |
| 9. voice/ (tts, stt) | LIVRE | SAPI/pyttsx3, whisper optionnel |
| 10. UI branchee sur le backend (ui/index.html) | LIVRE | chat SSE, convs, micro, improvos, bulk, config |
| 11. config/*.json + config/prompts/* (7 agents) | LIVRE | surcharges utilisateur dans data/config |
| 12. tests/ (22 tests) | LIVRE | pool, memoire, validateur, cms, moteurs — 22/22 PASS |

## 7. Rappels de livraison

- Livrer via branche `vibe/voanh2027-*-876f70` + PR brouillon.
- Le depot heberge le projet dans `voanh2027/` (sous-dossier). Si Laurent
  cree un depot dedie `voanh2027`, ce dossier en deviendra la racine.
- Le .bat telecharge `install/` depuis GitHub et reste idempotent
  (re-run = mise a jour, logs dans `./logs/install.log`).

## 8. Livraison du code source (PR #33, phase 2)

- 24 fichiers Python, 22 tests unitaires PASS, 24/24 routes testees live (sans cles Agnes).
- UI : `ui/index.html` = template valide + application JS (chat SSE, conversations SQLite, memoire, agents, CMS, bulk, config, versions).
- Cles Agnes : uniquement `data/secrets.json` (ou Config > Cles Agnes dans l'UI).
- Prochaine etape : test REEL par Laurent (voanh2027.bat + cles + chat + selfimprove) avant merge.

## 9. Correctif installation (PR #34 — apres retour terrain de Laurent)

Laurent a teste en reel : `localhost:2027` -> ERR_CONNECTION_REFUSED. Diagnostic :

1. **requirements.txt epingles trop vieux pour Python 3.14** : `pydantic==2.10.4`
   -> `pydantic-core==2.27.2` n'a AUCUNE wheel cp314 (verifie sur PyPI) -> pip
   echoue -> dependances jamais installees. Avant (TOTAL, port 8000), les
   deps n'etaient PAS epinglees -> pip prenait les dernieres -> marchait.
   CORRIGE : plages `>=` (pydantic>=2.12, etc.) — testees en live.
2. **voanh2027.bat masquait l'echec de pip** : `powershell | findstr` faisait
   perdre l'errorlevel -> le .bat lançait le serveur sans deps -> crash
   silencieux. CORRIGE : journalisation directe + si le serveur plante, le
   .bat affiche les 12 dernieres lignes de logs/app.log.
3. **install.ps1 ecrivait la cle et les configs dans `install/data/`** alors
   que le code lit `voanh2027/data/` (BASE = parent de install/) -> la cle
   Agnes saisie a l'install n'etait JAMAIS vue par le serveur. CORRIGE :
   install.ps1 pointe desormais sur `$Base\data` + migration auto de
   l'ancien secrets.json vers le bon emplacement.
4. **BUG BM25 petit corpus (memory/search.py)** : avec peu de souvenirs,
   l'IDF de BM25 devient negatif -> scores negatifs -> le filtre `s > 0`
   ecartait le bon resultat -> `recall()` renvoyait VIDE tant que la memoire
   n'etait pas bien remplie. CORRIGE : repli automatique vers le scoreur
   naif si BM25 ne produit aucun score positif.
5. **tests/conftest.py** : les tests ecrivaient dans la VRAIE base
   `data/voanh2027.db` (pollution d'un run a l'autre, deja cause de 2 faux
   echecs). CORRIGE : base temporaire par run.

Verification : 22/22 tests x3 runs (base temporaire, reproductible), serveur
reel port 2027, ~30 routes verifiees live (UI, health, conscience, engines,
agnes status, memoire remember/recall/drawers, agents, improvise, chat sans
cle = erreur propre, selfimprove, CMS cycle complet, config get/set, bulk,
profil). L'UI appelle bien les formats exacts des routes (actif/valeur/DELETE).
