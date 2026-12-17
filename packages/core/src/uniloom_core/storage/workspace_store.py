# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Self-contained `.uniloom/` workspace directory and configuration store."""

from __future__ import annotations

import os
import threading
import tomllib
import uuid
from datetime import UTC, datetime
from pathlib import Path

import tomli_w
from loguru import logger
from pydantic import ValidationError

from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models.workspace import AddMountInput, MountConfig, WorkspaceConfig
from uniloom_core.paths import normalize_mount_point

UNILOOM_DIR_NAME = ".uniloom"
WORKSPACE_CONFIG_FILE = "workspace.toml"
WORKSPACE_DB_FILE = "workspace.db"


class WorkspaceStore:
    """Manages `<workspace-dir>/.uniloom/` layout, `workspace.toml`, and mount validation."""

    def __init__(self, workspace_dir: Path, config: WorkspaceConfig) -> None:
        self._workspace_dir = workspace_dir.resolve()
        self._config = config
        self._lock = threading.RLock()

    @property
    def workspace_dir(self) -> Path:
        """Returns the resolved workspace root directory."""
        return self._workspace_dir

    @property
    def metadata_dir(self) -> Path:
        """Returns the `.uniloom/` metadata directory path."""
        return self._workspace_dir / UNILOOM_DIR_NAME

    @property
    def config_path(self) -> Path:
        """Returns the `workspace.toml` file path."""
        return self.metadata_dir / WORKSPACE_CONFIG_FILE

    @property
    def db_path(self) -> Path:
        """Returns the SQLite database file path."""
        return self.metadata_dir / WORKSPACE_DB_FILE

    @property
    def config(self) -> WorkspaceConfig:
        """Returns a snapshot of the current workspace configuration."""
        with self._lock:
            return self._config.model_copy(deep=True)

    @classmethod
    def open_or_create(
        cls,
        workspace_dir: str | Path,
        *,
        name: str | None = None,
        create_if_missing: bool = True,
        mount_self: bool = False,
        initial_mounts: list[AddMountInput] | None = None,
    ) -> WorkspaceStore:
        """Opens an existing workspace or initializes a new `.uniloom/` layout."""
        raw_str = str(workspace_dir)
        if not raw_str.strip():
            raise UniLoomError(ErrorCode.WORKSPACE_INVALID_PATH, "Workspace directory path must not be empty")

        root = Path(raw_str).expanduser()
        if root.exists():
            if not root.is_dir():
                raise UniLoomError(
                    ErrorCode.WORKSPACE_INVALID_PATH,
                    f"Workspace path is not a directory: {root}",
                    details={"path": str(root)},
                )
        else:
            if not create_if_missing:
                raise UniLoomError(
                    ErrorCode.WORKSPACE_NOT_FOUND,
                    f"Workspace directory does not exist: {root}",
                    details={"path": str(root)},
                )
            root.mkdir(parents=True, exist_ok=True)

        root = root.resolve()
        meta_dir = root / UNILOOM_DIR_NAME
        config_path = meta_dir / WORKSPACE_CONFIG_FILE
        is_new = not config_path.exists()

        if is_new:
            if not create_if_missing:
                raise UniLoomError(
                    ErrorCode.WORKSPACE_NOT_FOUND,
                    f"Directory is not an initialized UniLoom workspace: {root}",
                    details={"path": str(root)},
                )
            meta_dir.mkdir(parents=True, exist_ok=True)
            config = WorkspaceConfig(
                id=f"ws_{uuid.uuid4().hex[:12]}",
                name=name or root.name or "workspace",
                created_at=datetime.now(UTC),
                mounts=[],
            )
            store = cls(root, config)
            store.save_config()
            logger.info("Initialized new workspace '{}' at {}", config.id, root)
        else:
            try:
                config = WorkspaceConfig.model_validate(tomllib.loads(config_path.read_text(encoding="utf-8")))
            except (OSError, tomllib.TOMLDecodeError, ValidationError) as exc:
                raise UniLoomError(
                    ErrorCode.WORKSPACE_INVALID_PATH,
                    f"Invalid workspace configuration at {config_path}: {exc}",
                    details={"path": str(config_path)},
                ) from exc
            store = cls(root, config)
            logger.info("Loaded existing workspace '{}' from {}", config.id, root)

        store.apply_mounts(mount_self=mount_self, mounts=initial_mounts or [], ignore_duplicate=not is_new)
        return store

    def save_config(self) -> None:
        """Atomically writes `workspace.toml` inside `.uniloom/`."""
        with self._lock:
            payload = tomli_w.dumps(self._config.model_dump(mode="json", exclude_none=True))
            tmp_path = self.config_path.with_suffix(".toml.tmp")
            tmp_path.write_text(payload, encoding="utf-8")
            os.replace(tmp_path, self.config_path)

    def resolve_path(self, path_str: str) -> Path:
        """Resolves a relative or absolute path against the workspace root directory."""
        raw = Path(path_str).expanduser()
        return raw.resolve() if raw.is_absolute() else (self._workspace_dir / raw).resolve()

    def resolve_mount_path(self, mount: MountConfig) -> Path:
        """Resolves a mount's relative or absolute source path to an absolute Path."""
        return self.resolve_path(mount.path)

    def get_mount_roots(self) -> dict[str, Path]:
        """Returns a mapping of mount ID to resolved local directory path."""
        with self._lock:
            return {mount.id: self.resolve_mount_path(mount) for mount in self._config.mounts}

    def resolve_blob_path(
        self,
        mount_id: str | None,
        local_path: str | None,
        *,
        mount_roots: dict[str, Path] | None = None,
    ) -> Path | None:
        """Resolves a mounted `(mount_id, local_path)` pair to a local filesystem path."""
        if mount_id is None or local_path is None:
            return None
        roots = mount_roots if mount_roots is not None else self.get_mount_roots()
        root = roots.get(mount_id)
        return (root / local_path) if root is not None else None

    def apply_mounts(
        self,
        *,
        mount_self: bool = False,
        mounts: list[AddMountInput] | None = None,
        ignore_duplicate: bool = True,
    ) -> None:
        """Applies optional self-mount and explicit initial mounts to the workspace."""
        with self._lock:
            if mount_self:
                self.add_mount(AddMountInput(path=".", mount_point="", priority=0), ignore_duplicate=True)
            for mount_input in mounts or []:
                self.add_mount(mount_input, ignore_duplicate=ignore_duplicate)

    def add_mount(self, data: AddMountInput, *, ignore_duplicate: bool = False) -> MountConfig:
        """Validates and registers a read-only local directory mount."""
        if not data.path.strip():
            raise UniLoomError(ErrorCode.MOUNT_INVALID_PATH, "Mount path must not be empty")

        resolved = self.resolve_path(data.path)
        if not resolved.exists() or not resolved.is_dir():
            raise UniLoomError(
                ErrorCode.MOUNT_INVALID_PATH,
                f"Mount path does not exist or is not a directory: {data.path}",
                details={"path": data.path, "resolved": str(resolved)},
            )
        try:
            with os.scandir(resolved):
                pass
        except OSError as exc:
            raise UniLoomError(
                ErrorCode.MOUNT_INVALID_PATH,
                f"Mount directory is not readable: {data.path} ({exc})",
                details={"path": data.path, "resolved": str(resolved), "reason": str(exc)},
            ) from exc

        norm_mount_point = normalize_mount_point(data.mount_point)
        with self._lock:
            for existing in self._config.mounts:
                existing_mp = normalize_mount_point(existing.mount_point)
                if self.resolve_mount_path(existing) == resolved and existing_mp == norm_mount_point:
                    if ignore_duplicate:
                        return existing
                    raise UniLoomError(
                        ErrorCode.MOUNT_DUPLICATE,
                        f"Mount already exists for path '{resolved}' at mount point '{norm_mount_point}'",
                        details={"mount_id": existing.id, "path": str(resolved), "mount_point": norm_mount_point},
                    )

            stored_path = "." if resolved == self._workspace_dir else str(resolved)
            mount = MountConfig(
                id=f"mnt_{uuid.uuid4().hex[:8]}",
                path=stored_path,
                mount_point=norm_mount_point,
                priority=data.priority,
            )
            self._config.mounts.append(mount)
            self.save_config()
            logger.info("Added mount '{}' ({}) to workspace '{}'", mount.id, stored_path, self._config.id)
            return mount

    def remove_mount(self, mount_id: str) -> None:
        """Removes a mount by ID from workspace configuration."""
        with self._lock:
            remaining = [m for m in self._config.mounts if m.id != mount_id]
            if len(remaining) == len(self._config.mounts):
                raise UniLoomError(
                    ErrorCode.MOUNT_NOT_FOUND,
                    f"Mount not found: {mount_id}",
                    details={"mount_id": mount_id},
                )
            self._config.mounts = remaining
            self.save_config()
            logger.info("Removed mount '{}' from workspace '{}'", mount_id, self._config.id)

    def set_plugin_id(self, plugin_id: str | None) -> None:
        """Updates the bound plugin ID in `workspace.toml`, or clears it when `None`."""
        with self._lock:
            self._config.plugin_id = plugin_id
            self.save_config()
            if plugin_id is None:
                logger.info("Unbound plugin for workspace '{}' (using built-in Unity pipeline)", self._config.id)
            else:
                logger.info("Bound workspace '{}' to plugin '{}'", self._config.id, plugin_id)
