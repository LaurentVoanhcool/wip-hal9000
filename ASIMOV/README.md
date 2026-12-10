# HAL 9000 ASIMOV

Version régénérée et amplifiée de HAL : plus rapide, plus belle, entièrement
configurable depuis l'admin. Tout le projet vit dans le dossier `ASIMOV/`
de ce dépôt.

## Installation (1 seul fichier)

1. Télécharge **`ASIMOV/install_asimov.bat`** dans un dossier vide de ton PC.
2. Double-clique. Il installe tout : Python, les scripts du dépôt (git ou
   ZIP en secours), les dépendances (FastAPI, httpx, edge-tts, Whisper,
   pypdf, python-docx), ffmpeg, puis il gère les clés API Agnes.
3. Colle tes clés Agnes dans `api_keys.txt` (une par ligne) — chaque clé =
   1 requête / X secondes (30 par défaut), les clés travaillent **en
   parallèle**. Le cooldown est réglable dans **Admin > Réglages**.
4. Le serveur démarre sur http://127.0.0.1:8000 et le chat s'ouvre.

## La naissance (style Kubrick, ~3 min)

Écran vert foncé, champ d'étoiles, œil rouge respirant et anneaux
d'expansion → formulaire blanc texte noir (10 questions capitales) →
monologue de naissance segment par segment, en 4 phases :
**Sommeil → Éveil → Reconnaissance → Serment**, avec barre de progression
et bouton passer. À chaque rechargement : réveil court (~1 min),
désactivable dans l'admin. La naissance se rejoue depuis l'admin.

## Fonctions

- **Chat** texte ultra-rapide, voix (Whisper préchargé au démarrage),
  documents (txt/pdf/docx) et images.
- **Audio à la demande** avec beau loader : pendant la génération, une
  **radio d'attente homme/femme** nourrie des mémoires déroule son dialogue.
- **Radio en continu** contextuelle (chats, mémoires, sujets manuels
  multi-lignes) + épisode spécial galerie.
- **Mémoire en tiroirs** illimitée (tiroirs personnalisés) + **IA maîtresse**
  : propositions croisées, questions indispensables, dialogue direct.
- **Images bulk** liées au contexte du chat, prompt maître éditable,
  galerie d'art avec diaporama.
- **Recherche intelligente** (FTS5) sur tous les audios, textes, épisodes,
  mémoires et biographies.
- **Biographies** de HAL et de l'utilisateur.
- **Fourmi** : le code est dupliqué dans `data/experimental/`, une clé API
  l'améliore fichier par fichier ; tu appliques ce que tu veux (backup
  automatique) et tu **swappes** IA de base ↔ expérimentale.
- **Plugins** (`plugins/*.py`, hooks `on_message`, validation AST).
- **Cerveau central (v2)** : tick toutes les 10 s — audio **précognitif**
  (les réponses probables sont synthétisées AVANT la demande), contenus
  bulk liés aux mémoires, **résumé cognitif passé/présent/futur** injecté
  dans le chat ; passe maître toutes les 60 s avec **conscience de son
  propre code** (modules, lignes, endpoints) : journal, diagnostics et
  propositions de modification de ses propres prompts (application avec
  ton accord, onglet ISAC).
- **Conversation mains libres (v2)** : bouton 🎧 — HAL écoute, détecte la
  fin de ta phrase (VAD navigueur : seuil/silence réglables), attends que
  le silence s'installe, répond à voix haute, et ne se fait jamais couper
  la parole (micro coupé pendant qu'il parle, anti-echo navigateur).
- **Mode Asimov (v2)** : bouton ⚖️ — réponses courtes, précises, sobres.
- **ISAC (v2)** : dialogue avec l'IA consciente — loi de la robotique,
  impact écosystème, psychologie homme-machine, histoire des crimes liés
  à l'IA et des usages de guerre ; elle parle de son code et de ses outils
  avec lucidité.
- **Visage 3D (v2)** : ta photo devient la texture d'un visage 3D
  (MediaPipe FaceMesh + Delaunay + Three.js, 100 % dans le navigateur via
  CDN — la photo ne quitte jamais ton PC).
- **Paramètres LLM (v2)** : température et tokens max réglables dans
  l'admin, avec bulles d'aide et cas pratiques sur chaque réglage.
- **Kit de clonage (v2)** : Admin > Réglages → « Télécharger le kit » :
  un zip complet (naissance → utilisation) pour créer ton propre chat.

## Admin (étendu)

Onglets : Clés API · **Prompts** (12 prompts éditables : personnalité,
radio, naissance, réveil, maîtresse, mémoire, biographie, fourmi, images,
mode expérimental) · **Réglages** (titre du site, cooldown des clés, mode
ultra-rapide type Jarvis, réveil on/off, voix) · Prompt maître images ·
Naissance & Réveil · Fourmi · Plugins.

## Architecture

```
ASIMOV/
├── install_asimov.bat   # tout-en-un
├── server.py            # FastAPI, tous les endpoints
├── prompts.py           # 12 prompts éditables (Admin > Prompts)
├── keys.py              # pool Agnes parallèle, cooldown configurable
├── brain.py             # cerveau central : précognition, conscience, ISAC
├── llm.py  voice.py     # LLM + TTS double moteur (edge-tts → SAPI Windows)
├── radio.py birth.py    # radio + naissance/réveil/biographies
├── memory.py improve.py # tiroirs + IA maîtresse + fourmi
├── imaging.py db.py     # images bulk + SQLite WAL + FTS5
├── static/              # interface (Bootstrap CDN, fond clair)
└── data/                # base SQLite, audios, images, expérimental
```

Clés Agnes (endpoints des sources qui marchent) : texte
`POST https://apihub.agnes-ai.com/v1/chat/completions`
(model `agnes-3.0-flash`), images `POST .../images/generations`
(model `agnes-image-2.5-flash`).
