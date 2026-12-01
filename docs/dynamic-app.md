# Dynamic apps (QJS / RPK) — package, install, launch, what's verified

The watch runs third-party **dynamic apps**: JavaScript apps shipped as QuickApp **RPK**
packages, run on an on-watch JS runtime alongside the built-in UI. This page is the home for
how an RPK app is stored, installed, launched, and what the watch checks. Built-in watchface
install and the full verification matrix are in
[watchface-installers.md](watchface-installers.md); the file transport is
[mass-channel.md](mass-channel.md). Legal framing is [README.md](../README.md#legal).

Source: `[fw 2.2.111]` watch-image strings / Ghidra, `[gb]` vendored proto, `[apk 9.8.348i]`
Mi Fitness.

## On-watch storage and registry `[fw 2.2.111]`

- Apps live under `/dynamic_app/qjs_app/<id>/` (siblings `qjs_wf/` for JS watchfaces, `qjs_aod/`
  for always-on-display). Each app is a **directory**, not a single file
  (`app_fat_manager_remove_js_file: del_dir:%s` removes one).
- The launcher registry is `user_app_list`, a TSV with columns `id\tname\ticon\tentry` — id,
  display name, icon path, entry point. The id length is bounded by `GUI_APP_ID_MAX_LEN`.
- App kinds are `jsApplication` and `luaApplication`; a dynamic app is a `gui_app` in the
  framework ([firmware-symbols-lcpu.md](firmware-symbols-lcpu.md)), launched by id and driven
  by `GUI_APP_MSG_RUN_APP` on `gui_app_mbx`.
- `_tn.bin` is the app thumbnail; the FAT store is managed by `app_fat_manager_*`
  (`clear_dyn_file`, `remove_js_file`, `remove_c_wf_file`). On-watch launch also has a finsh
  command, `app_fat_run_now`, that runs an installed app from the FAT filesystem.

## Install & launch commands — channel 1, `Command{type=20}` `[gb]` `[apk 9.8.348i]`

`proto/xiaomi/wear_thirdparty_app.proto` `Rpk` rides command type 20:

| Subtype | Message | Meaning |
|---|---|---|
| `20/1` | `rpkInstallStart{cmd}` | begin an install |
| list/info | `rpkList`, `rpkInfo` | enumerate installed apps |
| `20/4` | `rpkLaunch{app, wearPackage}` | launch an app (before messaging it) |
| `20/7` | `rpkSessionEnd` | end a message session |
| `20/8` | `rpkMessage{app, payload}` | message the running app |

App identity is `RpkInfoList{id, name, sha, …}`; the **SHA** is the app's identity hash. App
side: `AppInstallManager.InstallTask.prepareInstall` → `prepareInstallApp(packageName,
versionCode, size)`, then `sendRpkFile` → `sendFile(did, 4, 0, …)` — **L1 file transfer type
4**, carried on the mass channel. `unInstall(packageName, fingerprint)` sends the fingerprint.

## What the watch verifies `[fw 2.2.111]`

- **Transport:** the mass layer checks **CRC-32 + MD5 + the declared size** on any file,
  the RPK included ([watchface-installers.md](watchface-installers.md)).
- **App identity:** the app declares id + SHA per RPK; whether the watch re-verifies the bytes
  against it is **not reachable statically**. The `20/1` handler is a runtime-populated
  `pb_dispatch` slot (`0x6039a248`, unresolved — see #19), and `verify app sign failed`
  (`0x122c50d4`) is referenced only from a data/error table (Ghidra `XrefsTo`), not from any
  assignable RPK-install function in either image. So no signature/HMAC gate beyond the
  transport checks + the app-declared SHA is demonstrable; absence here is not proof of absence
  (two-image caveat).

## The app platform — Xiaomi Vela QuickApp

The dynamic app is a **Xiaomi Vela QuickApp** `[ext VelaQuickApp]`: a JavaScript app (QuickJS —
"qjs") built with Xiaomi's `aiot-toolkit` and packaged as an `.rpk`. The engine and JS bindings
are **not in the firmware images** (#20: no `JS_Eval`/`quickjs` banner, no `.js`/manifest string,
`_res.so` built at runtime), so the API is Xiaomi-documented, not recoverable from the image; the
native substrate those bindings wrap *is* present — LVGL/LVSF and the `gsensor` `[fw 2.2.111]`.
`com.sina.weibo.quickapp` in the LCPU corroborates the platform `[fw 2.2.111]`.

### Package and manifest `[ext VelaQuickApp]` `[ext rw4-poc]`

Source tree under `src/`: `manifest.json`, `app.ux`, `pages/<name>/<name>.ux`, `common/` (shared
CSS/JS/images), optional `i18n/`. `aiot build` emits `dist/<package>.debug.<versionCode>.rpk` (the
`.rpk` is a zip `[inferred]`). A page is a declarative `.ux` file (`<template>`/`<style>`/
`<script>`); layout is CSS flex with `px` taken relative to `config.designWidth`, not physical
pixels. Key `manifest.json` fields:

| Field | Meaning |
|---|---|
| `package` | app id (`com.x.y`), distinct from any native package |
| `name`, `icon`, `versionName` | display name, icon path, label |
| `versionCode` (int, required) | bump every rebuild; the watch caches by it |
| `deviceTypeList: ["watch"]` | only `watch` is accepted |
| `config.designWidth` | CSS reference width — **320** for this 320×385 display ([watchface-installers.md](watchface-installers.md)) |
| `router.entry` + `router.pages.<n>.component` | entry page → its `.ux` file |
| `features: [{name: "system.*"}]` | each API must be declared before use |

### Input and sensors on this watch `[ext rw4-poc]` `[ext VelaQuickApp]`

- **Touch** is the usable input: bind `@click` (and `@touchstart`) on a component and guard
  double-delivery; verified on a Redmi Watch 4.
- **The accelerometer is not available on this watch.** `@system.sensor` `subscribeAccelerometer`
  exists but Xiaomi's support table lists it unsupported on Redmi Watch 4/5/6 and Watch S4 (only
  Band 9/10 and Watch S5 support it), so #21's accelerometer path is a documented dead end here.
- Sibling caveat (RW4, real hardware) `[ext rw4-poc]`: `<text>`/`<input>` render **no glyphs**
  (pre-render text as PNGs); `sensor`/`geolocation`/`battery`/`network`/`bluetooth`/`fetch`/
  `crypto` return error `203` "not supported"; `@system.device`/`storage`/`brightness`/`app` and
  `vibrator.vibrate()` work. Unconfirmed on the Redmi Watch 5 Active.
- **Signing:** a debug `.rpk` is unsigned (consistent with the gate finding above); a release cert
  is checked only for watch↔phone Interconnect, which a standalone app does not use `[ext rw4-poc]`.

## Next

- #21 builds a minimal touch-driven grid app (`designWidth` 320; div/image assets, not text) with
  `aiot-toolkit`, adds an `rpk_push` install path to the client (type 20 + file type 4), and
  validates on the watch.
- The Redmi Watch 5 Active is **not** in Xiaomi's tested-device list (RW4/RW6, Band 9/10, Watch
  S4/S5), so device-type and binding support still need a hardware check.
