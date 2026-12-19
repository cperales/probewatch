# SPDX-License-Identifier: AGPL-3.0-or-later
"""Talk to the Redmi Watch 5 Active over Xiaomi's SPP protocol, from Linux.

Python port of the relevant parts of Gadgetbridge, modified for this repository in
November 2026. Gadgetbridge is AGPL-3.0-or-later:
https://codeberg.org/Freeyourgadget/Gadgetbridge

  service/devices/xiaomi/XiaomiSppSupport.java     (version probe, protocol switch)
  service/devices/xiaomi/XiaomiSppPacketV1/V2.java (framing)
  service/devices/xiaomi/XiaomiSppProtocolV2.java  (session, acks)
  service/devices/xiaomi/XiaomiAuthService.java    (handshake, crypto)

Prerequisites:
  * watch bound to Mi Fitness (that is what creates the auth key) and paired
    with this PC at Bluetooth level (src/pair_watch.py --direct)
  * phone Bluetooth OFF (the watch talks to one client at a time)
  * auth key (32 hex chars) in secrets/auth_key.txt

Console usage:
  uv run python src/xiaomi_client.py --send 2 34                 # empty get
  uv run python src/xiaomi_client.py --send 2 25 \\
      --payload 'type: 2 subtype: 25 system { raiseToWake { mode: 2 } }'
  uv run python src/xiaomi_client.py --send 2 18 --listen 10     # find-device, then listen
  uv run python src/xiaomi_client.py --send 2 18 --channel 6     # send on channel 6 (OTA)
  uv run python src/xiaomi_client.py --send 2 18 --opcode read   # query opcode
  uv run python src/xiaomi_client.py --ota-require               # read-only OTA handshake
  uv run python src/xiaomi_client.py --mass-push FW.bin         # ota_type=2 mass-channel push
  uv run python src/xiaomi_client.py --watchface-push FACE.bin  # install a watchface .bin
  uv run python src/xiaomi_client.py --rpk-install APP.rpk       # install a Vela QuickApp .rpk
  uv run python src/xiaomi_client.py --listen 30                 # connect, dump unsolicited
  uv run python src/xiaomi_client.py --capture                   # record every frame, NDJSON

Legacy usage (hardcoded queries):
  uv run python src/xiaomi_client.py [MAC] [--channel 2] [-v]
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import hmac
import json
import locale
import os
import struct
import sys
import time
import zipfile
from collections.abc import Iterator
from pathlib import Path

from google.protobuf import text_format

from mass_transfer import mass_push, rpk_list_command, rpk_push, watchface_push
from ota_codec import (
    OTA_CMD_DATA,
    OTA_CMD_ERROR,
    OTA_CMD_NAMES,
    OTA_CMD_PROGRESS,
    OTA_CMD_REQUIRE,
    OtaReassembler,
    decode_ota_data,
    decode_ota_error,
    decode_ota_progress,
    decode_ota_require,
    ota_require_segment,
    parse_ota_command,
)
from spp_crypto import Session, hmac_sha256
from spp_log import is_verbose, log, set_verbose
from spp_wire import (
    CH_OTA,
    CH_PROTOBUF,
    CHANNEL_NAMES,
    OP_READ,
    OP_WRITE,
    OP_WRITE_ENC,
    SESSION_START,
    SPP_CHANNEL,
    T_ACK,
    T_DATA,
    T_NACK,
    T_SESSION,
    V1_VERSION_REQUEST,
    Rfcomm,
    encode_v2,
    parse_session_config,
    parse_v1,
    parse_v2,
)
from watch_secrets import resolve_mac
from xiaomi_protos import wear_account_pb2, xiaomi_pb2

ROOT = Path(__file__).resolve().parent.parent
KEY_FILE = ROOT / "secrets" / "auth_key.txt"

# --------------------------------------------------------------------------- capture
CAPTURE_DIR = ROOT / "captures"


def default_capture_path() -> Path:
    return CAPTURE_DIR / (time.strftime("%Y%m%dT%H%M%S") + ".ndjson")


class Capture:
    """Record every SPP frame, both directions, as one JSON object per line.

    RX payloads are stored after decryption and TX payloads before encryption, so a
    record always holds the protobuf bytes and never the ciphertext: records are
    comparable regardless of the opcode a frame used. Timestamps are relative to the
    moment the file was opened, which is what makes reply-vs-periodic analysis possible.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "w", encoding="utf-8")  # noqa: SIM115 - kept open for the run
        self._start = time.time()

    def frame(
        self,
        direction: str,
        ftype: int,
        seq: int,
        channel: int | None = None,
        opcode: int | None = None,
        data: bytes = b"",
        note: str | None = None,
    ):
        record = {"t": round(time.time() - self._start, 3), "dir": direction, "type": ftype}
        if channel is not None:
            record["ch"] = channel
        if opcode is not None:
            record["op"] = opcode
        record["seq"] = seq
        record["len"] = len(data)
        record["hex"] = data.hex()
        if note:
            record["note"] = note
        self._fh.write(json.dumps(record) + "\n")
        self._fh.flush()  # a crash must not cost the frames captured so far

    def close(self) -> None:
        self._fh.close()


# --------------------------------------------------------------------------- client
# Sending anything resets the watch's ~20 s idle timer, so a long listen needs a ping.
KEEPALIVE_COMMAND = (2, 1)  # battery: read-only, cheap, always answered


class XiaomiWatch:
    """SPP v2 client with selective-repeat ARQ (window 32, 10 s retransmit).

    The peer runs a real selective-repeat ARQ on top of the ``A5 A5`` framing.
    This class tracks a send window, delays ACKs, detects duplicates, and
    retransmits on NAK or timeout.
    """

    # ARQ parameters (from Gadgetbridge's SAR_DEFAULT_* constants)
    TX_WINDOW: int = 32  # max unacked DATA frames in flight
    REMOTE_WINDOW: int = 4  # peer's advertised window
    SEND_TIMEOUT: float = 10.0  # retransmit unacked DATA after this many seconds
    CUM_ACK_TIMEOUT: float = 0.5  # flush a delayed ACK after a quiet burst
    ACK_THRESHOLD: int = TX_WINDOW * 2 // 3  # pending ACKs that force an immediate ACK

    def __init__(self, mac: str, l2_channel: int, secret: bytes, capture: Capture | None = None):
        self.mac, self.l2_channel = mac, l2_channel
        self.sess = Session(secret)
        self.tx_base: int = 0  # oldest unacked seq
        self.tx_next: int = 0  # next seq to send
        self.rx_expect: int = 0  # next expected incoming seq
        self.rx_pending: int = 0  # in-order DATA frames received since the last ACK
        self.ack_deadline: float | None = None  # when to flush the delayed ACK
        self.inbox: list[xiaomi_pb2.Command] = []
        self.link: Rfcomm | None = None
        self.capture = capture
        # Insertion-ordered: oldest unacked first. An ACK releases every entry up to its seq.
        self._sent: dict[int, bytes] = {}  # seq -> encoded DATA frame
        self._sent_times: dict[int, float] = {}  # seq -> last send timestamp
        self.ota = OtaReassembler()  # joins the segments of a multi-segment channel-6 body
        self.ota_replies: list[tuple[int, bytes]] = []  # decoded channel-6 commands
        self.peer_window: int | None = None  # watch's advertised TX_WIN (from SESSION config)

    @property
    def pending_count(self) -> int:
        """Number of DATA frames sent but not ACKed yet."""
        return len(self._sent)

    @property
    def send_window(self) -> int:
        """Max DATA frames in flight.

        The watch advertises TX_WIN 3, but pacing to it collapses throughput (the ACK is
        delayed ~500 ms, so 3 frames/cycle is ~16 KB/s); the ARQ tolerates the 32-frame
        window and reaches ~150 KB/s, so keep TX_WINDOW.
        """
        return self.TX_WINDOW

    # -- low level
    def _send_data(self, opcode: int, payload: bytes) -> bytes | None:
        """Build and send a DATA frame, returning the full encoded frame for retransmit.

        Returns ``None`` when the send window is full; the caller should pump
        the link until space opens.
        """
        if self.pending_count >= self.send_window:
            log(f"window full ({self.pending_count}/{self.send_window}), cannot send")
            return None

        body = bytes([self.l2_channel & 0x0F, opcode]) + (
            self.sess.encrypt_v2(payload) if opcode == OP_WRITE_ENC else payload
        )
        seq = self.tx_next
        frame = encode_v2(T_DATA, seq, body)
        self.link.send(frame)
        self.tx_next = (seq + 1) & 0xFF
        self._sent[seq] = frame
        self._sent_times[seq] = time.time()
        if self.capture:
            self.capture.frame("tx", T_DATA, seq, self.l2_channel, opcode, payload)
        return frame

    def send_raw(self, opcode: int, payload: bytes, timeout: float = 30.0) -> bytes | None:
        """Send a DATA frame, pumping the link until the TX window opens.

        Returns the encoded frame, or ``None`` if the window never opened within *timeout*.
        Pumps in short slices so an ACK that arrives mid-wait is acted on at once instead
        of after the whole timeout: with the watch's delayed ACKs this is the difference
        between ~80 KB/s and a push that fits inside the ~25 s session.
        """
        deadline = time.time() + timeout
        frame = self._send_data(opcode, payload)
        while frame is None and time.time() < deadline:
            self._pump(min(0.02, deadline - time.time()))
            frame = self._send_data(opcode, payload)
        return frame

    @contextlib.contextmanager
    def use_channel(self, channel: int) -> Iterator[None]:
        """Send on *channel* inside the block, restoring `l2_channel` afterwards."""
        saved = self.l2_channel
        self.l2_channel = channel
        try:
            yield
        finally:
            self.l2_channel = saved

    def send_command(self, cmd: xiaomi_pb2.Command) -> None:
        log("send cmd", cmd.type, cmd.subtype)
        if cmd.type == 1:  # auth -> plaintext on the protobuf channel
            self._send_data(OP_WRITE, cmd.SerializeToString())
        else:
            self._send_data(OP_WRITE_ENC, cmd.SerializeToString())

    def _send_ack(self, seq: int) -> None:
        """Send an ACK frame for *seq*."""
        self.link.send(encode_v2(T_ACK, seq, b""))
        log("ack", seq)

    def _send_nak(self, seq: int) -> None:
        """Ask the peer to retransmit from *seq* (the first frame we are missing)."""
        self.link.send(encode_v2(T_NACK, seq, b""))
        log("nak, watch expects", seq)

    def _retransmit(self, seq: int) -> None:
        """Resend a tracked DATA frame verbatim and restart its timeout."""
        frame = self._sent.get(seq)
        if frame is None:
            return
        log("retransmitting seq", seq)
        self.link.send(frame)
        self._sent_times[seq] = time.time()

    def _ack_received(self, seq: int) -> None:
        """Release every tracked frame up to and including *seq*.

        Sequence numbers are 8 bit and wrap, so *seq* is looked up in the
        insertion-ordered ``_sent`` map instead of being compared numerically:
        an ACK for a frame we never sent releases nothing.
        """
        if seq not in self._sent:
            log(f"ack for untracked seq {seq}, ignoring")
            return
        released = 0
        for s in list(self._sent):
            del self._sent[s]
            self._sent_times.pop(s, None)
            released += 1
            if s == seq:
                break
        self.tx_base = (seq + 1) & 0xFF
        log(f"ack {seq} ({released} released, {self.pending_count} pending)")

    def _ack_now(self, seq: int) -> None:
        """Send the cumulative ACK for *seq* and drop any pending delayed ACK."""
        self._send_ack(seq & 0xFF)
        self.rx_pending = 0
        self.ack_deadline = None

    def _flush_due(self) -> None:
        """Fire the delayed ACK and any per-frame retransmit timers that are due."""
        now = time.time()
        if self.ack_deadline is not None and now >= self.ack_deadline:
            # rx_expect is the first missing seq, so this ACKs everything before it.
            self._ack_now(self.rx_expect - 1)
        for seq, sent_at in list(self._sent_times.items()):
            if now - sent_at >= self.SEND_TIMEOUT:
                self._retransmit(seq)

    def _pump(self, timeout: float):
        """Read and handle frames until ``timeout`` seconds pass without a complete frame.

        Implements the SAR selective-repeat ARQ:
        - Delayed ACKs: immediate for payload[0] in {1, 8} or after
          ``ACK_THRESHOLD`` pending frames, otherwise after 500 ms of quiet.
        - Duplicate suppression (unsigned diff >= 128 → drop silently).
        - Out-of-order NAK carrying the first missing seq.
        - Retransmit on timeout (10 s, per frame) and on NAK (range retransmit).
        - Window accounting (refuse to send past 32 unacked frames).
        """
        end = time.time() + timeout
        while True:
            self._flush_due()

            res = parse_v2(self.link.buf)
            if res is None:
                now = time.time()
                remaining = end - now
                if remaining <= 0:
                    return
                # Never sleep past a timer: cap the read by the next deadline so the
                # delayed ACK and retransmits fire even when the peer is quiet.
                wait = remaining
                ack_due = self.ack_deadline
                if ack_due is not None:
                    wait = min(wait, max(0.0, ack_due - now))
                retransmit_due = None
                if self._sent_times:
                    retransmit_due = min(self._sent_times.values()) + self.SEND_TIMEOUT
                    wait = min(wait, max(0.0, retransmit_due - now))
                if self.link.fill(wait):
                    continue
                now = time.time()
                if now >= end:
                    return
                if (ack_due is not None and now >= ack_due) or (
                    retransmit_due is not None and now >= retransmit_due
                ):
                    continue  # a timer was the reason the read ended; service it
                return

            ptype, seq, payload, used = res
            self.link.buf = self.link.buf[used:]
            if ptype is None:
                continue

            if ptype != T_DATA and self.capture:
                self.capture.frame("rx", ptype, seq, data=payload)

            if ptype == T_ACK:
                self._ack_received(seq)

            elif ptype == T_NACK:
                log("nack, watch expects", seq)
                # The peer ACKs whatever it already had: release up to seq-1 first.
                previous = (seq - 1) & 0xFF
                if previous in self._sent:
                    self._ack_received(previous)
                if not self._sent or next(iter(self._sent)) != seq:
                    log(f"nack for seq {seq}, which is not the oldest unacked, ignoring")
                    continue
                # Retransmit every unacked frame from seq onwards, oldest first.
                for s in list(self._sent):
                    self._retransmit(s)

            elif ptype == T_SESSION:
                cfg = parse_session_config(payload)
                if cfg.get(3):
                    self.peer_window = struct.unpack_from("<H", cfg[3])[0]
                log(
                    "session config from watch",
                    {k: v.hex() for k, v in cfg.items()},
                    "peer_window",
                    self.peer_window,
                )
                self.session_ok = True

            elif ptype == T_DATA:
                # Duplicate detection (unsigned arithmetic)
                diff = (seq - self.rx_expect) & 0xFF
                if diff >= 128:
                    log(f"stale duplicate seq {seq}, dropping")
                    continue

                # Out-of-order: NAK the first missing seq so the peer resends from there.
                if seq != self.rx_expect:
                    log(f"out-of-order seq {seq}, expected {self.rx_expect}, sending NAK")
                    if self.rx_pending:
                        self._ack_now(self.rx_expect - 1)
                    self._send_nak(self.rx_expect)
                    continue

                # In-order: process
                self.rx_expect = (seq + 1) & 0xFF
                self.rx_pending += 1

                # Immediate for "control" channels 1 and 8, or once enough ACKs are pending;
                # otherwise a 500 ms timer (armed once, not reset by every frame) flushes it.
                if (
                    len(payload) < 2
                    or payload[0] in (1, 8)
                    or self.rx_pending >= self.ACK_THRESHOLD
                ):
                    self._ack_now(seq)
                elif self.ack_deadline is None:
                    self.ack_deadline = time.time() + self.CUM_ACK_TIMEOUT

                if len(payload) < 2:  # a DATA frame needs the channel/opcode header
                    if self.capture:
                        self.capture.frame("rx", ptype, seq, data=payload, note="short data")
                    log(f"short DATA frame ({len(payload)} bytes), ignored")
                    continue

                ch, op, data = payload[0] & 0x0F, payload[1], payload[2:]
                if op == OP_WRITE_ENC:
                    data = self.sess.decrypt_v2(data)
                if self.capture:
                    self.capture.frame("rx", ptype, seq, ch, op, data)
                name = CHANNEL_NAMES.get(ch, f"CH{ch}")
                if op == OP_READ:
                    verb = "read"
                elif op == OP_WRITE_ENC:
                    verb = "write_enc"
                else:
                    verb = "write"
                print(f"  [{name}] ch{ch} {verb} {len(data)} B")
                if ch == CH_PROTOBUF:
                    cmd = xiaomi_pb2.Command()
                    try:
                        cmd.ParseFromString(data)
                    except Exception as e:  # noqa: BLE001
                        print(f"!! could not parse protobuf ({e}): {data.hex()}")
                        continue
                    log("recv cmd", cmd.type, cmd.subtype)
                    self.inbox.append(cmd)
                elif ch == CH_OTA:
                    self._handle_ota(data)
                else:
                    log(f"data on channel {ch} ({len(data)} bytes) ignored")

    def _handle_ota(self, data: bytes) -> None:
        """Decode one channel-6 payload (0x5A segment) and record its `0A` command."""
        body = self.ota.feed(data)
        if body is not None:
            self._deliver_ota(body)

    def _deliver_ota(self, payload: bytes) -> None:
        """Record and print one reassembled OTA body."""
        parsed = parse_ota_command(payload)
        if parsed is None:
            print(f"  [OTA] undecodable body {payload.hex()}")
            return
        cmd, args = parsed
        self.ota_replies.append((cmd, args))
        name = OTA_CMD_NAMES.get(cmd, f"cmd{cmd}")
        try:
            if cmd == OTA_CMD_REQUIRE:
                page, interval, timeout = decode_ota_require(args)
                print(f"  [OTA] {name}: page={page} B interval={interval} ms timeout={timeout} ms")
            elif cmd == OTA_CMD_DATA:
                offset, length, bitmap = decode_ota_data(args)
                print(f"  [OTA] {name}: offset={offset} length={length} bitmap={bitmap.hex()}")
            elif cmd == OTA_CMD_ERROR:
                code, desc = decode_ota_error(args)
                print(f"  [OTA] {name}: code={code} desc={desc!r}")
            elif cmd == OTA_CMD_PROGRESS:
                print(f"  [OTA] {name}: {decode_ota_progress(args)}%")
            else:
                print(f"  [OTA] {name}: args={args.hex()}")
        except ValueError as e:
            print(f"  [OTA] {name}: malformed reply ({e}): {args.hex()}")

    def wait_for(
        self, ctype: int, subtype: int | None, timeout: float = 10
    ) -> xiaomi_pb2.Command | None:
        end = time.time() + timeout
        while time.time() < end:
            for c in self.inbox:
                if c.type == ctype and (subtype is None or c.subtype == subtype):
                    self.inbox.remove(c)
                    return c
            self._pump(min(1.0, end - time.time()))
        return None

    # -- connection steps
    def connect(self, link: object | None = None):
        # `link` is a duck-typed byte link (Rfcomm or watch_sim.SocketLink). It is injected
        # by the simulator and the tests so the client can run without the watch.
        if link is None:
            print(f"[1] RFCOMM connect {self.mac} channel {SPP_CHANNEL} (SPP) ...")
            self.link = Rfcomm(self.mac, SPP_CHANNEL)
        else:
            self.link = link

        print("[2] SPP version probe ...")
        self.link.send(V1_VERSION_REQUEST)
        version = None
        end = time.time() + 5
        while time.time() < end and version is None:
            pkt, used = parse_v1(self.link.buf)
            if pkt:
                self.link.buf = self.link.buf[used:]
                if pkt["channel"] == 0:
                    version = pkt["payload"]
                continue
            self.link.fill(end - time.time())
        print(f"    SPP protocol version: {version.hex(' ') if version else 'no answer'}")
        if not version or version[0] < 2:
            raise RuntimeError("watch did not report SPP v2; only v2 is implemented here")

        print("[3] start SPPv2 session ...")
        self.session_ok = False
        self.link.send(encode_v2(T_SESSION, 0, SESSION_START))
        end = time.time() + 5
        while time.time() < end and not self.session_ok:
            self._pump(1)
        if not self.session_ok:
            raise RuntimeError("no session config response")

        # Auth commands always go on channel 1 (PB); restore the caller's channel after.
        with self.use_channel(CH_PROTOBUF):
            self._authenticate()

    def _authenticate(self) -> None:
        """Run the three auth steps on the current channel (channel 1)."""
        print("[4] auth step 1: send phone nonce ...")
        c = xiaomi_pb2.Command(type=1, subtype=26)
        c.auth.appVerify.nonce = self.sess.phone_nonce
        self.send_command(c)
        r = self.wait_for(1, None, 10)
        if r is None:
            raise RuntimeError("no answer to auth step 1")
        if not r.auth.HasField("deviceVerify"):
            raise RuntimeError(
                f"watch refused auth step 1: {text_format.MessageToString(r, as_one_line=True)}"
            )

        print("[5] auth step 2: verify watch, derive session keys ...")
        wn = r.auth.deviceVerify.nonce
        self.sess.set_keys(wn)
        expected = hmac_sha256(self.sess.dec_key, wn + self.sess.phone_nonce)
        if not hmac.compare_digest(expected, r.auth.deviceVerify.hmac):
            raise RuntimeError("watch HMAC mismatch -> wrong auth key")
        print("    watch proved it knows the same key ✓")

        lang = (locale.getlocale()[0] or os.environ.get("LANG", "en"))[:2].upper()
        info = wear_account_pb2.CompanionDevice(
            unknown1=0, phoneApiLevel=34, phoneName="Linux PC", unknown3=224, region=lang
        )
        c = xiaomi_pb2.Command(type=1, subtype=27)
        c.auth.appConfirm.encryptedNonces = hmac_sha256(
            self.sess.enc_key, self.sess.phone_nonce + wn
        )
        c.auth.appConfirm.encryptedDeviceInfo = self.sess.ccm_encrypt(info.SerializeToString(), 0)
        print("[6] auth step 3: send our proof ...")
        self.send_command(c)
        r = self.wait_for(1, 27, 10)
        if r is None:
            raise RuntimeError("no answer to auth step 3")
        print("    AUTHENTICATED ✓  " + text_format.MessageToString(r.auth, as_one_line=True))
        self.sess.encrypted = True

    def request(self, ctype: int, subtype: int, timeout: float = 8) -> xiaomi_pb2.Command | None:
        self.send_command(xiaomi_pb2.Command(type=ctype, subtype=subtype))
        return self.wait_for(ctype, subtype, timeout)

    def listen(self, seconds: float, keepalive: float = 0) -> None:
        """Listen for unsolicited frames for *seconds* seconds, printing each.

        ``keepalive`` sends a read-only battery query every that many seconds: the watch
        closes an idle SPP session after roughly 20 s, so a longer capture needs the ping.
        """
        start = time.time()
        end = start + seconds
        next_ping = start + keepalive if keepalive else None
        while time.time() < end:
            if next_ping is not None and time.time() >= next_ping:
                ctype, subtype = KEEPALIVE_COMMAND
                self.send_command(xiaomi_pb2.Command(type=ctype, subtype=subtype))
                print(f"  keepalive at t+{time.time() - start:.0f}s")
                next_ping = time.time() + keepalive
            self._pump(min(1.0, end - time.time()))
            while self.inbox:
                cmd = self.inbox.pop(0)
                print(
                    f"[{cmd.type}/{cmd.subtype}] {text_format.MessageToString(cmd, as_one_line=True)}"
                )
            if is_verbose():
                print(
                    f"  [window] tx_base={self.tx_base} tx_next={self.tx_next} "
                    f"rx_expect={self.rx_expect} pending={self.pending_count}",
                    file=sys.stderr,
                )

    def drain(self) -> None:
        """Drain the inbox and print every queued command."""
        while self.inbox:
            cmd = self.inbox.pop(0)
            print(
                f"[{cmd.type}/{cmd.subtype}] {text_format.MessageToString(cmd, as_one_line=True)}"
            )

    def close(self) -> None:
        if self.link:
            self.link.close()

    def disconnect(self) -> None:
        """Close the link and clear ARQ/session state, ready for a fresh `connect()`."""
        self.close()
        self.link = None
        self.tx_base = 0
        self.tx_next = 0
        self.rx_expect = 0
        self.rx_pending = 0
        self.ack_deadline = None
        self._sent.clear()
        self._sent_times.clear()
        self.inbox.clear()
        self.session_ok = False
        self.peer_window = None


def load_key(path: str | Path) -> bytes:
    try:
        with open(path) as f:
            k = f.read().strip().lower().removeprefix("0x")
    except OSError as e:
        raise SystemExit(f"cannot read auth key {path}: {e}") from e
    if len(k) != 32 or any(c not in "0123456789abcdef" for c in k):
        raise SystemExit(f"auth key in {path} must be 32 hex chars")
    return bytes.fromhex(k)


def build_command(ctype: int, subtype: int, payload_text: str | None = None) -> xiaomi_pb2.Command:
    """Build a Command protobuf from type/subtype and optional text_format payload.

    ``payload_text`` is parsed with ``text_format.Parse`` so the user names the
    field explicitly — nothing is inferred or guessed.
    """
    cmd = xiaomi_pb2.Command(type=ctype, subtype=subtype)
    if payload_text:
        text_format.Parse(payload_text, cmd)
    return cmd


def _run_sends(
    watch: XiaomiWatch,
    send_pairs: list[tuple[int, int]],
    payload: str | None,
    opcode: int,
    timeout: float,
) -> None:
    """Send one or more commands, each waiting for its response."""
    for ctype, subtype in send_pairs:
        cmd = build_command(ctype, subtype, payload)
        print(f"Sending command {ctype}/{subtype} on ch{watch.l2_channel} ({opcode}) ...")
        frame = watch.send_raw(opcode, cmd.SerializeToString(), timeout)
        if frame is None:
            print("send window still full, skipping this command")
            continue
        r = watch.wait_for(ctype, subtype, timeout)
        if r is None:
            print("(no answer)")
            if len(send_pairs) == 1 and not payload:
                sys.exit(1)  # a lone send that expects an answer failed
            continue
        print(f"Response: {text_format.MessageToString(r, as_one_line=True)}")


def _run_ota_require(watch: XiaomiWatch, timeout: float) -> None:
    """Send the read-only HyperOS OTA REQUIRE handshake on channel 6."""
    print("Sending OTA REQUIRE (5A 0A 00) on channel 6 ...")
    with watch.use_channel(CH_OTA):
        frame = watch.send_raw(OP_WRITE, ota_require_segment(), timeout)
    if frame is None:
        print("send window still full, aborting the OTA probe")
    else:
        end = time.time() + timeout
        while time.time() < end and not watch.ota_replies:
            watch._pump(min(1.0, end - time.time()))
        if not watch.ota_replies:
            print("(no OTA reply)")


def _run_mass_push(watch: XiaomiWatch, path: str) -> None:
    """Push a firmware file over the mass channel (2)."""
    print(f"Pushing {path} over the mass channel ...")
    with open(path, "rb") as fh:
        mass_push(watch, fh.read())


def _run_watchface_push(watch: XiaomiWatch, path: str, face_id: str) -> None:
    """Push a watchface .bin file (type 1): 4/4 pre-install + file transfer."""
    print(f"Pushing {path} as a watchface ...")
    with open(path, "rb") as fh:
        wf_data = fh.read()
    if not face_id:
        try:
            from watchface_bin import WatchFaceInfo

            info = WatchFaceInfo.inspect_bytes(wf_data)
            face_id = info.id or ""
            print(f"[wf] extracted face_id: {face_id!r}")
        except Exception:
            pass
    watchface_push(watch, wf_data, face_id=face_id)


def _run_rpk_install(watch: XiaomiWatch, path: str) -> None:
    """Install a Vela QuickApp .rpk: read id/versionCode from its manifest.json, then push."""
    print(f"Installing {path} as an RPK app ...")
    with open(path, "rb") as fh:
        rpk_data = fh.read()
    app_id = ""
    version_code = 1
    try:
        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read("manifest.json"))
        app_id = manifest.get("package", "")
        version_code = int(manifest.get("versionCode", 1))
        print(f"[rpk] manifest: package {app_id!r}, versionCode {version_code}")
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
        print(f"[rpk] could not read manifest.json from the .rpk: {e}")
    if not app_id:
        print("[rpk] no package id in the manifest; aborting")
        return
    rpk_push(watch, rpk_data, app_id, version_code)


def _run_rpk_list(watch: XiaomiWatch) -> None:
    """Send 20/0 and print what the type-20 service answers (the installed-app list or status)."""
    print("Requesting the installed RPK app list (20/0) ...")
    watch.send_command(rpk_list_command())
    reply = watch.wait_for(20, 0, timeout=10)
    if reply is None:
        print("[rpk] no 20/0 reply")
        return
    print(f"[rpk] 20/0 reply: {text_format.MessageToString(reply, as_one_line=True)}")


def _run_listen(watch: XiaomiWatch, seconds: float, keepalive: float) -> None:
    """Connect and listen for unsolicited frames."""
    print(f"Listening for {seconds} seconds ...")
    watch.listen(seconds, keepalive)


def main():
    p = argparse.ArgumentParser(
        description="Console for Xiaomi SPP v2: send commands, listen for responses."
    )
    p.add_argument(
        "mac", nargs="?", default=None, help="watch MAC (default: secrets/device.md or $WATCH_MAC)"
    )
    p.add_argument(
        "--channel",
        type=int,
        default=1,
        dest="l2_channel",
        help="L2 channel (default 1 = protobuf)",
    )
    p.add_argument("--key-file", default=KEY_FILE)
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument(
        "--opcode",
        type=str,
        default="write",
        choices=["write", "write_enc", "read"],
        help="L2 opcode for --send (default write)",
    )
    p.add_argument(
        "--ota-require",
        action="store_true",
        help="Send the read-only OTA REQUIRE handshake on channel 6 and print the reply",
    )
    p.add_argument(
        "--mass-push",
        type=str,
        default=None,
        metavar="PATH",
        help="Push a firmware file over the mass channel (2): prepare + DataUpload + raw push",
    )
    p.add_argument(
        "--watchface-push",
        type=str,
        default=None,
        metavar="PATH",
        help="Push a watchface .bin file (type 1): 4/4 pre-install + file transfer",
    )
    p.add_argument(
        "--watchface-id",
        type=str,
        default="",
        metavar="ID",
        help="Watchface ID (default: read from the .bin file)",
    )
    p.add_argument(
        "--rpk-install",
        type=str,
        default=None,
        metavar="FILE",
        help="Install a Vela QuickApp .rpk (20/1 install + file type 4 on the mass channel)",
    )
    p.add_argument(
        "--rpk-list",
        action="store_true",
        help="Send 20/0 and print the installed RPK app list (or the type-20 service status)",
    )
    p.add_argument(
        "--fw-version",
        type=str,
        default="",
        metavar="VER",
        help="Version string for the --mass-push prepare (not compared; battery gate only)",
    )
    p.add_argument(
        "--send",
        nargs=2,
        type=int,
        action="append",
        metavar=("TYPE", "SUBTYPE"),
        help="Send a command (type subtype), repeatable; empty body is the default",
    )
    p.add_argument(
        "--payload",
        default=None,
        help="Payload as text_format string (overrides empty body for --send)",
    )
    p.add_argument(
        "--timeout",
        type=float,
        default=8,
        metavar="SECONDS",
        help="Per-command wait for a response (default 8)",
    )
    p.add_argument(
        "--listen",
        type=float,
        default=None,
        metavar="SECONDS",
        help="After connect (and optional --send), listen for SECONDS and dump frames",
    )
    p.add_argument(
        "--keepalive",
        type=float,
        default=0,
        metavar="SECONDS",
        help="During --listen, send a read-only query every SECONDS to keep the session alive",
    )
    p.add_argument(
        "--capture",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="Record every frame to PATH as NDJSON (default: captures/<timestamp>.ndjson)",
    )
    a = p.parse_args()
    set_verbose(a.verbose)

    # Validate: a body only makes sense for exactly one --send
    if a.payload and not a.send:
        p.error("--payload requires --send")
    if a.payload and len(a.send) > 1:
        p.error("--payload applies to a single --send")

    # Resolve opcode string to constant
    opcode_map = {"write": OP_WRITE, "write_enc": OP_WRITE_ENC, "read": OP_READ}
    opcode = opcode_map[a.opcode]

    capture = None
    mac = resolve_mac(a.mac)  # validate before creating a capture file
    key = load_key(a.key_file)
    if a.capture is not None:
        capture = Capture(a.capture or default_capture_path())
        print(f"Capturing every frame to {capture.path}")

    w = XiaomiWatch(mac, a.l2_channel, key, capture=capture)
    try:
        w.connect()

        _run_sends(w, a.send or [], a.payload, opcode, a.timeout)
        if a.ota_require:
            _run_ota_require(w, a.timeout)
        if a.mass_push:
            _run_mass_push(w, a.mass_push)
        if a.watchface_push:
            _run_watchface_push(w, a.watchface_push, a.watchface_id)
        if a.rpk_install:
            _run_rpk_install(w, a.rpk_install)
        if a.rpk_list:
            _run_rpk_list(w)
        if a.listen:
            _run_listen(w, a.listen, a.keepalive)

    except ConnectionResetError:
        # The watch closes an SPP session after roughly 25 s; a capture keeps what it got.
        print("\nconnection reset by the watch (session lifetime is ~25 s), keeping the capture")
    except OSError as e:
        if e.errno != errno.EHOSTDOWN:
            raise
        print("\nwatch refused the connection (EHOSTDOWN): wait a few seconds and retry")
    finally:
        w.close()
        if capture:
            capture.close()
            print(f"Capture written to {capture.path}")


if __name__ == "__main__":
    main()
