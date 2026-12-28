# Local Matter Pairing & CN-Region Ecovacs Units

## Why Matter Matters
Kepler-generation DEEBOT units expose local **Matter** commissioning via `api-ngiot`:
- `getChipAgentNet` / `setChipAgentNet {"act": "start" | "stop"}` → returns `{startRsp, qrcode ("MT:..."), pairingCode, totalTime, leftTime}`.
- `getChipAgentList` / `setChipAgentList {"act": "del", "id": ...}` (or `"clear"`).

*(Never commit, log, or publish real `pairingCode` or `qrcode` values. `ecortc_diag.py --check-matter` reports only `paired_count`.)*

## What Matter Can vs. Cannot Do Locally
| Capability | Matter (local LAN, no cloud/JWT) | `api-ngiot` / EcoRTC |
|---|---|---|
| Start / Pause / Stop / Return to Dock | Yes | Yes |
| Battery `%`, cleaning/docked/error state | Yes | Yes |
| Basic mode (Vac / Mop / Vac+Mop) | Firmware-dependent | Yes |
| Room selection (`ServiceArea`) | Matter 1.4+ / firmware-dependent | Yes (`clean_V2 freeClean`) |
| Deep settings (`setWashInfo`, `setDryingDuration`, `setMopExpandState`, `setWaterInfo` 1–50, `setSwitchState`, `setChildLock`) | No | Yes |
| Maps, 3D geometry, `getModuleDetail` diagnostics | No | Yes |
| Live video, mic, Czech TTS speaker injection | No | Yes |

## Notes for China-Region (`CN`) Units
- Once paired via **Matter** to Home Assistant's `matter-server` on the same L2 LAN, day-to-day basic control runs **100 % locally** without requiring an EU or CN cloud account or 7-day JWT refreshes.
- For deep configuration or EcoRTC on a CN-region unit, the CN cloud hosts are `api-ngiot.dc-cn.cn.ecouser.net`, `api-app.dc-cn.cn.ecouser.net`, and `iot-api-nlp.dc-cn.cn.ecouser.net` (observed as defaults in `keplersph5` JS), requiring a CN-region token.
