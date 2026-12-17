-- Copyright (c) 2024-2026, Harry Huang
-- @ BSD 3-Clause License
-- Migration 0003: Compact L4/L5 storage with integer dictionaries, WITHOUT ROWID dependencies,
-- inlined primary logical asset members, and deduplicated FTS5 indexing.

-- Reset derived L3-L5 tables in reverse foreign-key order while preserving L1/L2 (blobs, snapshots, virtual_files).
DROP TRIGGER IF EXISTS logical_assets_ai;
DROP TRIGGER IF EXISTS logical_assets_ad;
DROP TRIGGER IF EXISTS logical_assets_au;
DROP TABLE IF EXISTS logical_assets_fts;
DROP TABLE IF EXISTS logical_asset_members;
DROP TABLE IF EXISTS logical_assets;
DROP TABLE IF EXISTS asset_dependencies;
DROP TABLE IF EXISTS asset_objects;
DROP TABLE IF EXISTS snapshot_containers;
DROP TABLE IF EXISTS containers;

UPDATE snapshots SET indexed_plugin_id = NULL, indexed_at = NULL;

CREATE TABLE cab_names (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE object_classes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE dependency_relations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE snapshot_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id TEXT NOT NULL UNIQUE REFERENCES snapshots (id) ON DELETE CASCADE
);

CREATE TABLE containers (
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

CREATE TABLE snapshot_containers (
    snapshot_id TEXT NOT NULL REFERENCES snapshots (id) ON DELETE CASCADE,
    virtual_file_id INTEGER NOT NULL REFERENCES virtual_files (id) ON DELETE CASCADE,
    container_id INTEGER NOT NULL REFERENCES containers (id) ON DELETE CASCADE,
    PRIMARY KEY (snapshot_id, virtual_file_id)
);

CREATE INDEX idx_snapshot_containers_container
    ON snapshot_containers (snapshot_id, container_id);

CREATE TABLE asset_objects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    container_id INTEGER NOT NULL REFERENCES containers (id) ON DELETE CASCADE,
    cab_id INTEGER NOT NULL REFERENCES cab_names (id),
    path_id INTEGER NOT NULL,
    class_id INTEGER NOT NULL REFERENCES object_classes (id),
    name TEXT NOT NULL,
    container_path TEXT,
    byte_size INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT,
    UNIQUE (container_id, cab_id, path_id)
);

CREATE INDEX idx_asset_objects_class
    ON asset_objects (class_id);

CREATE INDEX idx_asset_objects_cab_pathid
    ON asset_objects (cab_id, path_id);

CREATE TABLE asset_dependencies (
    source_object_id INTEGER NOT NULL REFERENCES asset_objects (id) ON DELETE CASCADE,
    target_cab_id INTEGER NOT NULL REFERENCES cab_names (id),
    target_path_id INTEGER NOT NULL,
    relation_id INTEGER NOT NULL REFERENCES dependency_relations (id),
    PRIMARY KEY (source_object_id, target_cab_id, target_path_id, relation_id)
) WITHOUT ROWID;

CREATE INDEX idx_asset_dependencies_target
    ON asset_dependencies (target_cab_id, target_path_id);

CREATE TABLE logical_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_key INTEGER NOT NULL REFERENCES snapshot_keys (id) ON DELETE CASCADE,
    virtual_file_id INTEGER NOT NULL REFERENCES virtual_files (id) ON DELETE CASCADE,
    primary_object_id INTEGER REFERENCES asset_objects (id) ON DELETE CASCADE,
    custom_key TEXT,
    asset_type TEXT NOT NULL CHECK (
        asset_type IN ('image', 'audio', 'text', 'binary', 'mesh', 'material', 'prefab', 'other')
    ),
    name TEXT NOT NULL,
    display_path TEXT,
    preview_mime TEXT,
    previewable INTEGER NOT NULL DEFAULT 0 CHECK (previewable IN (0, 1)),
    extra_metadata_json TEXT
);

CREATE INDEX idx_logical_assets_snap_type
    ON logical_assets (snapshot_key, asset_type, name, id);

CREATE INDEX idx_logical_assets_vf
    ON logical_assets (virtual_file_id, asset_type, id);

CREATE UNIQUE INDEX idx_logical_assets_custom_key
    ON logical_assets (snapshot_key, custom_key)
    WHERE custom_key IS NOT NULL;

CREATE TABLE logical_asset_members (
    logical_asset_id INTEGER NOT NULL REFERENCES logical_assets (id) ON DELETE CASCADE,
    object_id INTEGER NOT NULL REFERENCES asset_objects (id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    PRIMARY KEY (logical_asset_id, object_id, role)
) WITHOUT ROWID;

CREATE INDEX idx_logical_asset_members_object
    ON logical_asset_members (object_id);

CREATE VIRTUAL TABLE logical_assets_fts USING fts5(
    name,
    display_path,
    content='logical_assets',
    content_rowid='id',
    tokenize='trigram'
);

CREATE TRIGGER logical_assets_ai AFTER INSERT ON logical_assets BEGIN
    INSERT INTO logical_assets_fts (rowid, name, display_path)
    VALUES (new.id, new.name, new.display_path);
END;

CREATE TRIGGER logical_assets_ad AFTER DELETE ON logical_assets BEGIN
    INSERT INTO logical_assets_fts (logical_assets_fts, rowid, name, display_path)
    VALUES ('delete', old.id, old.name, old.display_path);
END;

CREATE TRIGGER logical_assets_au AFTER UPDATE OF name, display_path ON logical_assets BEGIN
    INSERT INTO logical_assets_fts (logical_assets_fts, rowid, name, display_path)
    VALUES ('delete', old.id, old.name, old.display_path);
    INSERT INTO logical_assets_fts (rowid, name, display_path)
    VALUES (new.id, new.name, new.display_path);
END;
