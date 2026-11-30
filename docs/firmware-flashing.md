# Firmware flashing routes

Whether a custom on-watch firmware could be installed, per route, and the go/no-go for a
custom-firmware fork. The four routes are the update path (over SPP), the physical SPI flash,
the debug port (SWD/JTAG), and the UART shell. "Not pursued" rows record the decision to keep
the case sealed (hardware risk); the update path's signature check is in
[firmware.md](firmware.md#update-verification).

| Route | Reachable | Authenticated | Would a custom image boot? |
|---|---|---|---|
| Update path (mass channel, `ota_type = 2`) | yes, over SPP [hw 2.2.111 2026-11-27] | RSA-2048 public key + cert chain, verified by the bootloader, no rollback check [fw 2.2.111] [ext Byterialab] | no — the signing key is not on the device, so an image cannot be re-signed [inferred] |
| Physical SPI (the two PUYA chips) | requires opening the case — not pursued | FCES header + RSA-2048 key region present [ext Byterialab] | unconfirmed — Byterialab saw no boot-time check on flash contents, not reproduced here [ext Byterialab] |
| Debug port (SWD/JTAG) | requires opening + the pin switch (itself needing the UART shell) — not pursued | unconfirmed | unconfirmed |
| UART shell (finsh/MSH) | requires opening (PA18/PA19); not reachable over SPP or BLE [hw 2.2.111 2026-11-28] | `rtthread` password [ext Byterialab] | n/a — a console, not a flash route |

**Go / no-go:** a custom-firmware fork on this hardware is a **no-go**. The only route
reachable without opening the case — the update path — is RSA-2048 signature-gated and cannot
be re-signed (key not on device). The remaining routes all require opening the case, which is
out of scope here, and none of them has been shown to allow booting a custom image on this
unit. The UART-shell and SPI-dump probes are therefore not pursued: both need the case opened,
judged too risky for the device.
