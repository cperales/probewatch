"""Measure the classic Bluetooth (BR/EDR) link to the watch, read-only.

Issue #18 asks why the official app completes a full firmware push over the mass
channel while this client stalls (~147 KB/s, the SPP session drops at ~10-15 s). The
transport is **classic Bluetooth BR/EDR + RFCOMM** (SPP channel 2), *not* BLE
(docs/protocol.md), so the levers are EDR packet type / ACL rate, L2CAP/RFCOMM MTU,
link supervision timeout and sniff / power-save mode -- not BLE connection interval
or PHY. This tool reports those link parameters so a Linux run can be compared with
the phone's HCI snoop log (docs/link-measurement.md).

Read-only: it never writes to the watch. ``--connect`` opens RFCOMM channel 2 (the SPP
channel, like src/spp_probe.py) to bring up an ACL, then reads that connection's HCI
parameters and the socket MTUs; without it, only the local adapter is summarised. The
per-connection reads shell out to BlueZ tools (hcitool); some need CAP_NET_ADMIN, so
missing values are reported, not fatal. Live EDR packet types and the exact link
supervision timeout come from a ``btmon`` trace taken alongside -- see the module's
Usage note below and docs/link-measurement.md.

Needs a Python built with Bluetooth support (socket.AF_BLUETOOTH); the distro
/usr/bin/python3 has it (see README "Setup"). Pair the watch first (src/pair_watch.py)
and turn the phone's Bluetooth off (the watch serves one client).

Usage:
  uv run python src/link_info.py [MAC]                 # local adapter only
  uv run python src/link_info.py [MAC] --connect       # + the live link to the watch
  uv run python src/link_info.py [MAC] --connect --seconds 20
      # hold the link open 20 s; in another terminal capture the push with
      #   sudo btmon -w captures/push-$(date +%s).btsnoop
      # then read EDR packet type, sniff transitions and the teardown reason in
      # Wireshark (btsnoop) -- see docs/link-measurement.md.

Source: [hw] this script's own reads; [inferred] mapping of levers to the BR/EDR link.
"""

import argparse
import re
import shutil
import socket
import subprocess
import time

from watch_secrets import resolve_mac

SPP_CHANNEL = 2  # RFCOMM channel of the Xiaomi SPP service (SDP 0x1101); see protocol.md

# RFCOMM_CONNINFO (bluetooth/rfcomm.h): struct { u16 hci_handle; u8 dev_class[3]; }. The
# RFCOMM socket has no MTU option (BT_SNDMTU/BT_RCVMTU are L2CAP/SCO only); the L2CAP MTU of
# the session is read from btmon instead (docs/link-measurement.md).
SOL_RFCOMM = 18
RFCOMM_CONNINFO = 0x02


def _run(cmd: list[str]) -> str:
    """Run a BlueZ helper read-only, returning its output or an ``<error>`` note."""
    if shutil.which(cmd[0]) is None:
        return f"<{cmd[0]} not installed>"
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"<{cmd[0]} failed: {e}>"
    text = (out.stdout + out.stderr).strip()
    return text or "<no output>"


def adapter_summary(dev: str = "hci0") -> None:
    """Print the local adapter's MTU, packet types and link policy (sniff etc.)."""
    print(f"== local adapter {dev} ==")
    info = _run(["hciconfig", dev, "-a"])
    for line in info.splitlines():
        s = line.strip()
        if any(
            k in s for k in ("BD Address", "ACL MTU", "Packet type", "Link policy", "Link mode")
        ) or s.startswith(("HCI Version", "LMP Version", "Features")):
            print(f"  {s}")
    print("  note: 'SNIFF' in Link policy means BlueZ MAY park the ACL in sniff mode")
    print("        mid-transfer (a throughput throttle); confirm with btmon.")


def connection_params(mac: str) -> None:
    """Print the live ACL connection's handle, policy, RSSI and link quality."""
    print(f"== live link to {mac} ==")
    cons = _run(["hcitool", "con"])
    print("  connections:")
    for line in cons.splitlines():
        if mac.upper() in line.upper() or "Connections" in line:
            print(f"    {line.strip()}")
    handle = None
    m = re.search(r"handle\s+(\d+)", cons, re.I)
    if m:
        handle = int(m.group(1))
        print(f"  ACL handle: {handle}")
    # Link policy for this peer (RSWITCH/HOLD/SNIFF/PARK that are ALLOWED on the link).
    print(f"  link policy : {_run(['hcitool', 'lp', mac])}")
    print(f"  RSSI        : {_run(['hcitool', 'rssi', mac])}")
    print(f"  link quality: {_run(['hcitool', 'lq', mac])}")
    print(
        "  note: live EDR packet type (2-DH5/3-DH5 -> 2/3 Mbps) and the link\n"
        "        supervision timeout read via raw HCI (root); take them from btmon."
    )


def socket_conninfo(sock: socket.socket) -> None:
    """Print the connected RFCOMM socket's HCI handle and the peer device class."""
    try:
        raw = sock.getsockopt(SOL_RFCOMM, RFCOMM_CONNINFO, 5)
        handle = int.from_bytes(raw[0:2], "little")
        dev_class = raw[2:5].hex()
        print(f"  RFCOMM conninfo: HCI handle {handle}, device class 0x{dev_class}")
    except OSError as e:
        print(f"  RFCOMM conninfo: <unavailable: {e}>")
    print("  (L2CAP MTU is not a RFCOMM socket option; read it from btmon)")


def main(mac: str, connect: bool, seconds: float, dev: str) -> None:
    adapter_summary(dev)
    if not connect:
        print("\n(pass --connect to also measure the live link to the watch)")
        return
    print(f"\nOpening RFCOMM {mac} channel {SPP_CHANNEL} (brings up the ACL) ...")
    sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    sock.settimeout(20)
    sock.connect((mac, SPP_CHANNEL))
    try:
        print("Connected (nothing is sent on the channel).\n")
        socket_conninfo(sock)
        connection_params(mac)
        if seconds > 0:
            print(f"\nHolding the link for {seconds:.0f} s (capture with btmon now) ...")
            time.sleep(seconds)
    finally:
        sock.close()
        print("Closed.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mac", nargs="?", help="watch MAC (else WATCH_MAC / secrets/device.md)")
    ap.add_argument("--connect", action="store_true", help="open RFCOMM and read the live link")
    ap.add_argument("--seconds", type=float, default=0, help="hold the link open this long")
    ap.add_argument("--device", default="hci0", help="local adapter (default hci0)")
    args = ap.parse_args()
    main(resolve_mac(args.mac), args.connect, args.seconds, args.device)
