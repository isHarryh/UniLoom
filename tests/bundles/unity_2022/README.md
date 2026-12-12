# Unity 2022.3 Test Bundles

Self-generated, copyright-free Unity AssetBundle test fixtures used by [UniLoom](https://github.com/isHarryh/UniLoom) automated tests.

## Build Provenance

- **Unity Version**: `2022.3.22f1`
- **Build Target**: `StandaloneWindows64`
- **Build Host**: Windows 11 (25H2)
- **License**: Unlicensed

## Contents

- `base/media_basic.ab`: RGBA32 texture, compressed texture, single Sprite, 440Hz Vorbis AudioClip, UTF-8 text, JSON config, binary TextAsset (v1)
- `base/ui_atlas.ab`: SpriteAtlas with two sprites, plus an RGB-Alpha texture pair
- `base/shared_tex.ab`: Shared albedo texture referenced across bundles
- `base/model_3d.ab`: Unit cube Mesh, Material referencing `shared_tex.ab`, and Prefab
- `hotfix/media_basic.ab`: Modified v2 bundle with same byte size but different content hash
- `variants/sample_lz4.ab`: LZ4 chunk-based compressed sample bundle
- `variants/sample_lzma.ab`: LZMA compressed sample bundle
- `variants/sample_bad_truncated.ab`: Truncated 64-byte corrupted UnityFS header
- `variants/sample_fake_file.ab`: Plain text file disguised with `.ab` extension
