# HAL 9000 R1 — réécriture « autrement »

Nouvelle version du projet, dans le dossier `REPARATION1/`, repensée autour
de 4 principes : **réponse texte d'abord**, **jamais d'attente dans le vide**,
**mémoire en tiroirs**, **décor généré par l'IA**.

## Lancer (Windows)

```bat
install_reparation1.bat
```

Le `.bat` télécharge/installe tout de façon idempotente :
1. Python ≥ 3.10 (télécharge l'installeur si absent),
2. Git + clonage/mise à jour des scripts depuis GitHub,
3. venv + dépendances (`requirements.txt` : FastAPI, uvicorn, httpx,
   edge-tts, faster-whisper, pypdf, python-docx, Pillow, python-multipart),
4. pré-téléchargement du modèle **Whisper small** (reconnaissance vocale),
5. **ffmpeg** (via winget si absent),
6. **gestion des clés API Agnes** : création/édition de `api_keys.txt`
   (une clé par ligne) + menu,
7. vérification syntaxique puis démarrage du serveur et ouverture du chat
   sur http://127.0.0.1:8000.

## Clés API (règle Agnes gratuite)

- **1 requête par clé toutes les 30 secondes** (`COOLDOWN_SEC` dans `keys.py`).
- Les clés travaillent **en parallèle** entre elles : 10 clés = 10 flux.
- Endpoints (identiques aux sources qui marchent) :
  - Texte : `POST https://apihub.agnes-ai.com/v1/chat/completions`,
    modèle `agnes-3.0-flash` (fallback `agnes-2.5-flash`).
  - Images : `POST https://apihub.agnes-ai.com/v1/images/generations`,
    modèle `agnes-image-2.5-flash`, `n=1`, `size=1024x1024`, réponse
    `data[0].url`.

## Architecture

| Fichier | Rôle |
|---|---|
| `server.py` | FastAPI : chat, voix, documents, jobs audio, radio, mémoire, images, recherche, naissance, plugins, admin |
| `keys.py` | Pool de clés : 1 req/30 s/clé, parallèle, priorités URGENT/NORMAL/BULK, backoff 429, hot-reload |
| `llm.py` | Appels texte Agnes (modèle + fallback) via le pool |
| `db.py` | SQLite WAL unique (`data/hal_r1.db`) : config, tiroirs, chat, audios, épisodes, images, segments, index FTS5 |
| `memory.py` | Mémoire en tiroirs + IA maîtresse (propositions croisées, questions indispensables) |
| `radio.py` | Radio contextuelle : épisodes homme/femme en BULK + **dialogue d'attente** segment par segment |
| `imaging.py` | Images bulk liées au contexte + prompt maître + galerie d'art |
| `birth.py` | Naissance (~3 min, style Kubrick 2001, mélange HAL + données du formulaire) et réveil (~1 min, désactivable) |
| `voice.py` | edge-tts (Henri/Denise), concat ffmpeg/binaire, transcription faster-whisper |
| `static/` | UI Bootstrap CDN : écran vert foncé → formulaire blanc texte noir → chat clair texte noir, onglets |
| `plugins/` | Espace plugins (validation AST, hook `on_message`) |

## Fonctionnalités (onglets)

- **Chat** : texte, micro (Whisper), fichiers txt/md/pdf/docx/images.
  L'audio d'une réponse se génère à la demande (Shift+Entrée) avec un
  loader pendant que la **radio d'attente** (dialogue LUI/ELLE nourri par
  toutes les mémoires) joue segment après segment.
- **Radio** : playlist infinie générée en continu depuis le contexte des
  chats et des mémoires + champ multi-lignes de sujets manuels.
- **Mémoire** : tiroirs (profil, métier, goûts, projets, relations,
  en_cours, soi), passe de l'IA maîtresse, propositions croisées.
- **Galerie** : toutes les images générées pendant le chat (déco du site).
- **Recherche** : FTS5 sur tous les audios (avec leur texte), messages,
  mémoires, épisodes et images.
- **Admin** : statut du pool de clés (masqué), prompt maître images,
  activation/désactivation du réveil, plugins.

## Séquence de démarrage

- Premier lancement : écran vert foncé → **formulaire blanc** (10 questions
  capitales) → naissance filmique de ~3 min mélangeant HAL 9000 et les
  données saisies.
- Chargements suivants : réveil de ~1 min (mémorisé), désactivable dans
  Admin > Réveil.
