# ProbeWatch

**Unofficial Linux probes for the Redmi Watch 5 Active (M2351W1).**

ProbeWatch discovers, pairs, queries, and streams audio from the watch over Bluetooth — BLE
discovery, BlueZ pairing, RFCOMM/L2CAP probes, and a full Python port of Xiaomi's SPP v2
protocol (framing, HKDF authentication, AES encryption, protobuf commands). Device-specific
identifiers are not in the repository; they live in the git-ignored `secrets/` directory.

ProbeWatch is a personal, unofficial hobby project: reverse engineering done on a watch I own, to
use it from Linux in the spirit of [Gadgetbridge](https://codeberg.org/Freeyourgadget/Gadgetbridge).
It reads state and talks to the device; it does not modify its firmware.

The repository is its own agent harness: `make check` (ruff, a docs lint, pytest, a
context-size budget, `compileall`) needs no watch and is exactly what CI runs. Hardware
behaviour still has to be verified by running a script against the watch.

## Documentation

`docs/` holds the long-form docs, one topic per page; start at the [index](docs/README.md).
Common entry points: [setup](docs/setup.md), [scripts reference](docs/scripts.md),
[the watch](docs/device.md), [protocol](docs/protocol.md) and [audio notes](docs/audio.md).
Each fact is written once, on its topic page, tagged with where it comes from (hardware run,
app, firmware or Gadgetbridge).

The same pages are published at <https://cperales.github.io/probewatch/>: `make docs` builds
the site locally with MkDocs + Material, and `.github/workflows/docs.yml` deploys it on push.

## Prerequisites

- The watch must be **paired and trusted** with this PC. Use `src/pair_watch.py --direct` when
  the watch is still bound to Mi Fitness (it won't advertise then, so discovery-based
  pairing fails).
- **Never reset / unbind the watch from Mi Fitness** — that regenerates the auth key and
  invalidates `secrets/auth_key.txt`. `--direct` exists precisely to avoid this.
- **Phone Bluetooth must be off** — the watch talks to one client at a time and stops
  advertising while connected to the phone.
- `secrets/auth_key.txt` (32 hex chars) is required by `src/xiaomi_client.py`. It is git-ignored.
- Local identifiers — the watch MAC, its serial number, and any other watch seen in range —
  live in `secrets/device.md` (git-ignored). Every script reads the `MAC:` line from it when no
  MAC is given on the command line; `WATCH_MAC` in the environment overrides the file.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and a Python with Bluetooth support.

```bash
# .venv from the distro interpreter, fetch proto/ + generate src/xiaomi_pb/
make setup
make protos

# local, git-ignored identifiers: at least the watch MAC, plus the auth key
mkdir -p secrets
echo "- MAC: AA:BB:CC:DD:EE:FF" > secrets/device.md
echo "0123456789abcdef0123456789abcdef" > secrets/auth_key.txt
```

`secrets/device.md` also records the serial number, the Mi Fitness device id, and any other
watch seen in range. Only the `MAC:` line is parsed (the rest is for humans and agents), so a
minimal file looks like:

```markdown
# Local device facts (git-ignored)
- MAC: AA:BB:CC:DD:EE:FF
- Serial: <device serial>
- Second watch in range: <MAC>
```

Every script that connects needs a MAC from that file, from `$WATCH_MAC`, or as its first
argument; without one it exits with that instruction instead of guessing an address.

`--python /usr/bin/python3` is not optional decoration: `socket.AF_BLUETOOTH` is enabled at
CPython build time, and the CPython builds uv downloads do **not** enable it. `src/spp_probe.py`
and `src/a2dp_probe.py` need it, so `pyproject.toml` also sets
`[tool.uv] python-preference = "system"` to keep uv from quietly choosing a downloaded
interpreter.

Dependencies live in `pyproject.toml` (lockfile: `uv.lock`): `bleak`, `cryptography`,
`pexpect`, `protobuf`, plus `grpcio-tools` in the `dev` group, used only by `fetch_protos.sh`
to regenerate `src/xiaomi_pb/`.

Prefix any command with `uv run`, or activate the venv once with `source .venv/bin/activate`.
`make check` runs the whole watch-free harness; `make test` and `make lint` are its halves.

## Scripts

| Script | Needs | Purpose |
|---|---|---|
| `src/find_watch.py` | BLE | Active scan, flags Xiaomi-looking advertisements |
| `src/scan.py` | BLE | Minimal scan, marks the target MAC |
| `src/watch_info.py` | BLE, phone BT off | Enumerates GATT services/chars + 10 s heart-rate notifications |
| `src/pair_watch.py` | `bluetoothctl`, `sdptool` | BlueZ pairing/trust; `--direct` skips scanning |
| `src/spp_probe.py` | RFCOMM ch 2 | Passive byte logger on the SPP channel |
| `src/a2dp_probe.py` | L2CAP PSM 25 | Read-only AVDTP discover/capabilities |
| `src/xiaomi_client.py` | paired watch, auth key | SPP v2 handshake + auth + device/battery queries (`-v` traces hex frames) |
| `src/audio_test.py` | PipeWire + `headset-head-unit` profile | `beep` / `record` / `loopback`; WAVs go to `recordings/` |

### Usage examples

```bash
# Discover the watch on the network
uv run python src/find_watch.py

# Pair / trust the watch with this PC
uv run python src/pair_watch.py --direct

# Enumerate BLE GATT services and subscribe to heart-rate
uv run python src/watch_info.py

# Query device info and battery over SPP v2
uv run python src/xiaomi_client.py -v

# Play beeps through the watch speaker
uv run python src/audio_test.py beep

# Record from the watch mic
uv run python src/audio_test.py record -s 5

# Record then play back on the watch
uv run python src/audio_test.py loopback -s 5
```

## The SPP client

Six modules, layered: `spp_wire` (RFCOMM, v1/v2 framing) → `spp_crypto` (HKDF, AES-CTR/CCM) →
`ota_codec` (0x5A segments, 0A commands) → `mass_transfer` (mass push, watchface push) →
`xiaomi_client` (CLI, Capture, `XiaomiWatch` connect/auth/ARQ). The code is described in
[docs/architecture.md](docs/architecture.md); the protocol in
[docs/protocol.md](docs/protocol.md), [docs/session.md](docs/session.md) and
[docs/arq.md](docs/arq.md).

## Audio (HFP) notes

The exit code of `paplay`/`parecord` proves nothing: check that `sco_tx` moves in
`hciconfig hci0`, re-create the SCO transport for every stream, and expect the watch to drop
playback after ~1.3 s. Measurements and workarounds: [docs/audio.md](docs/audio.md).

## Protobuf bindings (`proto/`, `src/xiaomi_pb/`)

Both directories are git-ignored: `proto/` is vendored from Gadgetbridge and `src/xiaomi_pb/` is
generated from it, so `src/xiaomi_client.py` does not run in a fresh clone until you bootstrap them:

```bash
./fetch_protos.sh                # download proto/, then regenerate src/xiaomi_pb/
./fetch_protos.sh --protos-only  # download proto/ only
```

The script pins a Gadgetbridge commit, verifies the 14 downloaded `.proto` files against
recorded SHA-256 sums, writes `proto/SOURCE.md`, and then runs `grpc_tools.protoc` into
`src/xiaomi_pb/` (see `fetch_protos.sh` for the exact command).
Override the pin with `GADGETBRIDGE_REF=<commit-or-tag>` (the checksum check is skipped then).
Expect a harmless `Import xiaomi/wear_common.proto is unused` warning.

Generated modules import each other as `from xiaomi import wear_*_pb2`. The generated tree
lives at `src/xiaomi_pb/xiaomi_pb2.py` + `src/xiaomi_pb/xiaomi/*` (namespace package, no
`__init__.py`). **Never hand-edit** the generated files.

Protos are `proto2` on purpose: every `required` field must be set before
`SerializeToString()` or it raises.

## Provenance / licensing

This repository is licensed under the **GNU Affero General Public License v3.0 or later**
(see [`LICENSE`](LICENSE)).

Gadgetbridge and its code belong to its authors.

`proto/` is vendored from [Gadgetbridge](https://codeberg.org/Freeyourgadget/Gadgetbridge)
(AGPL-3.0) by `fetch_protos.sh`, at the commit it pins, and `src/xiaomi_client.py` is a port of
Gadgetbridge's Java SPP/auth classes. Treat new protocol code as an AGPL-3.0 derivative, not
original work.

## Legal

Unofficial, unaffiliated project — not endorsed or sponsored by Xiaomi. "Redmi", "Xiaomi" and
"Mi Fitness" are trademarks of Xiaomi Inc.; "Bluetooth" is a trademark of the Bluetooth SIG.
The marks are used descriptively, to say which hardware these scripts talk to.

This is interoperability work on a watch I own: it reads device state and streams audio over
Bluetooth profiles. It ships no vendor code, firmware, logos, app assets, auth keys, or device
identifiers, and there is nothing here for bypassing paid services or copy protection.

Provided **as-is, without warranty of any kind**. Running it may void your watch's warranty or
breach Mi Fitness terms of service; you are responsible for what you do with your own hardware.

## Reference

- [`docs/device.md`](docs/device.md) — the watch: identity, firmware history, Bluetooth identity
  and SDP services. Hardware results live on their topic pages, indexed in
  [`docs/README.md`](docs/README.md).
