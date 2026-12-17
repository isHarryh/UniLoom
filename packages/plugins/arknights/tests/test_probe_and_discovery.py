# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Tests for entry-point discovery and directory probing of the Arknights plugin."""

from __future__ import annotations

import json
from pathlib import Path

from uniloom_core.plugins.registry import PluginRegistry
from uniloom_plugin_arknights import ArknightsPlugin


def test_entry_point_discovery_loads_arknights() -> None:
    registry = PluginRegistry()
    discovered = registry.discover()
    plugin_ids = [item.plugin_id for item in discovered]
    assert "arknights" in plugin_ids

    plugin = registry.get("arknights")
    assert isinstance(plugin, ArknightsPlugin)


def test_probe_matches_manifest_and_ab_bundles(tmp_path: Path) -> None:
    plugin = ArknightsPlugin()

    valid_mount = tmp_path / "ak_base"
    (valid_mount / "chararts").mkdir(parents=True)
    (valid_mount / "hot_update_list.json").write_text(
        json.dumps({"versionId": "26-11-19-10-33-18-37319694", "abInfos": [{"name": "chararts/test.ab"}]}),
        encoding="utf-8",
    )
    (valid_mount / "chararts" / "test.ab").write_bytes(b"UnityFS\x00")

    res_full = plugin.probe(tmp_path, [valid_mount])
    assert res_full.plugin_id == "arknights"
    assert res_full.matched is True
    assert res_full.score == 0.95
    assert "26-11-19-10-33-18-37319694" in res_full.reason

    # Manifest-only mount still matches with a lower confidence score.
    manifest_only = tmp_path / "ak_manifest_only"
    manifest_only.mkdir()
    (manifest_only / "hot_update_list.json").write_text(
        json.dumps({"versionId": "26-11-19-00-00-00", "abInfos": []}),
        encoding="utf-8",
    )
    res_manifest_only = plugin.probe(tmp_path, [manifest_only])
    assert res_manifest_only.matched is True
    assert res_manifest_only.score == 0.80

    # Generic Unity directory with .ab files but no hot_update_list.json must not match.
    generic_mount = tmp_path / "generic_unity"
    generic_mount.mkdir()
    (generic_mount / "sample.ab").write_bytes(b"UnityFS\x00")
    res_generic = plugin.probe(tmp_path, [generic_mount])
    assert res_generic.matched is False
    assert res_generic.score == 0.0

    # Invalid JSON manifest must not match.
    bad_manifest = tmp_path / "bad_manifest"
    bad_manifest.mkdir()
    (bad_manifest / "hot_update_list.json").write_text("{not valid json", encoding="utf-8")
    assert plugin.probe(tmp_path, [bad_manifest]).matched is False

    # Missing or unreadable mount alongside a valid mount must not break probing.
    missing_mount = tmp_path / "does_not_exist"
    res_mixed = plugin.probe(tmp_path, [missing_mount, valid_mount])
    assert res_mixed.matched is True
    assert res_mixed.score == 0.95
