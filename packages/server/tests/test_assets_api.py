# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""End-to-end HTTP REST and SSE tests for plugins, indexing, assets, previews, and exports."""

from pathlib import Path

from conftest import wait_for_job_via_events
from fastapi import FastAPI
from httpx import AsyncClient
from uniloom_core.errors import ErrorCode
from uniloom_core.models import ProbeResult
from uniloom_core.unity import DefaultUnityHandler


class _ApiStubPlugin(DefaultUnityHandler):
    plugin_id = "stub-game"
    display_name = "Stub Game"
    version = "0.1.0"

    def probe(self, workspace_root: Path, mount_roots: list[Path]) -> ProbeResult:
        return ProbeResult(plugin_id=self.plugin_id, matched=True, score=0.95, reason="API stub match")


async def _open_base_workspace(client: AsyncClient, ws_dir: Path, base_bundles: Path) -> str:
    resp = await client.post(
        "/api/v1/workspaces/open",
        json={"workspace_dir": str(ws_dir), "mounts": [{"path": str(base_bundles), "priority": 0}]},
    )
    assert resp.status_code == 200
    return str(resp.json()["id"])


async def test_api_v1_plugins_probe_and_bind(
    server_app: FastAPI,
    async_client: AsyncClient,
    tmp_path: Path,
    unity_base_bundles: Path,
) -> None:
    ws_id = await _open_base_workspace(async_client, tmp_path / "ws_plugins", unity_base_bundles)

    bad_bind = await async_client.put(
        f"/api/v1/workspaces/{ws_id}/plugins/bind",
        json={"plugin_id": "nonexistent"},
    )
    assert bad_bind.status_code == 404
    assert bad_bind.json()["code"] == ErrorCode.PLUGIN_NOT_FOUND.value

    server_app.state.app_context.plugin_registry.register(_ApiStubPlugin())
    plugins_resp = await async_client.get("/api/v1/plugins")
    assert plugins_resp.status_code == 200
    assert [p["plugin_id"] for p in plugins_resp.json()] == ["stub-game"]

    probe_resp = await async_client.post(f"/api/v1/workspaces/{ws_id}/plugins/probe")
    assert probe_resp.status_code == 200
    assert probe_resp.json()[0]["plugin_id"] == "stub-game"
    assert probe_resp.json()[0]["matched"] is True

    ok_bind = await async_client.put(
        f"/api/v1/workspaces/{ws_id}/plugins/bind",
        json={"plugin_id": "stub-game"},
    )
    assert ok_bind.status_code == 200
    assert ok_bind.json()["plugin_id"] == "stub-game"

    unbind = await async_client.put(
        f"/api/v1/workspaces/{ws_id}/plugins/bind",
        json={"plugin_id": None},
    )
    assert unbind.status_code == 200
    assert unbind.json()["plugin_id"] is None


async def test_api_v1_standalone_index_containers_objects_and_dependencies(
    server_app: FastAPI,
    async_client: AsyncClient,
    tmp_path: Path,
    unity_base_bundles: Path,
) -> None:
    ws_id = await _open_base_workspace(async_client, tmp_path / "ws_idx", unity_base_bundles)

    # Scan without auto_index, then invoke standalone POST /snapshots/index.
    scan_resp = await async_client.post(f"/api/v1/workspaces/{ws_id}/snapshots/scan", json={"label": "api-base"})
    assert scan_resp.status_code == 202
    scan_job = await wait_for_job_via_events(server_app, scan_resp.json()["job_id"])
    assert scan_job["status"] == "completed"
    assert scan_job["workspace_id"] == ws_id
    snap_id = scan_job["result"]["snapshot_id"]

    idx_resp = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/snapshots/index",
        json={"snapshot_id": snap_id},
    )
    assert idx_resp.status_code == 202
    idx_job = await wait_for_job_via_events(server_app, idx_resp.json()["job_id"])
    assert idx_job["status"] == "completed"
    assert idx_job["workspace_id"] == ws_id
    assert idx_job["result"]["indexed_containers"] == 4

    containers_resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/containers")
    assert containers_resp.status_code == 200
    assert containers_resp.json()["total"] == 4

    filtered_containers = await async_client.get(
        f"/api/v1/workspaces/{ws_id}/containers",
        params={"query": "shared_tex"},
    )
    assert filtered_containers.status_code == 200
    assert filtered_containers.json()["total"] == 1
    shared_container_id = filtered_containers.json()["items"][0]["id"]

    classes_resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/objects/classes")
    assert classes_resp.status_code == 200
    class_counts = {item["class_name"]: item["count"] for item in classes_resp.json()}
    assert class_counts["Material"] == 1
    assert class_counts["Texture2D"] >= 1

    scoped_classes = await async_client.get(
        f"/api/v1/workspaces/{ws_id}/objects/classes",
        params={"container_id": shared_container_id},
    )
    assert scoped_classes.status_code == 200
    scoped_names = {item["class_name"] for item in scoped_classes.json()}
    assert "Texture2D" in scoped_names
    assert "Material" not in scoped_names

    objects_resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/objects", params={"class_name": "Material"})
    assert objects_resp.status_code == 200
    assert objects_resp.json()["total"] == 1
    mat_id = objects_resp.json()["items"][0]["id"]

    deps_resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/objects/{mat_id}/dependencies")
    assert deps_resp.status_code == 200
    assert any(edge["target_vpath"] == "shared_tex.ab" for edge in deps_resp.json()["outgoing"])

    missing_snap = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/snapshots/index",
        json={"snapshot_id": "snap-missing"},
    )
    assert missing_snap.status_code == 404
    assert missing_snap.json()["code"] == ErrorCode.SNAPSHOT_NOT_FOUND.value


async def test_api_v1_preview_openapi_and_batch_export(
    server_app: FastAPI,
    async_client: AsyncClient,
    tmp_path: Path,
    unity_base_bundles: Path,
) -> None:
    openapi = (await async_client.get("/openapi.json")).json()
    preview_schema = openapi["paths"]["/api/v1/workspaces/{workspace_id}/assets/{asset_id}/preview"]["get"]
    assert "application/json" not in preview_schema["responses"]["200"].get("content", {})

    ws_id = await _open_base_workspace(async_client, tmp_path / "ws_media", unity_base_bundles)
    scan_resp = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/snapshots/scan",
        json={"label": "api-media", "auto_index": True},
    )
    assert scan_resp.status_code == 202
    assert (await wait_for_job_via_events(server_app, scan_resp.json()["job_id"]))["status"] == "completed"

    assets_resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/assets", params={"query": "checker"})
    assert assets_resp.status_code == 200
    assert assets_resp.json()["total"] == 1
    img_asset_id = assets_resp.json()["items"][0]["id"]

    detail_resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/assets/{img_asset_id}")
    assert detail_resp.status_code == 200
    assert len(detail_resp.json()["members"]) == 1
    assert detail_resp.json()["members"][0]["role"] == "primary"

    preview_resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/assets/{img_asset_id}/preview")
    assert preview_resp.status_code == 200
    assert preview_resp.headers["content-type"] == "image/png"
    assert "filename*=UTF-8''checker_rgba.png" in preview_resp.headers["content-disposition"]
    assert preview_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

    missing_asset = await async_client.get(f"/api/v1/workspaces/{ws_id}/assets/999999/preview")
    assert missing_asset.status_code == 404
    assert missing_asset.json()["code"] == ErrorCode.ASSET_NOT_FOUND.value

    mesh_resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/assets", params={"asset_type": "mesh"})
    assert mesh_resp.status_code == 200
    assert mesh_resp.json()["total"] == 1
    mesh_preview = await async_client.get(
        f"/api/v1/workspaces/{ws_id}/assets/{mesh_resp.json()['items'][0]['id']}/preview"
    )
    assert mesh_preview.status_code == 415
    assert mesh_preview.json()["code"] == ErrorCode.PREVIEW_UNSUPPORTED.value

    bad_exp = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/exports",
        json={"output_dir": str(unity_base_bundles)},
    )
    assert bad_exp.status_code == 400
    assert bad_exp.json()["code"] == ErrorCode.EXPORT_INVALID_PATH.value

    out_dir = tmp_path / "api_export"
    exp_resp = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/exports",
        json={"output_dir": str(out_dir), "asset_ids": [img_asset_id]},
    )
    assert exp_resp.status_code == 202
    exp_job = await wait_for_job_via_events(server_app, exp_resp.json()["job_id"])
    assert exp_job["status"] == "completed"
    assert exp_job["workspace_id"] == ws_id
    assert exp_job["result"]["exported_files"] == 1
    assert (out_dir / "image" / "checker_rgba.png").is_file()
