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

## JS bindings / engine — unresolved, with reason `[fw 2.2.111]`

- The native UI/input/sensor substrate a JS binding would wrap is present: **LVGL/LVSF**
  (graphics), **touch**, and the **gsensor** (`gsensors_open`, `gsensor_zh_acc`).
- The **QuickJS engine and the JS binding surface are not in the analyzed images**: no
  `JS_Eval`/`quickjs`/`duktape` banner, no `.js` / `app.json` / manifest string, and `_res.so`
  is built at runtime. The engine and bindings are a separately loaded or stripped module
  (likely per-app `_res.so` resources), so the JS API for graphics/input/sensors cannot be
  recovered from the firmware alone — it needs an actual RPK sample or the on-watch `_res.so`.

## Next

- #21 builds a minimal RPK app to validate this path end to end.
