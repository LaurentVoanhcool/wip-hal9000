# VOANH 2027 — Multi Modal AI Chat Bot CMS

Projet maitre de Laurent (identifiant : `voanh2027`).
Installation en un clic sous Windows, tout en local, aucun service externe
hors Agnes.

## Installation (une seule chose a faire)

1. Telecharge **un seul fichier** : `voanh2027.bat` (a la racine de ce dossier).
2. Double-clique-le, **dans le dossier ou tu veux installer** (ex : `C:\voanh2027`).
3. Il fait tout : verifie Python 3.10+ (propose l'installation via winget avec
   ton accord), cree le venv `.venv`, telecharge `install/`, installe les
   dependances, copie les configs, te demande ta cle Agnes (ou pas — tu pourras
   la mettre plus tard), puis ouvre **http://localhost:2027**.
4. Relancer le `.bat` plus tard = **mise a jour automatique** : tes donnees
   (`data/`), tes cles et tes journaux (`logs/`) sont toujours conserves.

## Ce qu'il y a dans install/

Voir `ARBORESCENCE.md` pour la carte complete du code.
Voir `MEMOIRE.md` pour la memoire du projet maitre (decisions, lecons,
references de design).

## Modules lourds (optionnels)

Le systeme fonctionne sans eux, avec des replis :

| Module | Repli actif par defaut |
|---|---|
| `sentence-transformers` (recherche vectorielle) | recherche BM25 (incluse) |
| `faster-whisper` (STT) | saisie texte (micro desactive proprement) |
| SAPI Windows (TTS) | `pyttsx3` (inclu) puis silence propre |

## Etat (phase 2 : code source livre)

Tout le code source est livre : noyau, pool Agnes, memoire en tiroirs,
3 agents maitres + 4 auxiliaires, 7 moteurs, CMS + plugins, voix,
UI branchee, config, prompts, 22 tests unitaires (PASS) et 24/24 routes
testees en live. Utilise `voanh2027.bat` chez toi, colle tes cles dans
Config > Cles Agnes, et teste reellement le chat.

## Securite

- Aucune cle API dans le depot : `data/secrets.json` (local) ou variables
  d'environnement.
- Tout code genere/utilisateur passe par `ast.parse` + RestrictedPython
  avant activation, avec versioning et rollback.
- Aucune action destructive sans confirmation en deux temps.

## Etat du projet

**Phase template** : l'interface visuelle (`ui/template.html`) est a valider
par Laurent AVANT tout code moteur. Ouvre simplement ce fichier dans un
navigateur pour la voir (donnees fictives, bandeau rouge de rappel).
Puis le code source est ecrit etape par etape, un fichier apres validation.
