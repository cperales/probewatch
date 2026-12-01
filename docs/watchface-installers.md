# Watchface / dynamic-app / third-party installers — what they verify

This page characterizes what each non-firmware install surface verifies before accepting a
package, and records the measured built-in watchface install. Legal framing is
[README.md](../README.md#legal).

Source: tagged per line — `[apk 9.8.348i]` for the app, `[fw 2.2.111]` for the image,
`[gb]` for Gadgetbridge / proto, `[ext Byterialab]` for external research.

## Surface × verification matrix

| Surface | Transport | What it verifies | Source |
|---|---|---|---|
| Built-in watchface | L1 file transfer type 1 + `4/4` pre-install | **4-byte magic `5A A5 34 12` only.** No signature or HMAC; the mass channel that carries the file adds CRC-32 + MD5 + a declared-size check. | `[ext Byterialab]` + `[fw 2.2.111]` |
| Dynamic app / QJS (RPK) | `20/1` install + L1 file transfer type 4 (mass); stored at `/dynamic_app/qjs_app/<id>/` | **Transport MD5 + CRC-32 + declared size, plus the app-declared SHA; no further signature gate is reachable** (`20/1` is runtime slot `0x6039a248`). Package, type-20 commands and JS bindings: [dynamic-app.md](dynamic-app.md). | `[fw 2.2.111]` `[gb]` |
| AIShan face | L1 file transfer type 3 + `4/11` edit request | **No signature/hash in the reachable path.** `4/11` drives the layout-edit UI (`watchface_alter_page_handle` `0x122a78a0`); the file goes over the mass channel (MD5 + CRC-32 only). | `[fw 2.2.111]` |
| Wear OS face | `15/3` with `FaceData.toMarket()` | **Unresolved command handler** — `15/3` is `pb_dispatch` slot 15 (`0x6039a234`), a runtime-populated table absent from both images. No Wear-OS verifier string exists. | `[fw 2.2.111]` |
| Watchface file format | `.bin`, magic `5A A5 34 12`, resource table at `0x1C0` | The watch reads the table/image headers; no bounds check (OOB/DoS reported). | `[ext Byterialab]` |

## Built-in watchface

### Install flow `[apk 9.8.348i]`

`FaceInstallBleImpl.preInstall` sends `4/4` with `{id, size, version, license, sign}`; the
reply is `Watchface{installStatus}` or `WatchfaceInstallStart{id, status, error, …}`. On
success, `doInstall` sends the file with `DeviceContact.sendFile(did, 1, 0, path,
segmentLength, …)` — file type **1** is the watchface. The watchface is a `.bin`; the first
transfer chunk carries `[cmd][chunk][00 10][md5][size]` and the remaining chunks carry data.

The normal path gets `license`/`sign` from `FaceDesignerViewModel.requestLicense`; the debug
`WatchFaceFunction.installFace` sends `4/4` with only `{id, size}` (no license/sign) and then
sends the same file. That is the app's own debug path, so the watch tolerates the empty
fields. The watch's only static gate is the 4-byte magic [ext Byterialab]; the
`watchface_ota_header_check=0x%x,0x%x,0x%x,0x%x` string is in the LCPU `[fw 2.2.111]`.

### Format (measured)

| Offset | Field |
|---|---|
| `0x00` | magic `5A A5 34 12` |
| `0x04` | flags `0x00010000` |
| `0x10` | file size |
| `0x14` | `0x00010000` |
| `0x18` | resource count |
| `0x1C` | `0x00020003` |
| `0x20` | resource-table end (`0x1C0 + count*16`) |
| `0x28` | 64-byte watchface id |
| `0x68` | 64-byte name |
| `0x1C0` | resource table: 16-byte entries `{type u32, flags u32, offset u32, size u32}` |

Each image resource starts `[0x28][format][flags u16][width u16][height u16]` (8 bytes),
then the pixels. Format `0x0C` is LVGL compressed, `0x06` RGB565, `0x04` ARGB8888,
`0x03`/`0x0A` appear on text/alpha assets in stock faces. The display is 320×385.
Measured against a stock `Light burst` face (423316 B) and re-verified by installing
a generated 246872 B face (`[hw 2.2.111 2026-11-29]`).

The format has more than images: `WatchFaceSlotItem{slotId, widgetId, positionIndex}` and the
`face_slot_name_*` list (time, date, battery, heart rate, weather, …) show that a face places
live widgets/slots; a purely image-based face is static. `face_slot_name_js_application` and
`face_slot_name_lua_application` are slot types `[apk 9.8.348i]`.

### Measured install (2.2.111, 2026-11-29)

The measured flow is **not** an L1 transfer: `sendFile(did, 1, …)` maps to the mass channel
with `DataUploadRequest.type = 16` — `4/4` pre-install, `22/0` `{type:16, md5, size}`, channel 2
(22-byte `00 10 <md5> <remaining>` header + file + CRC-32), then `4/5` finish. Framing is in
[mass-channel.md](mass-channel.md); the stock `Light burst` and a generated `Pip-Boy` both
installed `[hw 2.2.111 2026-11-29]`.

## Dynamic app / QJS (RPK)

The QJS dynamic-app and "Third-party RPK" surfaces are the **same platform** — a JS app shipped
as a QuickApp RPK, stored at `/dynamic_app/qjs_app/<id>/`, installed with `Command{type=20}` +
file type 4. Package, commands, gate and JS-binding status: [dynamic-app.md](dynamic-app.md)
(#20).

## AIShan / Wear OS / RPK `[apk 9.8.348i]`

- AIShan: `AFlashWatchFaceManager.sendWatchFace` → `sendFile(did, 3, 0, …)` (file type 3),
  then registers data handler 4; `createEditRequestPacket` sends `4/11` with
  `{id, bgImageMD5, bgImageSize, dataList, setCurrent}`.
- Wear OS: `FaceBleInfoViewModel.installWearOsFace` sends `15/3` with `FaceData.toMarket()`.
- RPK: `AppInstallManager.InstallTask.prepareInstall` calls `prepareInstallApp(packageName,
  versionCode, size)`, then `sendRpkFile` → `sendFile(did, 4, 0, …)` (file type 4);
  `unInstall(packageName, fingerprint)` sends the fingerprint. `RpkInfoList.sha` `[gb]` is
  the app identity hash; whether the watch verifies the file against it is not traced.

## Watch-side handlers (#19) `[fw 2.2.111]`

`pb_dispatch` `0x12208068` rejects `type > 0x17` and calls `table[type]` from a 24-entry table
at `0x6039a1f8`; slots 4/15/20 are `0x6039a208`/`0x6039a234`/`0x6039a248`. The table is
**runtime-populated**: the only static reference is the literal at `0x12208080`, and neither
the LCPU nor the HCPU image contains the table bytes or a store to those slots (byte search +
Ghidra scalar/xref search). So the exact `4/11`, `15/3` and `20/1` entries are **unresolved**;
the two-image caveat applies.

The reachable path:

- `watchface_ota_header_check` `0x122a9b8c` compares only `5A A5 34 12`.
- `watchface_read_decoded_data` `0x122a9c34` walks the 10 × 16-byte resource table; no hash.
- `FUN_122a9bf4` checks the `0xa8`-byte header word `0x1232455a` (`5A 45 32 12`) and a style
  word at `+0xa8`; a match returns 2 and installs.
- The mass handler `FUN_1229c61c` (from `mass_end_handler`/`mass_channel2_data`) switches on
  `DataUpload` type `1`/`0x10`/`0x20`/`0x30`/`0x32`, enforces the declared size, and (type 1)
  calls the magic check.
- The mass layer verifies **CRC-32 and MD5** (`FUN_1210feb4`, `mass_prepare_cb` `0x121101b8`).

The watchface container is gated by a 4-byte magic plus transport MD5/CRC-32; **no signature
or HMAC** is reachable. `15/3`/`20/1` have no assignable verifier (runtime slots). The HCPU
carries only the DFU installer (`dfu_image_install_flash_lite`).

## Caveats

- The watchface parser has no bounds check (OOB read/DoS reported) `[ext Byterialab]`; craft
  well-formed files and keep a stock face.
- The mass receiver keys its context by a `data_id` the app sends as `0`, so a dropped
  transfer leaves a non-zero `resumePosition` for the *next* upload too. Deleting the stale
  face (`4/2`) cleared it in the measured run `[hw 2.2.111 2026-11-29]`.
- "Unknown" means not traced in the LCPU/HCPU or the APK; it is not "ungated".
- Absence in one image is not proof of absence in the other.

## Next

1. Resolve the `4/11`, `15/3` and `20/1` handler slots from a live boot: the `pb_dispatch`
   table at `0x6039a1f8` is runtime-populated (see "Watch-side handlers" above) (#19).
2. Build a minimal RPK to validate the dynamic-app path end to end (#21); the install path and
   package are characterized in [dynamic-app.md](dynamic-app.md) (#20).
3. Build a third-party dynamic app (#21).
4. Decode the slot/widget section so a generated face can use live time/date instead of
   static pixels.
