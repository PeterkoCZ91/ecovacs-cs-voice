# Cloud API map: DEEBOT X9 Pro Omni (`ilt3k8`)

Unofficial notes from the Android app's traffic and code, the `deebot-client` library and probes against one robot (firmware 1.64.0, December 2026). Other models, firmware versions and regions may differ. All IDs below are placeholders.

## How to read the status column

| Mark | Meaning |
|---|---|
| ✅ | Sent to a real `ilt3k8` and answered with `code: 0` |
| 📱 | Seen in the official app's traffic |
| 📚 | From app code, `deebot-client` or its issues/PRs; **not tested here** |

`code: 0` means the robot accepted the command, not that every value in it was checked for effect.

## Transport

```
POST https://api-ngiot.dc-eu.ww.ecouser.net/api/iot/endpoint/control
     ?si=<random>&ct=q&eid=<DID>&et=<CLASS>&er=<RESOURCE>&apn=<COMMAND>&fmt=j
Authorization: Bearer <JWT>
Content-Type: application/octet-stream
```

```json
{"header": {"channel": "Android", "m": "request", "pri": 2, "reqid": "<random>",
            "ts": "<ms>", "tzc": "Europe/Prague", "tzm": 60, "ver": "0.0.22"},
 "body": {"data": {}}}
```

`body.data` in the tables below is the content of that last field. `ngiot_call()` in `ecortc_speak.py` is a complete example. `dc-eu` is the European data centre.

| Result | Meaning |
|---|---|
| `code: 0` | OK |
| `code: 20003` `rcp not support` | Command does not exist on this model |
| `code: 20004` | Unknown component (`getLifeSpan`) |
| `code: 20005` | Refused; reason unknown |
| `code: 20011` `format error` | Command exists, parameters are missing or wrong |
| HTTP 200, empty body, `X-Ngiot-Errno: 4200` | Robot is offline |

`getInfo` takes a JSON **array** of `get*` names and answers them in one request.

## Reading state (`get*`)

All ✅ unless marked otherwise.

| Command | Returns (example) |
|---|---|
| `getWorkState` | `{"paused":0,"robotState":{"state":"idle","trigger":"app"},"stationState":{...}}` |
| `getCleanInfo_V2` | `{"state":"idle","trigger":"none"}` |
| `getStationState` | station errors and dust-emptying state |
| `getBattery` | `{"value":100,"isLow":0}` |
| `getChargeState` | `{"isCharging":1,"mode":"autoEmpty"}` |
| `getError` | `{"code":[]}`, see [ERROR-CODES.md](ERROR-CODES.md) |
| `getModuleDetail` | `{"type":"r_his"\|"r_check"\|"r_debug"\|"c_debug"}`, see [REVERSE-ENGINEERING.md](REVERSE-ENGINEERING.md) |
| `getLifeSpan` | data `[]` returns all consumables |
| `getStats`, `getLastTimeStats`, `getTotalStats` | area, time, count |
| `getWorkProgressReport` | `{"clean":0,"dry":0,"wash":0}` |
| `getFWInfo` | `ai_ver`, `mac`, `sn`, `ver` (note the capital `FW`) |
| `getOta` | robot firmware version and auto-update switch |
| `getStationInfo` | station model, serial, firmware |
| `getWifiList` | saved networks; the password field is encrypted |

| Settings | Returns (example) |
|---|---|
| `getVolume` | `{"volume":3,"total":10}` |
| `getVoice_V2` | voice pack language |
| `getVoiceAssistantState` | YIKO on/off |
| `getAudioCallState` | `{"state":0}` |
| `getSpeed`, `getWorkMode`, `getCleanCount` | `{"speed":1}`, `{"mode":0}`, `{"count":1}` |
| `getWaterInfo` | water amount, mop passes |
| `getWashInfo`, `getDryingDuration` | mop washing and drying setup |
| `getAutoEmpty` | `{"enable":1,"frequency":"smart","intensity":1,"status":0}` |
| `getChargeTime`, `getBlock` | `{"enable":0,"start":"22:0","end":"8:0"}` |
| `getChildLock` | `{"on":0}` |
| `getTrueDetect`, `getMopExpandState` | `{"enable":1,"level":0}` |
| `getCarpertPressure` | carpet boost (the typo is real) |
| `getBreakPoint`, `getBreakPointStatus` | resume after charging |
| `getSleep`, `getAdvancedMode`, `getSweepMode`, `getSweepVibration` | switches |
| `getCustomAreaMode`, `getEfficiency`, `getAwdInfo`, `getCfState` | cleaning behaviour |
| `getSched_V2`, `getNextSched` | schedules |
| `getFillLight`, `getHDRState` | camera light and HDR |
| `getVideoStats`, `getVideoRemind`, `getLiveLaunchPwdState` | live video state |
| `getSwitchState` 📱 | data `{"funcs":["BreakPoint","autoMop",...]}` |
| `getChipAgentNet`, `getChipAgentList` | Matter pairing; **the reply contains pairing codes, do not log it** |

| Map and position | Notes |
|---|---|
| `getPos` ✅ | `deebotPos`, `chargePos`; `invalid: 1` means unknown position |
| `getPos_V2` 📱 | data `{"type":["chargePos","deebotPos"],"mid":"<MID>"}` |
| `getMapState`, `getRelocationState`, `getMultiMapState` ✅ | map built, relocation |
| `getMajorMap`, `getAIMap` ✅ | map metadata |
| `getMapInfo_V2`, `getMapSet_V2` 📱 | base64 Zstandard JSON: outlines, rooms, carpets, walls |
| `getFurnitureInfo_V2` 📱 | furniture polygons |
| `getMapTrace` 📱 | data `{"traceStart":0,"pointCount":4000}` |
| `getMopPos` 📚 | mop positions |

Exist but need parameters not worked out here: `getSched`, `getMinorMap`. Refused with `20005`: `getDusterRemind`, `getCleanPreference`, `getRecognization`.

## Actions

| Command | `body.data` | Status |
|---|---|---|
| `clean_V2` start | `{"act":"start","content":{"type":"auto"}}` | ✅ |
| `clean_V2` stop | `{"act":"stop"}` | ✅ |
| `clean_V2` rooms | `{"act":"start","content":{"type":"freeClean","value":"1,<room>;1,<room>"}}` | ✅ (plain `clean` returns `20003`) |
| `clean_V2` rectangle | `{"act":"start","content":{"type":"freeClean","value":"3,null,x1,y1,x2,y2"}}` | 📚 |
| `clean_V2` quick command | `{"act":"start","content":{"type":"qcClean","value":"<qcid>"}}` | 📚 |
| `charge` | `{"act":"go"}` | ✅ |
| `stationAction` | `{"act":1\|2\|3\|4,"type":1\|2\|3\|4\|5\|6\|8}` (act: start, pause, resume, stop; type: empty, dry, self-clean, wash, hand empty, drain, drain tray) | 📚 |
| `playSound` | `{"sid":30,"count":1}` (`30` = locate) | ✅ |
| `setAudioCallState` | `{"state":0\|1,"clientId":"<ICE session id>"}` | ✅ |
| `move` | manual driving, see `ecortc_teleop.py` | 📚 |

## Settings (`set*`)

| Command | `body.data` | Status |
|---|---|---|
| `setVolume` | `{"volume":0..10}` | ✅ |
| `setVoice_V2` | `{"type":"<lang>","vid":"..."}` (accepts a language code without checking that a pack exists) | ✅ |
| `setVoiceAssistantState` | `{"enable":0\|1}` | ✅ |
| `setFillLight` | `{"level":1,"videoMode":0\|1\|2,"workMode":0\|1}`. Meaning of the values is unclear: the app's "on" sent `videoMode 0, workMode 1`, "off" sent `videoMode 2, workMode 0`. It does not control the green camera indicator. | ✅ |
| `setSwitchState` | one key per request: `BreakPoint`, `CarpetPressure`, `aistain`, `carpetCleaningFine`, `carpetCleaningFirst`, `floorDirectionClean`, `petObstruction`, `ultrasonicRecognizeLevel`, `yikoSpeakMode` | 📱 |
| `setSwitchState` (other keys) | `sewage`, `autoMop`, `extremePassage`, `carpetDefaultSetting`, `yikoRoboGPT`, `kickClean` | 📚 |
| `setBlock` | `{"enable":0\|1,"start":"22:0","end":"8:0"}` (do not disturb) | 📱 |
| `setChargeTime` | `{"enable":0\|1,"start":"22:0","end":"8:0"}` | 📱 |
| `setAutoEmpty` | `{"enable":0\|1,"frequency":"auto"\|"smart","intensity":0\|1}` | 📱 |
| `setWashInfo` | `{"mode":0..3}` (eco, standard, deep, smart temperature) or `{"interval":10\|15,"wiseMode":0}` | 📱 |
| `setDryingDuration` | `{"duration":120\|180\|240}` (minutes) | 📱 |
| `setMopExpandState` | `{"enable":0\|1}` | 📱 |
| `setCfState` | `{"enable":0\|1}` (cleaning solution) | 📱 |
| `setAICleanItemState` | `{"items":[{"type":1,"state":0\|1}]}` | 📱 |
| `setChildLock` | `{"on":0\|1}` (`on`, not `enable`) | 📚 |
| `setTrueDetect` | `{"enable":0\|1,"level":0\|1}` | 📚 |
| `setSpeed` | `{"speed":1000\|0\|1\|2}` (quiet, normal, max, max+) | 📚 |
| `setWorkMode` | `{"mode":0..3}` (vac+mop, vac, mop, mop after vac) | 📚 |
| `setCleanCount` | `{"count":1..4}` | 📚 |
| `setWaterInfo` | `{"customAmount":1..50}` | 📚 |
| `setSweepMode` | `{"type":0\|1}` | 📚 |
| `setCustomAreaMode` | `{"sweepMode":0\|1\|2}` | 📚 |
| `setSleep`, `setBreakPoint`, `setAdvancedMode`, `setCarpertPressure` | `{"enable":0\|1}` | 📚 |
| `setEfficiency` | `{"efficiency":0\|1}` | 📚 |
| `setHDRState` | `{"hdr":0\|1}` | 📚 |
| `setOta` | `{"autoSwitch":0\|1}` | 📚 |
| `setChipAgentNet`, `setChipAgentList` | Matter pairing, see [REVERSE-ENGINEERING.md](REVERSE-ENGINEERING.md) | 📚 |

**Factory commands** (`setFct`, `check`, `debugHeartbeat`, `uploadLog`) can drive motors or leave the robot in maintenance mode. Read the warning in [REVERSE-ENGINEERING.md](REVERSE-ENGINEERING.md) first.

## Not supported on this model (`20003`)

Do not waste time on these:

`getHardwareInfo`, `getFwInfo`, `getDeviceInfo`, `getDevInfo`, `getSysInfo`, `getVersion`, `getMcuVersion`, `getSensorState`, `getSensorInfo`, `getSelfCheck`, `getDiag`, `getDiagnostics`, `getFault`, `getErrCode`, `getErrorCode`, `getStationError`, `getStationLog`, `getLidar`, `getDtof`, `getImu`, `getMotor`, `getTemperature`, `getTemp`, `getStatus`, `getUptime`, `getDebug`, `getDebugInfo`, `getTestMode`, `getMaintenance`, `getModuleState`, `getWaterTemp`, `getHeaterState`, `getDryingState`, `getPumpState`, `getErrorList`, `getHistoryError`, `getFaultCode`, `getStationFault`, `getSn`, `getDeviceSn`, `getCleanLogs`, `getCleanRecord`, `getLog`, `getCarpet`, `getCleanInfo`, `getWashInterval`, `getDrying`, `getDryDuration`, `getHotWaterWash`, `getCleanSolution`, `getAutoMop`, `getPetObstruction`, `getFloorDirectionClean`, `getEdgeDeepClean`, `getAiSwitch`, `getVoiceSimple`, `getVoiceLifeRemindState`, `getAtmoVolume`, `getAtmoLight`, `getLiveVideo`, `getVideoInfo`, `getNetworkInfo`, `getTimezone`, `getAIMap_V2`, `getAirDring`, `getBorderSpin`, `getMopMute`, `getAiBlockPlate`, `getHumanoidFollow`, `getLiveState`, `getMapTrace_V2`, `getAnitDrop`, `getConfig`, `getWarning`, `getProperties`, `getCleanSequence`, `getUWB`, `getDModule`, `getDModuleState`, `getVideoSatus`.

## Other HTTP endpoints

All take the same Bearer token.

| Endpoint | Purpose |
|---|---|
| `api/appsvr/video/ice/{start,evt,stop}` | WebRTC call signalling (used by `ecortc_speak.py`) |
| `GET api-app…/api/appsvr/device/prop/list` | cached device properties, offline reason |
| `POST api-app…/api/appsvr/app.do` (`GetGlobalDeviceList`) | robot list |
| `GET api-app…/app/dln/api/device/map/all` | whole cached map in one request |
| `GET api-app…/app/dln/api/log/clean_result/{latest,list,data,charts/v2}` | cleaning history and traces |
| `GET api-app…/api/pim/app/maintenanceTesting/display` | names of diagnostic fields |
| `GET iot-api-nlp…/api/v1/records` | text of what the robot has said |
| `POST iot-api-nlp…/api/v1/langs` | voice catalogue (no upload endpoint found) |
| `api-app…/api/appsvr/device/team/{create,discover,member,quit}` | companion robot pairing 📚 |

Live events arrive over MQTT (`mq-eu.ecouser.net:443`), topic `iot/atr/+/<DID>/<CLASS>/<RESOURCE>/j`; see `ecortc_status_announcer.py`.
