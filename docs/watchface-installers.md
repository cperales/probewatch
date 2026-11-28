# Watchface / dynamic-app / third-party installers — what they verify

This page characterizes what each non-firmware install surface *actually verifies* before
accepting a package — signature, hash, size, magic, or nothing — without ever pushing a
package to the watch. Legal framing is [README.md](../README.md#legal).

Source: tagged per line — `[apk 9.8.348i]` for the app, `[fw 2.2.111]` for the image,
`[gb]` for Gadgetbridge / proto, `[ext <label>]` for external sources.

## Surface × verification matrix

| Surface | Transport | What it verifies | Source |
|---|---|---|---|
| Built-in watchface (type 4/x, `22/0` type:16) | Mass channel 2, `DataUploadRequest{type:16}` | **Magic + version header** — `mass_file_header_check` (`0x12173a14`) requires word 0 == `0xafcdefad` and byte 6 == `0x02`. No hash or signature. | `[fw 2.2.111]` |
| Dynamic-app / installer (mass channel 2) | Mass channel 2, `DataUploadRequest{type:22}` | **Magic + version header** — same `mass_file_header_check` gate. Receiver (`FUN_121104d4`) routes channel 2 to the mass handler. No hash or signature. | `[fw 2.2.111]` |
| AIShan third-party faces (type 14) | SPP type 14 (14/0, 14/7) | **Unknown** — handler not traced. `AFlashPacketSender` wrapper known from app. No AIShan-specific strings in LCPU. | `[apk 9.8.348i]` + `[fw 2.2.111]` |
| Wear OS faces (type 15) | SPP type 15 (15/3 install) | **Unknown** — handler not traced. App uses Wear OS companion API. No Wear OS strings in LCPU. | `[apk 9.8.348i]` + `[fw 2.2.111]` |
| Third-party RPK apps (type 20) | SPP type 20 (20/0 list, 20/1 install, 20/3 uninstall) | **Unknown** — `RpkInfoList.sha` in proto names a SHA field, but watch verification not traced. | `[gb]` + `[fw 2.2.111]` |
| Watchface file format | Package magic `5A A5 34 12` | **Resource table at `0x1C0`** — 16-byte entries. Byterialab [ext Byterialab]. Watch validates SiFli header (`0xafcdefad`), not app-side magic. | `[ext Byterialab]` + `[fw 2.2.111]` |

## Built-in watchface (type 4/x, `22/0` type:16)

`[apk 9.8.348i]` `FaceInstallBleImpl` (in `com.xiaomi.fitness.watch.face.install`) handles
the BLE transport. The app sends `DataUploadRequest{type:16, md5sum, size}` on channel 1,
then streams raw package bytes over channel 2 as plaintext `OP_WRITE` chunks (no encryption
— `needEncrypt` is only `101`/`112` for mass). The watch's `mass_file_header_check`
(`0x12173a14`) validates the SiFli header (`0xafcdefad` magic, version byte `0x02`), then
erases and writes 4 KB flash pages in 1 KB sub-writes.

`[fw 2.2.111]` The only gate in `mass_file_header_check` is the **SiFli header check**:
word 0 == `0xafcdefad` and byte 6 == `0x02`. A mismatched header logs `not_match_head` and
raises the error flag; no bytes are written. There is **no hash, signature, or CRC check**
on the package data itself.

Key LCPU string anchors (file offset → string):

| Offset | String |
|---|---|
| `0x011fe6` | `Dial_Watch_Face_Write_Start` |
| `0x012000` | `Dial_Watch_Face_Write_End` |
| `0x04157e` | `WatchFace_WatchFaceID_EDIT_WATCH_FACE` |
| `0x069f4c` | `app_clock_set_watchface_state` |
| `0x0d446c` | `app_Get_Dial_Push_Style` |
| `0x0d448f` | `watchface_data_load` |
| `0x0d8a3c` | `ble_watchface_file_start_rsp` |
| `0x0d8ba8` | `ble_watchface_send_start_rsp` |
| `0x186818` | `app_wf_goback_to_watchface` |
| `0x189700` | `no watchface timer to stop!` |
| `0x410465` | `BLE_WATCHFACE` |
| `0x4208b0` | `BLE_APP_WATCHFACE_PUSHED` |
| `0x424ac0` | `app_watchface_alter` |
| `0x424c0d` | `app_wf_install_element_event_cb` |
| `0x424c2d` | `app_watchface_edit` |
| `0x424c5e` | `app_watchface_slot` |
| `0x50a906` | `APP_SETTING_WATCHFACE_ID` |
| `0x50acf4` | `APP_SAVE_WATCHFACE` |

The `ble_watchface_*` state machine (`0xd86e0`–`0xd944c`) handles start/end/info/download/
photo-preview/lose-check/abort/error handlers. The state machine logs `ble_watchface_file_start_rsp %d`,
`ble_watchface_send_start_rsp %d`, and `ble_watchface_lose_check %d, %d` — `__func__`-style
anchors. Transitions: idle → start → info → download → end → idle. No verification step
between transitions.

Additional strings: `watchface_sync_start!`, `watchface_sync_end!`, `watchface sync timeout`,
`watchface length error`, `watchface_ota_header_check`, `watchface_manager_tail_check`,
`watchface_manager_read_id/order`, `watchface_create_data_arc`, `watchface_get_decoded_from_uid`,
`watchface_read_decoded_data`, `watchface_order`, `watchface_widget_get_app_name`,
`watchface_alter_complex_editable`, `watchface_log`, `@pGWatchface`.

## Dynamic-app / installer

`[fw 2.2.111]` The dynamic-app installer uses the same mass channel (2) path. LCPU strings
`/dynamic_app/watchface/installer/` (`0x076ef8`) and `/ex/installer/` (`0x0469e0`) are the
installer path anchors. Installer list handlers:

| Symbol | Offset |
|---|---|
| `app_wf_install_list_new_cb` | `0x0baf90` |
| `app_wf_install_list_element` | `0x0baea8` |
| `app_wf_install_element_event_cb` | `0x424c0d` |

Path: `app_wf_install_list_new_cb` → `app_wf_install_list_element` →
`app_wf_install_element_event_cb` (at `0x424c0d`, called from `app_watchface_alter` at
`0x424ac0`). The installer uses the same `mass_file_header_check` gate as the built-in
watchface. The installer strings are path literals for logging; they do not indicate a
separate verification path.

## AIShan third-party faces (type 14)

`[apk 9.8.348i]` The app uses `AFlashPacketSender` as a wrapper. The watch has no AIShan-specific
strings beyond the generic installer paths. The `14/0` generic command and `14/7` connect-success
handshake are known from the app.

## Wear OS faces (type 15)

`[apk 9.8.348i]` The app uses the Wear OS companion API (`com.google.android.libraries.wear.companion.watchfaces.*`).
The `15/3` install command is known from the app. No Wear OS-specific strings in the LCPU.

## Third-party RPK apps (type 20)

`[gb]` `proto/xiaomi/wear_thirdparty_app.proto` defines `RpkInfoList` with a `sha` field
(field 2). The `RpkLaunch` message uses `RpkInfoList` (id + sha) to identify installed apps.
The `20/0` command lists installed apps, `20/1` prepares install, `20/3` uninstalls, and
`20/4` launches. No RPK-specific strings beyond the generic installer paths.

## Watchface file format

`[ext Byterialab]` Watchface packages use magic `5A A5 34 12` and a resource table at offset
`0x1C0` of 16-byte entries. This is the **app-side** format; the watch receives the package
as a SiFli image (`0xafcdefad` magic) over the mass channel. The app converts between the
two formats. The watch's `watchface_ota_header_check` validates the SiFli header, not the
app-side magic. `watchface_length_error` confirms a length check; `watchface_manager_tail_check`
confirms a tail validation.

## Caveats

- **Absence in the LCPU image is not proof of absence.** The HCPU may have additional
  verification logic. Both images must be read before a surface is declared ungated.
- **The type-14 / type-15 / type-20 handlers are not yet traced.** The static analysis
  of these surfaces is incomplete; the verification gates are unknown.
- **The `RpkInfoList.sha` field is proto-level.** Whether the watch verifies the SHA is
  not yet confirmed.
