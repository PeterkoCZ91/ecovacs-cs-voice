# Home Assistant Integration Guide (`DEEBOT X9 Pro Omni` / Kepler)

Home Assistant's built-in **`ecovacs`** integration uses `deebot-client`. It already exposes vacuum control, battery, station state, error code, room attributes, and map image — plus the raw `vacuum.send_command` action.

## Key Quirk: `vacuum.send_command`
- **No command whitelist (except legacy area helpers):** any command name (`clean_V2`, `setWashInfo`, `setDryingDuration`, `setMopExpandState`, `setWaterInfo`, `setWorkMode`, `setSwitchState`, `stationAction`, `playSound`, `setVolume`, ...) is forwarded directly as a `CustomCommand`, except `"spot_area"` and `"custom_area"` which HA routes through `capability.clean.action.area` (on `ilt3k8` in `deebot-client` 18.9.0 that maps to plain `clean`, which returns `20003` — use `clean_V2` instead).
- **Dict-only `params`:** HA rejects `params` of type `list` (`vacuum_send_command_params_dict`). Commands expecting JSON arrays (such as `getLifeSpan` / `getInfo`) must be called directly via `api-ngiot` or `ecortc_diag.py`.
- **Template parsing gotcha:** HA's `render_complex` runs `ast.literal_eval()` on rendered strings, so `"1,0"` in `value: "{{ passes }},{{ room_id }}"` becomes a JSON array `[1, 0]`. `deebot_clean_room` renders the `content` dict as a single template so `value` stays a string `"1,0"`.
- **Script defaults:** HA does not inject `fields.*.default` into runtime variables, so optional parameters use `| default(...) | int(...)`.
- **`ecovacs.raw_get_positions`:** built-in service returning `getPos` coordinates.

## Ready-to-Use YAML Files
- [`homeassistant/scripts.yaml`](../homeassistant/scripts.yaml) — see verification matrix below.
- [`homeassistant/automations.yaml`](../homeassistant/automations.yaml) — Czech Assist voice commands (`start`, `pause`, `dock`, `locate`, `status`) + `not_docked` watchdog. Uses HA's translated `station_state` values (`washing_mop`, `drying_mop`, `emptying_dustbin`, `idle`) and ignores error `'100'` (`NoError`).
- [`homeassistant/dashboard.yaml`](../homeassistant/dashboard.yaml) — minimal Lovelace card stack (uses `perform-action` and `sensor.my_deebot_wi_fi_rssi`).

> **Disabled-by-default entities:** HA's `ecovacs` integration disables `sensor.*_error` and `sensor.*_wi_fi_rssi` by default (`entity_registry_enabled_default=False`). Enable them in **Settings → Devices & Services → Ecovacs** if you use the status automation or dashboard telemetry card.

## Verification Status (HA `2026.12.3` + `deebot-client` `18.9.0`)

Checked offline with `hass --script check_config`, `render_complex`, and source inspection of HA's `ecovacs` integration and `deebot-client`. Live execution against a robot through HA has **not** been tested yet.

| Script / file | Status (schema & templates) | Live robot via HA |
|---|---|---|
| `deebot_clean_room` | Verified (after dict-template fix for `"1,0"`) | Not tested |
| `deebot_locate` | Verified (matches `PlaySound`) | Not tested |
| `deebot_set_volume` | Verified (after `default(3)` fix) | Not tested |
| `deebot_mop_extend_{on,off}` | Verified (matches H5 `setMopExpandState` schema via `CustomCommand`) | Not tested |
| `deebot_station_{wash,dry,empty}` | Verified (matches `StationAction` enum) | Not tested |
| `deebot_drying_duration` | Verified (after `default(120)` fix) | Not tested |
| `deebot_wash_mode_smart_temp` | Verified (matches H5 `setWashInfo` schema via `CustomCommand`) | Not tested |
| `deebot_work_mode` | Verified (after `default(0)` fix; matches `WorkMode`) | Not tested |
| `deebot_child_lock` | Verified (`"on"` parsed as string + `default(0)` fix; matches `SetChildLock`) | Not tested |
| `automations.yaml` | Verified (`check_config` + `render_complex` with HA `station_state` values) | Not tested |
| `dashboard.yaml` | Verified (entity IDs, `vacuum-commands`, `perform-action`) | Not tested |

## Coexistence with `ecortc_status_announcer.py`
- Keep `ecortc_status_announcer.py` running in `--transport mqtt` mode (default). It uses `mq-eu.ecouser.net:443` push updates and only runs a 300 s safety HTTP snapshot.
- If you enable local **Matter** pairing (`getChipAgentNet` / `setChipAgentNet`), HA's Matter integration provides cloud-free start/stop/dock/battery/state (especially handy for region-locked CN units), while `api-ngiot` / EcoRTC remain necessary for deep settings (`setWashInfo`, `setMopExpandState`, `setWaterInfo`), maps, diagnostics, and Czech speaker TTS.

## Safety Note on `getPos.invalid`
After a reboot, `getMapState` may report `"built"` and `getRelocationState` `"ok"` while `getPos` still reports `invalid: 1` (`x=0, y=0`). Avoid triggering unattended `clean_V2` automations while `invalid == 1`.
