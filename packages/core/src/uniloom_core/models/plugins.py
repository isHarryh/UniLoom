# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Pydantic v2 contracts for plugin discovery, workspace probing, and binding."""

from pydantic import BaseModel


class PluginInfo(BaseModel):
    """Public metadata describing a discovered UniLoom plugin."""

    plugin_id: str
    display_name: str
    version: str


class ProbeResult(BaseModel):
    """Match score produced when probing a workspace against a plugin."""

    plugin_id: str
    matched: bool
    score: float = 0.0
    reason: str = ""


class SetWorkspacePluginInput(BaseModel):
    """Input payload for binding a specific plugin to an open workspace, or `None` for built-in mode."""

    plugin_id: str | None = None
