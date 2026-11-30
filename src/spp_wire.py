# SPDX-License-Identifier: AGPL-3.0-or-later
"""SPP framing and the RFCOMM socket: the layers under the client.

Port of the framing half of Gadgetbridge's `XiaomiSppSupport`, `XiaomiSppPacketV1` and
`XiaomiSppPacketV2` for this repository, November 2026. No crypto and no protobuf here:
`Rfcomm` owns `buf`, and every parser consumes from its front, leaving an incomplete frame
in place for the next read.

Layers, lowest first: `Rfcomm` -> the v1 version probe -> the v2 `A5 A5` framing. The
session that drives them is `spp_crypto.Session`; the client is `xiaomi_client.XiaomiWatch`.
"""

from __future__ import annotations

import ctypes
import os
import select
import socket
import struct

from spp_log import log

# --------------------------------------------------------------------------- RFCOMM
# Opened through libc rather than socket.socket: sockaddr_rc keeps the MAC byte-reversed
# in an explicit, auditable struct, and this path works even on interpreters without
# socket.AF_BLUETOOTH (CPython builds downloaded by uv have no Bluetooth support).
AF_BLUETOOTH, BTPROTO_RFCOMM = 31, 3
SPP_CHANNEL = 2  # the watch's Serial Port profile channel


class _SockaddrRc(ctypes.Structure):
    _fields_ = [
        ("family", ctypes.c_ushort),
        ("bdaddr", ctypes.c_ubyte * 6),
        ("channel", ctypes.c_ubyte),
    ]


class Rfcomm:
    """Connected RFCOMM socket with an incremental receive buffer."""

    def __init__(self, mac: str, channel: int) -> None:
        libc = ctypes.CDLL(None, use_errno=True)
        fd = libc.socket(AF_BLUETOOTH, socket.SOCK_STREAM, BTPROTO_RFCOMM)
        if fd < 0:
            raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
        bd = bytes(reversed(bytes.fromhex(mac.replace(":", ""))))
        addr = _SockaddrRc(AF_BLUETOOTH, (ctypes.c_ubyte * 6)(*bd), channel)
        if libc.connect(fd, ctypes.byref(addr), ctypes.sizeof(addr)) != 0:
            err = ctypes.get_errno()
            os.close(fd)
            raise OSError(err, f"RFCOMM connect to {mac} ch{channel}: {os.strerror(err)}")
        self.fd = fd
        self.buf = b""

    def send(self, data: bytes) -> None:
        log("TX", data.hex(" "))
        # A 64 KiB (MPS) frame can exceed what one os.write accepts; write it all.
        view = memoryview(data)
        while view:
            written = os.write(self.fd, view)
            view = view[written:]

    def fill(self, timeout: float) -> bool:
        """Append the next chunk to `buf`; False when nothing arrived within *timeout*."""
        r, _, _ = select.select([self.fd], [], [], timeout)
        if not r:
            return False
        chunk = os.read(self.fd, 4096)
        if not chunk:
            raise ConnectionError("watch closed the connection")
        log("RX", chunk.hex(" "))
        self.buf += chunk
        return True

    def close(self) -> None:
        os.close(self.fd)


# --------------------------------------------------------------------------- SPP v1 (only the version probe)
V1_PREAMBLE, V1_EPILOGUE = b"\xba\xdc\xfe", b"\xef"
# channel 0 (version), flags 0xC0 (flag | needsResponse), len 3, opcode READ, serial 0, plain
V1_VERSION_REQUEST = (
    V1_PREAMBLE + bytes([0x00, 0xC0]) + struct.pack("<H", 3) + bytes([0, 0, 0]) + V1_EPILOGUE
)


def parse_v1(buf: bytes) -> tuple[dict[str, object] | None, int]:
    """Return (packet_dict, consumed) or (None, 0) if incomplete."""
    i = buf.find(V1_PREAMBLE)
    if i < 0 or len(buf) - i < 11:
        return None, 0
    ch, flags, ln = buf[i + 3], buf[i + 4], struct.unpack_from("<H", buf, i + 5)[0]
    total = 7 + ln + 1
    if len(buf) - i < total:
        return None, 0
    opcode, serial, dtype = buf[i + 7], buf[i + 8], buf[i + 9]
    payload = buf[i + 10 : i + 7 + ln]
    return dict(
        channel=ch & 0x0F, flags=flags, opcode=opcode, serial=serial, dtype=dtype, payload=payload
    ), i + total


# --------------------------------------------------------------------------- SPP v2 framing
V2_PREAMBLE = b"\xa5\xa5"
T_NACK, T_ACK, T_SESSION, T_DATA = 0, 1, 2, 3

# Channels (from Gadgetbridge's L2Packet.Channel / ChannelType)
CH_PROTOBUF, CH_DATA, CH_ACTIVITY = 1, 2, 5
CH_MASS_VOICE, CH_FILE_SENSOR, CH_OTA = 3, 4, 6
CH_NETWORK, CH_LYRA, CH_RESEARCH = 7, 8, 9

# Channel name table for display and capture
CHANNEL_NAMES: dict[int, str] = {
    1: "PB",
    2: "MASS",
    3: "VOICE",
    4: "SENSOR",
    5: "FITNESS",
    6: "OTA",
    7: "NET",
    8: "LYRA",
    9: "RESEARCH",
}

OP_WRITE, OP_WRITE_ENC, OP_READ = 1, 2, 3

# Session config captured from the official app (see XiaomiSppPacketV2.SessionConfigPacket)
SESSION_START = bytes(
    [
        1,  # opcode START_SESSION_REQUEST
        1,
        0x03,
        0x00,
        0x01,
        0x00,
        0x00,  # version 1.0.0
        2,
        0x02,
        0x00,
        0x00,
        0xFC,  # max packet size 0xfc00
        3,
        0x02,
        0x00,
        0x20,
        0x00,  # tx window 32
        4,
        0x02,
        0x00,
        0x10,
        0x27,  # send timeout 10000 ms
    ]
)


def crc16_arc(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def encode_v2(ptype: int, seq: int, payload: bytes) -> bytes:
    return (
        V2_PREAMBLE
        + struct.pack("<BBHH", ptype & 0x0F, seq & 0xFF, len(payload), crc16_arc(payload))
        + payload
    )


def parse_v2(buf: bytes) -> tuple[int | None, int, bytes, int] | None:
    """Return (ptype, seq, payload, consumed) / (None, ..., consumed>0 to skip junk) / None if incomplete."""
    i = buf.find(V2_PREAMBLE)
    if i < 0:
        return (None, 0, b"", len(buf)) if buf else None
    if len(buf) - i < 8:
        return None
    flags_type, seq, ln, crc = struct.unpack_from("<BBHH", buf, i + 2)
    if len(buf) - i < 8 + ln:
        return None
    payload = buf[i + 8 : i + 8 + ln]
    if crc16_arc(payload) != crc:
        log(f"bad CRC, skipping frame at {i}")
        return None, 0, b"", i + 2
    return flags_type & 0x0F, seq, payload, i + 8 + ln


def parse_session_config(payload: bytes) -> dict[int, bytes]:
    """Parse a SESSION config payload: ``[opcode][type][len u16 LE][value]...``.

    The watch answers SESSION_START with its own limits; config type 3 is TX_WIN, the
    number of DATA frames it can hold in flight. Sending past it overflows its buffer.
    """
    cfg: dict[int, bytes] = {}
    i = 1  # skip the opcode byte
    while i + 3 <= len(payload):
        kind = payload[i]
        ln = struct.unpack_from("<H", payload, i + 1)[0]
        cfg[kind] = payload[i + 3 : i + 3 + ln]
        i += 3 + ln
    return cfg
