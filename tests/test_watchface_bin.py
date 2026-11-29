"""Unit tests for the watchface .bin inspector and builder.

Pure logic: header/table round-trip, bounds checks, image headers, CLI.
No hardware.
"""

import json
import os
import struct
import subprocess
import tempfile

from watchface_bin import (
    DEFAULT_FLAGS,
    ENTRY_SIZE,
    FORMAT_RGB565,
    TABLE_OFFSET,
    WatchFaceInfo,
    build,
    parse_image_header,
    resource_table,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestBuildAndInspect:
    def test_minimal_header(self):
        data = build({"face_id": "test", "name": "Test"})
        info = WatchFaceInfo.inspect_bytes(data)
        assert info.magic == b"\x5a\xa5\x34\x12"
        assert info.flags == DEFAULT_FLAGS
        assert info.id == "test"
        assert info.name == "Test"
        assert info.resource_count == 0
        assert info.table_end == TABLE_OFFSET
        assert info.file_size == len(data)

    def test_image_resource_round_trip(self):
        pixels = bytes(range(16)) * 4
        data = build(
            {
                "face_id": "img",
                "name": "Img",
                "resources": [{"data": pixels, "width": 8, "height": 8, "format": FORMAT_RGB565}],
            }
        )
        info = WatchFaceInfo.inspect_bytes(data)
        assert info.resource_count == 1
        res = info.resources[0]
        assert res.type == 0x02000001
        assert res.res_size == 8 + len(pixels)
        hdr = res.image_header(data)
        assert hdr == {"format": FORMAT_RGB565, "flags": 0, "width": 8, "height": 8}

    def test_table_entries_are_four_u32(self):
        pixels = b"\x00" * 64
        data = build({"face_id": "t", "resources": [{"data": pixels, "width": 4, "height": 8}]})
        entries = resource_table(data)
        assert entries[0]["type"] == 0x02000001
        assert entries[0]["flags"] == 0
        assert entries[0]["offset"] == TABLE_OFFSET + ENTRY_SIZE
        assert entries[0]["size"] == 8 + 64


class TestValidation:
    def test_valid(self):
        data = build({"face_id": "ok", "name": "OK"})
        assert WatchFaceInfo.validate_bytes(data) == []

    def test_bad_magic(self):
        data = bytearray(build({"face_id": "x"}))
        data[0:4] = b"\xff\xff\xff\xff"
        errors = WatchFaceInfo.validate_bytes(bytes(data))
        assert any("magic" in e.lower() for e in errors)

    def test_offset_overflow(self):
        data = bytearray(
            build(
                {"face_id": "bad", "resources": [{"data": b"\x00" * 16, "width": 2, "height": 2}]}
            )
        )
        struct.pack_into("<I", data, TABLE_OFFSET + 8, 0xDEADBEE0)
        struct.pack_into("<I", data, TABLE_OFFSET + 12, 0x1000)
        errors = WatchFaceInfo.validate_bytes(bytes(data))
        assert any(">" in e for e in errors)


class TestImageHeader:
    def test_parse(self):
        raw = bytes([0x28, FORMAT_RGB565, 0, 0]) + struct.pack("<HH", 320, 385)
        assert parse_image_header(raw) == {
            "format": FORMAT_RGB565,
            "flags": 0,
            "width": 320,
            "height": 385,
        }

    def test_non_image(self):
        assert parse_image_header(bytes([0x10, 0, 0, 0, 0, 0, 0, 0])) is None

    def test_truncated(self):
        assert parse_image_header(bytes([0x28, 0x06])) is None


class TestCLI:
    def test_inspect_json(self):
        data = build({"face_id": "cli", "name": "CLI"})
        with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as f:
            f.write(data)
            f.flush()
            try:
                result = subprocess.run(
                    ["uv", "run", "python", "src/watchface_bin.py", "inspect", f.name],
                    capture_output=True,
                    text=True,
                    cwd=ROOT,
                )
                assert result.returncode == 0, result.stderr
                obj = json.loads(result.stdout.split("\n\n")[0])
                assert obj["id"] == "cli"
                assert obj["name"] == "CLI"
            finally:
                os.unlink(f.name)

    def test_build_json(self):
        spec = {"face_id": "cli_build", "name": "CliBuild"}
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w") as sf:
            json.dump(spec, sf)
            sf.flush()
            out_path = sf.name.replace(".json", ".bin")
            try:
                result = subprocess.run(
                    ["uv", "run", "python", "src/watchface_bin.py", "build", sf.name, out_path],
                    capture_output=True,
                    text=True,
                    cwd=ROOT,
                )
                assert result.returncode == 0, result.stderr
                with open(out_path, "rb") as f:
                    assert f.read(4) == b"\x5a\xa5\x34\x12"
            finally:
                os.unlink(out_path)
