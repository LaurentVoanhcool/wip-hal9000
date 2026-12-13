# -*- coding: utf-8 -*-
"""Conftest : sys.path + base SQLite TEMPORAIRE pour toute la suite.

IMPORTANT : les tests ne doivent JAMAIS toucher la vraie base de
l'utilisateur (voanh2027/data/voanh2027.db). On redirige donc DATA vers un
dossier temporaire AVANT d'importer core.db, puis on initialise le schema.
Cela rend la suite reproductible : aucun residu d'un run precedent ne peut
faire echouer un test (deja arrive : des souvenirs de tests anterieurs
polluaient le classement BM25 de recall()).
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# redirection de DATA vers un bac a sable temporaire (avant tout import db)
import core.config as _config  # noqa: E402

_sandbox = Path(tempfile.mkdtemp(prefix="voanh2027_tests_"))
_config.DATA = _sandbox
_config.DATA_CONFIG = _sandbox / "config"

from core import db  # noqa: E402

db.init()
