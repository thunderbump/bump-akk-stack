"""Offline controls for the headless launcher contract parser (bump-eqoxide 1097f46)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import launcher as L  # noqa: E402

READY = 'EQOXIDE_READY {"api_port":18766,"session":"8-123","zone_epoch":1}'


class Parse(unittest.TestCase):
    def test_seed_ready(self):
        parsed = L.parse("API_PORT=18766\n" + READY + "\n")
        self.assertEqual(parsed["problems"], [])
        self.assertEqual(L.ready_problems(parsed, api_port=18766, session="8-123", zone_epoch=1), [])

    def test_contract_violations(self):
        cases = {
            "log line on stdout": "API_PORT=18766\n2026 INFO something\n" + READY + "\n",
            "ready twice": "API_PORT=18766\n" + READY + "\n" + READY + "\n",
            "port after ready": READY + "\nAPI_PORT=18766\n",
            "unterminated": "API_PORT=18766\n" + READY + "\n" + "partial",
            "bad keys": 'API_PORT=18766\nEQOXIDE_READY {"api_port":18766}\n',
            "not json": "API_PORT=18766\nEQOXIDE_READY {oops\n",
        }
        for name, text in cases.items():
            self.assertTrue(L.parse(text)["problems"], name)

    def test_strict_types_and_json(self):
        bad = [
            'EQOXIDE_READY {"api_port":18766.0,"session":"8-1","zone_epoch":1}',
            'EQOXIDE_READY {"api_port":18766,"session":"8-1","zone_epoch":true}',
            'EQOXIDE_READY {"api_port":18766,"session":"","zone_epoch":1}',
            'EQOXIDE_READY {"api_port":18766,"api_port":18767,"session":"8-1","zone_epoch":1}',
        ]
        for line in bad:
            parsed = L.parse("API_PORT=18766\n" + line + "\n")
            self.assertTrue(parsed["problems"], line)
            self.assertIsNone(parsed["ready"], line)

    def test_never_raises_and_bounds(self):
        hostile = ["API_PORT=" + "9" * 4301, "EQOXIDE_READY " + "[" * 200000,
                   'EQOXIDE_READY {"api_port":18766,"session":"8-1","zone_epoch":18446744073709551616}']
        for line in hostile:
            parsed = L.parse(line + "\n")
            self.assertTrue(parsed["problems"], line[:40])
        many = L.parse("noise\n" * 500)
        self.assertEqual(len(many["problems"]), L.MAX_PROBLEMS + 1)
        self.assertIn("480 more problems", many["problems"][-1])

    def test_ready_must_agree_with_state(self):
        parsed = L.parse("API_PORT=18766\n" + READY + "\n")
        self.assertTrue(L.ready_problems(parsed, api_port=18766, session="9-999", zone_epoch=1))
        self.assertTrue(L.ready_problems(parsed, api_port=18766, session="8-123", zone_epoch=2))
        self.assertTrue(L.ready_problems(L.parse("API_PORT=18766\n"), api_port=18766, session="8-123", zone_epoch=1))
