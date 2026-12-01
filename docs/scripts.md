# Scripts Reference

All device-facing scripts are standalone entrypoints in `src/`, run with `uv run python
src/<script>.py`. Each has a module docstring describing its purpose, prerequisites, and usage.
Offline tooling lives in `scripts/` ([scripts-firmware.md](scripts-firmware.md)).

Every script that connects resolves its MAC the same way (`src/watch_secrets.py`): first
argument, then `$WATCH_MAC`, then the `MAC:` line in `secrets/device.md`.
`watch_secrets.py` is a shared helper, not an entrypoint.

## Discovery scripts

### `src/find_watch.py`

Active BLE scan that flags Xiaomi-looking advertisements by service UUID fragment (`fe95`,
`fee0`, `fee1`), company ID (`0x038F`, `0x0157`, `0x0B48`) or name (`redmi`, `xiaomi`,
`watch`, `mi `), even behind a random/private address.

```bash
uv run python src/find_watch.py [--timeout N]
```

### `src/scan.py`

Minimal BLE scan. Lists all devices and marks the target MAC from `secrets/device.md` with
`<== TARGET`. Prints service UUIDs, manufacturer data, service data, and TX power for the
target only.

```bash
uv run python src/scan.py
```

## Connection & pairing

### `src/pair_watch.py`

Interactive BlueZ pairing/trust automation. Drives `bluetoothctl` through `pexpect`, handles
the numeric-comparison passkey flow, and sets the device as trusted.

```bash
uv run python src/pair_watch.py [MAC] [--timeout N] [--direct]
```

| Flag | Effect |
|---|---|
| `--direct` | Skip scanning; use SDP query to page the watch directly (for watches bound to Mi Fitness) |

**Important**: Do **not** reset/unbind the watch from Mi Fitness — that regenerates the auth
key and invalidates `secrets/auth_key.txt`. Use `--direct` to pair without resetting.

### `src/watch_info.py`

Connect to the watch over BLE and read every readable GATT service/characteristic (decoded
values, SIG name mapping, and a 10 s heart-rate subscription when present), with a summary.

```bash
uv run python src/watch_info.py [MAC] [--scan-timeout N]
```

Requires: phone Bluetooth off, watch advertising.

## Protocol queries

### `src/xiaomi_client.py`

Full SPP v2 client: RFCOMM → version probe → session → 3-step HKDF auth → protobuf queries.

```bash
uv run python src/xiaomi_client.py [MAC] [--channel 1] [--key-file PATH] [-v]
```

| Flag | Effect |
|---|---|
| `--channel N` | L2 channel (default 1 = protobuf; 6 = OTA) |
| `--opcode MODE` | `write` (default), `write_enc`, or `read` for `--send` |
| `--key-file PATH` | Auth key file (default `secrets/auth_key.txt`) |
| `--send TYPE SUBTYPE` | Send a command, repeatable; empty body unless `--payload` is given |
| `--payload TEXT` | `text_format` body for a single `--send` |
| `--ota-require` | Send the read-only OTA `REQUIRE` handshake on channel 6 and decode the reply |
| `--mass-push PATH` | Push a firmware file over the mass channel (2); `--fw-version VER` sets the prepare version |
| `--watchface-push PATH` | Install a watchface `.bin` (`4/4` + `22/0` type 16 + `4/5`); `--watchface-id ID` overrides |
| `--timeout SECONDS` | Per-command wait for a response (default 8) |
| `--listen SECONDS` | Print unsolicited channel-1 frames for this long after connecting |
| `--keepalive SECONDS` | During `--listen`, send a read-only query this often |
| `--capture [PATH]` | Record every frame, both directions, to NDJSON (default `captures/<timestamp>.ndjson`) |
| `-v` | Verbose: trace every TX/RX frame in hex |

Without `--send`, `--ota-require`, `--mass-push`, `--watchface-push` or `--listen` it only connects and
authenticates. A basic read is `--send 2 2 --send 2 1` (device info, battery); ids in
[commands.md](commands.md), answers in [commands-tested.md](commands-tested.md).

Channel 6 is the `ota_type = 1` engine (`--ota-require` probes its `0x5A` handshake). This
watch is `ota_type = 2` and updates over the mass channel (2): `--mass-push` drives prepare
`2/5`, `DataUpload` `22/0`, then plaintext chunks ([mass-channel.md](mass-channel.md),
[ota.md](ota.md)).

### `src/probe_extra.py`

Extended query set: 20 additional Xiaomi protocol queries in a single session.
Queries device settings, workout types, widget config, activity data, health stats, and more.

```bash
uv run python src/probe_extra.py [MAC] [--key-file PATH]
```

Each entry is a read-only status request (`Command(type, subtype)` with no payload): camera
remote status, password status, raise-to-wake, DND status, workout types, widget screens,
heart-rate settings, vitality score, real-time stats, and more. `find-device` makes the
watch ring, so it stays last.

### `src/decode_capture.py`

Offline analysis of a `--capture` file. Prints per-channel frame counts, distinct lengths,
opcodes and interval medians; for channels other than 1 it also reports sample payloads, the
protobuf message that accounts for each (strict round-trip, ignoring unknown-field noise), and
whether the payloads form a u16 length-prefixed record stream.

```bash
uv run python src/decode_capture.py captures/<file>.ndjson [--channel N] [--samples N]
```

Read-only and hardware-free. See [channels.md](channels.md) for the capture method and the
trigger matrix.

## Audio

### `src/audio_test.py`

Hands-Free Profile (HFP) audio test: play beeps, record from the watch mic, or loopback.

```bash
uv run python src/audio_test.py beep
uv run python src/audio_test.py record [-s 5]
uv run python src/audio_test.py loopback [-s 5]
```

| Mode | Effect |
|---|---|
| `beep` | Generate tones, play on watch speaker |
| `record` | Record from watch mic → `recordings/watch_mic_<timestamp>.wav` |
| `loopback` | Record then play back on the watch |

See [audio.md](audio.md) for SCO transport quirks and verification.

## Probing scripts

### `src/dlvp_probe.py`

Lists the BLE GATT handle map and dumps the SiFli DLVP range (`0xA407`–`0xA40E`), which
static analysis reports carries the `jlink_uart_switch` debug-port setting. Read-only by
default; `--cycle` writes both modes and restores the original value.

```bash
uv run python src/dlvp_probe.py [MAC] [--scan-timeout N] [--cycle]
```

Requires: phone Bluetooth off, watch advertising.

### `src/spp_probe.py`

Passive RFCOMM byte logger on channel 2. Connects to the SPP channel and prints every byte
the watch sends, without sending anything itself. Useful for observing protocol behavior.

```bash
uv run python src/spp_probe.py [MAC] [--channel 2] [--seconds 15]
```

Requires: Python with `AF_BLUETOOTH` (system interpreter).

### `src/link_info.py`

Read-only BR/EDR link measurement for the stalled push
([link-measurement.md](link-measurement.md)): adapter MTU, packet types, link policy (sniff), and
with `--connect` the live link's socket MTU, policy and RSSI.

```bash
uv run python src/link_info.py [MAC] [--connect] [--seconds N] [--device hci0]
```

Requires: `AF_BLUETOOTH` (system interpreter); some live reads need `CAP_NET_ADMIN`.

### `src/a2dp_probe.py`

Read-only AVDTP probe over L2CAP PSM 25. Sends only DISCOVER and GET_CAPABILITIES commands,
then decodes and displays endpoints and codec capabilities (SBC, AAC, vendor-specific).

```bash
uv run python src/a2dp_probe.py [MAC]
```

Requires: the same system interpreter (`AF_BLUETOOTH`).

## Simulator

### `src/watch_sim.py`

In-process model of the watch's side of SPP v2: answers the v1 probe, session, auth and a
seeded command table over a loopback link, so `xiaomi_client` runs without the watch. Seed the
table from live captures; `--capture` both sides and diff the NDJSON to find where the model
and the watch disagree.

```bash
uv run python src/watch_sim.py --send 2 1 [--payload TEXT] [--timeout N] [--session-seconds S] [--capture [PATH]]
```

`--send`/`--payload`/`--timeout` mirror `xiaomi_client.py`, and `--capture` writes the same
NDJSON, so a sim run and a real-watch run are directly comparable. It also models unsolicited
traffic — the `8/47` stream after `8/45` and the `findDevice: 1` report after `2/18` — and,
with `--session-seconds`, the watch's session teardown.
