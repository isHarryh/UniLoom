# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Thin HTTP routes for plugin discovery, workspace probing, and plugin binding."""

from fastapi import APIRouter
from uniloom_core.models import PluginInfo, ProbeResult, SetWorkspacePluginInput, WorkspaceSummary

from uniloom_server.deps import AppCtxDep

router = APIRouter(tags=["plugins"])


@router.get("/plugins")
async def list_plugins(ctx: AppCtxDep) -> list[PluginInfo]:
    """Lists all discovered and registered UniLoom plugins."""
    return ctx.plugins.list_plugins()


@router.post("/workspaces/{workspace_id}/plugins/probe")
async def probe_workspace_plugins(workspace_id: str, ctx: AppCtxDep) -> list[ProbeResult]:
    """Probes mounted workspace directories across all registered plugins."""
    return await ctx.plugins.probe_workspace(workspace_id)


@router.put("/workspaces/{workspace_id}/plugins/bind")
async def set_workspace_plugin(
    workspace_id: str,
    body: SetWorkspacePluginInput,
    ctx: AppCtxDep,
) -> WorkspaceSummary:
    """Binds a plugin ID to an open workspace, or unbinds it back to built-in mode when `plugin_id` is `None`."""
    return await ctx.plugins.set_workspace_plugin(workspace_id, body)
