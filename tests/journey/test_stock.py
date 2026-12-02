"""stock.py and stockcompare.py: the client copy's reset and the comparison rules, on synthetic rows."""
import argparse
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import host  # noqa: E402
import stock  # noqa: E402
import stockcompare as SC  # noqa: E402

NAMES = {"0x000b": "OP_ClientUpdate", "0x0001": "OP_TargetMouse", "0x0002": "OP_MobHealth", "0x0003": "OP_AutoAttack", "0x0004": "OP_Death",
         "0x0005": "OP_DeleteSpawn", "0x0006": "OP_Camp", "0x0007": "OP_Logout", "0x0008": "OP_CancelTrade",
         "0x0009": "OP_WorldClientReady", "0x000a": "OP_Damage"}
OPS = {v: k for k, v in NAMES.items()}


def app(t, stream, direction, name, body="", client=1):
    return {"layer": "app", "t": t, "stream": stream, "dir": direction, "opcode": OPS[name], "body": body,
            "client": client, "crc": "ok"}


def update(entity: int) -> str:
    """A 46-byte client OP_ClientUpdate at rest for ``entity``."""
    import observer as O
    return O.encode_client_update(1, entity, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0, 0)[2:].hex()  # body after the opcode


def session_rows(*, native: bool) -> list[dict]:
    """A zone session: target rat 2, attack, kill at 20 s, camp, logout, back to world; plus disconnects."""
    rows = [app(1.0, "zone", "c2s", "OP_TargetMouse", "02000000"),
            app(2.0, "zone", "c2s", "OP_AutoAttack", "01000000"),
            app(10.0, "zone", "s2c", "OP_Damage", "02004d00"),
            app(22.0, "zone", "c2s", "OP_AutoAttack", "00000000"),
            app(30.0, "zone", "c2s", "OP_Camp", "00000000"),
            app(60.0, "zone", "c2s", "OP_Logout"),
            app(60.7, "world", "c2s", "OP_WorldClientReady", client=2),
            {"layer": "session", "t": 70.0, "stream": "login", "dir": "c2s", "kind": "session_disconnect", "client": 3}]
    if native:
        rows += [app(1.02, "zone", "s2c", "OP_MobHealth", "020064"),
                 app(21.9, "zone", "s2c", "OP_Death", "02000000"), app(21.9, "zone", "s2c", "OP_DeleteSpawn", "0200000001"),
                 app(60.02, "zone", "s2c", "OP_CancelTrade"),
                 {"layer": "session", "t": 70.01, "stream": "login", "dir": "s2c", "kind": "session_disconnect",
                  "client": 3}]
    else:
        rows += [app(21.9, "zone", "s2c", "OP_DeleteSpawn", "0200000001")]
    return sorted(rows, key=lambda r: r["t"])


class Compare(unittest.TestCase):
    def facts(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "transcript.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))
            return SC.facts(path, NAMES, 90)

    def test_a_native_run_matches_native(self):
        native = self.facts(session_rows(native=True))
        self.assertEqual((native["target_answered"], native["death"], native["kill_s"], native["attack_off_s"]),
                         (True, True, 19.9, 0.1))
        self.assertEqual(SC.compare(native, [native]), [])

    def test_a_server_without_the_death_set_is_listed_not_failed_by_hits(self):
        native = self.facts(session_rows(native=True))
        rust = self.facts(session_rows(native=False))
        self.assertTrue(rust["kill_within_cap"])  # the despawn ends the fight
        checks = {d["check"] for d in SC.compare(rust, [native])}
        self.assertEqual(checks, {"sequence", "target_answered", "death", "death_set", "logout_set",
                                  "login_disconnects_answered", "zone_server_types_missing"})

    def test_only_what_every_reference_agrees_on_is_exact(self):
        native = self.facts(session_rows(native=True))
        other = dict(native, death_set=["OP_Death"])
        self.assertNotIn("death_set", {d["check"] for d in SC.compare(native, [native, other])})

    def test_the_order_and_the_client_payloads_are_checked(self):
        native = self.facts(session_rows(native=True))
        self.assertEqual(native["sequence"][:3], ["c2s OP_TargetMouse 02000000", "s2c OP_MobHealth (target reply)",
                                                  "c2s OP_AutoAttack 01000000"])
        swapped = session_rows(native=True)
        for r in swapped:  # attack before target
            if r.get("opcode") == OPS["OP_AutoAttack"] and r["body"] == "01000000":
                r["t"] = 0.5
        payload = session_rows(native=True)
        for r in payload:
            if r.get("opcode") == OPS["OP_Camp"]:
                r["body"] = "01000000"
        for rows in (swapped, payload):
            self.assertIn("sequence", {d["check"] for d in SC.compare(self.facts(rows), [native])})

    def test_the_death_contents_are_checked_by_role(self):
        def with_death(killer, damage, player=0x4D):
            rows = session_rows(native=True)
            for r in rows:
                if r.get("opcode") == OPS["OP_Death"]:
                    r["body"] = (bytes.fromhex("02000000") + killer.to_bytes(4, "little") + bytes.fromhex(
                        "0200000000000000ffffffff00000000") + damage.to_bytes(4, "little") + bytes(4)).hex()
                if r.get("opcode") == OPS["OP_Damage"]:
                    r["body"] = "0000" + "0000"  # the server's damage IDs are not trusted for the killer
            rows.append(app(5.0, "zone", "c2s", "OP_ClientUpdate", update(player)))
            return self.facts(sorted(rows, key=lambda r: r["t"]))
        native = with_death(0x4D, 2)
        self.assertEqual(SC.compare(with_death(0x4D, 5), [native]), [])  # the damage roll
        self.assertEqual(SC.compare(with_death(0x4C, 4, player=0x4C), [native]), [])  # another player spawn ID
        self.assertIn("sequence", {d["check"] for d in SC.compare(with_death(0, 2), [native])})

    def test_timer_types_are_not_differences(self):
        native = self.facts(session_rows(native=True))
        ticked = dict(native, server_types=dict(native["server_types"], zone=native["server_types"]["zone"]
                                                 + ["OP_Stamina"]))
        self.assertEqual(SC.compare(ticked, [native]), [])
        self.assertEqual(SC.compare(native, [ticked]), [])

    def test_a_late_logout_or_a_missed_cap_is_a_difference(self):
        native = self.facts(session_rows(native=True))
        slow = dict(native, camp_to_logout_s=31.0, kill_within_cap=False)
        checks = {d["check"] for d in SC.compare(slow, [native])}
        self.assertTrue({"camp_to_logout_29.5_30.5s", "kill_within_cap"} <= checks)


class Copy(unittest.TestCase):
    def test_ini_values_replace_existing_keys_only(self):
        text = "[Defaults]\r\nLog=FALSE\r\nWidth=3440\r\n"
        self.assertEqual(stock.set_ini(text, {"Log": "TRUE", "Width": "1024"}), "[Defaults]\r\nLog=TRUE\r\nWidth=1024\r\n")
        with self.assertRaises(host.UsageError):
            stock.set_ini(text, {"Height": "768"})

    def test_reset_restores_settings_and_drops_new_files_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "game/Logs").mkdir(parents=True)
            (root / "pristine").mkdir()
            (root / "game/eqclient.ini").write_text("Log=TRUE")
            (root / "pristine/eqclient.ini").write_text("Log=TRUE")
            (root / "pristine/files.json").write_text(json.dumps(["eqclient.ini", "eqgame.exe"]))
            (root / "game/eqgame.exe").write_text("x")
            (root / "game/eqclient.ini").write_text("Log=TRUE\nWindowedHeight=746")
            (root / "game/Clientab_nativeq2.ini").write_text("new")
            (root / "game/Logs/dbg.txt").write_text("old")
            stock.reset_game(root)
            self.assertEqual(sorted(p.name for p in (root / "game").iterdir()), ["Logs", "eqclient.ini", "eqgame.exe"])
            self.assertEqual((root / "game/eqclient.ini").read_text(), "Log=TRUE")
            self.assertEqual(list((root / "game/Logs").iterdir()), [])

    def test_prepare_refuses_a_state_inside_the_source_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(state_root=str(Path(tmp) / "state"), source=tmp)
            with self.assertRaises(host.UsageError):
                stock.command_stock_prepare(args)
            self.assertFalse((Path(tmp) / "state").exists())

    def test_stock_run_refuses_a_state_symlinked_into_the_source_before_locking(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, state = Path(tmp) / "source", Path(tmp) / "state"
            source.mkdir()
            state.mkdir()
            (state / "stock-client").symlink_to(source)
            saved, stock.SOURCE = stock.SOURCE, source
            try:
                with self.assertRaises(host.UsageError):
                    stock.command_stock_run(argparse.Namespace(state_root=str(state), native="/n", server=None))
            finally:
                stock.SOURCE = saved
            self.assertEqual(list(source.iterdir()), [])

    def test_prepare_refuses_a_state_symlinked_into_the_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, state = Path(tmp) / "source", Path(tmp) / "state"
            source.mkdir()
            state.mkdir()
            (state / "stock-client").symlink_to(source)
            with self.assertRaises(host.UsageError):
                stock.command_stock_prepare(argparse.Namespace(state_root=str(state), source=str(source)))
            self.assertEqual(list(source.iterdir()), [])

    def test_a_rust_run_needs_a_native_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "stock-client").mkdir()
            (Path(tmp) / "stock-client/prepared.json").write_text("{}")
            (Path(tmp) / "stock-client/patch_RoF2.conf").write_text("")
            args = argparse.Namespace(state_root=tmp, native=None, server="/s", server_revision="a" * 40)
            with self.assertRaises(host.UsageError):
                stock.stock_run(args)

    def test_stock_run_needs_a_prepared_copy_and_one_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(state_root=tmp, native=None, server=None)
            with self.assertRaises(host.UsageError):
                stock.stock_run(args)
            (Path(tmp) / "stock-client").mkdir()
            (Path(tmp) / "stock-client/prepared.json").write_text("{}")
            with self.assertRaises(host.UsageError):
                stock.stock_run(args)

    def test_the_session_script_refuses_anything_but_loopback(self):
        script = (Path(stock.STOCK_DIR) / "session.sh").read_text()
        check = script.index('[ "$ifs" != "lo " ]')
        self.assertLess(check, script.index("Xvfb"))
        self.assertLess(check, script.index("wine eqgame.exe"))
        self.assertNotIn("LaunchPad", script.replace("Never starts LaunchPad.exe", ""))


if __name__ == "__main__":
    unittest.main()
