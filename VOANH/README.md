# VOANH — noyau modulaire + plugins

Héritier direct de JARVIX (édition vitesse) : le noyau qui marche, rendu
modulaire. Les grosses fonctions d'ASIMOV reviennent **une par une**, sous
forme de plugins qu'on active, teste et désactive sans jamais casser la base.

## Installer

Double-clique **VOANH.bat** (à côté de ce dossier). Il fait tout :
Python, venv, dépendances (fastapi, uvicorn, httpx, edge-tts,
python-multipart), téléchargement des 26 fichiers, clés Agnes, démarrage,
ouverture du navigateur sur http://localhost:8000.

## Le noyau (toujours présent, jamais cassable)

| Onglet   | Ce qu'il fait |
|----------|---------------|
| Chat     | texte + audio (micro Chrome), 10 avatars, réflexion brouillon→contrôle→final, agent codeur |
| Mémoire  | SQLite persistante, tiroirs, recherche sans accents |
| Agent    | objectif → plan 3-5 étapes → exécution → synthèse, historique |
| Plugins  | activation/désactivation à chaud, testeur, création de plugin par l'IA |
| Avatars  | édition + optimisation du prompt par l'IA (connaît les limites Agnes) |
| Admin    | voix, réflexion par défaut, cooldown des clés, clés API |

## Les 12 plugins livrés

naissance, radio, galerie, actualités, coach, sources, codex, ISAC,
graphiques, documents, archive, forge — chacun dans `plugins/<id>/`.

## Écrire un plugin

```
plugins/mon_plugin/manifest.json   {"id","nom","emoji","description","version","route"}
plugins/mon_plugin/plugin.py       une fonction register(ctx)
```

`ctx` fournit : `llm`, `tts`, `image_generate`, `http_get`, `http_post_json`,
`memory_add/search/list/digest`, `convo_search`, `config_get/set`,
`personas_all`, `keys_count`, `app` (FastAPI), `enabled(id)`, `refuse()`.

Chaque route commence par `if not ctx.enabled("<id>"): return ctx.refuse()`.
Imports interdits : os, sys, subprocess, pathlib, httpx, requests… (valide
au chargement). L'onglet Plugins peut générer un plugin entier par l'IA.
