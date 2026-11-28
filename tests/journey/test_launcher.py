"""Offline controls for the headless launcher contract parser (bump-eqoxide 1097f46)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import checks  # noqa: E402
import launcher as L  # noqa: E402

READY = 'EQOXIDE_READY {"api_port":18766,"session":"8-123","zone_epoch":1}'
CAMPED = ('EQOXIDE_EXIT {"status":"camped","reason":null,"command_id":"journey-camp-1",'
          '"observed":"camp_timer_completed_logout_sent","clock_ms":31432}')


class Parse(unittest.TestCase):
    def test_clean_camp(self):
        parsed = L.parse("API_PORT=18766\n" + READY + "\n" + CAMPED + "\n")
        self.assertEqual(parsed["problems"], [])
        self.assertEqual(L.ready_problems(parsed, api_port=18766, session="8-123", zone_epoch=1), [])
        self.assertEqual(L.exit_problems(parsed, 0, status="camped", command_id="journey-camp-1"), [])

    def test_contract_violations(self):
        cases = {
            "log line on stdout": "API_PORT=18766\n2026 INFO something\n" + READY + "\n" + CAMPED + "\n",
            "ready twice": "API_PORT=18766\n" + READY + "\n" + READY + "\n" + CAMPED + "\n",
            "exit not last": "API_PORT=18766\n" + READY + "\n" + CAMPED + "\n" + READY + "\n",
            "port after ready": READY + "\nAPI_PORT=18766\n" + CAMPED + "\n",
            "unterminated": "API_PORT=18766\n" + READY + "\n" + CAMPED,
            "bad keys": 'API_PORT=18766\nEQOXIDE_READY {"api_port":18766}\n' + CAMPED + "\n",
            "not json": "API_PORT=18766\nEQOXIDE_READY {oops\n" + CAMPED + "\n",
        }
        for name, text in cases.items():
            self.assertTrue(L.parse(text)["problems"], name)

    def test_strict_types_and_json(self):
        bad = [
            'EQOXIDE_READY {"api_port":18766.0,"session":"8-1","zone_epoch":1}',
            'EQOXIDE_READY {"api_port":18766,"session":"8-1","zone_epoch":true}',
            'EQOXIDE_READY {"api_port":18766,"session":"","zone_epoch":1}',
            'EQOXIDE_READY {"api_port":18766,"api_port":18767,"session":"8-1","zone_epoch":1}',
            'EQOXIDE_EXIT {"status":"camped","reason":null,"command_id":null,"observed":null,"clock_ms":NaN}',
            'EQOXIDE_EXIT {"status":["camped"],"reason":null,"command_id":null,"observed":null,"clock_ms":1}',
            'EQOXIDE_EXIT {"status":"vanished","reason":null,"command_id":null,"observed":null,"clock_ms":1}',
            'EQOXIDE_EXIT {"status":"camped","reason":3,"command_id":null,"observed":null,"clock_ms":1}',
        ]
        for line in bad:
            parsed = L.parse("API_PORT=18766\n" + line + "\n")
            self.assertTrue(parsed["problems"], line)
            self.assertIsNone(parsed["exit"] if "EXIT" in line else parsed["ready"], line)

    def test_never_raises_and_bounds(self):
        hostile = ["API_PORT=" + "9" * 4301, "EQOXIDE_EXIT " + "[" * 200000,
                   'EQOXIDE_EXIT {"status":"camped","reason":null,"command_id":null,"observed":null,"clock_ms":18446744073709551616}',
                   'EQOXIDE_READY {"api_port":18766,"session":"8-1","zone_epoch":18446744073709551616}']
        for line in hostile:
            parsed = L.parse(line + "\n")
            self.assertTrue(parsed["problems"], line[:40])
        many = L.parse("noise\n" * 500)
        self.assertEqual(len(many["problems"]), L.MAX_PROBLEMS + 1)
        self.assertIn("480 more problems", many["problems"][-1])

    def test_reason_and_observed(self):
        parsed = L.parse("API_PORT=18766\n" + READY + "\n" + CAMPED + "\n")
        self.assertEqual(L.exit_problems(parsed, 0, status="camped", observed="camp_timer_completed_logout_sent",
                                         check_reason=True), [])
        self.assertTrue(L.exit_problems(parsed, 0, status="camped", observed="logout_sent"))
        self.assertTrue(L.exit_problems(parsed, 0, status="camped", reason="camp"))
        zone = L.parse('API_PORT=18766\nEQOXIDE_EXIT {"status":"login_failed","reason":"zone_entry",'
                       '"command_id":null,"observed":null,"clock_ms":900}\n')
        self.assertTrue(L.exit_problems(zone, 4, status="login_failed", check_reason=True))

    def test_exit_code_must_match_status(self):
        parsed = L.parse("API_PORT=18766\n" + READY + "\n" + CAMPED + "\n")
        self.assertTrue(L.exit_problems(parsed, 4, status="camped"))
        self.assertTrue(L.exit_problems(parsed, 0, status="signal_logout"))
        self.assertTrue(L.exit_problems(parsed, 0, status="camped", command_id="other"))
        failed = L.parse('API_PORT=18766\nEQOXIDE_EXIT {"status":"login_failed","reason":"credentials",'
                         '"command_id":null,"observed":null,"clock_ms":900}\n')
        self.assertEqual(L.exit_problems(failed, 4, status="login_failed"), [])
        self.assertTrue(L.exit_problems(L.parse("API_PORT=18766\n"), 0, status="camped"))  # no EXIT

    def test_ready_must_agree_with_state(self):
        parsed = L.parse("API_PORT=18766\n" + READY + "\n")
        self.assertTrue(L.ready_problems(parsed, api_port=18766, session="9-999", zone_epoch=1))
        self.assertTrue(L.ready_problems(parsed, api_port=18766, session="8-123", zone_epoch=2))
        self.assertTrue(L.ready_problems(L.parse("API_PORT=18766\n"), api_port=18766, session="8-123", zone_epoch=1))

    def test_codes_cover_the_documented_table(self):
        self.assertEqual({k for k, v in L.EXIT_CODES.items() if v == 0}, {"camped", "signal_logout"})
        self.assertEqual(L.EXIT_CODES["login_failed"], 4)
        self.assertEqual(L.EXIT_CODES["never_ready"], 7)


class ChildText(unittest.TestCase):
    def test_merged_stream_partial_line_untouched_and_split_streams_joined(self):
        import tempfile
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))
        import guest
        with tempfile.TemporaryDirectory() as tmp:
            log, out = Path(tmp) / "a.log", Path(tmp) / "a.stdout.log"
            merged = guest.Child("server", ["sh", "-c", "printf 'gameplay attempt=1 outcome=camp_'"], log)
            merged.process.wait(); merged.handle.close()
            self.assertEqual(merged.text(), "gameplay attempt=1 outcome=camp_")
            split = guest.Child("client", ["sh", "-c", "printf 'log tail' >&2; printf 'API_PORT=1'"],
                                Path(tmp) / "b.log", stdout_log=out)
            split.process.wait(); split.handle.close(); split.out_handle.close()
            self.assertEqual(split.text(), "log tail\nAPI_PORT=1")


class CampAttackOff(unittest.TestCase):
    def test_rules(self):
        good = {"observer": [{"on": 0, "sequence": 30}], "client_trace": [{"on": 0, "wire_seq": 30, "n": 70}]}
        checks.camp_attack_off(good)
        checks.camp_attack_off({"client_trace": good["client_trace"]})
        for bad in ({"observer": []},
                    {"observer": [{"on": 0, "sequence": 30}, {"on": 0, "sequence": 31}]},
                    {"observer": [{"on": 0, "sequence": 30}, {"on": 1, "sequence": 31}]},
                    {"observer": [{"on": None, "sequence": 30}]},
                    {"observer": [{"on": 0, "sequence": 30}], "client_trace": [{"on": 0, "wire_seq": 29}]}):
            with self.assertRaises(checks.CheckFailed, msg=bad):
                checks.camp_attack_off(bad)

    def test_off_must_come_from_the_camp_command(self):
        expiry = {"client_trace": [{"on": 0, "wire_seq": 30, "n": 70, "command_id": None}]}
        with self.assertRaises(checks.CheckFailed):
            checks.camp_attack_off(expiry, command_id="journey-camp-1")
        checks.camp_attack_off({"client_trace": [{"on": 0, "wire_seq": 30, "n": 70, "command_id": "journey-camp-1"}]},
                               command_id="journey-camp-1")


if __name__ == "__main__":
    unittest.main()
