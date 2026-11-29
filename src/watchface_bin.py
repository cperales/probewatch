# SPDX-License-Identifier: AGPL-3.0-or-later
"""Watchface .bin file format generator and inspector.

Reads, validates, and builds Redmi Watch 5 Active watchface .bin files. The
layout below is verified against a real stock face (a 423 KB `Light burst` file)
and the Byterialab research generator. Legal framing is README.md#legal.

Usage:
    uv run python src/watchface_bin.py inspect PATH
    uv run python src/watchface_bin.py build SPEC OUT
"""

from __future__ import annotations

import argparse
import json
import struct
import sys

# --------------------------------------------------------------------------- constants

MAGIC = b"\x5a\xa5\x34\x12"
TABLE_OFFSET = 0x1C0
ENTRY_SIZE = 16
ID_OFFSET = 0x28
NAME_OFFSET = 0x68
FLAGS_OFFSET = 0x04
FILE_SIZE_OFFSET = 0x10
FLAG2_OFFSET = 0x14
RESOURCE_COUNT_OFFSET = 0x18
VERSION_OFFSET = 0x1C
TABLE_END_OFFSET = 0x20

DEFAULT_FLAGS = 0x00010000
DEFAULT_FLAG2 = 0x00010000
DEFAULT_VERSION = 0x00020003

# Image resources: [0x28][format][flags u16][width u16][height u16] + pixels
IMAGE_MARKER = 0x28
IMAGE_HEADER_SIZE = 8
RESOURCE_TYPE_MAIN_IMAGE = 0x02000001
FORMAT_LVGL_COMPRESSED = 0x0C
FORMAT_RGB565 = 0x06
FORMAT_ARGB8888 = 0x04


# --------------------------------------------------------------------------- helpers


def _read_u16_le(data: bytes, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]


def _read_u32_le(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _write_u16_le(data: bytearray, offset: int, value: int) -> None:
    struct.pack_into("<H", data, offset, value & 0xFFFF)


def _write_u32_le(data: bytearray, offset: int, value: int) -> None:
    struct.pack_into("<I", data, offset, value & 0xFFFFFFFF)


def parse_image_header(data: bytes) -> dict | None:
    """Decode an image resource header, or ``None`` if this is not one."""
    if len(data) < IMAGE_HEADER_SIZE or data[0] != IMAGE_MARKER:
        return None
    return {
        "format": data[1],
        "flags": _read_u16_le(data, 2),
        "width": _read_u16_le(data, 4),
        "height": _read_u16_le(data, 6),
    }


def image_payload(data: bytes, width: int, height: int, fmt: int) -> bytes:
    """Prefix raw pixel bytes with the 8-byte image header."""
    return bytes([IMAGE_MARKER, fmt]) + struct.pack("<HHH", 0, width, height) + data


# --------------------------------------------------------------------------- inspect


class ResourceEntry:
    """One 16-byte resource table entry: ``{type, flags, offset, size}`` (all u32)."""

    def __init__(self, index: int, entry: bytes) -> None:
        self.index = index
        self.type, self.flags, self.res_offset, self.res_size = struct.unpack("<IIII", entry)

    def image_header(self, data: bytes) -> dict | None:
        if self.res_offset + IMAGE_HEADER_SIZE > len(data):
            return None
        return parse_image_header(data[self.res_offset : self.res_offset + IMAGE_HEADER_SIZE])


class WatchFaceInfo:
    """Parsed watchface .bin metadata."""

    def __init__(self) -> None:
        self.magic = b""
        self.flags = 0
        self.file_size = 0
        self.declared_size = 0
        self.flag2 = 0
        self.resource_count = 0
        self.version = 0
        self.table_end = 0
        self.id = ""
        self.name = ""
        self.resources: list[ResourceEntry] = []
        self._data = b""

    @classmethod
    def inspect(cls, path: str) -> WatchFaceInfo:
        with open(path, "rb") as f:
            return cls.inspect_bytes(f.read())

    @classmethod
    def inspect_bytes(cls, data: bytes) -> WatchFaceInfo:
        info = cls()
        info._data = data
        info.file_size = len(data)
        info.magic = data[0:4]
        info.flags = _read_u32_le(data, FLAGS_OFFSET)
        info.declared_size = _read_u32_le(data, FILE_SIZE_OFFSET)
        info.flag2 = _read_u32_le(data, FLAG2_OFFSET)
        info.resource_count = _read_u32_le(data, RESOURCE_COUNT_OFFSET)
        info.version = _read_u32_le(data, VERSION_OFFSET)
        info.table_end = _read_u32_le(data, TABLE_END_OFFSET)
        info.id = data[ID_OFFSET : ID_OFFSET + 64].rstrip(b"\x00").decode("utf-8", "replace")
        info.name = data[NAME_OFFSET : NAME_OFFSET + 64].rstrip(b"\x00").decode("utf-8", "replace")

        count = info.resource_count
        max_entries = (info.table_end - TABLE_OFFSET) // ENTRY_SIZE if info.table_end else 0
        if max_entries and max_entries < count:
            count = max_entries
        for i in range(count):
            off = TABLE_OFFSET + i * ENTRY_SIZE
            if off + ENTRY_SIZE > len(data):
                break
            info.resources.append(ResourceEntry(i, data[off : off + ENTRY_SIZE]))
        return info

    def validate(self) -> list[str]:
        return self.validate_bytes(self._data)

    @staticmethod
    def validate_bytes(data: bytes) -> list[str]:
        errors: list[str] = []
        size = len(data)
        if data[0:4] != MAGIC:
            errors.append(f"bad magic: {data[0:4].hex()} (expected {MAGIC.hex()})")
        if size < TABLE_OFFSET:
            errors.append(f"file is only {size} B, shorter than the table base {TABLE_OFFSET:#x}")
            return errors

        count = _read_u32_le(data, RESOURCE_COUNT_OFFSET)
        table_end = _read_u32_le(data, TABLE_END_OFFSET)
        expected_end = TABLE_OFFSET + count * ENTRY_SIZE
        if table_end != expected_end:
            errors.append(f"table end {table_end:#x} != {expected_end:#x} for {count} entries")
        if expected_end > size:
            errors.append(f"resource table ends past EOF ({expected_end:#x} > {size:#x})")

        for i in range(count):
            off = TABLE_OFFSET + i * ENTRY_SIZE
            if off + ENTRY_SIZE > size:
                errors.append(f"resource {i}: table entry past EOF")
                break
            rtype, _rflags, roff, rsize = struct.unpack_from("<IIII", data, off)
            if roff + rsize > size:
                errors.append(
                    f"resource {i} (type {rtype:#010x}): {roff:#x} + {rsize:#x} "
                    f"= {roff + rsize:#x} > file {size:#x}"
                )
                continue
            if rtype & 0x02000000 and rsize >= IMAGE_HEADER_SIZE:
                hdr = parse_image_header(data[roff : roff + IMAGE_HEADER_SIZE])
                if hdr is None:
                    errors.append(f"resource {i}: bad image header")
        return errors

    def to_dict(self) -> dict:
        return {
            "magic": self.magic.hex(),
            "flags": f"0x{self.flags:08x}",
            "file_size": self.file_size,
            "declared_size": f"0x{self.declared_size:08x}",
            "flag2": f"0x{self.flag2:08x}",
            "version": f"0x{self.version:08x}",
            "resource_count": self.resource_count,
            "table_end": f"0x{self.table_end:08x}",
            "id": self.id,
            "name": self.name,
            "resources": [
                {
                    "index": r.index,
                    "type": f"0x{r.type:08x}",
                    "flags": f"0x{r.flags:08x}",
                    "offset": f"0x{r.res_offset:08x}",
                    "size": r.res_size,
                }
                for r in self.resources
            ],
        }


def inspect(path: str) -> WatchFaceInfo:
    return WatchFaceInfo.inspect(path)


# --------------------------------------------------------------------------- build


class WatchFaceBuilder:
    """Build a watchface .bin from a resource list."""

    def __init__(
        self,
        face_id: str = "",
        name: str = "Custom",
        flags: int = DEFAULT_FLAGS,
        resources: list[dict] | None = None,
    ) -> None:
        self.face_id = face_id[:64].ljust(64, "\x00")
        self.name = name[:64].ljust(64, "\x00")
        self.flags = flags
        self.resources = resources or []

    def build(self) -> bytes:
        payloads: list[bytes] = []
        for res in self.resources:
            if res.get("width") and res.get("height"):
                payload = image_payload(
                    res["data"],
                    res["width"],
                    res["height"],
                    res.get("format", FORMAT_RGB565),
                )
            else:
                payload = res["data"]
            payloads.append(payload)

        count = len(payloads)
        table_end = TABLE_OFFSET + count * ENTRY_SIZE
        offset = table_end
        entries = []
        for res, payload in zip(self.resources, payloads, strict=True):
            entries.append(
                (
                    res.get("type", RESOURCE_TYPE_MAIN_IMAGE),
                    res.get("flags", 0),
                    offset,
                    len(payload),
                )
            )
            offset += len(payload)
        file_size = offset

        header = bytearray(TABLE_OFFSET)
        header[0:4] = MAGIC
        _write_u32_le(header, FLAGS_OFFSET, self.flags)
        _write_u32_le(header, FILE_SIZE_OFFSET, file_size)
        _write_u32_le(header, FLAG2_OFFSET, DEFAULT_FLAG2)
        _write_u32_le(header, RESOURCE_COUNT_OFFSET, count)
        _write_u32_le(header, VERSION_OFFSET, DEFAULT_VERSION)
        _write_u32_le(header, TABLE_END_OFFSET, table_end)
        header[ID_OFFSET : ID_OFFSET + 64] = self.face_id.encode("utf-8")
        header[NAME_OFFSET : NAME_OFFSET + 64] = self.name.encode("utf-8")

        table = b"".join(struct.pack("<IIII", *entry) for entry in entries)
        header[TABLE_OFFSET : TABLE_OFFSET + len(table)] = table
        return bytes(header) + b"".join(payloads)


def build(spec: dict) -> bytes:
    """Build a watchface .bin from a spec.

    ``resources`` entries take ``data`` (raw pixels), optional ``width``,
    ``height``, ``format`` (default RGB565), ``type`` and ``flags``.
    """
    return WatchFaceBuilder(
        face_id=spec.get("face_id", ""),
        name=spec.get("name", "Custom"),
        flags=spec.get("flags", DEFAULT_FLAGS),
        resources=spec.get("resources", []),
    ).build()


def resource_table(data: bytes) -> list[dict]:
    """Return the resource table entries of a watchface file."""
    count = _read_u32_le(data, RESOURCE_COUNT_OFFSET)
    table_end = _read_u32_le(data, TABLE_END_OFFSET)
    max_entries = (table_end - TABLE_OFFSET) // ENTRY_SIZE if table_end else 0
    if max_entries:
        count = min(count, max_entries)
    return [
        {
            "index": i,
            "type": _read_u32_le(data, TABLE_OFFSET + i * ENTRY_SIZE),
            "flags": _read_u32_le(data, TABLE_OFFSET + i * ENTRY_SIZE + 4),
            "offset": _read_u32_le(data, TABLE_OFFSET + i * ENTRY_SIZE + 8),
            "size": _read_u32_le(data, TABLE_OFFSET + i * ENTRY_SIZE + 12),
        }
        for i in range(count)
    ]


# --------------------------------------------------------------------------- CLI


def main() -> None:
    p = argparse.ArgumentParser(description="Watchface .bin format inspector and builder.")
    sub = p.add_subparsers(dest="command")
    insp = sub.add_parser("inspect", help="Parse and display a watchface .bin")
    insp.add_argument("path")
    bld = sub.add_parser("build", help="Build a watchface .bin from a JSON spec")
    bld.add_argument("spec")
    bld.add_argument("out")
    a = p.parse_args()

    if a.command == "inspect":
        info = inspect(a.path)
        print(json.dumps(info.to_dict(), indent=2))
        errors = info.validate()
        if errors:
            print("\nValidation errors:", file=sys.stderr)
            for e in errors:
                print(f"  - {e}", file=sys.stderr)
            sys.exit(1)
        print("\nValidation: OK")
    elif a.command == "build":
        with open(a.spec) as f:
            spec = json.load(f)
        data = build(spec)
        with open(a.out, "wb") as f:
            f.write(data)
        print(f"Built {len(data)} B -> {a.out}")
    else:
        p.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
