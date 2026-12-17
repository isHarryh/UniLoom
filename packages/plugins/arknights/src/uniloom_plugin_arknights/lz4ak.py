# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Pure functional LZ4AK block converter and UnityFS stream rewriter."""

from __future__ import annotations

import re
import struct

import lz4.block
from UnityPy.enums.BundleFile import ArchiveFlags, ArchiveFlagsOld, CompressionFlags
from UnityPy.helpers import CompressionHelper

_UNITYFS_MAGIC = b"UnityFS\x00"
_COMP_MASK = int(ArchiveFlags.CompressionTypeMask)
_ENGINE_VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def _read_extra_length(buf: bytearray, cur_pos: int, end: int) -> tuple[int, int]:
    extra = 0
    while cur_pos < end:
        byte_val = buf[cur_pos]
        extra += byte_val
        cur_pos += 1
        if byte_val != 0xFF:
            return extra, cur_pos
    raise ValueError("Truncated LZ4AK length extension")


def _fix_lz4ak_block_inplace(buf: bytearray, start: int, end: int, uncompressed_size: int) -> None:
    """Converts an LZ4AK compressed block slice in `buf[start:end]` into standard LZ4 in place."""
    if uncompressed_size < 0 or start < 0 or end > len(buf) or start > end:
        raise ValueError("Invalid LZ4AK block bounds")

    ip = start
    op = 0
    while ip < end:
        token = buf[ip]
        literal_length = token & 0x0F
        match_length = (token >> 4) & 0x0F
        buf[ip] = (literal_length << 4) | match_length
        ip += 1

        if literal_length == 0x0F:
            extra, ip = _read_extra_length(buf, ip, end)
            literal_length += extra

        ip += literal_length
        if ip > end:
            raise ValueError("Truncated LZ4AK literal sequence")
        op += literal_length
        if op >= uncompressed_size:
            break
        if ip >= end:
            raise ValueError("Truncated LZ4AK block before expected uncompressed size")

        if ip + 2 > end:
            raise ValueError("Truncated LZ4AK match offset")
        buf[ip], buf[ip + 1] = buf[ip + 1], buf[ip]
        ip += 2

        if match_length == 0x0F:
            extra, ip = _read_extra_length(buf, ip, end)
            match_length += extra
        op += match_length + 4

    if op < uncompressed_size:
        raise ValueError("Truncated LZ4AK block before expected uncompressed size")


def convert_lz4ak_block_to_lz4(compressed_data: bytes | bytearray | memoryview, uncompressed_size: int) -> bytes:
    """Converts a single LZ4AK-compressed block into a standard LZ4 block of identical length."""
    buf = bytearray(compressed_data)
    _fix_lz4ak_block_inplace(buf, 0, len(buf), uncompressed_size)
    return bytes(buf)


def _parse_engine_version(version_engine: str) -> tuple[int, int, int]:
    match = _ENGINE_VERSION_RE.match(version_engine)
    if match is None:
        return (0, 0, 0)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _align16(offset: int) -> int:
    return (offset + 15) & ~15


def _decompress_blocks_info(raw_slice: memoryview, comp_type: int, uncompressed_size: int) -> bytearray | None:
    if comp_type == CompressionFlags.NONE:
        return bytearray(raw_slice)
    if comp_type in (CompressionFlags.LZ4, CompressionFlags.LZ4HC):
        return bytearray(lz4.block.decompress(raw_slice, uncompressed_size))
    if comp_type == CompressionFlags.LZHAM:
        fixed = bytearray(raw_slice)
        _fix_lz4ak_block_inplace(fixed, 0, len(fixed), uncompressed_size)
        return bytearray(lz4.block.decompress(fixed, uncompressed_size))
    if comp_type == CompressionFlags.LZMA:
        return bytearray(CompressionHelper.decompress_lzma(raw_slice))
    return None


def normalize_unityfs_lz4ak(raw_bytes: bytes) -> bytes:
    """Rewrites LZ4AK blocks in a UnityFS stream into standard LZ4 blocks.

    Returns `raw_bytes` unchanged when the payload is not a UnityFS bundle or contains no LZ4AK blocks.
    """
    if not raw_bytes.startswith(_UNITYFS_MAGIC):
        return raw_bytes

    total_len = len(raw_bytes)
    pos = len(_UNITYFS_MAGIC)
    if pos + 4 > total_len:
        return raw_bytes
    version = struct.unpack_from(">I", raw_bytes, pos)[0]
    pos += 4

    player_end = raw_bytes.find(b"\x00", pos)
    if player_end < 0:
        return raw_bytes
    pos = player_end + 1

    engine_end = raw_bytes.find(b"\x00", pos)
    if engine_end < 0:
        return raw_bytes
    version_engine = raw_bytes[pos:engine_end].decode("ascii", errors="replace")
    pos = engine_end + 1

    header_fields_offset = pos
    if header_fields_offset + 20 > total_len:
        return raw_bytes
    _archive_size, csize, usize, flags = struct.unpack_from(">QIII", raw_bytes, header_fields_offset)
    pos = header_fields_offset + 20

    engine_ver = _parse_engine_version(version_engine)
    is_old_flags = (
        engine_ver < (2020, 0, 0)
        or (engine_ver[0] == 2020 and engine_ver < (2020, 3, 34))
        or (engine_ver[0] == 2021 and engine_ver < (2021, 3, 2))
        or (engine_ver[0] == 2022 and engine_ver < (2022, 1, 1))
    )
    archive_flags = ArchiveFlagsOld(flags) if is_old_flags else ArchiveFlags(flags)
    if archive_flags & archive_flags.UsesAssetBundleEncryption:
        return raw_bytes

    if version >= 7 or (engine_ver[0] == 2019 and engine_ver >= (2019, 4, 15)):
        pos = _align16(pos)
    header_end = pos

    blocks_info_at_end = bool(archive_flags & ArchiveFlags.BlocksInfoAtTheEnd)
    needs_data_pad = isinstance(archive_flags, ArchiveFlags) and bool(
        archive_flags & ArchiveFlags.BlockInfoNeedPaddingAtStart
    )

    view = memoryview(raw_bytes)
    if blocks_info_at_end:
        blocks_info_start = total_len - csize
        if blocks_info_start < header_end:
            return raw_bytes
        blocks_info_raw = view[blocks_info_start:total_len]
        data_start = header_end
        data_limit = blocks_info_start
    else:
        if header_end + csize > total_len:
            return raw_bytes
        blocks_info_raw = view[header_end : header_end + csize]
        data_start = header_end + csize
        data_limit = total_len

    if needs_data_pad:
        data_start = _align16(data_start)
    if data_start > data_limit:
        return raw_bytes

    info_comp = flags & _COMP_MASK
    blocks_info = _decompress_blocks_info(blocks_info_raw, info_comp, usize)
    if blocks_info is None or len(blocks_info) < 20:
        return raw_bytes

    block_count = struct.unpack_from(">i", blocks_info, 16)[0]
    if block_count < 0 or 20 + block_count * 10 > len(blocks_info):
        return raw_bytes

    blocks: list[tuple[int, int, int, int]] = []
    has_lz4ak_data = False
    total_data_size = 0
    for idx in range(block_count):
        entry_off = 20 + idx * 10
        b_usize, b_csize, b_flags = struct.unpack_from(">IIH", blocks_info, entry_off)
        if (b_flags & _COMP_MASK) == CompressionFlags.LZHAM:
            has_lz4ak_data = True
        blocks.append((entry_off, b_usize, b_csize, b_flags))
        total_data_size += b_csize

    if info_comp != CompressionFlags.LZHAM and not has_lz4ak_data:
        return raw_bytes

    if data_start + total_data_size > data_limit:
        raise ValueError("Truncated UnityFS block payload")

    for entry_off, _b_usize, _b_csize, b_flags in blocks:
        if (b_flags & _COMP_MASK) == CompressionFlags.LZHAM:
            struct.pack_into(">H", blocks_info, entry_off + 8, (b_flags & ~_COMP_MASK) | int(CompressionFlags.LZ4))

    new_info_size = len(blocks_info)
    new_flags = (flags & ~_COMP_MASK) | int(CompressionFlags.NONE)

    if blocks_info_at_end:
        out_data_start = _align16(header_end) if needs_data_pad else header_end
        out_info_start = out_data_start + total_data_size
        out_total_size = out_info_start + new_info_size
    else:
        out_info_start = header_end
        after_info = out_info_start + new_info_size
        out_data_start = _align16(after_info) if needs_data_pad else after_info
        out_total_size = out_data_start + total_data_size

    out = bytearray(out_total_size)
    out[0:header_fields_offset] = view[0:header_fields_offset]
    struct.pack_into(">QIII", out, header_fields_offset, out_total_size, new_info_size, new_info_size, new_flags)
    out[out_info_start : out_info_start + new_info_size] = blocks_info
    out[out_data_start : out_data_start + total_data_size] = view[data_start : data_start + total_data_size]

    cur = out_data_start
    for _entry_off, b_usize, b_csize, b_flags in blocks:
        if (b_flags & _COMP_MASK) == CompressionFlags.LZHAM:
            _fix_lz4ak_block_inplace(out, cur, cur + b_csize, b_usize)
        cur += b_csize

    return bytes(out)
