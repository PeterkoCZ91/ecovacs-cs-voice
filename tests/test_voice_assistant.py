import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ecortc_voice_assistant as m  # noqa: E402


class TestMatchCommand(unittest.TestCase):
    def test_room_clean_exact_names(self) -> None:
        cases = {
            "vysaj koupelnu": "1,0",
            "vysaj obývák": "1,1",
            "vysaj ložnici": "1,2",
            "vysaj kuchyni": "1,3",
        }
        for text, value in cases.items():
            with self.subTest(text=text):
                apn, payload, _ = m.match_command(text)
                self.assertEqual(apn, "clean_V2")
                self.assertEqual(payload, {"act": "start", "content": {"type": "freeClean", "value": value}})

    def test_room_clean_fuzzy_variants(self) -> None:
        cases = {
            "uklid koupelně": "1,0",
            "vysaj v kuchyni": "1,3",
            "uklid obyvak": "1,1",
        }
        for text, value in cases.items():
            with self.subTest(text=text):
                apn, payload, _ = m.match_command(text)
                self.assertEqual(apn, "clean_V2")
                self.assertEqual(payload["content"], {"type": "freeClean", "value": value})

    def test_whole_apartment_clean(self) -> None:
        for text in ("uklid byt", "vyčisti", "vysaj celý byt"):
            with self.subTest(text=text):
                self.assertEqual(
                    m.match_command(text),
                    ("clean_V2", {"act": "start", "content": {"type": "auto"}}, "Dobře, uklízím celý byt."),
                )

    def test_misheard_beep_does_not_start_cleaning(self) -> None:
        # real transcript of "ozvi se"; "vyse" must not count as "vysaj"
        self.assertIsNone(m.match_command("Os vyse! Os vyse!"))

    def test_punctuation_is_not_part_of_the_word(self) -> None:
        # real transcript of "ozvi se"
        self.assertEqual(m.match_command("Osvise! Osvise!")[0], "playSound")

    def test_charge_dock(self) -> None:
        self.assertEqual(m.match_command("jdi na dok"), ("charge", {"act": "go"}, "Dobře, jedu na dok."))
        self.assertEqual(m.match_command("jdi domů")[0], "charge")

    def test_stop(self) -> None:
        self.assertEqual(m.match_command("zastav"), ("clean_V2", {"act": "stop"}, "Dobře, zastavuji."))

    def test_light_on(self) -> None:
        apn, payload, _ = m.match_command("zapni světlo")
        self.assertEqual(apn, "setFillLight")
        self.assertEqual(payload, {"level": 1, "videoMode": 1, "workMode": 1})

    def test_light_off(self) -> None:
        for text in ("vypni světlo", "zhasni světlo"):
            with self.subTest(text=text):
                apn, payload, _ = m.match_command(text)
                self.assertEqual(apn, "setFillLight")
                self.assertEqual(payload, {"level": 1, "videoMode": 0, "workMode": 0})

    def test_bare_ozvi_does_not_fire_light(self) -> None:
        apn, _, _ = m.match_command("ozvi")
        self.assertNotEqual(apn, "setFillLight")
        self.assertEqual(apn, "playSound")

    def test_bare_zhasni_does_not_fire_light(self) -> None:
        # Light is gated on the "světlo" word, so a bare "zhasni" must not switch the light off.
        self.assertIsNone(m.match_command("zhasni"))

    def test_child_lock_on_off(self) -> None:
        self.assertEqual(m.match_command("zamkni"), ("setChildLock", {"on": 1}, "Dobře, zapínám dětský zámek."))
        self.assertEqual(m.match_command("odemkni"), ("setChildLock", {"on": 0}, "Dobře, vypínám dětský zámek."))

    def test_empty_dustbin(self) -> None:
        self.assertEqual(
            m.match_command("vyprázdni sáček"),
            ("stationAction", {"act": 1, "type": 1}, "Dobře, vyprazdňuji sáček."),
        )

    def test_dry_mop(self) -> None:
        self.assertEqual(m.match_command("suš mop"), ("stationAction", {"act": 1, "type": 2}, "Dobře, suším mop."))

    def test_wash_mop(self) -> None:
        for text in ("umyj mop", "vyper mop"):
            with self.subTest(text=text):
                self.assertEqual(
                    m.match_command(text),
                    ("stationAction", {"act": 1, "type": 4}, "Dobře, peru mop."),
                )

    def test_clean_base_station(self) -> None:
        self.assertEqual(
            m.match_command("vyčisti základnu"),
            ("stationAction", {"act": 1, "type": 3}, "Dobře, čistím základnu."),
        )

    def test_play_sound_beep(self) -> None:
        for text in ("pípni", "ozvi se"):
            with self.subTest(text=text):
                self.assertEqual(m.match_command(text), ("playSound", {"sid": 30, "count": 1}, "Jsem tady!"))

    def test_speed_up(self) -> None:
        self.assertEqual(m.match_command("zrychli"), ("setSpeed", {"speed": 2}, "Dobře, zrychluji."))

    def test_speed_down(self) -> None:
        self.assertEqual(m.match_command("zpomal"), ("setSpeed", {"speed": 0}, "Dobře, zpomaluji."))

    def test_unrecognized_phrase_returns_none(self) -> None:
        self.assertIsNone(m.match_command("dobrý den jak se máš"))
        self.assertIsNone(m.match_command(""))


class LockMisfireTest(unittest.TestCase):
    def test_light_verbs_never_touch_child_lock(self) -> None:
        for text in ["zhasni", "zhasnout", "zapni", "zapnout"]:
            with self.subTest(text=text):
                self.assertIsNone(m.match_command(text))

if __name__ == "__main__":
    unittest.main()
