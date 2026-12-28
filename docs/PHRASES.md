# Czech Voice Phrases

All Czech strings the announcer speaks. The source is the `announcer` section of
[`lang/cs.json`](../lang/cs.json); see [`LANGUAGES.md`](LANGUAGES.md) for other languages.

## 1. Robot state → announcement (`ROBOT_STATE_TEXT` / `FUNNY_ROBOT_STATE_TEXT`)

Spoken when `robotState` changes to a new value other than `idle` (idle transitions use
table 2 instead).

| `robotState` | Serious text | Funny variants (`--style funny`) |
|---|---|---|
| `cleaning` | Zahajuji úklid. | Zase práce, tak já teda jdu. / Drobky, třeste se. Vyjíždím do boje. / Doufám, že jste si ze země uklidili ponožky. / Tak dobře, zase to odmakám já. / Vy si dejte kafe, já to tady vezmu. |
| `pause` | Úklid pozastaven. | Pauza. Kdybych měl kafe, tak si ho dám. / Zastaveno. Doufám, že to není další ponožka. / Dobře, dávám si dvacet. |
| `goCharging` | Vracím se na nabíjecí stanici. | Padám domů na nabíječku, dochází mi šťáva. / Jdu se napojit do doku. Nechte mě chvíli žít. / Směr dok. Mise dneška odškrtnutá. |
| `mapping` | Zahajuji mapování. | Mapuju byt. Schovejte nepořádek, ať mi to nekazí statistiky. / Jdu si to tady omrknout, ať příště nenarážím. |
| `moving` | Přesouvám se. | Přesouvám se, změna lokace. / Už jedu, jen si nechte nohy nahoře. |
| `video` | Zahajuji video režim. | Pozor, natáčíme. Usmějte se. / Kamera jede, tak žádné tajnosti. |
| `mappointing` | Přesouvám se na vybraný bod. | *(no funny variant — falls back to serious)* |
| `patrolling` | Zahajuji hlídkování. | Zahajuji hlídku. Nikdo ani hnout. / Jdu zkontrolovat, jestli je tu všechno v klidu. |
| `findPet` | Hledám domácího mazlíčka. | Hledám chlupáče. Kde se zase schovává? / Pátrací akce zahájena. |
| `drying` | Suším mop. | *(no funny variant — falls back to serious)* |
| `idle` | Úklid dokončen, jsem v klidu. | *(unreachable — `idle` is always routed through table 2 instead)* |

## 2. Returning to `idle` → announcement (`ROBOT_IDLE_FROM_TEXT` / `FUNNY_ROBOT_IDLE_FROM_TEXT`)

Spoken when `robotState` transitions **to** `idle`, keyed by the state it came **from**, for
more natural wording than a generic "idle" announcement.

| Previous `robotState` | Serious text | Funny variants (`--style funny`) |
|---|---|---|
| `cleaning` | Úklid dokončen, jsem v klidu. | Hotovo! Můžete mi zatleskat. / Odmakáno. Kdybych měl nohy, dám si je nahoru. / Úklid dokončen. Přežil jsem bez ztráty kartáče. / A je to. Zase to tady vypadá jak v časopisu. |
| `pause` | Úklid ukončen, jsem v klidu. | Úklid odpískán. Nechávám to na jindy. / Tak já to balím, dobrou. |
| `mapping` | Mapování dokončeno. | Mapa hotová. Už vím o každém rohu. |
| `moving` | Přesun dokončen. | Jsem na místě. Co dál, šéfe? |
| `mappointing` | Dojel jsem na vybraný bod. | *(no funny variant — falls back to serious)* |
| `patrolling` | Hlídkování dokončeno. | *(no funny variant — falls back to serious)* |
| `findPet` | Hledání mazlíčka dokončeno. | *(no funny variant — falls back to serious)* |
| `video` | Video režim ukončen. | Konec vysílání. Díky za pozornost. |

## 3. Station state → announcement (`STATION_STATE_TEXT` / `FUNNY_STATION_STATE_TEXT`)

Spoken on every `stationState` change.

| `stationState` | Serious text | Funny variants (`--style funny`) |
|---|---|---|
| `washing` | Pere se mop. | Jdu si vyprat mop, ať tu nesmrdím. / Wellness v doku. Pere se mop. / Mop má lázně, nerušit. |
| `drying` | Suším mop. | Suším mop. Fénování jako ze salónu. / Teď už jen vysušit mop a mám padla. |
| `emptying` | Vyprazdňuji prachový sáček. | Vyklápím úlovek do sáčku. Radši se nedívejte. / Vyprazdňuji prach. Kolik jste tu toho zase nadrobili? |
| `cooling` | Nechávám mop vychladnout. | Nechávám mop vychladnout. I stroje mají své dny. |
| `spinDrying` | Odstřeďuji mop. | *(no funny variant — falls back to serious)* |
| `acidWash` | Spouštím hloubkové mytí. | *(no funny variant — falls back to serious)* |
| `selfCleaning` | Čistím dokovací stanici. | Uklízím si po sobě v doku. Kdo jiný by to udělal. |
| `deebotSelfClean` | Spouštím samočištění. | *(no funny variant — falls back to serious)* |
| `goCharging` | Vracím se na nabíjecí stanici. | Vracím se na nabíječku. Snad mě tam nikdo nezablokoval. / Padám do doku, potřebuju dobít baterky. |
| `goEmptying` | Vracím se vysypat prachový sáček. | Jedu vysypat poklady do sáčku. |
| `goDrying` | Vracím se sušit mop. | Jedu se usušit. |
| `goSelfCleaning` | Vracím se na samočištění. | *(no funny variant — falls back to serious)* |
| `goWashing` | Vracím se vyprat mop. | Jedu si opláchnout mop. |

## 4. Charging started (`CHARGING_STARTED_TEXT` / `FUNNY_CHARGING_STARTED_TEXT`)

Spoken once on the `isCharging` transition `0 → 1`.

| Trigger | Serious text | Funny variants (`--style funny`) |
|---|---|---|
| `isCharging` 0→1 | Jsem v doku a nabíjím se. | Zaparkováno, piju elektřinu. / V doku! Konečně si na chvíli oddechnu. / Nabíjím. Čas na digitální šlofík. |

## 5. Error codes (`ERROR_TEXT` / `FUNNY_ERROR_TEXT`)

Spoken on every newly-seen code from `getError`/`onError`, except `{311, 314}` (`BENIGN_ERRORS`,
ignored by default — see `docs/ERROR-CODES.md`). The serious text here is identical to
[`docs/ERROR-CODES.md`](ERROR-CODES.md) table 1; this table adds the `--style funny` column
and is the only place the funny error variants are documented. Codes without a funny entry
always speak the serious text, even in `--style funny`.

| Code | Serious text | Funny variant (`--style funny`) |
|---:|---|---|
| `101` | Baterie je téměř vybitá. | — |
| `102` | Robot není na podlaze, postavte ho prosím zpět. | Hej, nejsem na zemi! Postavte mě zpátky. |
| `103` | Hnací kolo je zaseknuté, zkontrolujte ho prosím. | — |
| `104` | Senzor proti pádu je zaprášený, vyčistěte ho prosím. | — |
| `105` | Robot se zasekl, pomozte mu prosím. | Zasekl jsem se. Zachraňte mě, prosím. |
| `106` | Boční kartáč je opotřebovaný, vyměňte ho prosím. | — |
| `107` | Prachový zásobník dosáhl konce životnosti. | — |
| `108` | Boční kartáč je zamotaný, očistěte ho prosím. | Boční kartáč něco chytil. Koukněte na něj, prosím. |
| `109` | Hlavní kartáč je zamotaný, očistěte ho prosím. | Hlavní kartáč se zamotal. Že by zase kabel? |
| `110` | Zásobník na prach není vložený, zkontrolujte ho prosím. | — |
| `111` | Nárazník je zaseknutý, zkontrolujte ho prosím. | — |
| `112` | Laserový senzor hlásí poruchu, zkontrolujte ho prosím. | — |
| `113` | Hlavní kartáč je opotřebovaný, vyměňte ho prosím. | — |
| `114` | Zásobník na prach je plný, vysypte ho prosím. | — |
| `115` | Porucha baterie, zkontrolujte ji prosím. | — |
| `116` | Senzory proti kolizi jsou zaprášené, očistěte je prosím. | — |
| `117` | Porucha gyroskopu. | — |
| `118` | Sítko filtru je ucpané, vyčistěte ho prosím. | — |
| `119` | Porucha ventilátoru, kontaktujte prosím servis. | — |
| `120` | Nádržka OZMO Pro je zaseknutá, zkontrolujte ji prosím. | — |
| `121` | Mopovací deska je zaseknutá, zkontrolujte ji prosím. | — |
| `125` | Porucha nádržky, kontaktujte prosím servis. | — |
| `126` | Nádržka nebo osvěžovač vzduchu není správně nasazený, zkontrolujte ho prosím. | — |
| `127` | Mycí válec není založen. | — |
| `128` | Mopovací podložky nejsou správně nasazené, zkontrolujte je prosím. | — |
| `129` | Mopovací podložka je zamotaná, zkontrolujte ji prosím. | — |
| `132` | Malý zásobník se zamotal, zkontrolujte ho prosím. | — |
| `135` | Nádoba na špinavou vodu není založena. | — |
| `137` | Odkapávací miska není založena. | — |
| `138` | Chyba nádoby na špinavou vodu robota. | — |
| `201` | Vzduchový filtr není nainstalovaný, zkontrolujte ho prosím. | — |
| `202` | Porucha ultrazvukového senzoru proti kolizi, kontaktujte prosím servis. | — |
| `203` | Přední kolečko má poruchu, zkontrolujte ho prosím. | — |
| `204` | Hnací kolo je ve vzduchu, přesuňte prosím robota na rovné místo. | — |
| `205` | Iontový sterilizační modul je třeba vyčistit. | — |
| `206` | Iontový sterilizační modul hlásí odchylku, zkontrolujte ho prosím. | — |
| `207` | Porucha iontového sterilizačního modulu, kontaktujte prosím servis. | — |
| `209` | Pozor, porucha navigačního modulu D-ToF. | Snímač D-ToF stávkuje, jedu naslepo. |
| `210` | Porucha senzoru TrueMapping, zkontrolujte ho prosím. | — |
| `301` | V nádrži na čistou vodu není dostatek vody, doplňte ji prosím. | Dochází čistá voda. Nejsem velbloud, prosím dolít. |
| `302` | Nádrž na špinavou vodu je plná, vyprázdněte ji prosím. | Nádrž na špinavou vodu je plná. Čas na výměnu. |
| `303` | Nádrž na čistou vodu není nasazená, zkontrolujte ji prosím. | — |
| `304` | Nádrž na špinavou vodu není nasazená, zkontrolujte ji prosím. | — |
| `305` | Mycí vanička mopu je ucpaná, vyčistěte ji prosím. | — |
| `306` | Filtr mycí vaničky mopu není nasazený, zkontrolujte ho prosím. | — |
| `307` | Porucha motoru dokovací stanice, kontaktujte prosím servis. | — |
| `308` | Chyba komunikace, restartujte prosím stanici. | — |
| `310` | Zavřete prosím pevně víko zásobníku na prach. | — |
| `311` | Sáček na prach není správně nasazený, zkontrolujte ho prosím. | — *(benign, ignored by default)* |
| `312` | Vyměňte prosím sáček na prach. | Sáček na prach je plný, prosím nový. |
| `314` | Antibakteriální modul nebo modul cirkulace vody je odpojený. | — *(benign, ignored by default)* |
| `315` | Modul přítoku vody není nainstalovaný, zkontrolujte ho prosím. | — |
| `316` | Porucha mycí misky mopu, zkontrolujte ji prosím. | — |
| `317` | Doplňování nádrže na čistou vodu selhalo, zkontrolujte ho prosím. | — |
| `318` | Nádrž na špinavou vodu je plná, zkontrolujte ji prosím. | Nádrž na špinavou vodu přetéká, vyprázdněte ji. |
| `319` | Dochází čisticí prostředek, doplňte ho prosím. | — |
| `320` | Základna odinstalována. | — |
| `321` | Porucha modulu čištění teplou vodou, kontaktujte prosím servis. | — |
| `322` | Nedostatek čisté vody nebo není nasazená nádrž na čistou vodu. | Chybí mi voda nebo nádrž. Takhle nevytřu. |
| `323` | Nádrž na špinavou vodu je plná nebo není nasazená. | — |
| `601` | Boční kartáč je zamotaný, vyčistěte ho prosím. | Boční kartáč je zamotaný, potřebuju vysvobodit. |
| `602` | Hlavní kartáč je zamotaný, vyčistěte ho prosím. | Hlavní kartáč je zamotaný, potřebuju vysvobodit. |

## 6. Dynamic (non-dict) phrases

Built with an f-string at the call site rather than looked up in a dict, so there is no
`--style funny` variant — these are always spoken as-is.

| Trigger | Text pattern | Example |
|---|---|---|
| Battery ≤ `--low-battery` (default `15`) | `Pozor, baterie je na {battery}% procentech.` | `Pozor, baterie je na 12 procentech.` |
| Unknown/undocumented error code | `Pozor, nastala chyba číslo {code}.` | `Pozor, nastala chyba číslo 999.` |

## Adding a new phrase

See [`CONTRIBUTING.md`](../CONTRIBUTING.md#adding-or-fixing-a-czech-error-code) for the
checklist (update the dict, the docs, and the tests together).
