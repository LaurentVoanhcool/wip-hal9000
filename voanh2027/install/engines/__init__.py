# -*- coding: utf-8 -*-
"""Registre des 7 moteurs IA de voanh2027."""
from __future__ import annotations

from .base import Engine, AgentState
from .claude_style import ClaudeStyleEngine
from .react import ReactEngine
from .reflexion import ReflexionEngine
from .tree_of_thought import TreeOfThoughtEngine
from .planner_executor import PlannerExecutorEngine
from .critic_oracle import CriticOracleEngine
from .experimental_multi import ExperimentalMultiEngine

def tous(pool) -> dict:
    """Instances des 7 moteurs, indexees par nom."""
    return {c.name: c(pool) for c in (
        ClaudeStyleEngine, ReactEngine, ReflexionEngine, TreeOfThoughtEngine,
        PlannerExecutorEngine, CriticOracleEngine, ExperimentalMultiEngine)}
