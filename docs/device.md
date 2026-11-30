# Device — Redmi Watch 5 Active

What the watch is: identity, firmware history, Bluetooth identity and SDP services. Local
identifiers (MAC, serial number, Mi Fitness `did`) are in the git-ignored `secrets/device.md`,
never here.

Source: [hw 2.2.110 2026-11-16] unless tagged.

## Identity

| Field | Value | Source |
|---|---|---|
| Name | Redmi Watch 5 Active | |
| Model | `M2351W1` (also what `2/2` reports) | |
| Mi Fitness model | `lchz.watch.n65agl` | |
| MAC, serial, `did` | see `secrets/device.md` (not published) | |
| OS | Xiaomi HyperOS | |
| SoC | SiFli SF32LB5x, dual Cortex-M33: HCPU (RT-Thread app) + LCPU (Bluetooth/SPP stack); exact SKU unconfirmed — possibly SF32LB551, see [firmware.md](firmware.md) | [fw 2.2.111] |
| OTA engine | `ota_type = 2`, general update over the mass channel; see [ota.md](ota.md) | [apk 9.8.348i] |

Other watches of the same model may be in radio range: always check the address against
`secrets/device.md`.

## Firmware history

| Version | When | How it was seen |
|---|---|---|
| 2.2.105 | out of the box | on the watch's screen |
| 2.2.110 | 2026-11-16 | read over the protocol (`2/2`); probably installed when the watch was bound to Mi Fitness |
| 2.2.111 | 2026-11-22 | installed by Mi Fitness; read with `2/2` on 2026-11-24 |

Firmware 2.2.111 is the image documented in [firmware.md](firmware.md).

## Bluetooth identity

Source: [hw 2.2.110 2026-11-20], read from the PC.

| Field | Value |
|---|---|
| Bluetooth name | Redmi Watch 5 Active, plus a suffix from the MAC |
| Address type | public |
| Mode | dual: Bluetooth Classic + BLE |
| Device class | `0x280704`: Wearable / Wrist watch (services: Audio, Telephony) |
| Bluetooth chip / stack | SiFli (vendor in the SDP records) |
| PnP / modalias | `bluetooth:v0AC4pB009d011B` (vendor `0x0AC4`, product `0xB009`, version `0x011B`) |
| Pairing | Secure Simple Pairing, numeric comparison (not legacy) |
| Discoverable | only in "Connect new phone" mode; while bound to a phone it does not advertise |

Recheck on 2.2.111 [hw 2.2.111 2026-11-24]: the class, the modalias (`d011B`) and the UUIDs
cached by BlueZ are unchanged. `sdptool` could not reread the records (`browse` returned only
HID and PnP, `records` timed out), so the service table below is still the 2.2.110 one.

## SDP services

Source: [hw 2.2.110 2026-11-20].

| Service | UUID | Transport | Likely use |
|---|---|---|---|
| BTS2 SPPA (Serial Port) | `0x1101` | RFCOMM channel 2 | Xiaomi protocol: data and sync ([protocol.md](protocol.md)) |
| Hands-Free unit | `0x111E` v1.8 | RFCOMM channel 3 | calls through the watch ([audio.md](audio.md)) |
| Advanced Audio (A2DP Source) | `0x110A` v1.4 | L2CAP PSM 25 | audio from the watch |
| AV Remote Controller | `0x110E`/`0x110F` v1.6 | L2CAP PSM 23 | media control of the phone |
| AV Remote Target | `0x110E`/`0x110C` v1.6 | L2CAP PSM 23 | media control |
| HID remote control | `0x1124` | L2CAP PSM 17 | remote button (e.g. camera shutter) |
| PnP Information | `0x1200` | SDP | device identification |
| Xiaomi Inc. (GATT over BR/EDR) | `0xFDAB` | ATT, handles `0x0028`–`0x0030` | Xiaomi service |
| Unknown (GATT over BR/EDR) | `0x3802` | ATT, handles `0x0031`–`0x0034` | vendor service |

## Physical hardware

Source: [ext Byterialab] unless tagged.

| Component | Value |
|---|---|
| SoC | SiFli SF32LB551 (ARM Cortex-M33, dual core) |
| Main flash | PUYA PY250128HA — 128 Mbit (16 MB), USON-8, on MPI2 at `0x12000000` |
| Data flash | PUYA PY25064HA — 64 Mbit (8 MB), USON-8, on MPI1 at `0x10000000` |
| Debug UART | PA18 / PA19, pinmux register `0x5000307c` — `0x2F4`/`0x2B4` (UART) or `0x2D2`/`0x2D2` (JTAG/SWD) |
| UART password | `rtthread` (RT-Thread finsh default) |
| SDK bootloader lock | `66776677` (hardcoded across SF32LB5x families) |
| Board access | adhesive-sealed case; pogo pins or clips only, no soldering |

The board has a single exposed GND pad; PA18/PA19 are under the RF shield and require clip or
pogo-pin access. The two PUYA chips are USON-8 (2×3 mm) and were read via CH341A + QFN8 adapter
after desoldering [ext Byterialab].

## Debug surface

Static analysis of the LCPU confirms a SiFli **DLVP** settings handler,
`app_setting_dlvp_set_jlink_uart_switch` (`0x120fc090`): it writes the PA18/PA19 pinmux at
`0x5000307c` to `0x2d2`/`0x2d2` (JTAG/SWD) or `0x2f4`/`0x2b4` (debug UART) and persists the
choice via `0x12234820`; the function itself performs no auth check [fw 2.2.111]. Its only
static reference is the MSH shell command `cmd_dbguart2jlink` (`0x1249b5a8`, "Switch debug
uart to jlink"), which parses `argv[1]` with `atoi`; no DLVP/GATT descriptor table, literal
or branch targets it. The candidate dispatch at `0x120fbdb0` calls through a RAM callback
(`0x60398d9c`) with RAM state (`0x603c0700`/`0x603c0708`), so any BLE binding is built at
runtime [fw 2.2.111]. Byterialab reports it reachable over BLE GATT handles `0xA407`–`0xA40E`
(runtime-built UUIDs) with no auth in the dispatch chain [ext Byterialab]; the static image
cannot confirm that route or its auth. A read-only probe on 2.2.111 (2026-11-28) found no
service at `0xA407`–`0xA40E` on either bearer (LE: 7 services, max handle `0x0033`; BR/EDR
ATT: the same table, max `0x0034`), so the BLE route is not advertised on this firmware; the
confirmed path to the pinmux handler is the UART MSH command `cmd_dbguart2jlink`. Results are
in [commands-tested.md](commands-tested.md); the symbol is in
[firmware-symbols-lcpu.md](firmware-symbols-lcpu.md#symbols).

The MSH shell is RT-Thread **finsh**, a serial console, not a Bluetooth bearer: its command
table at `0x49b4d0` holds 174 entries `{name, description, handler}` (dumped read-only from
`image1` [fw 2.2.111]). `cmd_dbguart2jlink` is entry 18 at `0x49b5a8`
(`__cmd_dbguart2jlink`, "Switch debug uart to jlink", handler `0x120fc091` →
`app_setting_dlvp_set_jlink_uart_switch`). The nearby `adc` entry (`0x49bc14`, "adc function")
is the function earlier misnamed `channel_msh_command` (`0x12049a78`): its subcommands are
`probe`/`read`/`enable`/`disable`, not a "channel" transport. Neither command is reachable
over SPP — the L2 dispatcher routes only channels 1–7 to PB/MASS/OTA/NETWORK
([lcpu.md](lcpu.md)); the shell is the debug UART that `cmd_dbguart2jlink` itself re-pins.

Read-only type 13 (factory/self-check/debug) probes over authenticated SPP channel 1 on
2.2.111 [hw 2.2.111 2026-11-28] confirm no debug path reaches the shell: `13/6` device mode get
answers and `13/0` factory mode is silent, while `13/2` log dump and `13/11` debug packet
return `status: 1` (rejected); none dispatches into the finsh table. The command catalogue is
in [commands-internal.md](commands-internal.md#type-13--factory-self-check-and-debug).

## Flashing routes

Whether a custom image could be installed, and the go/no-go for a firmware fork, is the
[flashing-routes matrix](firmware-flashing.md).

## Battery and state readings

| Reading | Source |
|---|---|
| 86 %, charging; last recorded charge 2026-11-16 17:35:34 CET | [hw 2.2.110 2026-11-16] |
| `level: 95 state: 2`; last recorded charge 2026-11-20 16:29:42 CET (`timestampSeconds: 1795188582`); the same 4 watchfaces, Swirl active | [hw 2.2.111 2026-11-24] |

What each command returns is in [commands-tested.md](commands-tested.md).
