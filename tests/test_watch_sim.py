"""Tests for the watch-side protocol simulator (`src/watch_sim.py`).

The fast tests cover the pure logic (v1 framing, session config, dispatch + encryption);
the two slow tests run the real client against an in-process simulator over a socketpair to
prove the handshake and wrong-key rejection end to end. No Bluetooth, no watch.
"""

import socket
import struct
import threading
import time

import pytest
from google.protobuf import text_format

from spp_crypto import Session
from spp_wire import (
    CH_PROTOBUF,
    OP_WRITE_ENC,
    T_DATA,
    parse_session_config,
    parse_v1,
    parse_v2,
)
from watch_sim import WATCH_CONFIG, SocketLink, WatchSim, _v1_response
from watch_sim_data import DEFAULT_RESPONSES
from xiaomi_client import XiaomiWatch
from xiaomi_protos import xiaomi_pb2

SECRET = bytes(range(16))  # a fixed 16-byte fake auth key


class _FakeLink:
    """A link that only records what the sim sends, for the dispatch unit test."""

    def __init__(self) -> None:
        self.buf = b""
        self.sent: list[bytes] = []

    def send(self, data: bytes) -> None:
        self.sent.append(data)

    def fill(self, timeout: float) -> bool:
        return False

    def close(self) -> None:
        pass


# --------------------------------------------------------------------------- pure logic


def test_v1_response_roundtrip():
    frame = _v1_response(b"\x02\x00\x5f")
    pkt, used = parse_v1(frame)
    assert pkt is not None
    assert pkt["channel"] == 0
    assert pkt["payload"] == b"\x02\x00\x5f"
    assert used == len(frame)


def test_watch_config_advertises_txwin_three():
    cfg = parse_session_config(WATCH_CONFIG)
    assert cfg[1] == b"\x02\x00\x5f"  # the SPP version the watch reports
    assert struct.unpack_from("<H", cfg[3])[0] == 3


def test_seeded_responses_parse():
    """Every string seed is valid text_format for a Command (no typo'd field names)."""
    for (ctype, subtype), body in DEFAULT_RESPONSES.items():
        if not isinstance(body, str):
            continue  # responders are exercised by their own test
        cmd = xiaomi_pb2.Command(type=ctype, subtype=subtype)
        text_format.Parse(body, cmd)


def test_answer_echoes_type_subtype_and_encrypts():
    sim = WatchSim(SECRET, _FakeLink())
    sim.sess = Session(SECRET)
    sim.sess.enc_key = bytes(range(16))
    sim.sess.dec_key = bytes(range(16, 32))
    sim._answer(xiaomi_pb2.Command(type=2, subtype=999))  # unknown -> default status: 1

    ptype, _seq, payload, _used = parse_v2(sim.link.sent[0])
    assert ptype == T_DATA
    assert payload[0] & 0x0F == CH_PROTOBUF
    assert payload[1] == OP_WRITE_ENC
    plain = sim.sess.encrypt_v2(payload[2:])  # CTR is its own inverse
    cmd = xiaomi_pb2.Command()
    cmd.ParseFromString(plain)
    assert cmd.type == 2 and cmd.subtype == 999 and cmd.status == 1


def _decode_sent(sim: WatchSim, index: int = 0) -> xiaomi_pb2.Command:
    """Decode the index-th frame the sim sent (CTR is its own inverse under enc_key)."""
    _ptype, _seq, payload, _used = parse_v2(sim.link.sent[index])
    plain = sim.sess.encrypt_v2(payload[2:])
    cmd = xiaomi_pb2.Command()
    cmd.ParseFromString(plain)
    return cmd


def test_misc_setting_get_is_payload_aware():
    sim = WatchSim(SECRET, _FakeLink())
    sim.sess = Session(SECRET)
    sim.sess.enc_key = bytes(range(16))
    sim.sess.dec_key = bytes(range(16, 32))

    ask_two = xiaomi_pb2.Command(type=2, subtype=14)
    ask_two.system.miscSettingGet.setting = 2
    sim._answer(ask_two)
    reply_two = _decode_sent(sim)

    ask_one = xiaomi_pb2.Command(type=2, subtype=14)
    ask_one.system.miscSettingGet.setting = 1
    sim._answer(ask_one)
    reply_one = _decode_sent(sim, 1)

    assert reply_two.system.miscSettingSet.dndSync.enabled == 0
    assert reply_one.system.miscSettingSet.miscNotificationSettings.wakeScreen == 2


def test_workout_types_responder():
    sim = WatchSim(SECRET, _FakeLink())
    sim.sess = Session(SECRET)
    sim.sess.enc_key = bytes(range(16))
    sim.sess.dec_key = bytes(range(16, 32))

    sim._answer(xiaomi_pb2.Command(type=2, subtype=39))
    reply = _decode_sent(sim)
    assert len(reply.system.workoutTypes.workoutType) == 142
    assert reply.system.workoutTypes.workoutType[0].type == 1


def test_widget_parts_responder():
    sim = WatchSim(SECRET, _FakeLink())
    sim.sess = Session(SECRET)
    sim.sess.enc_key = bytes(range(16))
    sim.sess.dec_key = bytes(range(16, 32))

    sim._answer(xiaomi_pb2.Command(type=2, subtype=53))
    reply = _decode_sent(sim)
    assert len(reply.system.widgetParts.widgetPart) == 69
    assert reply.system.widgetParts.widgetPart[0].title == "Estadísticas"


# --------------------------------------------------------------------------- integration


def _run(
    secret: bytes = SECRET, **sim_kwargs: object
) -> tuple[socket.socket, threading.Thread, XiaomiWatch]:
    """Start a simulator on one end of a socketpair and return (client_sock, sim_thread, client)."""
    left, right = socket.socketpair()
    sim = WatchSim(secret, SocketLink(right), **sim_kwargs)
    thread = threading.Thread(target=sim.serve, daemon=True)
    thread.start()
    watch = XiaomiWatch("00:00:00:00:00:00", CH_PROTOBUF, secret)
    return left, thread, watch


def test_client_against_sim():
    left, thread, watch = _run()
    try:
        watch.connect(link=SocketLink(left))

        battery = watch.request(2, 1)
        assert battery is not None
        assert battery.system.power.battery.level == 98
        assert battery.system.power.battery.lastCharge.state == 0

        info = watch.request(2, 2)
        assert info is not None
        assert info.system.deviceInfo.unknown3 == "(null)"

        unlock = watch.request(2, 19)
        assert unlock is not None
        assert unlock.HasField("system")

        unknown = watch.request(2, 999)
        assert unknown is not None
        assert unknown.status == 1

        silent = watch.request(8, 3, timeout=1)
        assert silent is None
    finally:
        watch.close()
        left.close()
        thread.join(timeout=1)


def test_wrong_key_is_rejected():
    left, thread, watch = _run()
    watch.sess.secret = bytes([0xFF] * 16)  # a key the simulator does not have
    try:
        with pytest.raises(RuntimeError, match="HMAC mismatch"):
            watch.connect(link=SocketLink(left))
    finally:
        watch.close()
        left.close()
        thread.join(timeout=1)


def test_845_starts_the_realtime_stream(monkeypatch):
    monkeypatch.setattr(WatchSim, "REALTIME_INTERVAL", 0.2)
    left, thread, watch = _run()
    try:
        watch.connect(link=SocketLink(left))
        watch.send_command(xiaomi_pb2.Command(type=8, subtype=45))
        stats = watch.wait_for(8, 47, timeout=3)
        assert stats is not None
        assert stats.health.HasField("realTimeStats")
    finally:
        watch.close()
        left.close()
        thread.join(timeout=1)


def test_218_schedules_the_find_device_end(monkeypatch):
    monkeypatch.setattr(WatchSim, "FIND_DEVICE_DELAY", 0.3)
    left, thread, watch = _run()
    try:
        watch.connect(link=SocketLink(left))
        assert watch.request(2, 18) is not None  # immediate status: 0
        follow = None
        for _ in range(4):  # the sim emits findDevice: 1 shortly after the ring starts
            candidate = watch.wait_for(2, 18, timeout=1)
            if candidate is not None and candidate.system.findDevice == 1:
                follow = candidate
                break
        assert follow is not None
    finally:
        watch.close()
        left.close()
        thread.join(timeout=1)


def test_session_teardown_closes_the_link():
    left, thread, watch = _run(session_seconds=2.0)
    try:
        watch.connect(link=SocketLink(left))
        time.sleep(2.5)  # the sim closes 2 s after auth
        with pytest.raises((ConnectionError, OSError)):
            watch.request(2, 1)
    finally:
        watch.close()
        left.close()
        thread.join(timeout=1)
