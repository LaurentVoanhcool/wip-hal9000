# -*- coding: utf-8 -*-
"""Plugin exemple : met en evidence les URLs dans les messages du chat."""


def on_message(texte):
    """Remplace les URLs par une version cliquable (hook on_message)."""
    import re
    return re.sub(r"(https?://[^\s]+)", r"<\1>", texte)
