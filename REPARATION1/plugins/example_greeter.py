"""
Plugin d'exemple HAL 9000 R1.

Un plugin = un fichier dans plugins/. Interdits : os, sys, subprocess,
socket, shutil, pathlib, importlib, ctypes, httpx, requests (validation
AST au chargement).

Hooks disponibles :
    - async on_message(role: str, text: str)  # 'user' | 'assistant'

PLUGIN_INFO : nom + description affichés dans l'onglet Admin > Plugins.
"""

PLUGIN_INFO = {
    "name": "example_greeter",
    "description": "Compte les messages échangés (démo de hook).",
}

_count = 0


async def on_message(role: str, text: str) -> None:
    global _count
    _count += 1
