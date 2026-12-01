# Documentation Index

Load only what the task needs: these pages are the long-form reference, `AGENTS.md` is the
short contract. `make sizes` tracks their cost (~3.8 bytes/token).

| Document | Size | Description |
|---|---|---|
| [overview.md](overview.md) | 3 KB | Project overview, capabilities, script map |
| [setup.md](setup.md) | 4 KB | Bootstrap, dependencies, environment, troubleshooting |
| [scripts.md](scripts.md) | 8 KB | Every script: purpose, arguments, usage examples |
| [scripts-firmware.md](scripts-firmware.md) | 1 KB | Offline firmware tooling under scripts/ |
| [device.md](device.md) | 7 KB | The watch: identity, firmware history, Bluetooth identity, SDP services |
| [architecture.md](architecture.md) | 6 KB | The SPP client: module layout, layers, functions, protobuf bindings |
| [protocol.md](protocol.md) | 5 KB | Wire format: L1 frame, session start, the channel/opcode table, v1 probe |
| [session.md](session.md) | 5 KB | Handshake, auth, HKDF keys, AES-CTR/CCM, session lifetime |
| [arq.md](arq.md) | 3 KB | L1 ACKs, windows and retransmission; app constants and measurements |
| [commands.md](commands.md) | 4 KB | Command ids from the app: system, settings, watchfaces |
| [commands-health.md](commands-health.md) | 4 KB | Command ids: notifications, health, alarms, contacts |
| [commands-internal.md](commands-internal.md) | 8 KB | Command ids: bind, NFC, eSIM, media, apps, mass channel |
| [commands-tested.md](commands-tested.md) | 8 KB | What each command returned on the watch: reads, writes, live stream |
| [channels.md](channels.md) | 7 KB | Channels 2 and 5: capture method, trigger matrix, analysis, findings |
| [apk-analysis.md](apk-analysis.md) | 4 KB | Official app: provenance, where the protocol lives, what it gave |
| [ota.md](ota.md) | 8 KB | Official app's firmware update: version check, download, channel-6 protocol |
| [mass-channel.md](mass-channel.md) | 7 KB | Channel 2 (`ota_type = 2`): `DataUpload` handshake, chunk framing, watch receiver, read-only open results |
| [link-measurement.md](link-measurement.md) | 4 KB | Issue #18: why the firmware push stalls on Linux — BR/EDR link levers, `btmon`/snoop procedure, phone comparison |
| [firmware.md](firmware.md) | 8 KB | The watch package: two images (HCPU/LCPU), unpacking, DFU, load map |
| [firmware-flashing.md](firmware-flashing.md) | 2 KB | The four flashing routes and the go/no-go for a custom-firmware fork |
| [sound-alarms.md](sound-alarms.md) | 7 KB | Sound: DAC volume, the 1 kHz tone routine, the alert popup dispatch |
| [alarm-scheduler.md](alarm-scheduler.md) | 8 KB | The `alarmsvc` list scan, the RTC `SET_ALARM` path, the internal message router |
| [firmware-symbols.md](firmware-symbols.md) | 8 KB | HCPU symbol map: method, confidence rules, DFU/OTA and RTC cluster |
| [firmware-symbols-flash.md](firmware-symbols-flash.md) | 6 KB | HCPU FAL and FlashDB KV store symbols, recovered by call graph |
| [firmware-symbols-kernel.md](firmware-symbols-kernel.md) | 8 KB | HCPU kernel group: IPC, timers, device framework, BSim cross-check |
| [firmware-symbols-drivers.md](firmware-symbols-drivers.md) | 8 KB | HCPU drivers, serial/I2C, LCD/GPU and logging symbols |
| [firmware-symbols-lcpu.md](firmware-symbols-lcpu.md) | 8 KB | LCPU symbol table: load map, caveat, addresses, call sites |
| [lcpu.md](lcpu.md) | 6 KB | LCPU firmware: SPP/protobuf/mass code, load map, login FSM |
| [audio.md](audio.md) | 6 KB | HFP audio, SCO quirks, verification, workarounds |
| [watchface-installers.md](watchface-installers.md) | 8 KB | What each non-firmware install surface verifies: built-in faces, dynamic-app, AIShan, Wear OS, RPK apps |
| [dynamic-app.md](dynamic-app.md) | 6 KB | Dynamic apps (QJS/RPK): on-watch storage, type-20 install/launch commands, what's verified, JS-binding status |
| [firmware-upstreams.md](firmware-upstreams.md) | 2 KB | Firmware build bases, published facts and the reuse boundary |

## Sources

Fact pages tag where each claim comes from. A page names its default source once under its
title ("Source: [apk 9.8.348i] unless tagged"); only lines that differ carry a tag, and tables
use a `Source` column. `make lint` checks the syntax.

| Tag | Meaning |
|---|---|
| `[hw 2.2.111 2026-11-24]` | measured on the watch: firmware (`?` if not recorded) and date (of the measurement, or of the commit that first recorded it) |
| `[apk 9.8.348i]` | from the Mi Fitness app: APK static analysis, or its own logs |
| `[fw 2.2.111]` | read from the firmware image, static analysis |
| `[gb]` | from Gadgetbridge or the vendored `.proto` files |
| `[ext <label>]` | from an external source named in the tag; URLs in [External sources](#external-sources) |
| `[inferred]` | reasoned, not confirmed |

When a newer firmware changes a result, keep the old line with its own tag: the difference is
a finding too.

### External sources

| Label | Where |
|---|---|
| `Byterialab` | [xiaomi-smart-watch-research](https://github.com/Byterialab/xiaomi-smart-watch-research) |
| `SiFli-SDK` | [OpenSiFli/SiFli-SDK](https://github.com/OpenSiFli/SiFli-SDK) |
| `VelaQuickApp` | [Xiaomi Vela QuickApp docs](https://iot.mi.com/vela/quickapp/en/) |
| `rw4-poc` | [hyperpostulate/rw4-poc](https://github.com/hyperpostulate/rw4-poc) (Redmi Watch 4 PoC) |

## Quick links

- **Getting started**: [setup.md](setup.md) → [scripts.md](scripts.md)
- **The watch**: [device.md](device.md) → [commands-tested.md](commands-tested.md)
- **Understanding the protocol**: [protocol.md](protocol.md) → [session.md](session.md) → [arq.md](arq.md) → [commands.md](commands.md) → [architecture.md](architecture.md)
- **Sources**: [apk-analysis.md](apk-analysis.md) (the app) → [ota.md](ota.md) → [mass-channel.md](mass-channel.md) → [firmware.md](firmware.md) → [firmware-upstreams.md](firmware-upstreams.md) (upstreams) → [lcpu.md](lcpu.md) (the watch)
- **Audio troubleshooting**: [audio.md](audio.md)
