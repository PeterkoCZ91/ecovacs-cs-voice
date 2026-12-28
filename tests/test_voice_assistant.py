import importlib.util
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
        for text in ("uklid byt", "vyčisti všechno", "vysaj celý byt"):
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
                self.assertEqual(payload, {"level": 1, "videoMode": 0, "workMode": 1})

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


class FalsePositiveAndVadTest(unittest.TestCase):
    def test_short_words_and_mishearings_never_trigger_risky_commands(self) -> None:
        phrases = [
            "to",
            "do",
            "mu",
            "kdo",
            "konec",
            "zákon",
            "vysoko",
            "výška",
            "je to na 12. 2. 3.",
            "jedna, zva, zřeštěli",
            "Jednání dva, to, to...",
            "Jednictva tepce",
            "Os vyse! Os vyse!",
            "od vlise",
            "Odlice.",
            "Odrůsem!Odrůsem!",
            "zastávka",
            "doktor",
            "domov",
            "zamet",
            "vypadat",
            "České hlasové povely pro robotický vysavač",
        ]
        for text in phrases:
            with self.subTest(text=text):
                res = m.match_command(text)
                if res is not None:
                    self.fail(f"{text!r} unexpectedly matched {res[0]} {res[1]}")

    def test_ožvise_and_ozli_match_beep_safely(self) -> None:
        for text in ["Osvise! Osvise!", "Ožvise!", "Ozvi se!"]:
            with self.subTest(text=text):
                res = m.match_command(text)
                self.assertIsNotNone(res)
                self.assertEqual(res[0], "playSound")

    def test_build_hotwords_nonempty_and_deduped(self) -> None:
        hw = m.build_hotwords()
        tokens = hw.split()
        self.assertIn("ozvi", tokens)
        self.assertIn("koupelna", tokens)
        self.assertEqual(len(tokens), len({t.lower() for t in tokens}))

    def test_default_whisper_model_per_lang(self) -> None:
        self.assertEqual(m.default_whisper_model("cs"), "fayx/faster-whisper-small-cs")
        self.assertEqual(m.default_whisper_model("en"), "medium")

    def test_streaming_vad_end_of_speech(self) -> None:
        probs = iter([0.1] * 10 + [0.9] * 20 + [0.1] * 40)
        vad = m.StreamingVadDetector(lambda _w: next(probs, 0.0), end_silence_seconds=1.0, max_seconds=12.0)
        reason = None
        for _ in range(100):
            reason = vad.push_window([0.0] * 512)
            if reason is not None:
                break
        self.assertEqual(reason, "end_of_speech")
        self.assertTrue(vad.speech_detected)
        self.assertLess(vad.elapsed, 3.0)

    def test_whole_home_cleaning_needs_more_than_the_verb(self):
        for heard in ("Slyši masem, osvě vysat!", "vysaj", "ukliď", "uklid prosím"):
            self.assertIsNone(m.match_command(heard), heard)
        for heard in ("ukliď byt", "vysaj všechno", "ukliď celý byt"):
            self.assertEqual(m.match_command(heard)[1]["content"], {"type": "auto"}, heard)

    def test_early_silence_does_not_stop_before_min_seconds(self):
        # the robot's own announcement arrives late, followed by a pause before the person speaks
        probs = iter([0.9] * 20 + [0.0] * 90 + [0.9] * 20)
        vad = m.StreamingVadDetector(lambda _w: next(probs, 0.0), min_seconds=8.0, max_seconds=12.0)
        while vad.stop_reason is None:
            vad.push_window([0.0] * 512)
        self.assertEqual(vad.stop_reason, "end_of_speech")
        self.assertGreaterEqual(vad.elapsed, 8.0)
        self.assertEqual(vad.speech_frames, 40)

    def test_streaming_vad_no_speech_timeout(self) -> None:
        vad = m.StreamingVadDetector(lambda _w: 0.05, no_speech_timeout=2.0, max_seconds=12.0)
        reason = None
        for _ in range(200):
            reason = vad.push_window([0.0] * 512)
            if reason is not None:
                break
        self.assertEqual(reason, "no_speech_timeout")
        self.assertFalse(vad.speech_detected)

    def test_streaming_vad_max_duration(self) -> None:
        vad = m.StreamingVadDetector(lambda _w: 0.9, end_silence_seconds=1.0, max_seconds=2.0)
        reason = None
        for _ in range(200):
            reason = vad.push_window([0.0] * 512)
            if reason is not None:
                break
        self.assertEqual(reason, "max_duration")
        self.assertTrue(vad.speech_detected)

    def test_dvou_and_doma_do_not_trigger_dock(self) -> None:
        for text in ["jedná dvou dřej džerej", "dvou", "doma", "domov"]:
            with self.subTest(text=text):
                self.assertIsNone(m.match_command(text))

    def test_light_off_preserves_work_mode(self) -> None:
        apn, payload, _ = m.match_command("vypni světlo")
        self.assertEqual(apn, "setFillLight")
        self.assertEqual(payload, {"level": 1, "videoMode": 0, "workMode": 1})

    def test_default_whisper_model_is_licensed_and_pinned(self) -> None:
        self.assertEqual(m.default_whisper_model("cs"), "fayx/faster-whisper-small-cs")
        self.assertEqual(m.default_whisper_revision("cs"), "dbe5f563183aab7cea1e88045f7d1489fea1c9dd")
        self.assertEqual(m.default_whisper_model("en"), "medium")
        self.assertIsNone(m.default_whisper_revision("en"))

    def test_empty_beep_exclude_prefix_does_not_disable_beep(self) -> None:
        old_prefix = m.LANG["assistant"]["beep_exclude_prefix"]
        m.LANG["assistant"]["beep_exclude_prefix"] = ""
        try:
            self.assertEqual(m.match_command("ozvi se")[0], "playSound")
        finally:
            m.LANG["assistant"]["beep_exclude_prefix"] = old_prefix

    def test_uppercase_and_hyphenated_rooms(self) -> None:
        old_rooms = dict(m.ROOMS)
        m.ROOMS.clear()
        m.ROOMS.update({"WC": 9, "living-room": 10})
        try:
            res_wc = m.match_command("ukliď WC")
            self.assertIsNotNone(res_wc)
            self.assertEqual(res_wc[1]["content"]["value"], "1,9")
            res_lr = m.match_command("vysaj living-room")
            self.assertIsNotNone(res_lr)
            self.assertEqual(res_lr[1]["content"]["value"], "1,10")
        finally:
            m.ROOMS.clear()
            m.ROOMS.update(old_rooms)

    def test_silero_step_fn_if_faster_whisper_installed(self) -> None:
        if not all(importlib.util.find_spec(name) for name in ("faster_whisper", "numpy")):
            self.skipTest("faster_whisper not installed in this venv")
        import numpy as np

        step = m._make_silero_step_fn()
        prob = step(np.zeros(512, dtype=np.float32))
        self.assertIsInstance(prob, float)
        self.assertGreaterEqual(prob, 0.0)
        self.assertLessEqual(prob, 1.0)


if __name__ == "__main__":
    unittest.main()
