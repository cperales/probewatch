# SPDX-License-Identifier: AGPL-3.0-or-later
"""The channel-6 OTA codec: `0x5A` segments and `0A` commands (`ota_type == 1`).

The official app's `HyOtaExecutor` frames channel-6 payloads itself: `0x5A`, a big-endian
length, a segment flag/frame number, and a CRC-16/ARC over everything after the magic. The
body is `[SERVICE_ID][command][args]`. Every integer here is big-endian, unlike the L1
header. Decompiled shapes and the read-only `REQUIRE` handshake: docs/ota.md.

This module is byte-in/byte-out: it never touches a socket, so the client can feed it one
payload at a time (`OtaReassembler`) and print what comes out.
"""

from __future__ import annotations

import struct

from spp_log import log
from spp_wire import crc16_arc

OTA_MAGIC = 0x5A
OTA_SERVICE_ID = 10
OTA_FLAG_SINGLE, OTA_FLAG_FIRST, OTA_FLAG_MIDDLE, OTA_FLAG_LAST = 0, 1, 2, 3

OTA_CMD_REQUIRE = 0
OTA_CMD_START = 1
OTA_CMD_DATA = 2
OTA_CMD_ERROR = 3
OTA_CMD_RESET = 4
OTA_CMD_PROGRESS = 5
OTA_CMD_SILENT_START = 6
OTA_CMD_SILENT_PAUSE = 7

OTA_CMD_NAMES: dict[int, str] = {
    0: "REQUIRE",
    1: "START",
    2: "DATA",
    3: "ERROR",
    4: "RESET",
    5: "PROGRESS",
    6: "SILENT_START",
    7: "SILENT_PAUSE",
}

OTA_MAX_SEGMENT_DATA = 4217  # HyOtaModel.MAX_SEGMENT_DATA_SIZE


def encode_ota_segment(payload: bytes, flag: int = OTA_FLAG_SINGLE, frame_no: int = 0) -> bytes:
    """Wrap *payload* in one 0x5A segment (big-endian length and CRC)."""
    if len(payload) > OTA_MAX_SEGMENT_DATA:
        raise ValueError(f"OTA payload is {len(payload)} B, max {OTA_MAX_SEGMENT_DATA}")
    body = bytes([flag & 0xFF, frame_no & 0xFF]) + payload
    head = bytes([OTA_MAGIC]) + struct.pack(">H", len(body))
    return head + body + struct.pack(">H", crc16_arc(head[1:] + body))


def parse_ota_segment(buf: bytes) -> tuple[int | None, int, bytes, int] | None:
    """Return (flag, frame_no, payload, consumed) for the first complete segment.

    ``None`` means "wait for more bytes"; ``(None, 0, b"", consumed)`` means junk was
    skipped and the caller should retry at *consumed*. A CRC mismatch is logged but
    accepted, because the official app does not verify it on receive either.
    """
    i = buf.find(bytes([OTA_MAGIC]))
    if i < 0:
        return (None, 0, b"", len(buf)) if buf else None
    if len(buf) - i < 5:
        return None
    length = struct.unpack_from(">H", buf, i + 1)[0]
    if length < 2 or length > OTA_MAX_SEGMENT_DATA + 2:
        return None, 0, b"", i + 1  # implausible length: skip this magic byte
    total = length + 5
    if len(buf) - i < total:
        return None
    flag, frame_no = buf[i + 3], buf[i + 4]
    payload = buf[i + 5 : i + 3 + length]
    crc = struct.unpack_from(">H", buf, i + 3 + length)[0]
    if crc16_arc(buf[i + 1 : i + 3 + length]) != crc:
        log("bad OTA segment CRC (accepted anyway, the app ignores it)")
    return flag, frame_no, payload, i + total


def encode_ota_command(cmd: int, body: bytes = b"") -> bytes:
    """Build `[SERVICE_ID][command][body]`."""
    return bytes([OTA_SERVICE_ID, cmd & 0xFF]) + body


def parse_ota_command(payload: bytes) -> tuple[int, bytes] | None:
    """Split a segment body into (command, args), or None if it is not ours."""
    if len(payload) < 2 or payload[0] != OTA_SERVICE_ID:
        return None
    return payload[1], payload[2:]


def ota_require_segment() -> bytes:
    """The read-only `CMD_REQUIRE` probe: one segment with an empty body."""
    return encode_ota_segment(encode_ota_command(OTA_CMD_REQUIRE))


def decode_ota_require(args: bytes) -> tuple[int, int, int]:
    """Return (page_size, interval_ms, timeout_ms) from a REQUIRE reply."""
    if len(args) < 3:
        raise ValueError(f"REQUIRE reply is {len(args)} B, expected 3")
    return args[0] * 32, args[1] * 10, args[2] * 100


def decode_ota_data(args: bytes) -> tuple[int, int, bytes]:
    """Return (offset, length, page bitmap) from a DATA reply."""
    if len(args) < 8:
        raise ValueError(f"DATA reply is {len(args)} B, expected at least 8")
    offset, length = struct.unpack_from(">II", args, 0)
    return offset, length, args[8:]


def decode_ota_error(args: bytes) -> tuple[int, str]:
    """Return (code, description) from an ERROR reply."""
    if not args:
        raise ValueError("ERROR reply needs a code byte")
    return args[0], args[1:].decode("utf-8", "replace")


def decode_ota_progress(args: bytes) -> int:
    """Return the percent from a PROGRESS reply."""
    if not args:
        raise ValueError("PROGRESS reply needs a percent byte")
    return args[0]


class OtaReassembler:
    """Join the segments of one logical OTA body across `_pump` calls.

    A single segment `OTA_FLAG_SINGLE` is a whole body; `FIRST`/`MIDDLE`/`LAST` carry the
    numbered pieces of a longer one. `feed()` returns a body only when it is complete.
    """

    def __init__(self) -> None:
        self._parts: dict[int, bytes] = {}

    @property
    def pending(self) -> dict[int, bytes]:
        """Segments received but not yet joined (empty between bodies)."""
        return self._parts

    def feed(self, data: bytes) -> bytes | None:
        """Feed one channel-6 payload; return the assembled body, or None."""
        res = parse_ota_segment(data)
        if res is None:
            log("incomplete OTA segment")
            return None
        flag, frame_no, payload, _used = res
        if flag is None:
            log("junk before OTA segment")
            return None
        if flag == OTA_FLAG_SINGLE:
            return payload
        if flag == OTA_FLAG_FIRST:
            self._parts = {frame_no: payload}
            return None
        self._parts[frame_no] = payload
        if flag == OTA_FLAG_LAST:
            joined = b"".join(self._parts[k] for k in sorted(self._parts))
            self._parts = {}
            return joined
        return None
