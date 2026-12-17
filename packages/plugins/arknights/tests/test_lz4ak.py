# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Unit tests for pure functional LZ4AK block conversion and UnityFS stream rewriting."""

from __future__ import annotations

from pathlib import Path

import lz4.block
import pytest
import UnityPy
from lz4ak_fixtures import encode_lz4_to_lz4ak, repack_unityfs_as_lz4ak
from uniloom_plugin_arknights.lz4ak import convert_lz4ak_block_to_lz4, normalize_unityfs_lz4ak


def test_lz4ak_block_roundtrip_and_truncation_guards() -> None:
    # Include long literal runs (> 270 bytes) and long repeated matches to exercise extra length bytes.
    payload = bytes(range(256)) + b"XYZ" * 20 + (b"ARKNIGHTS_LZ4AK_PATTERN_" * 400) + b"TAIL_BYTES"
    compressed_std = lz4.block.compress(payload, mode="high_compression", compression=9, store_size=False)
    compressed_ak = encode_lz4_to_lz4ak(compressed_std, len(payload))
    assert compressed_ak != compressed_std

    restored_std = convert_lz4ak_block_to_lz4(compressed_ak, len(payload))
    assert restored_std == compressed_std
    assert lz4.block.decompress(restored_std, len(payload)) == payload

    with pytest.raises(ValueError, match="Truncated LZ4AK"):
        convert_lz4ak_block_to_lz4(b"", 100)

    with pytest.raises(ValueError, match="Truncated LZ4AK"):
        convert_lz4ak_block_to_lz4(compressed_ak[:4], len(payload))

    # Truncated cleanly on a sequence boundary (1 literal + 4-byte match = 5 bytes < expected 32 bytes).
    with pytest.raises(ValueError, match="Truncated LZ4AK"):
        convert_lz4ak_block_to_lz4(b"\x01A\x00\x01", 32)

    # Truncated length extension (token literal_length=0xF followed by 0xFF with no terminator).
    with pytest.raises(ValueError, match="Truncated LZ4AK length extension"):
        convert_lz4ak_block_to_lz4(b"\x0f\xff\xff", 1024)

    # Truncated match offset (1 byte left after literal instead of 2).
    with pytest.raises(ValueError, match="Truncated LZ4AK match offset"):
        convert_lz4ak_block_to_lz4(b"\x01A\x00", 32)


def test_normalize_unityfs_passthrough_for_non_lz4ak_and_encrypted(
    pytestconfig: pytest.Config,
) -> None:
    raw_text = b"not a unity bundle"
    assert normalize_unityfs_lz4ak(raw_text) is raw_text

    bundle_path = pytestconfig.rootpath / "tests" / "bundles" / "unity_2022" / "variants" / "sample_lz4.ab"
    standard_bytes = bundle_path.read_bytes()
    assert normalize_unityfs_lz4ak(standard_bytes) is standard_bytes

    # Encrypted UnityFS bundles (both 0x400 and 0x1000 flags) must pass through untouched.
    for enc_flag in (0x400, 0x1000):
        encrypted_bytes = repack_unityfs_as_lz4ak(standard_bytes, extra_flags=enc_flag)
        assert normalize_unityfs_lz4ak(encrypted_bytes) is encrypted_bytes


@pytest.mark.parametrize(
    ("blocks_info_at_end", "lz4ak_blocks_info", "pad_data_start"),
    [
        (False, False, False),
        (True, False, False),
        (False, True, False),
        (True, True, False),
        (False, False, True),
        (True, True, True),
    ],
)
def test_normalize_unityfs_lz4ak_all_layouts(
    pytestconfig: pytest.Config,
    blocks_info_at_end: bool,
    lz4ak_blocks_info: bool,
    pad_data_start: bool,
) -> None:
    bundle_path: Path = pytestconfig.rootpath / "tests" / "bundles" / "unity_2022" / "variants" / "sample_lz4.ab"
    standard_bytes = bundle_path.read_bytes()
    lz4ak_bytes = repack_unityfs_as_lz4ak(
        standard_bytes,
        blocks_info_at_end=blocks_info_at_end,
        lz4ak_blocks_info=lz4ak_blocks_info,
        pad_data_start=pad_data_start,
    )

    with pytest.raises(NotImplementedError):
        UnityPy.load(lz4ak_bytes)

    normalized = normalize_unityfs_lz4ak(lz4ak_bytes)
    assert normalized != lz4ak_bytes

    orig_env = UnityPy.load(standard_bytes)
    restored_env = UnityPy.load(normalized)
    orig_summary = sorted((r.type.name, r.peek_name(), r.path_id) for r in orig_env.objects)
    restored_summary = sorted((r.type.name, r.peek_name(), r.path_id) for r in restored_env.objects)
    assert restored_summary == orig_summary
