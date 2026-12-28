# Ecovacs DEEBOT Error Codes (Kepler / `ilt3k8` / X9 Pro Omni)

Compiled from `base.apk` (`WarningVM.j()`, `DeviceErr.smali`, `assets/lang/app/cs.json`),
embedded i18n inside the `keplersph5` H5 bundle (39 languages), and `/api/pim/app/maintenanceTesting/display`.

## 1. Robot & Station Error Codes (`getError` / `onError` — 62 codes)

| Code | Czech spoken text | Flags |
|---:|---|---|
| `101` | Baterie je téměř vybitá. | - |
| `102` | Robot není na podlaze, postavte ho prosím zpět. | critical (ignores quiet hours) |
| `103` | Hnací kolo je zaseknuté, zkontrolujte ho prosím. | critical (ignores quiet hours) |
| `104` | Senzor proti pádu je zaprášený, vyčistěte ho prosím. | - |
| `105` | Robot se zasekl, pomozte mu prosím. | critical (ignores quiet hours) |
| `106` | Boční kartáč je opotřebovaný, vyměňte ho prosím. | - |
| `107` | Prachový zásobník dosáhl konce životnosti. | - |
| `108` | Boční kartáč je zamotaný, očistěte ho prosím. | - |
| `109` | Hlavní kartáč je zamotaný, očistěte ho prosím. | - |
| `110` | Zásobník na prach není vložený, zkontrolujte ho prosím. | - |
| `111` | Nárazník je zaseknutý, zkontrolujte ho prosím. | - |
| `112` | Laserový senzor hlásí poruchu, zkontrolujte ho prosím. | critical (ignores quiet hours) |
| `113` | Hlavní kartáč je opotřebovaný, vyměňte ho prosím. | - |
| `114` | Zásobník na prach je plný, vysypte ho prosím. | - |
| `115` | Porucha baterie, zkontrolujte ji prosím. | critical (ignores quiet hours) |
| `116` | Senzory proti kolizi jsou zaprášené, očistěte je prosím. | - |
| `117` | Porucha gyroskopu. | - |
| `118` | Sítko filtru je ucpané, vyčistěte ho prosím. | - |
| `119` | Porucha ventilátoru, kontaktujte prosím servis. | critical (ignores quiet hours) |
| `120` | Nádržka OZMO Pro je zaseknutá, zkontrolujte ji prosím. | - |
| `121` | Mopovací deska je zaseknutá, zkontrolujte ji prosím. | - |
| `125` | Porucha nádržky, kontaktujte prosím servis. | - |
| `126` | Nádržka nebo osvěžovač vzduchu není správně nasazený, zkontrolujte ho prosím. | - |
| `127` | Mycí válec není založen. | - |
| `128` | Mopovací podložky nejsou správně nasazené, zkontrolujte je prosím. | - |
| `129` | Mopovací podložka je zamotaná, zkontrolujte ji prosím. | - |
| `132` | Malý zásobník se zamotal, zkontrolujte ho prosím. | - |
| `135` | Nádoba na špinavou vodu není založena. | - |
| `137` | Odkapávací miska není založena. | - |
| `138` | Chyba nádoby na špinavou vodu robota. | - |
| `201` | Vzduchový filtr není nainstalovaný, zkontrolujte ho prosím. | - |
| `202` | Porucha ultrazvukového senzoru proti kolizi, kontaktujte prosím servis. | - |
| `203` | Přední kolečko má poruchu, zkontrolujte ho prosím. | - |
| `204` | Hnací kolo je ve vzduchu, přesuňte prosím robota na rovné místo. | critical (ignores quiet hours) |
| `205` | Iontový sterilizační modul je třeba vyčistit. | - |
| `206` | Iontový sterilizační modul hlásí odchylku, zkontrolujte ho prosím. | - |
| `207` | Porucha iontového sterilizačního modulu, kontaktujte prosím servis. | - |
| `209` | Pozor, porucha navigačního modulu D-ToF. | critical (ignores quiet hours) |
| `210` | Porucha senzoru TrueMapping, zkontrolujte ho prosím. | critical (ignores quiet hours) |
| `301` | V nádrži na čistou vodu není dostatek vody, doplňte ji prosím. | - |
| `302` | Nádrž na špinavou vodu je plná, vyprázdněte ji prosím. | critical (ignores quiet hours) |
| `303` | Nádrž na čistou vodu není nasazená, zkontrolujte ji prosím. | - |
| `304` | Nádrž na špinavou vodu není nasazená, zkontrolujte ji prosím. | - |
| `305` | Mycí vanička mopu je ucpaná, vyčistěte ji prosím. | - |
| `306` | Filtr mycí vaničky mopu není nasazený, zkontrolujte ho prosím. | - |
| `307` | Porucha motoru dokovací stanice, kontaktujte prosím servis. | critical (ignores quiet hours) |
| `308` | Chyba komunikace, restartujte prosím stanici. | critical (ignores quiet hours) |
| `310` | Zavřete prosím pevně víko zásobníku na prach. | - |
| `311` | Sáček na prach není správně nasazený, zkontrolujte ho prosím. | benign (ignored) |
| `312` | Vyměňte prosím sáček na prach. | - |
| `314` | Antibakteriální modul nebo modul cirkulace vody je odpojený. | benign (ignored) |
| `315` | Modul přítoku vody není nainstalovaný, zkontrolujte ho prosím. | - |
| `316` | Porucha mycí misky mopu, zkontrolujte ji prosím. | critical (ignores quiet hours) |
| `317` | Doplňování nádrže na čistou vodu selhalo, zkontrolujte ho prosím. | - |
| `318` | Nádrž na špinavou vodu je plná, zkontrolujte ji prosím. | critical (ignores quiet hours) |
| `319` | Dochází čisticí prostředek, doplňte ho prosím. | - |
| `320` | Základna odinstalována. | - |
| `321` | Porucha modulu čištění teplou vodou, kontaktujte prosím servis. | critical (ignores quiet hours) |
| `322` | Nedostatek čisté vody nebo není nasazená nádrž na čistou vodu. | - |
| `323` | Nádrž na špinavou vodu je plná nebo není nasazená. | critical (ignores quiet hours) |
| `601` | Boční kartáč je zamotaný, vyčistěte ho prosím. | - |
| `602` | Hlavní kartáč je zamotaný, vyčistěte ho prosím. | - |

## 2. `deebot_minitof_check_errcode` & `r_his` `alert_lds_error` Subcodes

Returned by `check {"act":"start","model":"r","bid":"deebot_minitof_check"}` and seen as suffixes
in `getModuleDetail {"type":"r_his"}` entries such as `{"alert_lds_error":"YYYY-MM-DD HH:MM:SS_2"}`.

| Subcode | Official meaning (`maintenanceTesting/display`) |
|---:|---|
| `0` | No error |
| `1` | No data (no data received within unit time) |
| `2` | Data format error, electronic circuit abnormal |
| `3` | Frame rate too low |
| `4` | Frame rate too high |
| `5` | Motor speed too low |
| `6` | Motor speed too high |
| `7` | Motor speed unstable |
| `8` | Packet loss |
| `9` | Pose not matched |
| `10` | Too few points |
| `11` | Obstructed |
| `12` | Startup abnormal |
| `13` | Control abnormal |
| `14` | OTA abnormal / upgrade power failure |
| `15` | Undefined abnormal |
