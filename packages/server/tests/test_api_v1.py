# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""End-to-end tests for UniLoom FastAPI workspace, VFS, and SSE endpoints."""

from pathlib import Path

from conftest import open_sse_stream, wait_for_job_via_events
from fastapi import FastAPI
from httpx import AsyncClient
from uniloom_core.errors import ErrorCode
from uniloom_server.app import ERROR_STATUS_MAP


def test_error_status_map_is_exhaustive() -> None:
    assert set(ERROR_STATUS_MAP.keys()) == set(ErrorCode)


async def test_api_v1_end_to_end_workspace_vfs_and_sse(
    server_app: FastAPI,
    async_client: AsyncClient,
    tmp_path: Path,
) -> None:
    repo_dir = tmp_path / "self_repo"
    (repo_dir / "assets" / "char").mkdir(parents=True)
    (repo_dir / "assets" / "char" / "texas.ab").write_bytes(b"texas-bundle")
    (repo_dir / "assets" / "bgm.ab").write_bytes(b"bgm-bundle")

    extra_dir = tmp_path / "extra_mount"
    extra_dir.mkdir()
    (extra_dir / "extra_item.ab").write_bytes(b"extra")

    async with open_sse_stream(server_app) as events:
        async for event_name, payload in events:
            assert event_name == "snapshot"
            assert payload["status"] == "ok"
            assert payload["jobs"] == []
            break

    open_resp = await async_client.post(
        "/api/v1/workspaces/open", json={"workspace_dir": str(repo_dir), "mount_self": True}
    )
    assert open_resp.status_code == 200
    ws_id = open_resp.json()["id"]
    assert [w["id"] for w in (await async_client.get("/api/v1/workspaces")).json()] == [ws_id]

    mount_resp = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/mounts",
        json={"path": str(extra_dir), "mount_point": "extra", "priority": 5},
    )
    assert mount_resp.status_code == 200
    mount_id = mount_resp.json()["id"]

    dup_resp = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/mounts",
        json={"path": str(extra_dir), "mount_point": "extra", "priority": 5},
    )
    assert dup_resp.status_code == 409
    assert dup_resp.json()["code"] == ErrorCode.MOUNT_DUPLICATE.value

    scan_resp = await async_client.post(f"/api/v1/workspaces/{ws_id}/snapshots/scan")
    assert scan_resp.status_code == 202
    job_id = scan_resp.json()["job_id"]

    scan_job = await wait_for_job_via_events(server_app, job_id)
    assert scan_job["status"] == "completed"
    assert scan_job["workspace_id"] == ws_id
    assert scan_job["result"]["file_count"] == 3

    jobs_resp = await async_client.get("/api/v1/jobs")
    assert jobs_resp.status_code == 200
    assert [j["id"] for j in jobs_resp.json()] == [job_id]

    list_resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/vfs/list")
    assert list_resp.status_code == 200
    assert [item["name"] for item in list_resp.json()["items"]] == ["assets", "extra"]

    tree_resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/vfs/tree", params={"path": "assets"})
    assert tree_resp.status_code == 200
    assert tree_resp.json() == [
        {"name": "char", "path": "assets/char", "has_subdirectories": False, "children_count": 1}
    ]

    search_resp = await async_client.get(
        f"/api/v1/workspaces/{ws_id}/vfs/search", params={"query": "texas", "field": "name"}
    )
    assert search_resp.status_code == 200
    assert search_resp.json()["total"] == 1
    assert search_resp.json()["items"][0]["path"] == "assets/char/texas.ab"

    assert (await async_client.delete(f"/api/v1/workspaces/{ws_id}/mounts/{mount_id}")).status_code == 200
    assert (await async_client.post("/api/v1/jobs/cleanup")).json()["removed"] == 1
    assert (await async_client.post(f"/api/v1/workspaces/{ws_id}/close")).status_code == 200
    assert (await async_client.get(f"/api/v1/workspaces/{ws_id}")).status_code == 404


async def test_api_v1_error_responses(async_client: AsyncClient, tmp_path: Path) -> None:
    file_not_dir = tmp_path / "plain.txt"
    file_not_dir.write_text("hi", encoding="utf-8")

    r1 = await async_client.post(
        "/api/v1/workspaces/open",
        json={"workspace_dir": str(tmp_path / "missing"), "create_if_missing": False},
    )
    assert r1.status_code == 404
    assert r1.json()["code"] == ErrorCode.WORKSPACE_NOT_FOUND.value

    r2 = await async_client.post("/api/v1/workspaces/open", json={"workspace_dir": str(file_not_dir)})
    assert r2.status_code == 400
    assert r2.json()["code"] == ErrorCode.WORKSPACE_INVALID_PATH.value

    r3 = await async_client.get("/api/v1/jobs/job_missing")
    assert r3.status_code == 404
    assert r3.json()["code"] == ErrorCode.JOB_NOT_FOUND.value
