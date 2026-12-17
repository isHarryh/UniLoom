# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Shared synthetic LZ4AK test fixture builders for the Arknights plugin."""

from __future__ import annotations

import re
import struct

import lz4.block
from UnityPy.enums.BundleFile import ArchiveFlags, CompressionFlags

_ENGINE_VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def encode_lz4_to_lz4ak(standard_lz4: bytes, uncompressed_size: int) -> bytes:
    """Inverse transform turning a standard LZ4 block into an LZ4AK block for test fixtures."""
    buf = bytearray(standard_lz4)
    ip = 0
    op = 0
    end = len(buf)

    while ip < end:
        token = buf[ip]
        literal_length = (token >> 4) & 0x0F
        match_length = token & 0x0F
        buf[ip] = (match_length << 4) | literal_length
        ip += 1

        if literal_length == 0x0F:
            while ip < end:
                b = buf[ip]
                literal_length += b
                ip += 1
                if b != 0xFF:
                    break

        ip += literal_length
        op += literal_length
        if op >= uncompressed_size or ip >= end:
            break

        buf[ip], buf[ip + 1] = buf[ip + 1], buf[ip]
        ip += 2

        if match_length == 0x0F:
            while ip < end:
                b = buf[ip]
                match_length += b
                ip += 1
                if b != 0xFF:
                    break
        op += match_length + 4

    return bytes(buf)


def repack_unityfs_as_lz4ak(
    standard_unityfs: bytes,
    *,
    blocks_info_at_end: bool = False,
    lz4ak_blocks_info: bool = False,
    pad_data_start: bool | None = None,
    extra_flags: int = 0,
) -> bytes:
    """Converts a standard LZ4/LZ4HC UnityFS fixture into a synthetic LZ4AK UnityFS bundle."""
    pos = len(b"UnityFS\x00")
    version = struct.unpack_from(">I", standard_unityfs, pos)[0]
    pos += 4
    pos = standard_unityfs.index(b"\x00", pos) + 1
    engine_end = standard_unityfs.index(b"\x00", pos)
    engine_str = standard_unityfs[pos:engine_end].decode("ascii", errors="replace")
    pos = engine_end + 1
    header_fields_offset = pos
    _size, csize, usize, flags = struct.unpack_from(">QIII", standard_unityfs, pos)
    pos += 20
    if version >= 7:
        pos = (pos + 15) & ~15
    header_end = pos

    match = _ENGINE_VERSION_RE.match(engine_str)
    major, minor, patch = (int(match.group(1)), int(match.group(2)), int(match.group(3))) if match else (0, 0, 0)
    engine_ver = (major, minor, patch)
    is_old_flags = (
        engine_ver < (2020, 0, 0)
        or (engine_ver[0] == 2020 and engine_ver < (2020, 3, 34))
        or (engine_ver[0] == 2021 and engine_ver < (2021, 3, 2))
        or (engine_ver[0] == 2022 and engine_ver < (2022, 1, 1))
    )

    info_at_end_orig = bool(flags & ArchiveFlags.BlocksInfoAtTheEnd)
    orig_data_pad = (not is_old_flags) and bool(flags & ArchiveFlags.BlockInfoNeedPaddingAtStart)
    if info_at_end_orig:
        info_raw = standard_unityfs[len(standard_unityfs) - csize :]
        data_start = header_end
    else:
        info_raw = standard_unityfs[header_end : header_end + csize]
        data_start = header_end + csize
    if orig_data_pad:
        data_start = (data_start + 15) & ~15

    comp_mask = int(ArchiveFlags.CompressionTypeMask)
    comp = flags & comp_mask
    if comp == CompressionFlags.NONE:
        blocks_info = bytearray(info_raw)
    elif comp in (CompressionFlags.LZ4, CompressionFlags.LZ4HC):
        blocks_info = bytearray(lz4.block.decompress(info_raw, usize))
    else:
        raise AssertionError(f"Unsupported fixture blocksInfo compression: {comp}")

    block_count = struct.unpack_from(">i", blocks_info, 16)[0]
    cur = data_start
    encoded_blocks = bytearray()
    for idx in range(block_count):
        entry_off = 20 + idx * 10
        b_usize, b_csize, b_flags = struct.unpack_from(">IIH", blocks_info, entry_off)
        block_bytes = standard_unityfs[cur : cur + b_csize]
        cur += b_csize
        b_comp = b_flags & comp_mask
        if b_comp in (CompressionFlags.LZ4, CompressionFlags.LZ4HC):
            encoded_blocks.extend(encode_lz4_to_lz4ak(block_bytes, b_usize))
            struct.pack_into(">H", blocks_info, entry_off + 8, (b_flags & ~comp_mask) | int(CompressionFlags.LZHAM))
        else:
            encoded_blocks.extend(block_bytes)

    new_usize = len(blocks_info)
    lz4_info = lz4.block.compress(bytes(blocks_info), mode="high_compression", compression=9, store_size=False)
    if lz4ak_blocks_info:
        out_info = encode_lz4_to_lz4ak(lz4_info, new_usize)
        info_comp_flag = int(CompressionFlags.LZHAM)
    else:
        out_info = lz4_info
        info_comp_flag = int(CompressionFlags.LZ4HC)

    use_data_pad = orig_data_pad if pad_data_start is None else pad_data_start
    clear_mask = comp_mask | int(ArchiveFlags.BlocksInfoAtTheEnd) | int(ArchiveFlags.BlockInfoNeedPaddingAtStart)
    new_flags = (
        (flags & ~clear_mask)
        | info_comp_flag
        | (int(ArchiveFlags.BlocksInfoAtTheEnd) if blocks_info_at_end else 0)
        | (int(ArchiveFlags.BlockInfoNeedPaddingAtStart) if use_data_pad else 0)
        | extra_flags
    )

    if blocks_info_at_end:
        out_data_start = ((header_end + 15) & ~15) if use_data_pad else header_end
        out_info_start = out_data_start + len(encoded_blocks)
        total = out_info_start + len(out_info)
    else:
        out_info_start = header_end
        after_info = out_info_start + len(out_info)
        out_data_start = ((after_info + 15) & ~15) if use_data_pad else after_info
        total = out_data_start + len(encoded_blocks)

    out = bytearray(total)
    out[0:header_fields_offset] = standard_unityfs[0:header_fields_offset]
    struct.pack_into(">QIII", out, header_fields_offset, total, len(out_info), new_usize, new_flags)
    out[out_info_start : out_info_start + len(out_info)] = out_info
    out[out_data_start : out_data_start + len(encoded_blocks)] = encoded_blocks
    return bytes(out)
