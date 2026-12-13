# -*- coding: utf-8 -*-
"""Conftest : sys.path + base SQLite initialisee pour toute la suite."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import db  # noqa: E402

db.init()
