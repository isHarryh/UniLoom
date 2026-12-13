-- Copyright (c) 2024-2026, Harry Huang
-- @ BSD 3-Clause License
-- Migration 0002: Add snapshot index metadata, containers, asset objects, dependencies, and logical asset tables.

ALTER TABLE snapshots ADD COLUMN indexed_plugin_id TEXT;
ALTER TABLE snapshots ADD COLUMN indexed_at TEXT;

CREATE TABLE IF NOT EXISTS containers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content_sha256 TEXT NOT NULL,
    plugin_id TEXT NOT NULL DEFAULT '',
    container_type TEXT NOT NULL CHECK (container_type IN ('unity_ab', 'raw_file', 'unknown')),
    status TEXT NOT NULL CHECK (status IN ('ok', 'failed')),
    error_message TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    indexed_at TEXT NOT NULL,
    UNIQUE (content_sha256, plugin_id)
);

CREATE TABLE IF NOT EXISTS snapshot_containers (
    snapshot_id TEXT NOT NULL REFERENCES snapshots (id) ON DELETE CASCADE,
    virtual_file_id INTEGER NOT NULL REFERENCES virtual_files (id) ON DELETE CASCADE,
    container_id INTEGER NOT NULL REFERENCES containers (id) ON DELETE CASCADE,
    PRIMARY KEY (snapshot_id, virtual_file_id)
);

CREATE INDEX IF NOT EXISTS idx_snapshot_containers_container
    ON snapshot_containers (snapshot_id, container_id);

CREATE TABLE IF NOT EXISTS asset_objects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    container_id INTEGER NOT NULL REFERENCES containers (id) ON DELETE CASCADE,
    cab_name TEXT NOT NULL DEFAULT '',
    path_id INTEGER NOT NULL,
    class_name TEXT NOT NULL,
    name TEXT NOT NULL,
    container_path TEXT,
    byte_size INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE (container_id, cab_name, path_id)
);

CREATE INDEX IF NOT EXISTS idx_asset_objects_class
    ON asset_objects (class_name);

CREATE INDEX IF NOT EXISTS idx_asset_objects_cab_pathid
    ON asset_objects (cab_name, path_id);

CREATE TABLE IF NOT EXISTS asset_dependencies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_object_id INTEGER NOT NULL REFERENCES asset_objects (id) ON DELETE CASCADE,
    target_cab_name TEXT NOT NULL,
    target_path_id INTEGER NOT NULL,
    relation TEXT NOT NULL DEFAULT 'pptr',
    UNIQUE (source_object_id, target_cab_name, target_path_id, relation)
);

CREATE INDEX IF NOT EXISTS idx_asset_dependencies_target
    ON asset_dependencies (target_cab_name, target_path_id);

CREATE TABLE IF NOT EXISTS logical_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id TEXT NOT NULL REFERENCES snapshots (id) ON DELETE CASCADE,
    plugin_id TEXT NOT NULL DEFAULT '',
    asset_key TEXT NOT NULL,
    asset_type TEXT NOT NULL CHECK (
        asset_type IN ('image', 'audio', 'text', 'binary', 'mesh', 'material', 'prefab', 'other')
    ),
    name TEXT NOT NULL,
    display_path TEXT NOT NULL,
    source_vpath TEXT NOT NULL,
    preview_mime TEXT,
    previewable INTEGER NOT NULL DEFAULT 0 CHECK (previewable IN (0, 1)),
    metadata_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE (snapshot_id, asset_key)
);

CREATE INDEX IF NOT EXISTS idx_logical_assets_snapshot_type
    ON logical_assets (snapshot_id, asset_type, display_path, id);

CREATE INDEX IF NOT EXISTS idx_logical_assets_snapshot_previewable
    ON logical_assets (snapshot_id, previewable);

CREATE TABLE IF NOT EXISTS logical_asset_members (
    logical_asset_id INTEGER NOT NULL REFERENCES logical_assets (id) ON DELETE CASCADE,
    object_id INTEGER NOT NULL REFERENCES asset_objects (id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'primary',
    PRIMARY KEY (logical_asset_id, object_id, role)
);

CREATE INDEX IF NOT EXISTS idx_logical_asset_members_object
    ON logical_asset_members (object_id);

CREATE VIRTUAL TABLE IF NOT EXISTS logical_assets_fts USING fts5(
    name,
    display_path,
    source_vpath,
    content='logical_assets',
    content_rowid='id',
    tokenize='trigram'
);

CREATE TRIGGER IF NOT EXISTS logical_assets_ai AFTER INSERT ON logical_assets BEGIN
    INSERT INTO logical_assets_fts (rowid, name, display_path, source_vpath)
    VALUES (new.id, new.name, new.display_path, new.source_vpath);
END;

CREATE TRIGGER IF NOT EXISTS logical_assets_ad AFTER DELETE ON logical_assets BEGIN
    INSERT INTO logical_assets_fts (logical_assets_fts, rowid, name, display_path, source_vpath)
    VALUES ('delete', old.id, old.name, old.display_path, old.source_vpath);
END;

CREATE TRIGGER IF NOT EXISTS logical_assets_au AFTER UPDATE OF name, display_path, source_vpath ON logical_assets BEGIN
    INSERT INTO logical_assets_fts (logical_assets_fts, rowid, name, display_path, source_vpath)
    VALUES ('delete', old.id, old.name, old.display_path, old.source_vpath);
    INSERT INTO logical_assets_fts (rowid, name, display_path, source_vpath)
    VALUES (new.id, new.name, new.display_path, new.source_vpath);
END;
