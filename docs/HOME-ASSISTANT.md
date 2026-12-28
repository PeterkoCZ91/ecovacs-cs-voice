# Home Assistant Integration Guide (`DEEBOT X9 Pro Omni` / Kepler)

Home Assistant's built-in **`ecovacs`** integration uses `deebot-client`. It already exposes vacuum control, battery, station state, error code, room attributes, and map image — plus the raw `vacuum.send_command` action.

## Key Quirk: `vacuum.send_command`
- **No command whitelist:** any command name (`clean_V2`, `setWashInfo`, `setDryingDuration`, `setMopExpandState`, `setWaterInfo`, `setWorkMode`, `setSwitchState`, `stationAction`, `playSound`, `setVolume`, ...) is forwarded directly as a `CustomCommand`.
- **Dict-only `params`:** HA rejects `params` of type `list` (`vacuum_send_command_params_dict`). Commands expecting JSON arrays (such as `getLifeSpan` / `getInfo`) must be called directly via `api-ngiot` or `ecortc_diag.py`.
- **`ecovacs.raw_get_positions`:** built-in service returning `getPos` coordinates.

## Ready-to-Use YAML Files
- [`homeassistant/scripts.yaml`](../homeassistant/scripts.yaml) — `deebot_clean_room`, `deebot_locate`, `deebot_set_volume`, `deebot_mop_extend_{on,off}`, `deebot_station_{wash,dry,empty}`, `deebot_drying_duration`, `deebot_wash_mode_smart_temp`, `deebot_work_mode`, `deebot_child_lock`.
- [`homeassistant/automations.yaml`](../homeassistant/automations.yaml) — Czech Assist voice commands (`start`, `pause`, `dock`, `locate`, `status`) + `not_docked` watchdog.
- [`homeassistant/dashboard.yaml`](../homeassistant/dashboard.yaml) — minimal Lovelace card stack.

## Coexistence with `ecortc_status_announcer.py`
- Keep `ecortc_status_announcer.py` running in `--transport mqtt` mode (default). It uses `mq-eu.ecouser.net:443` push updates and only runs a 300 s safety HTTP snapshot.
- If you enable local **Matter** pairing (`getChipAgentNet` / `setChipAgentNet`), HA's Matter integration provides cloud-free start/stop/dock/battery/state (especially handy for region-locked CN units), while `api-ngiot` / EcoRTC remain necessary for deep settings (`setWashInfo`, `setMopExpandState`, `setWaterInfo`), maps, diagnostics, and Czech speaker TTS.

## Safety Note on `getPos.invalid`
After a reboot, `getMapState` may report `"built"` and `getRelocationState` `"ok"` while `getPos` still reports `invalid: 1` (`x=0, y=0`). Avoid triggering unattended `clean_V2` automations while `invalid == 1`.
