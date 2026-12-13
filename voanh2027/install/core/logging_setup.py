# -*- coding: utf-8 -*-
"""Logs structurels de voanh2027 : logs/app.log avec rotation."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from .config import LOGS

def setup(nom: str = "voanh2027") -> logging.Logger:
    """Logger racine : fichier tournant (1 Mo x 5) + console."""
    LOGS.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger(nom)
    if log.handlers:
        return log
    log.setLevel(logging.INFO)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s")
    fh = RotatingFileHandler(LOGS / "app.log", maxBytes=1_000_000,
                             backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(fh)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    log.addHandler(sh)
    log.propagate = False
    return log

def journal(nom: str = "voanh2027") -> logging.Logger:
    return logging.getLogger(nom)
