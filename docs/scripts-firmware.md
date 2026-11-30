# Firmware tooling

Offline tools under `scripts/` that download, unpack and analyse the firmware image. They
never touch the watch; the formats and load maps they produce are documented in
[firmware.md](firmware.md) and [lcpu.md](lcpu.md).

## `scripts/fetch_firmware_url.py`

Reproduces the app's `latest_ver` request (`POST hlth.io.mi.com/healthapp/device/latest_ver`)
and prints the JSON reply; `--download` saves and MD5-checks the image.

```bash
uv run python scripts/fetch_firmware_url.py --fw-ver 2.2.110 [--download [PATH]]
```

Needs the `miothealth` cookie (`cUserId`/`serviceToken`) in `secrets/miot_health_cookie.txt`,
`--cookie`, or `$MIOT_HEALTH_COOKIE` (else 401). `--print-curl` prints the request. See
[ota.md](ota.md).

## `scripts/extract_firmware.py`

Unpacks a SiFli `ad ef cd af` package into `secrets/firmware/extracted/{hcpu,lcpu}.bin`,
verifying the size fields and aborting on mismatch instead of writing a short image.

```bash
uv run python scripts/extract_firmware.py [IMAGE] [--out DIR]
```

See [firmware.md](firmware.md) and [lcpu.md](lcpu.md).

## `scripts/pointer_density.py`

Counts the words that address the image itself over candidate load bases; a wrong base
collapses the count. Read-only.

```bash
uv run python scripts/pointer_density.py [--image hcpu|lcpu] [--shift OFFSET]
```

Result: [firmware.md](firmware.md#load-map-hcpu-verified).
