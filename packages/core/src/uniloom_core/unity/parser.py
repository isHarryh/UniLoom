# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Lazy UnityFS container parser, text/MIME helpers, and technical PPtr dependency extractor."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import UnityPy
from loguru import logger
from UnityPy.helpers import TypeTreeHelper
from UnityPy.helpers.TypeTreeNode import TypeTreeNode

from uniloom_core.models.assets import ContainerStatus, ContainerType
from uniloom_core.plugins.protocols import (
    ParsedContainerResult,
    ParsedDependencyData,
    ParsedObjectData,
)

_UNITY_MAGICS = (b"UnityFS\x00", b"UnityWeb\x00", b"UnityRaw\x00")
_RAW_UTF8_SAMPLE_BYTES = 65536
_BINARY_CONTROL_RE = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_PREFIX_META_SPECS: dict[str, tuple[tuple[str, str], ...]] = {
    "Texture2D": (
        ("m_Width", "width"),
        ("m_Height", "height"),
        ("m_TextureFormat", "texture_format"),
    ),
    "AudioClip": (
        ("m_Channels", "channels"),
        ("m_Frequency", "frequency"),
        ("m_Length", "length"),
        ("m_CompressionFormat", "compression_format"),
    ),
}
_SCALAR_TYPETREE_TYPES: frozenset[str] = frozenset(TypeTreeHelper.FUNCTION_READ_MAP.keys())


class _MemoryOnlyEnvironment(UnityPy.Environment):
    """UnityPy Environment restricted strictly to already-loaded in-memory CABs."""

    def find_file(self, name: str, is_dependency: bool = True) -> Any:
        cab = self.get_cab(name)
        if cab is not None:
            return cab
        raise FileNotFoundError(f"External Unity CAB '{name}' is not present in memory")


def load_unity_bytes(data: bytes) -> UnityPy.Environment:
    """Loads a Unity container from bytes without allowing implicit host filesystem scans."""
    return _MemoryOnlyEnvironment(data, path="")


_PLAN_PPTR = object()
_PLAN_DYNAMIC = object()


class _SeqPlan:
    __slots__ = ("elem",)

    def __init__(self, elem: Any) -> None:
        self.elem = elem


class _PairPlan:
    __slots__ = ("first", "second")

    def __init__(self, first: Any, second: Any) -> None:
        self.first = first
        self.second = second


def _compile_pptr_plan(node: TypeTreeNode) -> Any:
    m_type = node.m_Type
    if m_type in _SCALAR_TYPETREE_TYPES:
        return None
    if m_type in {"ReferencedObject", "ReferencedObjectData"}:
        return _PLAN_DYNAMIC

    children = node.m_Children
    if m_type == "pair":
        if len(children) != 2:
            return None
        first_plan = _compile_pptr_plan(children[0])
        second_plan = _compile_pptr_plan(children[1])
        if first_plan is None and second_plan is None:
            return None
        return _PairPlan(first_plan, second_plan)

    if children and children[0].m_Type == "Array":
        arr_children = children[0].m_Children
        if len(arr_children) < 2:
            return None
        elem_plan = _compile_pptr_plan(arr_children[1])
        return _SeqPlan(elem_plan) if elem_plan is not None else None

    if len(children) <= 3 and {"m_FileID", "m_PathID"} <= {child.m_Name for child in children}:
        return _PLAN_PPTR

    entries: list[tuple[str, str | None, Any]] = []
    for child in children:
        child_plan = _compile_pptr_plan(child)
        if child_plan is not None:
            child_rel = child.m_Name if child.m_Name.startswith("m_") else None
            entries.append((child.m_Name, child_rel, child_plan))
    return tuple(entries) if entries else None


def is_unity_container(data: bytes) -> bool:
    """Returns True if the payload starts with a standard Unity archive header."""
    return data.startswith(_UNITY_MAGICS)


def normalize_cab_name(raw_name: str | None) -> str:
    """Normalizes a Unity SerializedFile / external CAB identifier to lowercase basename."""
    if not raw_name:
        return ""
    return raw_name.replace("\\", "/").rsplit("/", 1)[-1].lower()


def decode_text_bytes(raw_script: Any) -> bytes:
    """Recovers exact raw bytes from UnityPy `TextAsset.m_Script` using `surrogateescape`."""
    if isinstance(raw_script, bytes):
        return raw_script
    if isinstance(raw_script, str):
        return raw_script.encode("utf-8", "surrogateescape")
    return b""


def _decode_utf8_prefix(data: bytes, *, is_truncated: bool = False) -> str | None:
    sample = data[:_RAW_UTF8_SAMPLE_BYTES]
    if _BINARY_CONTROL_RE.search(sample):
        return None
    # Trim up to 3 trailing continuation/lead bytes when slicing mid-character.
    if is_truncated or len(data) > _RAW_UTF8_SAMPLE_BYTES:
        for trim in range(4):
            chunk = sample[: len(sample) - trim] if trim else sample
            try:
                return chunk.decode("utf-8")
            except UnicodeDecodeError:
                continue
        return None
    try:
        return sample.decode("utf-8")
    except UnicodeDecodeError:
        return None


def infer_text_mime(raw_bytes: bytes, ext_hint: str, *, is_truncated: bool = False) -> tuple[str, str, bool]:
    """Classifies text vs binary bytes and returns `(mime_type, extension, is_utf8)`."""
    text = _decode_utf8_prefix(raw_bytes, is_truncated=is_truncated)
    if text is None:
        return "application/octet-stream", ext_hint or ".bytes", False

    if ext_hint == ".json":
        return "application/json", ".json", True
    if not is_truncated and len(raw_bytes) <= _RAW_UTF8_SAMPLE_BYTES:
        stripped = text.lstrip()
        if stripped.startswith(("{", "[")):
            try:
                json.loads(text)
            except json.JSONDecodeError:
                pass
            else:
                return "application/json", ".json", True
    return "text/plain; charset=utf-8", ext_hint or ".txt", True


def _resolve_pptr(
    node: Any,
    *,
    source_cab: str,
    externals: list[str],
) -> tuple[str, int] | None:
    if not isinstance(node, dict):
        return None
    raw_file_id = node.get("m_FileID")
    raw_path_id = node.get("m_PathID")
    if (
        isinstance(raw_file_id, bool)
        or isinstance(raw_path_id, bool)
        or not isinstance(raw_file_id, int)
        or not isinstance(raw_path_id, int)
        or raw_path_id == 0
    ):
        return None
    if raw_file_id == 0:
        target_cab = source_cab
    elif 1 <= raw_file_id <= len(externals):
        target_cab = externals[raw_file_id - 1]
    else:
        return None
    return (target_cab, raw_path_id) if target_cab else None


def _extract_material_tex_envs(
    tree: dict[str, Any],
    *,
    source_cab: str,
    externals: list[str],
) -> dict[str, dict[str, Any]]:
    saved_props = tree.get("m_SavedProperties")
    raw_envs = saved_props.get("m_TexEnvs") if isinstance(saved_props, dict) else None
    if not isinstance(raw_envs, (list, tuple)):
        return {}
    tex_envs: dict[str, dict[str, Any]] = {}
    for entry in raw_envs:
        if isinstance(entry, (list, tuple)) and len(entry) == 2:
            prop_name, env_val = entry
        elif isinstance(entry, dict):
            prop_name, env_val = entry.get("first"), entry.get("second")
        else:
            continue
        if isinstance(prop_name, str) and prop_name and isinstance(env_val, dict):
            resolved = _resolve_pptr(env_val.get("m_Texture"), source_cab=source_cab, externals=externals)
            if resolved is not None:
                tex_envs[prop_name] = {"cab_name": resolved[0], "path_id": resolved[1]}
    return tex_envs


def _extract_sprite_texture_refs(
    tree: dict[str, Any],
    *,
    source_cab: str,
    externals: list[str],
) -> dict[str, dict[str, Any]]:
    rd = tree.get("m_RD")
    if not isinstance(rd, dict):
        return {}
    refs: dict[str, dict[str, Any]] = {}
    for src_key, dst_key in (("texture", "texture"), ("alphaTexture", "alpha_texture")):
        resolved = _resolve_pptr(rd.get(src_key), source_cab=source_cab, externals=externals)
        if resolved is not None:
            refs[dst_key] = {"cab_name": resolved[0], "path_id": resolved[1]}
    return refs


def _extract_pptr_edges(
    tree: Any,
    *,
    source_cab: str,
    source_path_id: int,
    externals: list[str],
    plan: Any = _PLAN_DYNAMIC,
) -> set[tuple[str, int, str]]:
    out: set[tuple[str, int, str]] = set()

    def _record(node: Any, relation: str) -> None:
        resolved = _resolve_pptr(node, source_cab=source_cab, externals=externals)
        if resolved is not None:
            target_cab, raw_path_id = resolved
            if not (target_cab == source_cab and raw_path_id == source_path_id):
                out.add((target_cab, raw_path_id, relation))

    def _walk_dynamic(node: Any, relation: str) -> None:
        if isinstance(node, dict):
            if "m_FileID" in node and "m_PathID" in node and len(node) <= 3:
                _record(node, relation)
                return
            for key, value in node.items():
                _walk_dynamic(value, key if isinstance(key, str) and key.startswith("m_") else relation)
        elif isinstance(node, (list, tuple)):
            for item in node:
                _walk_dynamic(item, relation)

    def _walk_plan(value: Any, cur_plan: Any, relation: str) -> None:
        if cur_plan is _PLAN_PPTR:
            _record(value, relation)
        elif isinstance(cur_plan, tuple):
            if isinstance(value, dict):
                for key, child_rel, child_plan in cur_plan:
                    child_val = value.get(key)
                    if child_val is not None:
                        _walk_plan(child_val, child_plan, child_rel if child_rel is not None else relation)
        elif isinstance(cur_plan, _SeqPlan):
            if isinstance(value, (list, tuple)):
                elem_plan = cur_plan.elem
                for item in value:
                    _walk_plan(item, elem_plan, relation)
        elif isinstance(cur_plan, _PairPlan):
            if isinstance(value, (list, tuple)) and len(value) == 2:
                if cur_plan.first is not None:
                    _walk_plan(value[0], cur_plan.first, relation)
                if cur_plan.second is not None:
                    _walk_plan(value[1], cur_plan.second, relation)
        elif cur_plan is _PLAN_DYNAMIC:
            _walk_dynamic(value, relation)

    _walk_plan(tree, plan, "pptr")
    return out


def _build_container_path_map(env: UnityPy.Environment) -> dict[tuple[str, int], str]:
    mapping: dict[tuple[str, int], str] = {}
    for assets_file in env.assets:
        container_entries = assets_file.container.container
        if not container_entries:
            continue
        cab_name = normalize_cab_name(assets_file.name)
        for container_path, asset_info in container_entries:
            pptr = asset_info.asset
            if pptr.m_FileID != 0:
                continue
            target_af = pptr.assetsfile
            target_cab = (
                cab_name if target_af is None or target_af is assets_file else normalize_cab_name(target_af.name)
            )
            if target_cab:
                mapping[(target_cab, int(pptr.m_PathID))] = str(container_path)
    return mapping


def _text_metadata(sample_bytes: bytes, container_path: str | None, *, total_bytes: int) -> dict[str, Any]:
    ext_hint = Path(container_path or "").suffix.lower()
    mime, ext, is_utf8 = infer_text_mime(
        sample_bytes,
        ext_hint,
        is_truncated=total_bytes > _RAW_UTF8_SAMPLE_BYTES,
    )
    return {"script_bytes": total_bytes, "is_utf8": is_utf8, "mime_type": mime, "extension": ext}


def _safe_read_typetree(reader: Any, vpath: str, class_name: str, path_id: int) -> dict[str, Any] | None:
    try:
        raw_tree = reader.read_typetree()
        return raw_tree if isinstance(raw_tree, dict) else None
    except Exception as exc:
        logger.debug("Skipping typetree for '{}' ({} {}): {}", vpath, class_name, path_id, exc)
        return None


def _read_typetree_prefix(reader: Any, node: TypeTreeNode, field_names: frozenset[str]) -> dict[str, Any] | None:
    children = node.m_Children
    matched_indices = [idx for idx, child in enumerate(children) if child.m_Name in field_names]
    if not matched_indices:
        return None
    prefix = TypeTreeNode(
        node.m_Level,
        node.m_Type,
        node.m_Name,
        node.m_ByteSize,
        node.m_Version,
        children[: max(matched_indices) + 1],
    )
    raw = reader.parse_as_dict(prefix, check_read=False)
    return raw if isinstance(raw, dict) else None


def _read_text_asset_head(
    reader: Any,
    node: TypeTreeNode,
    container_path: str | None,
) -> tuple[str | None, dict[str, Any]] | None:
    if [c.m_Name for c in node.m_Children[:2]] != ["m_Name", "m_Script"]:
        return None
    try:
        reader.reset()
        bin_reader = reader.reader
        obj_name = bin_reader.read_aligned_string()
        script_len = int(bin_reader.read_int())
        if script_len < 0 or script_len > reader.byte_size:
            return None
        sample = bin_reader.read_bytes(min(script_len, _RAW_UTF8_SAMPLE_BYTES))
    except Exception:
        return None
    return (obj_name or None), _text_metadata(sample, container_path, total_bytes=script_len)


def _parse_raw_file(vpath: str, data: bytes) -> ParsedContainerResult:
    name = Path(vpath).name or "file"
    ext_hint = Path(vpath).suffix.lower()
    mime, ext, is_utf8 = infer_text_mime(data, ext_hint)

    obj = ParsedObjectData(
        cab_name="",
        path_id=1,
        class_name="RawFile",
        name=name,
        container_path=vpath,
        byte_size=len(data),
        metadata={"is_utf8": is_utf8, "extension": ext, "mime_type": mime},
    )
    return ParsedContainerResult(
        container_type=ContainerType.RAW_FILE,
        status=ContainerStatus.OK,
        metadata={"byte_size": len(data)},
        objects=[obj],
        dependencies=[],
    )


def parse_unity_or_raw_container(vpath: str, data: bytes) -> ParsedContainerResult:
    """Parses a UnityFS bundle lazily or falls back to a raw file container for non-Unity inputs."""
    if not is_unity_container(data):
        return _parse_raw_file(vpath, data)

    try:
        env = load_unity_bytes(data)
        readers = list(env.objects)
    except Exception as exc:
        return ParsedContainerResult(
            container_type=ContainerType.UNITY_AB,
            status=ContainerStatus.FAILED,
            error_message=f"{type(exc).__name__}: {exc}",
        )

    if not readers and not env.assets:
        return ParsedContainerResult(
            container_type=ContainerType.UNITY_AB,
            status=ContainerStatus.FAILED,
            error_message="Truncated or empty Unity container",
        )

    container_paths = _build_container_path_map(env)
    unity_versions: set[str] = set()
    cab_names: set[str] = set()
    externals_cache: dict[int, list[str]] = {}
    pptr_plan_cache: dict[int, tuple[TypeTreeNode, Any]] = {}
    parsed_objects: list[ParsedObjectData] = []
    parsed_deps: list[ParsedDependencyData] = []
    seen_object_keys: set[tuple[str, int]] = set()

    for reader in readers:
        if reader.byte_size == 0:
            continue

        assets_file = reader.assets_file
        cab_name = normalize_cab_name(assets_file.name if assets_file is not None else None)
        if cab_name:
            cab_names.add(cab_name)

        if assets_file is not None and assets_file.unity_version:
            unity_versions.add(str(assets_file.unity_version))

        path_id = int(reader.path_id)
        if (cab_name, path_id) in seen_object_keys:
            continue
        seen_object_keys.add((cab_name, path_id))

        class_name = reader.type.name
        cpath = container_paths.get((cab_name, path_id))

        node: TypeTreeNode | None = None
        try:
            node = reader._get_typetree_node()
        except Exception as exc:
            logger.debug("Skipping typetree node for '{}' ({} {}): {}", vpath, class_name, path_id, exc)

        tree: dict[str, Any] | None = None
        tree_name: Any = None
        metadata: dict[str, Any] = {}
        pptr_plan: Any = None

        if class_name == "TextAsset" and node is not None:
            text_head = _read_text_asset_head(reader, node, cpath)
            if text_head is not None:
                tree_name, metadata = text_head
            else:
                tree = _safe_read_typetree(reader, vpath, class_name, path_id)
                if tree is not None:
                    tree_name = tree.get("m_Name")
                    raw_script = tree.get("m_Script")
                    if isinstance(raw_script, (str, bytes)):
                        raw_bytes = decode_text_bytes(raw_script)
                        metadata = _text_metadata(raw_bytes, cpath, total_bytes=len(raw_bytes))
        elif class_name in _PREFIX_META_SPECS and node is not None:
            specs = _PREFIX_META_SPECS[class_name]
            fields = frozenset({"m_Name", *(src for src, _ in specs)})
            try:
                prefix_tree = _read_typetree_prefix(reader, node, fields)
            except Exception as exc:
                logger.debug("Skipping prefix typetree for '{}' ({} {}): {}", vpath, class_name, path_id, exc)
                prefix_tree = None
            if prefix_tree is not None:
                tree_name = prefix_tree.get("m_Name")
                metadata = {dst: prefix_tree[src] for src, dst in specs if src in prefix_tree}
        elif node is not None:
            node_key = id(node)
            cached_plan = pptr_plan_cache.get(node_key)
            if cached_plan is None:
                pptr_plan = _compile_pptr_plan(node)
                pptr_plan_cache[node_key] = (node, pptr_plan)
            else:
                pptr_plan = cached_plan[1]
            if pptr_plan is not None:
                tree = _safe_read_typetree(reader, vpath, class_name, path_id)
                if tree is not None:
                    tree_name = tree.get("m_Name")

        if isinstance(tree_name, str) and tree_name:
            obj_name = tree_name
        else:
            peeked = ""
            try:
                peeked = reader.peek_name() or ""
            except Exception as exc:
                logger.debug("Skipping peek_name for '{}' ({} {}): {}", vpath, class_name, path_id, exc)
            if peeked:
                obj_name = peeked
            elif cpath:
                obj_name = Path(cpath).stem
            else:
                obj_name = f"{class_name}_{path_id}"

        if tree is not None and assets_file is not None:
            af_key = id(assets_file)
            externals = externals_cache.get(af_key)
            if externals is None:
                externals = [normalize_cab_name(ext.path) for ext in assets_file.externals]
                externals_cache[af_key] = externals
            if class_name == "Material":
                tex_envs = _extract_material_tex_envs(tree, source_cab=cab_name, externals=externals)
                if tex_envs:
                    metadata["tex_envs"] = tex_envs
            elif class_name == "Sprite":
                sprite_refs = _extract_sprite_texture_refs(tree, source_cab=cab_name, externals=externals)
                if sprite_refs:
                    metadata.update(sprite_refs)

            if pptr_plan is not None:
                edges = _extract_pptr_edges(
                    tree,
                    source_cab=cab_name,
                    source_path_id=path_id,
                    externals=externals,
                    plan=pptr_plan,
                )
                for target_cab, target_pid, relation in sorted(edges):
                    parsed_deps.append(
                        ParsedDependencyData(
                            source_cab_name=cab_name,
                            source_path_id=path_id,
                            target_cab_name=target_cab,
                            target_path_id=target_pid,
                            relation=relation,
                        )
                    )

        parsed_objects.append(
            ParsedObjectData(
                cab_name=cab_name,
                path_id=path_id,
                class_name=class_name,
                name=obj_name,
                container_path=cpath,
                byte_size=int(reader.byte_size),
                metadata=metadata,
            )
        )

    container_meta: dict[str, Any] = {
        "cab_names": sorted(cab_names),
        "unity_versions": sorted(unity_versions),
    }
    if len(unity_versions) == 1:
        container_meta["unity_version"] = next(iter(unity_versions))

    return ParsedContainerResult(
        container_type=ContainerType.UNITY_AB,
        status=ContainerStatus.OK,
        metadata=container_meta,
        objects=parsed_objects,
        dependencies=parsed_deps,
    )
