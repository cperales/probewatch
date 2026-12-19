# Link measurement (issue #18)

The mass-channel firmware push ([mass-channel.md](mass-channel.md)) stalls on Linux — throughput
caps at ~147 KB/s and the SPP session drops at ~10-15 s — while the official app completes the
same 3.45 MB package. This page is the home for measuring the **link** on both sides to find out
why.

## Why these parameters (not BLE ones)

The transport is **classic Bluetooth BR/EDR + RFCOMM** (SPP channel 2), not BLE
([protocol.md](protocol.md)), and the official app uses the same SPP path. So the issue's
"connection interval / PHY / supervision timeout" are BLE concepts that do not apply; the
classic-BT levers are:

| Lever | Effect | 
|---|---|
| EDR packet type (`2-DH5` / `3-DH5` vs basic `DH5`) | 1 vs 2 vs 3 Mbps ACL rate — up to a 3× throughput cap |
| L2CAP / RFCOMM MTU | small MTU caps the payload carried per ACL burst |
| Sniff / power-save mode | parks the ACL between bursts — a throughput throttle |
| Link supervision timeout | how long a quiet link survives before the controller drops it |

## Linux side

`src/link_info.py` ([scripts.md](scripts.md#srclink_infopy)) reads the adapter and, with
`--connect`, the live link, read-only. Capture a real push beside it
(`sudo btmon -w captures/push-$(date +%s).btsnoop` then `--mass-push FW.bin`) and decode with
`btmon -r <file>`.

Measured `[hw 2.2.111 2026-12-01]` (Intel adapter, HCI 4.2), one `--mass-push` of the 3.45 MB
image, read back from `btmon`:

- **EDR is used, and the radio is not the bottleneck.** The data channel carries 1021-byte
  ACL frames every 1-4 ms in bursts (~470 KB/s *instantaneous*); the ~147 KB/s *average* is the
  gaps waiting for the watch's ~0.5 s delayed cumulative ACKs ([arq.md](arq.md)).
- **L2CAP MTU = 1018 B** on the SPP channel (a second channel negotiates 672) — not the app's
  advertised `16394`, which is an app-layer abstraction, not the wire MTU.
- **Sniff is entered only at idle** (`Mode Change -> Sniff`, interval ~499 ms), *not* during
  active streaming, so the sniff throttle is not the cap here.
- **Link supervision timeout = 6000 ms** (`0x2580`).
- **The teardown is a link supervision timeout, not a clean SPP close.** The client streams to
  ~1.49 MB in ~20 s, then both TX and RX go silent at t~20.1 s (the watch ends its SPP session
  — the ~10-20 s cut), and with the link quiet BlueZ's 6 s supervision timer drops the ACL at
  t~26.1 s with `Reason: Connection Timeout (0x08)`. The client's socket then returns
  `Errno 107`; it reconnects and the watch re-arms with `resumePosition 0`
  ([mass-channel.md](mass-channel.md#how-the-official-app-sends-it)), so the next session
  restarts from 0.

So on Linux the binding constraint is the **watch ending the session at ~20 s combined with
resume-0**, not throughput, MTU or sniff: each reconnect starts over, so the 3.45 MB image never
completes. A longer supervision timeout would only change how the already-silent link is torn
down, not the ~20 s watch cut.

## Phone side (open)

The one thing this does not settle is why the app's session survives. Enable Android *Bluetooth
HCI snoop log* (Developer options), run a real firmware push from Mi Fitness with Linux
disconnected (the watch serves one client), pull `btsnoop_hci.log`, and read in Wireshark whether
the app's session **lasts past ~20 s** (the watch does not cut it) or whether its reconnect gets
a **non-zero `resumePosition`**. One of those must be true for the app to complete; which one
tells us whether this is reachable from Linux at all.

First phone capture `[hw 2.2.111 2026-12-19]` (Mi Fitness 3.60.0i, full snoop log, read at the
HCI/ACL layer only — the SPP payload is still encrypted; decoder: #24):

- A **watchface install** (~223 KB) went out in **1.8 s** (ACL frames up to 1004 B, ~120 KB/s
  average) on one link: far inside the ~20 s window, so it **does not settle** the question.
- **The phone is not faster than Linux** (~120 vs ~147 KB/s average): throughput is not the
  app's advantage.
- The phone's link also dropped once, before the install: `Connection Timeout (0x08)` ~20 s
  after the last SPP traffic, then a reconnect ~9 s later. Whether the watch ended the session
  first is not visible without decrypting.

Still needed: a **firmware-size push from Mi Fitness** under the snoop log, decrypted (#24).

## Conclusion

Linux side `[hw 2.2.111 2026-12-01]`: not a radio/MTU/sniff problem — the watch stops at ~20 s
and partial firmware is not persisted (resume-0), so the client cannot finish regardless of link
tuning. Whether the app wins by a longer-lived session or a working resume is the phone-side
measurement above; record its result here when taken.
