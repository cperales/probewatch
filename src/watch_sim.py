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
from watch_sim_data import DEFAULT_RESPONSE, DEFAULT_RESPONSES, SILENT, Responder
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

    REALTIME_INTERVAL = 1.0  # seconds between unsolicited 8/47 realTimeStats frames
    FIND_DEVICE_DELAY = 3.0  # seconds after 2/18 before the findDevice: 1 report

    def __init__(
        self,
        secret: bytes,
        link: SocketLink,
        responses: dict[tuple[int, int], str | Responder] | None = None,
        silent: set[tuple[int, int]] | None = None,
        default_response: str = DEFAULT_RESPONSE,
        session_seconds: float | None = None,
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
        # Timed behaviour: unsolicited frames and the ~22 s session teardown.
        self._events: list[tuple[float, Callable[[], None]]] = []
        self._closed = False
        self._streaming = False
        self._session_seconds = session_seconds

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

    def _schedule(self, delay: float, action: Callable[[], None]) -> None:
        self._events.append((time.time() + delay, action))

    def _next_event(self) -> float | None:
        return min((due for due, _ in self._events), default=None)

    def _flush_events(self) -> None:
        """Run due scheduled actions; raise ConnectionError once the session is closed."""
        now = time.time()
        due = [item for item in self._events if item[0] <= now]
        self._events = [item for item in self._events if item[0] > now]
        for _, action in due:
            action()
            if self._closed:
                raise ConnectionError("sim ended the session")

    def _emit(self, cmd: xiaomi_pb2.Command) -> None:
        self._send_data(OP_WRITE_ENC, cmd.SerializeToString())

    @staticmethod
    def _command(ctype: int, subtype: int, body: str) -> xiaomi_pb2.Command:
        cmd = xiaomi_pb2.Command(type=ctype, subtype=subtype)
        text_format.Parse(body, cmd)
        return cmd

    def _read_frame(self, timeout: float = READ_TIMEOUT) -> tuple[int, int, bytes] | None:
        """Read one frame, waking early to run a scheduled event; None on timeout."""
        end = time.time() + timeout
        while True:
            res = parse_v2(self.link.buf)
            if res is not None:
                ptype, seq, payload, used = res
                self.link.buf = self.link.buf[used:]
                if ptype is None:  # junk / CRC skip
                    continue
                return ptype, seq, payload
            now = time.time()
            if now >= end:
                return None
            wait = end - now
            nxt = self._next_event()
            if nxt is not None:
                wait = min(wait, max(0.0, nxt - now))
            if wait <= 0:
                return None
            if not self.link.fill(wait):
                return None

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
            self._flush_events()
            frame = self._read_frame()
            if frame is not None:
                self._handle_frame(*frame)

    def _handle_frame(self, ptype: int, seq: int, payload: bytes) -> None:
        if ptype == T_ACK:
            self._release(seq)
        elif ptype == T_NACK:
            self._retransmit_all()
        elif ptype == T_DATA and self._ack_client_data(seq):
            self._process_command(payload)

    def _process_command(self, payload: bytes) -> None:
        if len(payload) < 2:
            return
        ch, op = payload[0] & 0x0F, payload[1]
        data = payload[2:]
        if op == OP_WRITE_ENC:
            data = self.sess.decrypt_v2(data)
        cmd = xiaomi_pb2.Command()
        try:
            cmd.ParseFromString(data)
        except Exception:  # noqa: BLE001 - a non-Command payload is dropped like the LCPU
            return
        log(f"sim recv {cmd.type}/{cmd.subtype} on ch{ch}")
        if op == OP_READ:  # a read on channel 1 is ACKed but unanswered, like channel 2
            log(f"sim: OP_READ ignored ({cmd.type}/{cmd.subtype})")
            return
        self._answer(cmd)
        self._side_effects(cmd)

    def _side_effects(self, cmd: xiaomi_pb2.Command) -> None:
        """Timed follow-ups: the 8/45 live stream and the 2/18 find-device alert end."""
        key = (cmd.type, cmd.subtype)
        if key == (8, 45):
            self._start_realtime_stream()
        elif key == (2, 18):
            body = "system { findDevice: 1 }"
            self._schedule(self.FIND_DEVICE_DELAY, lambda: self._emit(self._command(2, 18, body)))

    def _start_realtime_stream(self, interval: float | None = None) -> None:
        """Emit an unsolicited 8/47 realTimeStats every *interval* seconds until teardown."""
        if self._streaming:
            return
        self._streaming = True
        interval = self.REALTIME_INTERVAL if interval is None else interval
        # A snapshot: the watch was not worn, so heartRate reads 0.
        body = "health { realTimeStats { steps: 0 calories: 0 heartRate: 0 } }"

        def tick() -> None:
            self._emit(self._command(8, 47, body))
            self._schedule(interval, tick)

        self._schedule(interval, tick)

    def _teardown(self) -> None:
        """End the session the way the watch does: close the link."""
        self._closed = True
        self.link.close()

    def serve(self) -> None:
        """Run the full server: handshake then dispatch, until the link closes."""
        try:
            self._version_probe()
            self._session_start()
            self._authenticate()
            if self._session_seconds is not None:
                self._schedule(self._session_seconds, self._teardown)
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
        "--session-seconds",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Close the simulated session this long after auth (default: never)",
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

    sim = WatchSim(secret, SocketLink(right), session_seconds=a.session_seconds)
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
