"""Offline controls for the trace contract parser and the pure journey checks."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import checks  # noqa: E402
from servertrace import startup


class Startup(unittest.TestCase):
    def test_waits_for_complete_load(self):
        endpoints = "login=127.0.0.1:5999 world=127.0.0.1:9000 zone=127.0.0.1:7001 zone_id=2"
        line = "persistence attempt=none stage=load outcome=ok character=Clientab zone=2 x=-925 y=1194 z=3.125 heading=0"
        self.assertIsNone(startup(endpoints + "\n" + line))
        ports, load = startup(endpoints + "\n" + line + "\n")
        self.assertEqual((ports.world, load.outcome, load.xyz), (9000, "ok", (-925, 1194, 3.125)))


class SecretForms(unittest.TestCase):
    def test_forms(self):
        forms = dict(checks.secret_forms('p"a/s s'))
        self.assertEqual(forms["raw"], 'p"a/s s')
        self.assertEqual(forms["json_escaped"], 'p\\"a/s s')
        self.assertEqual(forms["percent_encoded"], "p%22a%2Fs%20s")
        self.assertEqual(forms["form_encoded"], "p%22a%2Fs+s")
        self.assertEqual(forms["percent_every_byte"], "%70%22%61%2F%73%20%73")
