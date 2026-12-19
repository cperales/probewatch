# SPDX-License-Identifier: AGPL-3.0-or-later
"""File pushes over the mass channel (2), the `ota_type = 2` path.

`ota_type = 2` (this watch) updates firmware over the mass channel: a channel-1 protobuf
handshake arms the receiver, then the raw SiFli package is streamed on channel 2 as
plaintext `OP_WRITE` chunks of the device-advertised `chunkSize` (4096). The watchface
variant uses the app's round framing instead of raw chunks. Both mirror decompiled code
from Mi Fitness 9.8.348i; the wire details are in docs/mass-channel.md.

These are functions over a connected `XiaomiWatch`, not methods: they are the one place
that reconnects a dropped session, and the client stays the protocol layer. Nothing here
runs without the watch.
"""

from __future__ import annotations

import hashlib
import struct
import time
import zlib
from typing import TYPE_CHECKING

from google.protobuf import text_format

from spp_wire import CH_DATA, OP_WRITE, OP_WRITE_ENC
from xiaomi_protos import xiaomi_pb2

if TYPE_CHECKING:  # the client imports this module for its CLI, so avoid a runtime cycle
    from xiaomi_client import XiaomiWatch

# DataUploadRequest.type and the mass-round header's second byte are the same number:
# fileType * 16 (watchface fileType 1 -> 0x10, firmware 2 -> 0x20, RPK app 4 -> 0x40).
MASS_UPLOAD_FIRMWARE = 32  # firmware image (fileType 2)
MASS_UPLOAD_WATCHFACE = 16  # watchface .bin (fileType 1)
MASS_UPLOAD_RPK = 64  # Vela QuickApp .rpk (fileType 4); Gadgetbridge XiaomiDataUploadService
MASS_DEFAULT_CHUNK = 4096  # DataUploadAck.chunkSize measured on this watch


def mass_chunks(data: bytes, chunk_size: int) -> list[bytes]:
    """Split *data* into *chunk_size* pieces; the last may be short."""
    return [data[i : i + chunk_size] for i in range(0, len(data), chunk_size)]


def mass_prepare_command(version: str, md5_hex: str) -> xiaomi_pb2.Command:
    """Build the firmware prepare ``Command{2,5}`` (battery-gated; version/md5 not compared)."""
    cmd = xiaomi_pb2.Command(type=2, subtype=5)
    cmd.system.firmwareInstallRequest.unknown1 = 0
    cmd.system.firmwareInstallRequest.unknown2 = 0
    cmd.system.firmwareInstallRequest.version = version
    cmd.system.firmwareInstallRequest.md5 = md5_hex
    return cmd


def mass_upload_command(
    md5sum: bytes, size: int, upload_type: int = MASS_UPLOAD_FIRMWARE
) -> xiaomi_pb2.Command:
    """Build the ``Command{22,0}`` DataUploadRequest that arms the mass-channel receiver."""
    cmd = xiaomi_pb2.Command(type=22, subtype=0)
    cmd.dataUpload.dataUploadRequest.type = upload_type
    cmd.dataUpload.dataUploadRequest.md5sum = md5sum
    cmd.dataUpload.dataUploadRequest.size = size
    return cmd


def watchface_round_header(
    md5sum: bytes, remaining: int, upload_type: int = MASS_UPLOAD_WATCHFACE
) -> bytes:
    """22-byte mass-round header: ``[0x00][dataType][md5][remaining u32 LE]``.

    Decompiled from ``MassDataDispatcher.b.d()`` in the app: the leading byte is 0,
    the second is ``type*16 + detailType`` (1*16+0 = 0x10 for a watchface, 4*16+0 = 0x40
    for an RPK app), then the file MD5 and the number of bytes still to send. The second
    byte equals the ``DataUploadRequest.type`` for the same file kind.
    """
    return bytes([0x00, upload_type]) + md5sum + struct.pack("<I", remaining)


def varint(value: int) -> bytes:
    """Encode an unsigned protobuf varint."""
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def watchface_preinstall_bytes(
    face_id: str, size: int, version: int = 0, license: str = "", sign: str = ""
) -> bytes:
    """Build the ``4/4`` pre-install command the app sends before the file.

    Decompiled from ``FaceInstallBleImpl.preInstall`` (Mi Fitness 9.8.348i):
    ``Command{4,4}.watchface`` (field 6) carries
    ``{id=1:string, size=2:uint32, version=3:int64, trial=5:{license=1, sign=2,
    trialDuration=3}}``. The pre-install reply creates the face entry; only then does
    the app stream the ``.bin``.
    """
    ident = face_id.encode("utf-8")
    inner = b"\x0a\x00\x12\x00"  # license = "", sign = "" (both written as empty)
    oyh = (
        b"\x0a"
        + varint(len(ident))
        + ident
        + b"\x10"
        + varint(size)
        + (b"\x18" + varint(version) if version else b"")
        + b"\x2a"
        + varint(len(inner))
        + inner
    )
    qyh = b"\x32" + varint(len(oyh)) + oyh
    return b"\x08\x04\x10\x04\x32" + varint(len(qyh)) + qyh


def reconnect(watch: XiaomiWatch, attempts: int = 3, delay: float = 2.0) -> None:
    """Tear down and re-run connect/auth, clearing ARQ/session state.

    A dropped mass session leaves stale sequence numbers and a closed socket; the watch
    re-arms from a ``DataUploadRequest`` after auth, so the state must start clean.
    """
    watch.disconnect()
    for attempt in range(attempts):
        try:
            watch.connect()
            return
        except OSError as e:
            if attempt == attempts - 1:
                raise
            print(f"[mass] reconnect failed ({e}); retrying ...")
            time.sleep(delay)


def mass_pause(watch: XiaomiWatch) -> bytes | None:
    """Send the app's ``22/1`` pause control (``DataUpload.dataUploadControl {a=1, b=47}``).

    The vendored proto has no ``DataUpload`` field 3 (the control), so the ``Command`` is
    hand-built: ``type=22, subtype=1, dataUpload{control{a=1, b=47}}``. Sent encrypted on
    channel 1, like any non-auth command.
    """
    raw = bytes.fromhex("08161001c201061a040801102f")
    return watch.send_raw(OP_WRITE_ENC, raw, timeout=5.0)


def mass_push(
    watch: XiaomiWatch,
    data: bytes,
    chunk_size: int | None = None,
    fw_version: str = "",
    upload_type: int = MASS_UPLOAD_FIRMWARE,
    max_reconnects: int = 8,
    reconnect_delay: float = 1.0,
) -> xiaomi_pb2.Command | None:
    """Push a file over the mass channel (2), the ``ota_type = 2`` path.

    Mirrors the official app: send the battery-gated prepare (``2/5``) once, then per
    session arm the receiver with a ``DataUploadRequest`` (``22/0``) and stream the raw
    bytes as plaintext ``OP_WRITE`` segments of the advertised ``chunkSize``. The watch
    drops the SPP session at ~20 s, so a dropped session reconnects and resumes from
    ``DataUploadAck.resumePosition``. Returns the last ``DataUploadAck`` command.
    """
    md5 = hashlib.md5(data).digest()
    print(f"[mass] {len(data)} B, md5 {md5.hex()}")

    if upload_type == MASS_UPLOAD_FIRMWARE:
        watch.send_command(mass_prepare_command(fw_version, md5.hex()))
        r = watch.wait_for(2, 5)
        if r is not None and r.system.HasField("firmwareInstallResponse"):
            print(f"[mass] prepare status {r.system.firmwareInstallResponse.status}")

    offset = 0
    reconnects = 0
    ack = None
    while True:
        # Arm the receiver for this session and learn where to resume from.
        watch.send_command(mass_upload_command(md5, len(data), upload_type))
        ack = watch.wait_for(22, 0)
        chunk = chunk_size or MASS_DEFAULT_CHUNK
        resume = 0
        if ack is not None and ack.dataUpload.HasField("dataUploadAck"):
            a = ack.dataUpload.dataUploadAck
            print(f"[mass] ack errno {a.errno} chunkSize {a.chunkSize} resume {a.resumePosition}")
            if a.errno != 0:
                print(f"[mass] receiver not ready (errno {a.errno}), aborting")
                return ack
            if chunk_size is None and a.chunkSize:
                chunk = a.chunkSize
            resume = a.resumePosition
        elif ack is None:
            print("[mass] no DataUploadAck; pushing with the default chunk size")
        if resume != offset:
            print(f"[mass] resuming at {resume} B (local offset {offset})")
            offset = resume

        with watch.use_channel(CH_DATA):
            try:
                while offset < len(data):
                    piece = data[offset : offset + chunk]
                    if watch.send_raw(OP_WRITE, piece, timeout=40.0) is None:
                        print(f"[mass] window stalled at {offset} B; reconnecting")
                        break
                    offset += len(piece)
                    if offset % (chunk * 32) < chunk:
                        print(f"[mass] {offset}/{len(data)} B")
            except (OSError, ConnectionError) as e:
                print(f"[mass] session dropped at {offset} B: {e}")

        if offset >= len(data):
            print(f"[mass] pushed {offset}/{len(data)} B")
            return ack

        reconnects += 1
        if reconnects > max_reconnects:
            print(f"[mass] giving up after {max_reconnects} reconnects")
            return ack
        print(f"[mass] reconnecting ({reconnects}/{max_reconnects}) ...")
        time.sleep(reconnect_delay)
        reconnect(watch)


def watchface_push(
    watch: XiaomiWatch,
    data: bytes,
    face_id: str = "",
    chunk_size: int | None = None,
    max_reconnects: int = 8,
    reconnect_delay: float = 1.0,
) -> xiaomi_pb2.Command | None:
    """Push a watchface .bin over the mass channel, using the app's exact framing.

    The channel-1 ``22/0`` request (type 16 + md5 + size) arms the receiver. The
    channel-2 payload is one round: a 22-byte header (``00 10 md5 remaining``),
    the file bytes, and a CRC-32 over ``header || file``. It is cut into
    ``chunkSize - 4`` byte pieces, each prefixed with ``u16 totalSegments`` and
    ``u16 segmentIndex`` (both LE, index starts at 1). All of this is decompiled
    from ``MassDataDispatcher`` and ``MassDataSplitter`` in Mi Fitness 9.8.348i.
    """
    md5 = hashlib.md5(data).digest()
    print(f"[wf] {len(data)} B, id {face_id or '?'}, md5 {md5.hex()}")

    # 4/4 pre-install creates the face entry; the app sends it before the file.
    watch.send_raw(OP_WRITE_ENC, watchface_preinstall_bytes(face_id, len(data)), timeout=10.0)
    pre = watch.wait_for(4, 4, timeout=10)
    if pre is None:
        print("[wf] no 4/4 reply; continuing with the file transfer")
    else:
        print(f"[wf] 4/4 reply: {text_format.MessageToString(pre, as_one_line=True)}")

    ack, ok = _mass_round_push(
        watch, data, MASS_UPLOAD_WATCHFACE, chunk_size, max_reconnects, reconnect_delay, "wf"
    )
    if ok:
        fin = watch.wait_for(4, 5, timeout=15)
        if fin is None:
            print("[wf] no 4/5 install-finish packet")
        else:
            print(f"[wf] 4/5 reply: {text_format.MessageToString(fin, as_one_line=True)}")
    return ack


def _mass_round_push(
    watch: XiaomiWatch,
    data: bytes,
    upload_type: int,
    chunk_size: int | None,
    max_reconnects: int,
    reconnect_delay: float,
    label: str,
) -> tuple[xiaomi_pb2.Command | None, bool]:
    """Stream *data* as one mass round and return ``(last_ack, completed)``.

    The round is ``watchface_round_header(... upload_type) || file || CRC-32`` cut into
    ``chunkSize - 4`` byte segments, each prefixed with ``u16 total`` + ``u16 index`` (LE,
    index from 1). Each session arms the ``22/0`` receiver, resumes from
    ``DataUploadAck.resumePosition``, and reconnects on a dropped SPP session. The watchface
    and RPK paths share this; only the pre/post handshake differs.
    """
    md5 = hashlib.md5(data).digest()
    sent = 0
    reconnects = 0
    ack = None
    while True:
        watch.send_command(mass_upload_command(md5, len(data), upload_type))
        ack = watch.wait_for(22, 0)
        segment = chunk_size or MASS_DEFAULT_CHUNK
        resume = 0
        if ack is not None and ack.dataUpload.HasField("dataUploadAck"):
            a = ack.dataUpload.dataUploadAck
            print(
                f"[{label}] ack errno {a.errno} chunkSize {a.chunkSize} resume {a.resumePosition}"
            )
            if a.errno != 0:
                print(f"[{label}] receiver not ready (errno {a.errno}), aborting")
                return ack, False
            if chunk_size is None and a.chunkSize:
                segment = a.chunkSize
            resume = a.resumePosition
        elif ack is None:
            print(f"[{label}] no DataUploadAck; pushing with the default chunk size")
        if resume != sent:
            print(f"[{label}] resuming at {resume} B (local offset {sent})")
            sent = resume

        remaining = data[sent:]
        header = watchface_round_header(md5, len(remaining), upload_type)
        crc = zlib.crc32(header + remaining) & 0xFFFFFFFF
        round_data = header + remaining + struct.pack("<I", crc)
        seg_data = max(1, segment - 4)
        total = (len(round_data) + seg_data - 1) // seg_data
        print(f"[{label}] round {len(round_data)} B -> {total} segments of {seg_data} B")

        index = 0
        with watch.use_channel(CH_DATA):
            try:
                while index < total:
                    start = index * seg_data
                    piece = (
                        struct.pack("<HH", total & 0xFFFF, (index + 1) & 0xFFFF)
                        + round_data[start : start + seg_data]
                    )
                    if watch.send_raw(OP_WRITE, piece, timeout=40.0) is None:
                        print(
                            f"[{label}] window stalled at segment {index + 1}/{total}; reconnecting"
                        )
                        break
                    index += 1
                    if index % 32 == 0:
                        print(f"[{label}] segment {index}/{total}")
            except (OSError, ConnectionError) as e:
                print(f"[{label}] session dropped at segment {index + 1}/{total}: {e}")

        if index >= total:
            print(f"[{label}] pushed {len(data)}/{len(data)} B")
            return ack, True

        reconnects += 1
        if reconnects > max_reconnects:
            print(f"[{label}] giving up after {max_reconnects} reconnects")
            return ack, False
        print(f"[{label}] reconnecting ({reconnects}/{max_reconnects}) ...")
        time.sleep(reconnect_delay)
        reconnect(watch)


def rpk_install_command(app_id: str, version_code: int, size: int) -> xiaomi_pb2.Command:
    """Build the ``Command{20,1}`` RPK install request (``Rpk.rpkInfo{id, versionCode, size}``).

    Mirrors ``XiaomiRpkService.installRpk`` (Gadgetbridge): the band replies ``20/1`` with
    ``RpkInstallStart.cmd`` (0 = accepted) before the file upload. ``unknown2`` is the
    manifest ``versionCode``; no SHA is sent on install.
    """
    cmd = xiaomi_pb2.Command(type=20, subtype=1)
    cmd.rpk.rpkInfo.id = app_id
    cmd.rpk.rpkInfo.unknown2 = version_code
    cmd.rpk.rpkInfo.size = size
    return cmd


def rpk_list_command() -> xiaomi_pb2.Command:
    """Build the ``Command{20,0}`` "list installed RPK apps" request (no rpk payload).

    Mirrors ``XiaomiRpkService.requestRpkList`` (Gadgetbridge): the band answers ``20/0`` with
    ``RpkList{rpkInfo[...]}``, or ``status: 1`` on a device whose type-20 service is absent.
    """
    return xiaomi_pb2.Command(type=20, subtype=0)


def rpk_push(
    watch: XiaomiWatch,
    data: bytes,
    app_id: str,
    version_code: int = 1,
    chunk_size: int | None = None,
    max_reconnects: int = 8,
    reconnect_delay: float = 1.0,
) -> xiaomi_pb2.Command | None:
    """Install a Vela QuickApp ``.rpk`` over the mass channel (file type 4 -> ``0x40``).

    Sequence (``XiaomiRpkService``, Gadgetbridge #5864): send ``20/1`` with
    ``rpkInfo{id, versionCode, size}``; the band answers ``20/1`` with
    ``RpkInstallStart.cmd`` (0 = accepted) — or, on this watch, a top-level ``status`` != 0
    with no ``RpkInstallStart``, which aborts the install here. Then stream the file with the
    same mass-round framing as a watchface but ``upload_type = 0x40``. The band sends ``20/2``
    when the install completes; the app then appears in the launcher (launch it on the watch).
    See docs/dynamic-app.md.
    """
    md5 = hashlib.md5(data).digest()
    print(f"[rpk] {len(data)} B, id {app_id}, versionCode {version_code}, md5 {md5.hex()}")

    watch.send_command(rpk_install_command(app_id, version_code, len(data)))
    start = watch.wait_for(20, 1, timeout=15)
    if start is None:
        print("[rpk] no 20/1 reply; continuing with the upload")
    elif start.status != 0:
        # This watch refuses with a top-level Command.status (field 100) and no RpkInstallStart;
        # Gadgetbridge's Mi Band 9 path only ever sees rpkInstallStart.cmd.
        print(f"[rpk] 20/1 install refused (status {start.status}), aborting")
        return start
    elif start.rpk.HasField("rpkInstallStart"):
        code = start.rpk.rpkInstallStart.cmd
        print(f"[rpk] 20/1 install-start cmd {code} ({'accepted' if code == 0 else 'rejected'})")
        if code != 0:
            print("[rpk] install rejected by the watch, aborting")
            return start
    else:
        print("[rpk] 20/1 replied with no status and no install-start; continuing with the upload")

    ack, ok = _mass_round_push(
        watch, data, MASS_UPLOAD_RPK, chunk_size, max_reconnects, reconnect_delay, "rpk"
    )
    if ok:
        done = watch.wait_for(20, 2, timeout=15)
        if done is None:
            print("[rpk] no 20/2 install-complete notification")
        else:
            print(f"[rpk] 20/2 reply: {text_format.MessageToString(done, as_one_line=True)}")
    return ack
