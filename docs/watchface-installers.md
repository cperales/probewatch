# Watchface / dynamic-app / third-party installers — what they verify

This page characterizes what each non-firmware install surface verifies before accepting a
package, and records the measured built-in watchface install. Legal framing is
[README.md](../README.md#legal).

Source: tagged per line — `[apk 9.8.348i]` for the app, `[fw 2.2.111]` for the image,
`[gb]` for Gadgetbridge / proto, `[ext Byterialab]` for external research.

## Surface × verification matrix

| Surface | Transport | What it verifies | Source |
|---|---|---|---|
| Built-in watchface | L1 file transfer type 1 + `4/4` pre-install | **4-byte magic `5A A5 34 12` only.** No signature, HMAC, CRC or size check. | `[ext Byterialab]` + `[fw 2.2.111]` |
| Dynamic app / QJS | `/dynamic_app/qjs_app/`, `qjs_wf/`, `qjs_aod/`; GUI app framework | **Unknown** — the framework and paths are present; the install/verification path is not traced. | `[fw 2.2.111]` |
| AIShan face | L1 file transfer type 3 + `4/11` edit request | **Unknown** — the app sends `bgImageMD5` + size in `4/11`; the watch handler is not traced. | `[apk 9.8.348i]` |
| Wear OS face | `15/3` with `FaceData.toMarket()` | **Unknown** — the watch handler is not traced. | `[apk 9.8.348i]` |
| Third-party RPK | `20/1` prepare + L1 file transfer type 4 | **Unknown** — prepare sends packageName/versionCode/size; uninstall sends a fingerprint. Watch verification is not traced. | `[apk 9.8.348i]` + `[gb]` |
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

The measured flow is **not** an L1 file transfer. The app's `sendFile(did, 1, 0, …)` maps to
the mass channel with `DataUploadRequest.type = 16`:

1. `4/4` pre-install with `{id, size, version 0}`. The reply carries a `4/4` field 9
   (`id`, status `0`, slice length `4096`) that the vendored proto does not name.
2. `22/0` `DataUploadRequest{type:16, md5, size}` → `DataUploadAck{errno:0, chunkSize:4096}`.
3. Channel 2, one round: 22-byte header `00 10 <md5> <remaining u32 LE>`, the file, then
   CRC-32 over `header || file` (4 bytes LE). The round is cut into `chunkSize-4` byte pieces,
   each prefixed `u16 totalSegments` + `u16 segmentIndex` (1-based).
4. `4/5` install finish: `watchfaceInstallFinish{id, code}`; code `3` (or `2`) is success.

Measured result: the stock `Light burst` face and a generated `Pip-Boy` face both installed;
`4/0` then lists `Pip-Boy` as `active: true` `[hw 2.2.111 2026-11-29]`.

## Dynamic app / QJS `[fw 2.2.111]`

The LCPU has `/dynamic_app/qjs_app/`, `/dynamic_app/qjs_wf/`, `/dynamic_app/qjs_aod/`,
`jsApplication`/`luaApplication`, a GUI app framework (`gui_app_fwk`, `gui_app_run`,
`gui_app_create_page`, `GUI_APP_MSG_RUN_APP`), a `user_app_list`, and an app list format
`id\tname\ticon\tentry`. The file manager has `app_fat_manager_remove_js_file`,
`app_fat_manager_remove_c_wf_file`, `app_fat_manager_clear_dyn_file`, and the suffixes
`_tn.bin` / `_res.so`. The JS engine's symbol names are not in the strings (only the paths and
`QJS Syncing`), so the API and package layout are not yet characterized.

## AIShan / Wear OS / RPK `[apk 9.8.348i]`

- AIShan: `AFlashWatchFaceManager.sendWatchFace` → `sendFile(did, 3, 0, …)` (file type 3),
  then registers data handler 4; `createEditRequestPacket` sends `4/11` with
  `{id, bgImageMD5, bgImageSize, dataList, setCurrent}`.
- Wear OS: `FaceBleInfoViewModel.installWearOsFace` sends `15/3` with `FaceData.toMarket()`.
- RPK: `AppInstallManager.InstallTask.prepareInstall` calls `prepareInstallApp(packageName,
  versionCode, size)`, then `sendRpkFile` → `sendFile(did, 4, 0, …)` (file type 4);
  `unInstall(packageName, fingerprint)` sends the fingerprint. `RpkInfoList.sha` `[gb]` is
  the app identity hash; whether the watch verifies the file against it is not traced.

## Caveats

- The watchface parser has no bounds check (OOB read/DoS reported) `[ext Byterialab]`; craft
  well-formed files and keep a stock face.
- The mass receiver keys its context by a `data_id` the app sends as `0`, so a dropped
  transfer leaves a non-zero `resumePosition` for the *next* upload too. Deleting the stale
  face (`4/2`) cleared it in the measured run `[hw 2.2.111 2026-11-29]`.
- "Unknown" means not traced in the LCPU/HCPU or the APK; it is not "ungated".
- Absence in one image is not proof of absence in the other.

## Next

1. Trace the `4/11`, `15/3` and `20/1` handlers in the LCPU (#19).
2. Characterize the QJS app manifest/API and the dynamic-app install path (#20).
3. Build a third-party dynamic app (#21).
4. Decode the slot/widget section so a generated face can use live time/date instead of
   static pixels.
