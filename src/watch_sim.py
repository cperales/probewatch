# SPDX-License-Identifier: AGPL-3.0-or-later
"""The watch's side of Xiaomi's SPP v2 protocol, as a read-only software model.

`WatchSim` answers the SPP v2 handshake (v1 version probe, session start, three-step auth)
and a table of command responses over an injected byte link, so the real client
(`xiaomi_client.XiaomiWatch`) can be driven against it instead of hardware. It is a model of
the protocol, not an emulator of the firmware: it only knows what `docs/` records, and its
value is diffing its behaviour against real-watch captures, which the client's `--capture`
records in the same post-decrypt form. Nothing here talks to hardware; no frame leaves the
process unless a real link is wired in.

Usage: uv run python src/watch_sim.py --send 2 1
"""

from __future__ import annotations

import argparse
import hmac
import secrets
import select
import socket
import struct
import threading
import time
from collections.abc import Callable

from google.protobuf import text_format

from spp_crypto import Session, derive_keys, hmac_sha256
from spp_log import log, set_verbose
from spp_wire import (
    CH_PROTOBUF,
    OP_READ,
    OP_WRITE,
    OP_WRITE_ENC,
    T_ACK,
    T_DATA,
    T_NACK,
    T_SESSION,
    V1_EPILOGUE,
    V1_PREAMBLE,
    encode_v2,
    parse_session_config,
    parse_v1,
    parse_v2,
)
from xiaomi_protos import xiaomi_pb2

# The version bytes the watch answers to the v1 probe (SPP v2, see protocol.md).
VERSION_BYTES = b"\x02\x00\x5f"

# The session config the watch answers SESSION_START with: version 1.0.0, MPS 0x8000,
# TX window 3, send timeout 16000 ms (protocol.md#session-parameters). Same TLV layout as
# spp_wire.SESSION_START but with the response opcode.
WATCH_CONFIG = bytes(
    [
        2,  # opcode START_SESSION_RESPONSE
        1,
        0x03,
        0x00,
        0x02,
        0x00,
        0x5F,  # version 02 00 5f, the SPP version the v1 probe also reports
        2,
        0x02,
        0x00,
        0x00,
        0x80,  # MPS 0x8000 (32768)
        3,
        0x02,
        0x00,
        0x03,
        0x00,  # TX window 3
        4,
        0x02,
        0x00,
        0x80,
        0x3E,  # send timeout 16000 ms
    ]
)

# The fixed capability the watch reports in its auth reply (session.md#authentication).
DEVICE_CAPABILITY = 52851550

# What an unknown (type, subtype) answers: the watch's common "not implemented" status.
DEFAULT_RESPONSE = "status: 1"

# A responder builds a reply body (text_format) from the request, or None for no reply.
Responder = Callable[[xiaomi_pb2.Command], str | None]

# 2/39: the workout types the firmware supports (142 on 2.2.111). Firmware-defined, not user
# state, so it is worth modelling; the responder keeps the seed compact.
_WORKOUT_TYPES = (
    1,
    2,
    8,
    15,
    6,
    3,
    14,
    4,
    5,
    200,
    201,
    202,
    203,
    204,
    205,
    206,
    207,
    16,
    12,
    7,
    11,
    13,
    300,
    302,
    324,
    303,
    304,
    305,
    306,
    307,
    308,
    309,
    301,
    310,
    311,
    312,
    313,
    314,
    315,
    316,
    317,
    318,
    319,
    320,
    321,
    322,
    323,
    325,
    327,
    328,
    326,
    329,
    330,
    331,
    332,
    333,
    399,
    400,
    401,
    402,
    403,
    404,
    405,
    406,
    407,
    408,
    409,
    410,
    411,
    412,
    499,
    500,
    501,
    502,
    503,
    504,
    505,
    506,
    507,
    508,
    509,
    510,
    511,
    609,
    601,
    619,
    600,
    602,
    603,
    604,
    605,
    606,
    607,
    608,
    610,
    611,
    612,
    613,
    614,
    615,
    616,
    617,
    618,
    621,
    622,
    623,
    624,
    625,
    626,
    708,
    709,
    710,
    700,
    707,
    701,
    702,
    703,
    704,
    705,
    706,
    800,
    801,
    802,
    803,
    804,
    805,
    806,
    807,
    808,
    809,
    810,
    620,
    627,
    811,
    900,
    901,
    902,
    903,
    904,
    10000,
    10001,
    10002,
)


def _respond_workout_types(_cmd: xiaomi_pb2.Command) -> str:
    entries = " ".join(f"workoutType {{ type: {t} unknown2: 1 }}" for t in _WORKOUT_TYPES)
    return f"system {{ workoutTypes {{ {entries} unknown2: 1 }} }}"


# 2/53: the widget-part catalogue (69 entries, Spanish locale on this watch). A responder keeps
# the seed compact; the titles are locale/device state and will differ on another watch.
_WIDGET_PARTS = (
    (1, 2, 3089, "Estadísticas"),
    (2, 2, 3105, "Estadísticas"),
    (1, 2, 3090, "Pasos"),
    (1, 2, 3346, "Pasos"),
    (2, 2, 3106, "Pasos"),
    (2, 2, 3362, "Pasos"),
    (1, 2, 3091, "Calorías"),
    (1, 2, 3347, "Calorías"),
    (2, 2, 3107, "Calorías"),
    (2, 2, 3363, "Calorías"),
    (1, 2, 3093, "Movimiento"),
    (1, 2, 3349, "Movimiento"),
    (2, 2, 3109, "Movimiento"),
    (2, 2, 3365, "Movimiento"),
    (1, 2, 3092, "Levantado"),
    (1, 2, 3348, "Levantado"),
    (2, 2, 3108, "Levantado"),
    (2, 2, 3364, "Levantado"),
    (1, 3, 4113, "Ritmo cardíaco"),
    (1, 3, 4369, "Ritmo cardíaco"),
    (2, 3, 4130, "Ritmo cardíaco"),
    (2, 3, 4386, "Ritmo cardíaco"),
    (4, 3, 4162, "Ritmo cardíaco"),
    (1, 20, 7185, "SpO₂"),
    (1, 20, 7441, "SpO₂"),
    (2, 20, 7202, "SpO₂"),
    (2, 20, 7458, "SpO₂"),
    (4, 20, 7234, "SpO₂"),
    (1, 4, 6161, "Estrés"),
    (1, 4, 6417, "Estrés"),
    (2, 4, 6178, "Estrés"),
    (2, 4, 6434, "Estrés"),
    (4, 4, 6209, "Estrés"),
    (1, 6, 8209, "Sueño"),
    (1, 6, 8465, "Sueño"),
    (2, 6, 8225, "Sueño"),
    (2, 6, 8481, "Sueño"),
    (4, 6, 8257, "Sueño"),
    (1, 16, 2065, "Entrenamiento"),
    (1, 16, 2321, "Entrenamiento"),
    (2, 16, 2081, "Entrenamiento"),
    (2, 16, 2337, "Entrenamiento"),
    (1, 9, 18450, "Eventos"),
    (1, 9, 18706, "Eventos"),
    (2, 9, 18465, "Eventos"),
    (1, 13, 10257, "Tiempo"),
    (1, 13, 10513, "Tiempo"),
    (2, 13, 10273, "Tiempo"),
    (2, 13, 10529, "Tiempo"),
    (1, 18, 14353, "Música"),
    (1, 18, 14609, "Música"),
    (2, 18, 14369, "Música"),
    (2, 18, 14625, "Música"),
    (1, 23, 17, "Batería"),
    (1, 12, 17425, "Temporizador"),
    (2, 12, 17442, "Temporizador"),
    (1, 29, 24593, "Puntuación de Vitalidad"),
    (1, 29, 24849, "Puntuación de Vitalidad"),
    (2, 29, 24609, "Puntuación de Vitalidad"),
    (2, 29, 24865, "Puntuación de Vitalidad"),
    (4, 29, 24641, "Puntuación de Vitalidad"),
    (1, 7, 5137, "Respiración"),
    (1, 7, 5393, "Respiración"),
    (2, 7, 5153, "Respiración"),
    (2, 7, 5409, "Respiración"),
    (1, 11, 16401, "Cronómetro"),
    (1, 10, 25617, "Alarma"),
    (1, 5, 18, "Linterna"),
    (4, 19, 11330, "Alexa"),
)


# Four "Entrenamiento" parts carry an explicit `subType: 0`; the rest omit it.
_WIDGET_PARTS_SUBTYPE0 = {(1, 16, 2065), (1, 16, 2321), (2, 16, 2081), (2, 16, 2337)}


def _respond_widget_parts(_cmd: xiaomi_pb2.Command) -> str:
    parts = []
    for t, f, i, title in _WIDGET_PARTS:
        sub = " subType: 0" if (t, f, i) in _WIDGET_PARTS_SUBTYPE0 else ""
        parts.append(f'widgetPart {{ type: {t} function: {f} id: {i} title: "{title}"{sub} }}')
    return f"system {{ widgetParts {{ {' '.join(parts)} }} }}"


def _respond_misc_setting_get(cmd: xiaomi_pb2.Command) -> str | None:
    """2/14: the reply is a miscSettingSet-shaped snapshot that depends on `setting`."""
    setting = cmd.system.miscSettingGet.setting
    if setting == 1:
        return (
            "system { miscSettingSet { miscNotificationSettings { wakeScreen: 2"
            " onlyWhenPhoneLocked: 1 onlyWhenWorn: 1 } } }"
        )
    if setting == 2:
        return (
            "system { miscSettingSet { miscNotificationSettings { wakeScreen: 0"
            " onlyWhenPhoneLocked: 0 } dndSync { enabled: 0 } } }"
        )
    return DEFAULT_RESPONSE


# Seeded command responses, as text_format bodies (or responders) parsed into a Command whose
# type/subtype echo the request. Grown by diffing against real captures; unknown ids answer the
# default.
DEFAULT_RESPONSES: dict[tuple[int, int], str | Responder] = {
    # `lastCharge` was missing from commands-tested.md until a 2.2.111 capture (2026-11-30).
    (2, 1): (
        "system { power { battery { level: 98 state: 2"
        " lastCharge { state: 0 timestampSeconds: 1795905105 } } } }"
    ),
    (2, 2): (
        'system { deviceInfo { serialNumber: "SIM" firmware: "2.2.111"'
        ' unknown3: "(null)" model: "M2351W1" } }'
    ),
    (2, 14): _respond_misc_setting_get,  # payload-dependent: setting 1 vs 2
    (
        2,
        24,
    ): "system { raiseToWake { mode: 2 start { hour: 8 minute: 0 } end { hour: 22 minute: 0 } } }",
    # read calls verified live on 2.2.111 (2026-11-30)
    (8, 2): 'health { activityRequestFileIds: "" }',
    (8, 29): "health { workoutStatusWatchV2 { status: 0 } }",
    (8, 35): "health { vitalityScore { sevenDay: false dailyProgress: false } }",
    # from commands-tested.md; not re-sent live so the active watchface is left alone
    (4, 1): "watchface { ack: 1 }",
    (4, 4): "watchface {}",  # install status: empty, verified live 2026-11-30
    (8, 8): (
        "health { spo2 { allDayCapable: 1 mode: SPO2_MODE_OFF"
        " alarmLow { alarmLowEnabled: false alarmLowThreshold: 80 } } }"
    ),
    (8, 42): (
        "health { goalsConfig { currentGoals { id: 1 } currentGoals { id: 2 }"
        " currentGoals { id: 3 } supportedGoals { id: 1 } supportedGoals { id: 2 }"
        " supportedGoals { id: 3 } supportedGoals { id: 4 } } }"
    ),
    (2, 39): _respond_workout_types,  # firmware workout-type list (142 entries)
    # alarm layout, verified live 2026-11-30 (a snapshot of the current alarms)
    (17, 0): (
        "schedule { alarms { alarm { id: 1 alarmDetails { time { hour: 8 minute: 39 }"
        " repeatMode: 4 enabled: false smart: 2 } }"
        " alarm { id: 2 alarmDetails { time { hour: 12 minute: 30 }"
        " repeatMode: 0 enabled: false smart: 2 } }"
        " alarm { id: 0 alarmDetails { time { hour: 18 minute: 50 }"
        " repeatMode: 0 enabled: false smart: 2 } }"
        " maxAlarms: 10 unknown4: 1 } }"
    ),
    # device-state snapshots from the 2026-11-30 capture (differ with user config and locale)
    (4, 0): (
        'watchface { watchfaceList { watchface { id: "120917343714" name: "Swirl"'
        ' active: false canDelete: false unknown11: 0 } watchface { id: "120917343716"'
        ' name: "Dynamic data" active: false canDelete: false unknown11: 0 } watchface'
        ' { id: "120917343715" name: "Step space" active: true canDelete: false unknown11: 0 }'
        ' watchface { id: "120917344160" name: "Twilight" active: false canDelete: true'
        ' unknown6: 1 unknown11: 0 } watchface { id: "120917343665" name: "Light burst"'
        " active: false canDelete: true unknown6: 1 unknown11: 0 } watchface"
        ' { id: "120917399999" name: "Pip-Boy" active: false canDelete: true'
        " unknown6: 1 unknown11: 0 } } }"
    ),
    # the out-of-range times match the real watch; the HourMinute mapping is known-broken here
    (8, 12): (
        "health { standingReminder { enabled: true start { hour: 14 minute: 96 }"
        " end { hour: 14 minute: 96 } dnd: true dndStart { hour: 17 minute: 2 }"
        " dndEnd { hour: 160 minute: 30 } } }"
    ),
    (2, 51): (
        "system { widgetScreens { widgetScreen { id: 1 layout: 2 widgetPart { type: 2"
        ' function: 13 id: 10273 title: "Tiempo" appId: "" unknown7: "" } widgetPart'
        ' { type: 1 function: 6 id: 8465 title: "Sueño" appId: "" unknown7: "" } widgetPart'
        ' { type: 1 function: 16 id: 2321 title: "Correr al aire libre" subType: 1'
        ' appId: "" unknown7: "" } } widgetScreen { id: 2 layout: 1 widgetPart { type: 1'
        ' function: 3 id: 4113 title: "Ritmo cardíaco" appId: "" unknown7: "" } widgetPart'
        ' { type: 1 function: 20 id: 7441 title: "SpO₂" appId: "" unknown7: "" } widgetPart'
        ' { type: 1 function: 7 id: 5393 title: "Respiración" appId: "" unknown7: "" }'
        ' widgetPart { type: 1 function: 4 id: 6161 title: "Estrés" appId: "" unknown7: "" } }'
        " widgetScreen { id: 3 layout: 128 widgetPart { type: 4 function: 19 id: 11330"
        ' title: "Alexa" appId: "" unknown7: "" } } widgetScreen { id: 4 layout: 4'
        ' widgetPart { type: 1 function: 10 id: 25617 title: "Alarma" appId: "" unknown7: "" }'
        ' widgetPart { type: 1 function: 12 id: 17425 title: "Temporizador" appId: ""'
        ' unknown7: "" } widgetPart { type: 2 function: 18 id: 14625 title: "Música"'
        ' appId: "" unknown7: "" } } widgetsCapabilities { minWidgets: 1 maxWidgets: 4'
        " supportedLayoutStyles: 135 } } }"
    ),
    (2, 53): _respond_widget_parts,
    # write acknowledgements, from commands-tested.md (not re-sent to avoid side effects)
    (2, 15): "status: 0",
    (2, 18): "status: 0",
    (17, 5): "schedule { ackId: 0 }",
}

# Commands the watch ACKs at transport level but does not answer (commands-tested.md).
# 2/25 (raise-to-wake set), 8/3 (past activity), 17/6/17/16 (weekday info, alert/dismiss).
SILENT: set[tuple[int, int]] = {(2, 25), (8, 3), (8, 30), (17, 6), (17, 16)}

READ_TIMEOUT = 5.0  # seconds the sim waits between frames


def _v1_response(payload: bytes) -> bytes:
    """Build a v1 frame carrying *payload*, mirroring the request layout parse_v1 reads.

    ``parse_v1`` lays the frame out as ``preamble | ch | flags | len | opcode | serial |
    dtype | payload | epilogue``, where the length field counts ``opcode + serial + dtype +
    payload`` (see ``tests/test_spp_wire.py::TestParseV1``).
    """
    return (
        V1_PREAMBLE
        + bytes([0x00, 0xC0])
        + struct.pack("<H", 3 + len(payload))
        + bytes([0x00, 0x00, 0x00])
        + payload
        + V1_EPILOGUE
    )


class SocketLink:
    """A byte link with the same interface as ``spp_wire.Rfcomm``, over one end of a socketpair.

    ``Rfcomm`` opens a Bluetooth socket; this opens nothing, so the client and the simulator
    can share a process over ``socket.socketpair()``. The client only uses the ``.send``,
    ``.fill``, ``.buf`` and ``.close`` attributes, so any object with those methods works.
    """

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.buf = b""

    def send(self, data: bytes) -> None:
        log("TX", data.hex(" "))
        view = memoryview(data)
        while view:
            written = self.sock.send(view)
            view = view[written:]

    def fill(self, timeout: float) -> bool:
        """Append the next chunk to ``buf``; False when nothing arrived within *timeout*."""
        readable, _, _ = select.select([self.sock], [], [], timeout)
        if not readable:
            return False
        chunk = self.sock.recv(4096)
        if not chunk:
            raise ConnectionError("peer closed the link")
        log("RX", chunk.hex(" "))
        self.buf += chunk
        return True

    def close(self) -> None:
        self.sock.close()


class WatchSim:
    """The watch side of the SPP v2 protocol: handshake, auth and command dispatch.

    Server ARQ mirrors the client's selective-repeat rules (arq.md): in-order DATA is ACKed
    at once, an out-of-order frame is NAKed, a stale duplicate (seq delta >= 128) is dropped,
    and its own DATA frames are retransmitted on NAK.
    """

    def __init__(
        self,
        secret: bytes,
        link: SocketLink,
        responses: dict[tuple[int, int], str | Responder] | None = None,
        silent: set[tuple[int, int]] | None = None,
        default_response: str = DEFAULT_RESPONSE,
    ) -> None:
        self.secret = secret
        self.link = link
        self.responses = dict(responses if responses is not None else DEFAULT_RESPONSES)
        self.silent = set(silent if silent is not None else SILENT)
        self.default_response = default_response
        self.sess: Session | None = None
        self.rx_expect = 0  # next expected client seq
        self.tx_next = 0  # next watch seq
        self._sent: dict[int, bytes] = {}  # seq -> encoded DATA frame, for retransmit
        self.client_config: dict[int, bytes] = {}

    # -- low level
    def _send(self, ptype: int, seq: int, payload: bytes) -> bytes:
        frame = encode_v2(ptype, seq, payload)
        self.link.send(frame)
        return frame

    def _send_data(self, opcode: int, payload: bytes) -> None:
        """Send one DATA frame on channel 1, encrypted or plain, tracking it for retransmit."""
        body = bytes([CH_PROTOBUF, opcode]) + (
            self.sess.encrypt_v2(payload) if opcode == OP_WRITE_ENC else payload
        )
        seq = self.tx_next
        self._sent[seq] = self._send(T_DATA, seq, body)
        self.tx_next = (seq + 1) & 0xFF

    def _read_v2(self, timeout: float = READ_TIMEOUT) -> tuple[int, int, bytes]:
        """Read the next complete v2 frame, returning ``(ptype, seq, payload)``."""
        while True:
            res = parse_v2(self.link.buf)
            if res is None:  # incomplete: wait for more bytes
                self.link.fill(timeout)
                continue
            ptype, seq, payload, used = res
            self.link.buf = self.link.buf[used:]
            if ptype is None:  # junk / CRC skip
                continue
            return ptype, seq, payload

    def _release(self, seq: int) -> None:
        """Release tracked frames up to and including *seq* (an ACK from the client)."""
        if seq not in self._sent:
            return
        for s in list(self._sent):
            del self._sent[s]
            if s == seq:
                break

    def _retransmit_all(self) -> None:
        for s in list(self._sent):
            self.link.send(self._sent[s])

    def _ack_client_data(self, seq: int) -> bool:
        """ACK or NAK a client DATA frame; True when in-order and worth processing."""
        diff = (seq - self.rx_expect) & 0xFF
        if diff >= 128:  # stale duplicate
            return False
        if seq != self.rx_expect:
            self._send(T_NACK, self.rx_expect, b"")
            return False
        self.rx_expect = (seq + 1) & 0xFF
        self._send(T_ACK, seq, b"")
        return True

    # -- handshake phases
    def _version_probe(self) -> None:
        end = time.time() + READ_TIMEOUT
        while time.time() < end:
            pkt, used = parse_v1(self.link.buf)
            if pkt is not None:
                self.link.buf = self.link.buf[used:]
                if pkt["channel"] == 0:
                    self.link.send(_v1_response(VERSION_BYTES))
                    return
                continue
            self.link.fill(end - time.time())
        raise RuntimeError("no SPP v1 version probe from the client")

    def _session_start(self) -> None:
        ptype, _seq, payload = self._read_v2()
        if ptype != T_SESSION:
            raise RuntimeError(f"expected SESSION start, got frame type {ptype}")
        self.client_config = parse_session_config(payload)
        self._send(T_SESSION, 0, WATCH_CONFIG)

    def _authenticate(self) -> None:
        # Step 1: appVerify (1/26), plaintext.
        cmd = self._recv_command()[1]
        if not (cmd.type == 1 and cmd.auth.HasField("appVerify")):
            raise RuntimeError("expected auth appVerify (1/26)")
        phone_nonce = cmd.auth.appVerify.nonce
        watch_nonce = secrets.token_bytes(16)
        keys = derive_keys(self.secret, phone_nonce, watch_nonce)
        # The watch derives the same 64 bytes but in swapped roles: it encrypts with what the
        # client calls dec_key, and decrypts with what the client calls enc_key.
        self.sess = Session(self.secret)
        self.sess.enc_key = keys[0:16]  # watch -> client
        self.sess.dec_key = keys[16:32]  # client -> watch

        reply = xiaomi_pb2.Command(type=1, subtype=26)
        reply.auth.deviceVerify.nonce = watch_nonce
        reply.auth.deviceVerify.hmac = hmac_sha256(keys[0:16], watch_nonce + phone_nonce)
        self._send_data(OP_WRITE, reply.SerializeToString())

        # Step 3: appConfirm (1/27), plaintext. Verify the client's proof.
        cmd = self._recv_command()[1]
        if not (cmd.type == 1 and cmd.auth.HasField("appConfirm")):
            raise RuntimeError("expected auth appConfirm (1/27)")
        expected = hmac_sha256(keys[16:32], phone_nonce + watch_nonce)
        if not hmac.compare_digest(expected, cmd.auth.appConfirm.encryptedNonces):
            raise RuntimeError("client HMAC mismatch -> wrong auth key")

        reply = xiaomi_pb2.Command(type=1, subtype=27)
        reply.auth.authStep4.unknown1 = True
        reply.auth.authStep4.device_capability = DEVICE_CAPABILITY
        self._send_data(OP_WRITE, reply.SerializeToString())

    # -- dispatch
    def _recv_command(self) -> tuple[int, xiaomi_pb2.Command]:
        """Wait for the next channel-1 DATA frame and return ``(opcode, Command)``."""
        while True:
            ptype, seq, payload = self._read_v2()
            if ptype == T_ACK:
                self._release(seq)
                continue
            if ptype == T_NACK:
                self._retransmit_all()
                continue
            if ptype != T_DATA:
                continue
            if not self._ack_client_data(seq):
                continue
            if len(payload) < 2:
                continue
            ch, op = payload[0] & 0x0F, payload[1]
            data = payload[2:]
            if op == OP_WRITE_ENC:
                data = self.sess.decrypt_v2(data)
            cmd = xiaomi_pb2.Command()
            try:
                cmd.ParseFromString(data)
            except Exception:  # noqa: BLE001 - a non-Command payload is dropped like the LCPU
                continue
            log(f"sim recv {cmd.type}/{cmd.subtype} on ch{ch}")
            return op, cmd

    def _answer(self, cmd: xiaomi_pb2.Command) -> None:
        key = (cmd.type, cmd.subtype)
        if key in self.silent:
            log(f"sim: {cmd.type}/{cmd.subtype} silent (no reply)")
            return
        entry = self.responses.get(key, self.default_response)
        body = entry(cmd) if callable(entry) else entry
        if body is None:
            log(f"sim: {cmd.type}/{cmd.subtype} responder returned no reply")
            return
        reply = xiaomi_pb2.Command(type=cmd.type, subtype=cmd.subtype)
        text_format.Parse(body, reply)
        self._send_data(OP_WRITE_ENC, reply.SerializeToString())

    def _dispatch_loop(self) -> None:
        while True:
            op, cmd = self._recv_command()
            if op == OP_READ:  # a read on channel 1 is ACKed but unanswered, like channel 2
                log(f"sim: OP_READ ignored ({cmd.type}/{cmd.subtype})")
                continue
            self._answer(cmd)

    def serve(self) -> None:
        """Run the full server: handshake then dispatch, until the link closes."""
        try:
            self._version_probe()
            self._session_start()
            self._authenticate()
            self._dispatch_loop()
        except ConnectionError:
            return


def main() -> None:
    p = argparse.ArgumentParser(
        description="Run the SPP client against an in-process watch simulator (read-only).",
        epilog="Usage: uv run python src/watch_sim.py --send 2 1",
    )
    p.add_argument(
        "--send",
        nargs=2,
        type=int,
        action="append",
        metavar=("TYPE", "SUBTYPE"),
        help="Send a command (type subtype) after connecting, repeatable",
    )
    p.add_argument(
        "--payload",
        default=None,
        help="Payload as text_format for a single --send (overrides the empty body)",
    )
    p.add_argument(
        "--listen",
        type=float,
        default=0,
        metavar="SECONDS",
        help="Listen for unsolicited frames for SECONDS after the sends",
    )
    p.add_argument(
        "--timeout",
        type=float,
        default=8,
        metavar="SECONDS",
        help="Per-command wait for a response (default 8)",
    )
    p.add_argument(
        "--capture",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="Record every frame to PATH as NDJSON (default: captures/<timestamp>.ndjson)",
    )
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args()
    set_verbose(a.verbose)
    if a.payload and not a.send:
        p.error("--payload requires --send")
    if a.payload and len(a.send) > 1:
        p.error("--payload applies to a single --send")

    # Imported lazily: the simulator core does not depend on the client, only this demo does.
    from xiaomi_client import Capture, XiaomiWatch, build_command, default_capture_path

    secret = secrets.token_bytes(16)  # a fresh key for this in-process session
    left, right = socket.socketpair()

    capture = Capture(a.capture or default_capture_path()) if a.capture is not None else None
    if capture:
        print(f"Capturing every frame to {capture.path}")

    sim = WatchSim(secret, SocketLink(right))
    thread = threading.Thread(target=sim.serve, daemon=True)
    thread.start()

    watch = XiaomiWatch("00:00:00:00:00:00", CH_PROTOBUF, secret, capture=capture)
    try:
        watch.connect(link=SocketLink(left))
        for ctype, subtype in a.send or []:
            watch.send_command(build_command(ctype, subtype, a.payload))
            reply = watch.wait_for(ctype, subtype, a.timeout)
            if reply is None:
                print(f"[{ctype}/{subtype}] (no answer)")
            else:
                print(
                    f"[{reply.type}/{reply.subtype}] {text_format.MessageToString(reply, as_one_line=True)}"
                )
        if a.listen:
            watch.listen(a.listen)
    finally:
        watch.close()  # closes the client end; the sim sees EOF and serve() returns
        thread.join(timeout=1)
        right.close()  # safe only after the sim thread has stopped selecting on it
        left.close()
        if capture:
            capture.close()
            print(f"Capture written to {capture.path}")


if __name__ == "__main__":
    main()
