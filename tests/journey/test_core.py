"""core-diff and core-run (central-00d6.2.6): the client core's L0 against the real client's references."""
import argparse
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import compare as C  # noqa: E402
import core  # noqa: E402
import host  # noqa: E402
import stock  # noqa: E402
import movement as M  # noqa: E402
import stockcompare as SC  # noqa: E402
import transcript  # noqa: E402

if __package__:
    from . import test_movement as TM
else:  # unittest discover -s tests/journey imports test modules by their bare names.
    import test_movement as TM

UPDATE, ENTER = "0x7dfc", "0x1111"


def l0_transcript(acks=3, update_gap=1.0, extra=(), resent=False, updates=12, second_zone=5, late_stats=(0.0, 0.0),
                  undecoded=False, quit_body="02", bad_crc=False) -> list[dict]:
    """An l0 transcript's client rows: login, world, two zone entries that idle and camp, the world in between and
    the world login after the second camp (the quit).
    ``second_zone`` is the second zone session's client port; ``late_stats`` delays each zone session's second
    statistics request."""
    rows, t = [], 0.0

    def session(stream, client, kind):
        rows.append({"layer": "session", "t": t, "stream": stream, "dir": "c2s", "kind": kind, "client": client})

    def app(stream, client, opcode, body="00", reliable=True, **more):
        rows.append({"layer": "app", "t": t, "stream": stream, "dir": "c2s", "client": client, "reliable": reliable,
                     "seq": 0 if reliable else None, "opcode": opcode, "len": len(body) // 2, "body": body, **more})

    for stream, client in (("login", 1), ("world", 2)):
        session(stream, client, "session_request")
        app(stream, client, "0x0001", "aa")
        t += 1
    for entry, (world, zone) in enumerate(((2, 3), (4, second_zone))):
        if entry:
            session("world", world, "session_request")
            app("world", world, ENTER, "01")
            t += 1
        session("zone", zone, "session_request")
        app("zone", zone, C.READY, "00", **({"copies": 2} if resent and entry else {}))
        for k in range(updates if entry else 12):
            t += update_gap
            app("zone", zone, UPDATE, "%02x" % k, reliable=False)
            if k in (0, 1, 4):
                t += late_stats[entry] if k == 1 else 0
                session("zone", zone, "session_stats_request")
                t -= late_stats[entry] if k == 1 else 0
        if undecoded and entry:
            rows.append({"layer": "undecoded", "t": t, "stream": "zone", "dir": "c2s", "client": zone, "len": 3,
                         "reason": "incomplete fragment", "payload": "000d00"})
        for _ in range(acks):
            session("zone", zone, "ack")
        t += 1
        app("zone", zone, C.CAMP, "00")
        t += 30
    for opcode in extra:
        app("zone", second_zone, opcode, "00")
    session("world", 6, "session_request")
    app("world", 6, ENTER, quit_body, **({"crc": "bad"} if bad_crc else {}))
    return rows


def write_reference(directory: Path, rows: list[dict], **manifest) -> Path:
    directory.mkdir(parents=True)
    (directory / "transcript.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (directory / core.RAW).write_text("")
    (directory / "manifest.json").write_text(json.dumps({"server_kind": "native", "status": "PASS",
                                                         "stock_mode": "l0", **manifest}))
    return directory / "transcript.jsonl"


HEADER = {"t": 0, "kind": "stream", "schema": 1, "ops": ["0x5089", "0x7dfc", "0x1795"]}
# A stream for l0_transcript(), which has no server rows: the header and two zone sessions that camped.
STREAM_OK = "".join(json.dumps(r) + "\n" for r in (HEADER, {"t": 9, "kind": "zone_left", "entry": 1, "reason": "camp"},
                                                   {"t": 99, "kind": "zone_left", "entry": 2, "reason": "camp"}))


class CoreDiff(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.refs = self.tmp / "references-l0"
        for name, acks in (("a", 3), ("b", 4), ("c", 3)):
            write_reference(self.refs / name, l0_transcript(acks=acks))

    def run_diff(self, rows, listed=(), raw=()):
        path = self.tmp / "run.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        (self.tmp / core.RAW).write_text(transcript.raw_lines(raw))
        return core.diff(path, self.refs, core.C.check_rows(list(listed), core.PHASES, core.KINDS))

    def test_a_run_like_the_references_passes(self):
        report = self.run_diff(l0_transcript(acks=4))
        self.assertEqual((report["differences"], report["passed"]), ([], True))

    def test_session_counts_intervals_resends_and_app_rows_outside_the_references_fail_unless_listed(self):
        report = self.run_diff(l0_transcript(acks=5, update_gap=1.2, extra=["0x2222"], resent=True))
        found = {(d["phase"], d["group"], d["opcode"], d["kind"]): (d.get("native"), d.get("rust"), d["verdict"])
                 for d in report["differences"]}
        self.assertEqual(found, {
            ("session", "zone/c2s/session", "ack", "count"): ([6, 8], 10, "UNLISTED"),  # both entries
            ("session", "zone/c2s/session", "resent", "extra"): (0, 1, "UNLISTED"),
            ("gameplay", "zone/c2s/unreliable", UPDATE, "interval"): ([0.95, 1.05], 1.2, "UNLISTED"),
            ("session", "zone/c2s/session", "session_stats_request_first", "interval"): ([0.95, 1.05], 1.2, "UNLISTED"),
            ("session", "zone/c2s/session", "session_stats_request", "interval"): ([2.95, 3.05], 3.6, "UNLISTED"),
            ("gameplay", "zone/c2s/reliable", "0x2222", "extra"): (0, 1, "UNLISTED"),
        })
        self.assertFalse(report["passed"])
        listed = [{"phases": [p], "group": g, "opcode": o, "kind": k, "reason": "core", "way_back": "x",
                   **({"rule": "range", "range": [0, 10]} if k in ("count", "interval") else {"rule": "deliberate"})}
                  for p, g, o, k in found]
        report = self.run_diff(l0_transcript(acks=5, update_gap=1.2, extra=["0x2222"], resent=True), listed)
        self.assertTrue(report["passed"], report["differences"])

    def test_gameplay_counts_undecoded_datagrams_and_a_reused_ports_statistics_are_checked(self):
        kinds = lambda report: {(d["phase"], d["group"], d["opcode"], d["kind"]) for d in report["differences"]}
        self.assertEqual(kinds(self.run_diff(l0_transcript(acks=4, updates=11))),
                         {("gameplay", "zone/c2s/unreliable", UPDATE, "count")})
        self.assertEqual(kinds(self.run_diff(l0_transcript(acks=4, undecoded=True))),
                         {("session", "zone/c2s/session", "undecoded", "extra")})
        for port in (3, 5):  # a second zone session on the first one's port is still its own session
            with self.subTest(port=port):
                self.assertEqual(kinds(self.run_diff(l0_transcript(acks=4, second_zone=port, late_stats=(0.0, 1.0)))),
                                 {("session", "zone/c2s/session", "session_stats_request_first", "interval"),
                                  ("session", "zone/c2s/session", "session_stats_request", "interval")})

    def test_a_count_some_references_lack_and_gaps_that_cancel_out_are_still_checked(self):
        kinds = lambda report: {(d["phase"], d["opcode"], d["kind"], str(d["rust"])) for d in report["differences"]}
        # Statistics gaps of 1.2 s and 0.8 s average to the references' 1.0 s: each gap is checked.
        self.assertEqual(kinds(self.run_diff(l0_transcript(acks=4, late_stats=(0.2, -0.2)))),
                         {("session", "session_stats_request_first", "interval", "[0.8, 1.2]"),
                          ("session", "session_stats_request", "interval", "[2.8, 3.2]")})
        for name, extra in (("a", ()), ("b", ("0x2222",)), ("c", ("0x2222",))):
            (self.refs / name / "transcript.jsonl").write_text(
                "".join(json.dumps(r) + "\n" for r in l0_transcript(acks=3, extra=extra)))
        self.assertEqual(kinds(self.run_diff(l0_transcript(acks=3, extra=["0x2222"] * 3))),
                         {("gameplay", "0x2222", "count", "3")})

    def test_a_periodic_opcode_sent_once_is_a_missing_interval_not_a_crash(self):
        rows = [r for r in l0_transcript(acks=4) if r.get("opcode") != UPDATE]
        rows.insert(next(i for i, r in enumerate(rows) if r.get("opcode") == C.READY) + 1,
                    {**next(r for r in l0_transcript() if r.get("opcode") == UPDATE), "t": 2.5})
        found = {(d["opcode"], d["kind"], str(d["rust"])) for d in self.run_diff(rows)["differences"]}
        self.assertEqual(found, {(UPDATE, "count", "1"), (UPDATE, "interval", "None")})

    def test_the_world_login_after_the_second_camp_is_compared_exactly(self):
        phases = core.c2s_phases(l0_transcript())
        self.assertEqual([(r["stream"], r["opcode"]) for r in phases["quit"]], [("world", ENTER)])
        self.assertEqual([r["client"] for r in phases["relog"]], [4, 5])
        report = self.run_diff(l0_transcript(acks=4, quit_body="03", bad_crc=True))
        self.assertEqual({(d["phase"], d["opcode"], d["kind"], str(d.get("bytes"))) for d in report["differences"]},
                         {("quit", ENTER, "bytes", "[[0, 0]]"), ("session", "crc_bad", "extra", "None")})

    def test_combined_datagrams_and_app_groups_are_counted_on_the_wire(self):
        group = b"\x00\x19\x02\x01\x02\x02\x03\x04"  # an application group of two packets
        reliable = b"\x00\x09\x00\x01" + group
        combined = lambda *parts: b"\x00\x03" + b"".join(bytes([len(p)]) + p for p in parts)
        ack, request = b"\x00\x15\x00\x01", b"\x00\x01" + bytes(4) + b"\x00\x00\x00\x07" + bytes(12)
        response = b"\x00\x02\x00\x00\x00\x08" + bytes(4) + b"\x00\x01\x00" + bytes(4)  # compression, no CRC
        datagrams = [(0.0, 40000, 7001, request),
                     (0.000001, 40000, 7001, combined(ack, reliable)),  # 1 combined, 1 group
                     (0.000002, 40000, 7001, combined(ack, ack)),  # the same time when rounded: still counted
                     (0.1, 40000, 7001, reliable), (0.2, 40000, 7001, combined(reliable)),  # resends: no new group
                     (0.3, 40000, 7001, group),  # a group outside a reliable packet
                     (0.4, 40000, 7001, request),  # a retry with the same connect code keeps the session
                     (0.5, 40000, 7001, b"\x00\x0d\x00\x02" + len(group).to_bytes(4, "big") + group[:3]),
                     (0.6, 40000, 7001, b"\x00\x0d\x00\x03" + group[3:]),  # a group across two fragments
                     (0.7, 7001, 40000, combined(ack, reliable)),  # the server's: not counted
                     (1.0, 40002, 7001, request.replace(b"\x07", b"\x08")), (1.1, 7001, 40002, response),
                     (1.2, 40002, 7001, b"\x00\x03\x5a\x00\x01"),  # does not inflate: skipped, as decode does
                     (1.3, 40002, 7001, b"\x00\x03\xa5" + combined(ack)[2:]),  # sent uncompressed (a5): counted
                     (2.0, 40001, 9000, combined(group, group)),
                     (2.1, 40001, 9000, b"\x00"), (2.2, 40001, 9000, combined(b"\x00"))]  # too short: no group
        raw = self.tmp / "raw.jsonl"
        raw.write_text(transcript.raw_lines(datagrams))
        self.assertEqual(dict(core.framing_counts(raw)), {("zone", "combined"): 4, ("zone", "app_combined"): 3,
                                                          ("world", "combined"): 2, ("world", "app_combined"): 2})
        for name in ("a", "b", "c"):
            (self.refs / name / core.RAW).write_text(transcript.raw_lines(datagrams))
        self.assertEqual(self.run_diff(l0_transcript(acks=3), raw=datagrams)["differences"], [])
        found = self.run_diff(l0_transcript(acks=3), raw=datagrams[:2])["differences"]
        self.assertEqual([(d["group"], d["opcode"], d["kind"], d["native"], d["rust"]) for d in found],
                         [("world/c2s/session", "app_combined", "missing", [2, 2], 0),
                          ("world/c2s/session", "combined", "missing", [2, 2], 0),
                          ("zone/c2s/session", "app_combined", "count", [3, 3], 1),
                          ("zone/c2s/session", "combined", "count", [4, 4], 1)])
        (self.refs / "a" / core.RAW).unlink()
        with self.assertRaisesRegex(ValueError, "raw-datagrams.jsonl"):
            self.run_diff(l0_transcript(acks=3))

    def test_a_reference_is_compared_with_the_others_and_two_are_needed(self):
        report = core.diff(self.refs / "b/transcript.jsonl", self.refs, [])
        self.assertEqual(report["references"], [str(self.refs / "a"), str(self.refs / "c")])
        self.assertEqual([(d["opcode"], d["kind"]) for d in report["differences"]], [("ack", "count")])
        (self.refs / "c/manifest.json").write_text(json.dumps({"server_kind": "native", "status": "PASS",
                                                               "stock_mode": "default"}))
        with self.assertRaisesRegex(ValueError, "native l0 reference"):
            core.diff(self.refs / "b/transcript.jsonl", self.refs, [])
        shutil.rmtree(self.refs / "c")
        with self.assertRaisesRegex(ValueError, "at least two"):
            core.diff(self.refs / "b/transcript.jsonl", self.refs, [])

    def test_the_differences_file_takes_the_session_phase_and_interval_kind_only_for_the_core(self):
        row = {"phases": ["session"], "group": "zone/c2s/session", "opcode": "ack", "kind": "interval",
               "rule": "range", "range": [0, 1], "reason": "r"}
        self.assertEqual(C.check_rows([row], core.PHASES, core.KINDS), [row])
        with self.assertRaisesRegex(ValueError, "phases"):
            C.check_rows([row])
        with self.assertRaisesRegex(ValueError, "kind"):
            C.check_rows([dict(row, phases=["gameplay"])])

    def test_core_differences_files_reject_stock_modes(self):
        listed = self.tmp / "listed.json"
        for phase in ("entry", "movement"):
            listed.write_text(json.dumps([{"phases": [phase], "group": "zone/c2s/reliable", "opcode": "0x0001",
                                           "kind": "missing", "rule": "ignored", "reason": "r", "modes": ["merchant"]}]))
            with self.subTest(phase=phase), self.assertRaisesRegex(ValueError, "row 0: modes"):
                core.read_rows(listed, movement=phase == "movement")

    def test_the_command_writes_the_report_and_exits_on_the_verdict(self):
        listed = self.tmp / "listed.json"
        listed.write_text("[]")
        out = self.tmp / "out"
        argv = ["core-diff", str(self.refs / "a/transcript.jsonl"), "--references", str(self.refs),
                "--differences", str(listed), "--output", str(out)]
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(host.main(argv), host.EXIT_PASS)
        self.assertIn("PASS: 0 unlisted", stdout.getvalue())
        self.assertIn("| Native | Core |", (out / "core-diff.md").read_text())
        self.assertTrue(json.loads((out / "core-diff.json").read_text())["passed"])
        listed.write_text('[{"phases": ["nowhere"]}]')
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(host.main(argv), host.EXIT_USAGE)


class CoreRun(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.state / "stock-client"
        for name in ("a", "b"):
            write_reference(self.root / "references-l0" / name, l0_transcript())
        (self.root / "patch_RoF2.conf").write_text("")
        self.binary = self.state / "core-client"
        self.binary.write_bytes(b"binary")
        self.listed = self.state / "listed.json"
        self.listed.write_text("[]")
        self.hold_dir = self.state / "hold"
        (self.hold_dir / "output/evidence").mkdir(parents=True)

    def play(self, *, client_exit=0, hold_status="PASS", rows=None, server=("--native", "/n"), stamp="1", source=None,
             stream_text=STREAM_OK, script=(), sessions=2, events="", started_unix=1000.0):
        transcript = self.hold_dir / "output/evidence/transcript.jsonl"
        transcript.write_text("".join(json.dumps(r) + "\n" for r in (rows or l0_transcript())))
        transcript.with_name(core.RAW).write_text("")
        (self.hold_dir / "result.json").write_text(json.dumps({"status": hold_status}))
        (self.hold_dir / "output/guest-result.json").write_text(json.dumps({"transcript": {"started_unix": started_unix}}))
        (self.hold_dir / "inputs").mkdir(exist_ok=True)
        (self.hold_dir / "inputs/hold.json").write_text('{"account": "a", "password": "p"}')
        (self.hold_dir / "inputs/hold2.json").write_text('{"account": "b", "password": "q", "character": "Clientcd"}')
        ready = {"hold": str(self.hold_dir / "inputs/hold.json"), "docker_host": "mock", "join_label": "mock",
                 "container": "hold", "hold2": str(self.hold_dir / "inputs/hold2.json")}
        self.seen_hold = None
        hold = mock.Mock(stdout=io.StringIO(json.dumps(ready) + "\n"), returncode=0)
        hold.communicate.return_value = ("", "")

        def popen(*args, **kwargs):
            kwargs["stderr"].close()
            return hold

        def run(argv, **kwargs):
            if "rm" not in argv:
                out = Path(next(a for a in argv if a.endswith("dst=/out")).split(",")[1][4:])
                (out / "events.jsonl").write_text('{"t": 1, "event": "zone_entered"}\n' + events +
                                                  f'{{"t": 2, "event": "exit", "code": {client_exit}}}\n')
                (out / "stream.jsonl").write_text(stream_text)
                hold_mount = next(a for a in argv if a.endswith("dst=/hold.json,readonly"))
                self.seen_hold = json.loads(Path(hold_mount.split(",")[1][4:]).read_text())
            return mock.Mock(returncode=client_exit)

        with contextlib.ExitStack() as stack:
            launch = stack.enter_context(mock.patch.object(core.subprocess, "Popen", side_effect=popen))
            client = stack.enter_context(mock.patch.object(core.subprocess, "run", side_effect=run))
            stack.enter_context(mock.patch.object(stock, "wait_for"))
            stack.enter_context(mock.patch.object(host, "stamp", return_value=stamp))
            stack.enter_context(mock.patch.object(SC, "l0_facts", return_value={"sessions": [
                {"stream": "zone", "camped": True, "camp_to_logout_s": 30.0}] * sessions}))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            args = host.parser().parse_args(["--state-root", str(self.state), "core-run", *server,
                                             *(source or ["--binary", str(self.binary)]),
                                             "--differences", str(self.listed), *script])
            code = args.func(args)
        out = self.root / "core-runs" / f"{stamp}-{'native' if server[0] == '--native' else 'rust'}"
        return code, json.loads((out / "core-result.json").read_text()), launch.call_args.args[0], \
            client.call_args_list[0].args[0], out

    def test_a_passing_run_joins_the_sealed_hold_read_only_without_game_files_and_compares(self):
        code, result, hold_argv, client_argv, out = self.play()
        self.assertEqual((code, result["status"], result["client_exit_name"], result["diff_passed"]),
                         (host.EXIT_PASS, "PASS", "complete", True))
        self.assertEqual(result["exit_event"], {"t": 2, "event": "exit", "code": 0})
        self.assertTrue({"--sealed", "--raw-datagrams", "--native", "--maps"}.issubset(hold_argv))
        self.assertTrue({"--read-only", "--network", "container:hold", "--cap-drop", "ALL"}.issubset(client_argv))
        mounts = [a for a in client_argv if a.startswith("type=bind")]
        self.assertEqual([m.split(",")[2] for m in mounts], ["dst=/core/client", "dst=/session.sh", "dst=/hold.json",
                                                             "dst=/out"])
        self.assertEqual([m.endswith(",readonly") for m in mounts], [True, True, True, False])
        self.assertFalse(any("game" in m for m in mounts))
        self.assertEqual(client_argv[-3:], [host.DEFAULT_IMAGE, "/session.sh", "127.0.0.1:5999"])
        self.assertTrue((out / "transcript.jsonl").is_file())
        self.assertTrue(core.diff(out / "transcript.jsonl", self.root / "references-l0", [])["passed"])  # raw beside it
        self.assertIn("PASS", (out / "core-diff.md").read_text())

    def test_the_run_fails_on_the_binary_the_hold_the_camps_or_an_unlisted_difference(self):
        for i, (change, name) in enumerate(((dict(client_exit=11), "missing server packet"),
                                            (dict(client_exit=10), "login refused"),
                                            (dict(hold_status="FAIL"), "complete"),
                                            (dict(rows=l0_transcript(extra=["0x2222"])), "complete"))):
            with self.subTest(change=change):
                code, result, *_ = self.play(stamp=str(i), **change)
                self.assertEqual((code, result["status"], result["client_exit_name"]), (host.EXIT_FAIL, "FAIL", name))
        with mock.patch.object(SC, "l0_complete", return_value=False):
            code, result, *_ = self.play(stamp="camps")
        self.assertEqual(result["status"], "FAIL")

    def test_a_rust_run_needs_its_revision_and_a_valid_differences_file_before_the_hold(self):
        for argv in (["--server", "/s"], ["--native", "/n", "--server", "/s", "--server-revision", "a" * 40]):
            args = host.parser().parse_args(["--state-root", str(self.state), "core-run", *argv,
                                             "--binary", str(self.binary), "--differences", str(self.listed)])
            with self.subTest(argv=argv), self.assertRaises(host.UsageError):
                args.func(args)
        self.listed.write_text('[{"phases": ["x"]}]')
        args = host.parser().parse_args(["--state-root", str(self.state), "core-run", "--native", "/n",
                                         "--binary", str(self.binary), "--differences", str(self.listed)])
        with mock.patch.object(core.subprocess, "Popen") as launch, self.assertRaisesRegex(host.UsageError, "phases"):
            args.func(args)
        launch.assert_not_called()
        self.listed.write_text("[]")
        code, result, hold_argv, *_ = self.play(server=("--server", "/s", "--server-revision", "a" * 40))
        self.assertEqual((code, result["server"]), (host.EXIT_PASS, "rust"))
        self.assertEqual(hold_argv[hold_argv.index("--maps") + 1], stock.DEFAULT_MAPS)


    def l1_reference(self):
        """references-l1 with two copies of one run (TM.l1_run plus its entry: ClientReady, then the HPUpdate for
        the player's spawn, at 5.1), and the run as the core would capture it, its inputs as events."""
        rows, inputs = TM.l1_run()
        zone = {"layer": "app", "stream": "zone", "client": 3, "reliable": True}
        entry = [{"layer": "session", "stream": "zone", "client": 3, "t": 4.9, "dir": "c2s", "kind": "session_request"},
                 {**zone, "t": 5.0, "dir": "c2s", "opcode": C.READY, "len": 0, "body": ""},
                 {**zone, "t": 5.05, "dir": "s2c", "opcode": core.HP_UPDATE, "len": 10, "body": "0100" + "00" * 8},
                 {**zone, "t": 5.1, "dir": "s2c", "opcode": core.HP_UPDATE, "len": 10, "body": "0000" + "00" * 8}]
        rows = entry + rows
        for name in ("a", "b"):
            TM.write_l1(self.root / "references-l1" / name, rows, inputs)
        (self.root / "game").mkdir(exist_ok=True)
        events = "".join(json.dumps({"t": 0, "event": "input", "unix": 1000.0 + i["t"], **{k: v for k, v in i.items()
                                                                                          if k != "t"}}) + "\n"
                         for i in inputs)
        stream = "".join(json.dumps(r) + "\n" for r in [{**HEADER, "schema": 2, "ops": [core.HP_UPDATE]},
                                                         *({"t": r["t"], "kind": "hp", "op": core.HP_UPDATE,
                                                            "crc": f"{zlib.crc32(bytes.fromhex(r['body'])):08x}"}
                                                           for r in rows[2:4])]
                         + TM.own_records(rows) + [{"t": 60, "kind": "zone_left", "entry": 1, "reason": "camp"}])
        return rows, inputs, events, stream

    def test_the_l1_script_replays_a_reference_from_its_entry_with_the_client_mounted_and_compares_movement(self):
        rows, inputs, events, stream = self.l1_reference()
        code, result, hold_argv, client_argv, out = self.play(rows=rows, script=["--script", "l1"], sessions=1,
                                                              events=events, stream_text=stream)
        self.assertEqual((code, result["status"], result["script"], result["inputs"]),
                         (host.EXIT_PASS, "PASS", "l1", len(inputs)))
        self.assertEqual((result["diff_passed"], result["stream_check_passed"]), (True, True))
        mounts = [a.split(",")[1:] for a in client_argv if a.startswith("type=bind")]
        self.assertIn([f"src={self.root / 'game'}", "dst=/eq", "readonly"], mounts)
        self.assertIn([f"src={out / 'replay-inputs.jsonl'}", "dst=/inputs.jsonl", "readonly"], mounts)
        self.assertEqual(client_argv[-7:], ["127.0.0.1:5999", "--install", "/eq", "--script", "l1", "--inputs",
                                            "/inputs.jsonl"])
        self.assertNotIn("--second-account", hold_argv)
        replay = [json.loads(line) for line in (out / "replay-inputs.jsonl").read_text().splitlines()]
        self.assertEqual([i["t"] for i in replay], [round(i["t"] - 5.1, 4) for i in inputs])
        self.assertEqual(result["replayed"], str(self.root / "references-l1/a"))
        self.assertEqual((out / "inputs.jsonl").read_text().splitlines(), [json.dumps(i) for i in inputs])
        report = json.loads((out / "core-diff.json").read_text())
        self.assertEqual((report["steps"][0], report["own_checked"]), ("/say Hi 1", True))

    def test_an_l1_run_fails_on_its_movement_its_own_records_or_missing_inputs(self):
        rows, inputs, events, stream = self.l1_reference()
        walked = [dict(r) for r in rows]
        for r in walked:
            u = M.decode(r["body"]) if r.get("opcode") == M.UPDATE else {}
            if u.get("anim") == 12:  # 10 % faster
                r["body"] = TM.body(u["x"], u["y"], heading=u["heading"], anim=12, dx=u["dx"] * 1.1, dy=u["dy"] * 1.1)
        for i, (change, kinds) in enumerate(((dict(rows=walked), {"steady", "held_last", "ramp", "own"}),
                                             (dict(stream_text=stream.replace('"anim": 12', '"anim": 27')), {"own"}),
                                             (dict(events=""), {"steps"}))):  # the core's input events are the steps
            with self.subTest(kinds=kinds):
                code, result, *_, out = self.play(stamp=f"l1-{i}", script=["--script", "l1"], sessions=1,
                                                  **{"rows": rows, "events": events, "stream_text": stream, **change})
                self.assertEqual((code, result["status"], result["diff_passed"]), (host.EXIT_FAIL, "FAIL", False))
                report = json.loads((out / "core-diff.json").read_text())
                self.assertEqual({d["kind"] for d in report["differences"]}, kinds)

    @staticmethod
    def follow_transcript(lag=0.0, gap=4.0, speed=1.0, offset=0.5) -> list[dict]:
        """Two zone sessions, one update a second each: Clientcd walks north at ``speed`` units a second for 20 s
        from t 10; Clientab follows ``gap`` units behind, ``lag`` s late, its updates ``offset`` s after Clientcd's.
        Deltas are velocities (units a second / 20)."""
        rows = []

        def app(t, port, opcode, body):
            rows.append({"layer": "app", "t": t, "stream": "zone", "dir": "c2s", "client": port, "reliable": False,
                         "opcode": opcode, "len": len(body) // 2, "body": body})

        for port, name in ((3, b"Clientab"), (4, b"Clientcd")):
            app(1.0, port, core.ZONE_ENTRY, (b"\0\0\0\0" + name + b"\0").hex())
        for k in range(0, 31):
            t = 5.0 + k
            walking = 10 <= t < 30
            y = speed * min(max(t - 10, 0), 20)
            app(t, 4, M.UPDATE, TM.body(0.0, y, anim=12 if walking else 0, dy=speed / 20 if walking else 0))
            ft = t + offset
            following = 10 + lag <= ft < 30 + lag
            fy = speed * min(max(ft - lag - 10, 0), 20) - gap
            app(ft, 3, M.UPDATE, TM.body(0.0, fy, anim=27 if following else 0, dy=speed / 20 if following else 0))
        return rows

    def test_the_follow_check_reads_both_cores_from_the_transcript(self):
        found = core.follow_check(self.follow_transcript())
        self.assertEqual((found["passed"], found["checked"], found["too_far"]), (True, 17, []))
        found = core.follow_check(self.follow_transcript(lag=12.0))
        self.assertFalse(found["passed"])
        self.assertEqual(found["too_far"][0], {"t": 22.0, "distance": 16.0, "packet": 16.0})  # 12 ahead, 4 behind
        alone = [r for r in self.follow_transcript() if r["client"] != 4]
        self.assertEqual(core.follow_check(alone)["error"], "no walker movement")

    def test_the_follower_is_taken_where_its_last_update_puts_it_by_then(self):
        # walking (12.8 units a second), 8 behind, the follower's update 0.9 s old at each of the walker's: its packet
        # is 8 + 11.52 away, but other clients show it 8 away
        found = core.follow_check(self.follow_transcript(gap=8.0, speed=12.8, offset=0.1))
        self.assertTrue(found["passed"])
        sample = found["samples"][5]
        self.assertEqual((sample["distance"], sample["packet"]), (8.0, 19.52))

    def test_the_follow_script_gets_both_logins_and_passes_on_two_camps_and_the_check(self):
        code, result, hold_argv, client_argv, out = self.play(script=["--script", "follow"],
                                                              rows=self.follow_transcript())
        self.assertEqual((code, result["status"], result["script"]), (host.EXIT_PASS, "PASS", "follow"))
        self.assertIn("--second-account", hold_argv)
        self.assertEqual(self.seen_hold, {"account": "a", "password": "p",
                                          "second": {"account": "b", "password": "q", "character": "Clientcd"}})
        self.assertFalse((out / "hold.json").exists())  # the two passwords do not outlive the binary
        self.assertEqual(client_argv[-5:], ["127.0.0.1:5999", "--install", "/eq", "--script", "follow"])
        self.assertNotIn("diff_passed", result)
        self.assertTrue(json.loads((out / "follow-check.json").read_text())["passed"])
        for i, change in enumerate((dict(sessions=1), dict(rows=self.follow_transcript(lag=12.0)))):
            with self.subTest(change=list(change)):
                code, result, *_ = self.play(stamp=f"follow-{i}", script=["--script", "follow"],
                                             **{"rows": self.follow_transcript(), **change})
                self.assertEqual(result["status"], "FAIL")
        code, result, hold_argv, *_ = self.play(stamp="rust", script=["--script", "follow"],
                                                server=("--server", "/s", "--server-revision", "a" * 40),
                                                rows=self.follow_transcript())
        self.assertEqual((code, result["server"], "--second-account" in hold_argv), (host.EXIT_PASS, "rust", True))

    def test_follow_needs_no_differences_file_and_l0_and_l1_do(self):
        listed = str(self.listed)
        self.listed = self.state / "absent.json"  # play() passes it: a follow run never reads it
        code, result, *_ = self.play(script=["--script", "follow"], rows=self.follow_transcript())
        self.assertEqual((code, result["differences_file"]), (host.EXIT_PASS, None))
        for script in ("l0", "l1"):
            args = host.parser().parse_args(["--state-root", str(self.state), "core-run", "--native", "/n",
                                             "--binary", str(self.binary), "--script", script])
            with self.subTest(script=script), self.assertRaisesRegex(host.UsageError, "needs --differences"), \
                    mock.patch.object(core.subprocess, "Popen") as launch:
                args.func(args)
            launch.assert_not_called()
        self.listed = Path(listed)

    def test_inputs_go_with_l1_and_l1_needs_a_reference(self):
        for argv in (["--native", "/n", "--inputs", "x"], ["--native", "/n", "--script", "l1"]):
            args = host.parser().parse_args(["--state-root", str(self.state), "core-run", *argv,
                                             "--binary", str(self.binary), "--differences", str(self.listed)])
            with self.subTest(argv=argv), self.assertRaises(host.UsageError), \
                    mock.patch.object(core.subprocess, "Popen") as launch:
                args.func(args)
            launch.assert_not_called()

    def test_the_core_binary_comes_from_a_build_checked_against_its_hash(self):
        build = self.state / "builds/b1"
        build.mkdir(parents=True)
        made = build / "rof2-client"
        made.write_bytes(b"core")
        record = {"commit": "c" * 40, "core_binary": {"path": str(made), "sha256": host.sha256(made), "bytes": 4}}
        (build / "build.json").write_text(json.dumps(record))
        for given in (build, build / "build.json"):
            with self.subTest(given=given):
                code, result, _, client_argv, _ = self.play(source=["--build", str(given)], stamp=given.name)
                self.assertEqual((code, result["binary"], result["binary_build"]),
                                 (host.EXIT_PASS, str(made), {"build": str(build / "build.json"), "commit": "c" * 40}))
                self.assertIn(f"type=bind,src={made},dst=/core/client,readonly", client_argv)
        for change, message in ((lambda: made.write_bytes(b"changed"), "no longer matches"),
                                (lambda: (build / "build.json").write_text(json.dumps({"commit": "c" * 40})),
                                 "built no rof2-client")):
            change()
            args = host.parser().parse_args(["--state-root", str(self.state), "core-run", "--native", "/n",
                                             "--build", str(build), "--differences", str(self.listed)])
            with self.subTest(message=message), mock.patch.object(core.subprocess, "Popen") as launch, \
                    self.assertRaisesRegex(host.UsageError, message):
                args.func(args)
            launch.assert_not_called()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):  # one of the two, not both
            host.parser().parse_args(["core-run", "--native", "/n", "--build", str(build), "--binary", "/b",
                                      "--differences", str(self.listed)])


    def test_a_missing_or_unmatched_stream_fails_the_run(self):
        code, result, *_ = self.play(stamp="nostream", stream_text="")
        self.assertEqual((code, result["status"], "stream_check_error" in result), (host.EXIT_FAIL, "FAIL", True))
        code, result, _, _, out = self.play(stamp="ok")
        self.assertEqual((code, result["stream_check_passed"]), (host.EXIT_PASS, True))
        self.assertIn("PASS", (out / "stream-check.md").read_text())


class StreamCheck(unittest.TestCase):
    """The core's stream against the observer's capture (central-00d6.3.3)."""

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def check(self, transcript_rows, records):
        transcript, stream = self.tmp / "transcript.jsonl", self.tmp / "stream.jsonl"
        transcript.write_text("".join(json.dumps(r) + "\n" for r in transcript_rows))
        stream.write_text("".join(json.dumps(r) + "\n" for r in records))
        return core.stream_check(transcript, stream)

    @staticmethod
    def packet(t, opcode, body, client=7):
        return {"layer": "app", "t": t, "stream": "zone", "dir": "s2c", "client": client, "reliable": True,
                "seq": 0, "opcode": opcode, "len": len(body) // 2, "body": body, "crc": "ok"}

    @staticmethod
    def record(t, op, body, kind="spawn"):
        return {"t": t, "kind": kind, "op": op, "crc": f"{zlib.crc32(bytes.fromhex(body)):08x}"}

    def capture(self):
        """Two zone sessions on one reused port: a spawn twice (the same bytes), a move, NewZone, and a packet the
        header does not list; the second session sends one move."""
        request = lambda t: {"layer": "session", "t": t, "stream": "zone", "dir": "c2s", "client": 7,
                             "kind": "session_request", "len": 24}
        return [request(0.0), self.packet(0.1, "0x5089", "aa"), self.packet(0.2, "0x5089", "aa"),
                self.packet(0.3, "0x7dfc", "bb"), self.packet(0.4, "0x1795", "cc"), self.packet(0.5, "0x1111", "dd"),
                {"layer": "app", "t": 0.6, "stream": "zone", "dir": "c2s", "client": 7, "reliable": False,
                 "seq": None, "opcode": "0x7dfc", "len": 1, "body": "ee", "crc": "ok"},  # the core's own: not checked
                request(5.0), self.packet(5.1, "0x7dfc", "ff")]

    def stream(self):
        return [HEADER, self.record(10, "0x5089", "aa"), self.record(11, "0x5089", "aa"),
                self.record(9, "0x7dfc", "bb", "move"),  # t can step back: file order is kept, t is not used
                self.record(12, "0x1795", "cc", "zone"), {"t": 13, "kind": "own", "id": 1},
                {"t": 14, "kind": "snapshot", "entry": 1}, {"t": 14, "kind": "zone_left", "entry": 1, "reason": "camp"},
                self.record(20, "0x7dfc", "ff", "move"), {"t": 21, "kind": "zone_left", "entry": 2, "reason": "camp"}]

    def test_every_listed_packet_has_its_record_in_its_session(self):
        report = self.check(self.capture(), self.stream())
        self.assertTrue(report["passed"])
        self.assertEqual([(s["entry"], s["captured"], s["recorded"], s["missing"], s["extra"]) for s in report["sessions"]],
                         [(1, 4, 4, [], []), (2, 1, 1, [], [])])

    def test_a_lost_duplicate_a_record_in_the_wrong_session_and_a_changed_body_are_listed(self):
        records = self.stream()
        del records[2]  # one of the two identical spawns: identical copies cannot be told apart, the first is listed
        records[-2] = self.record(20, "0x7dfc", "f0", "move")  # different bytes
        report = self.check(self.capture(), records)
        self.assertFalse(report["passed"])
        self.assertEqual([(s["missing"], s["extra"]) for s in report["sessions"]], [
            ([{"t": 0.1, "op": "0x5089", "len": 1}], []),
            ([{"t": 5.1, "op": "0x7dfc", "len": 1}], [{"t": 20, "op": "0x7dfc", "kind": "move"}])])
        moved = self.stream()
        moved.insert(6, moved.pop(-2))  # the second session's move recorded in the first session
        self.assertEqual([(len(s["missing"]), len(s["extra"])) for s in self.check(self.capture(), moved)["sessions"]],
                         [(0, 1), (1, 0)])

    def test_a_session_that_failed_before_newzone_and_one_left_unclosed_still_pair_in_order(self):
        capture = self.capture()
        records = [HEADER, self.record(1, "0x5089", "aa"), self.record(2, "0x5089", "aa"),
                   self.record(3, "0x7dfc", "bb"), self.record(4, "0x1795", "cc"),
                   {"t": 5, "kind": "zone_left", "entry": 1, "reason": "failed"}, self.record(6, "0x7dfc", "ff")]
        report = self.check(capture, records)
        self.assertEqual([(s["entry"], s["missing"], s["extra"]) for s in report["sessions"]],
                         [(1, [], []), (2, [], [])])
        self.assertTrue(report["passed"])
        report = self.check(capture, records[:-1])  # the binary stopped before the second session's records
        self.assertEqual([(s["entry"], len(s["missing"])) for s in report["sessions"]], [(1, 0), (2, 1)])
        with self.assertRaisesRegex(ValueError, "no stream header"):
            self.check(capture, records[1:])

    def test_what_the_core_could_not_see_and_the_entries_it_recorded_decide(self):
        session = lambda t, kind, direction: {"layer": "session", "t": t, "stream": "zone", "dir": direction,
                                              "client": 7, "kind": kind, "len": 6}
        capture = self.capture()
        # The server's disconnect ends what the core sees: a move after it (and its resend) is not expected.
        late = capture[:6] + [session(0.7, "session_disconnect", "s2c"), self.packet(0.8, "0x7dfc", "99")] + capture[6:]
        self.assertTrue(self.check(late, self.stream())["passed"])
        # A session request the server has not answered yet is a retry, not a new session.
        retry = capture[:1] + [session(0.05, "session_request", "c2s")] + capture[1:]
        self.assertTrue(self.check(retry, self.stream())["passed"])
        # Sessions pair by entry: swapped labels put each session's records against the other's packets.
        swapped = [dict(r, entry=3 - r["entry"]) if r.get("kind") == "zone_left" else r for r in self.stream()]
        self.assertEqual([len(s["missing"]) for s in self.check(capture, swapped)["sessions"]], [4, 1])
        # A record with no captured packet is listed, not failed; one whose opcode the header leaves out is ignored.
        extra = self.stream()
        extra[5:5] = [self.record(13, "0x7dfc", "12", "move"), self.record(13, "0x9999", "12", "other")]
        report = self.check(capture, extra)
        self.assertTrue(report["passed"])
        self.assertEqual(report["sessions"][0]["extra"], [{"t": 13, "op": "0x7dfc", "kind": "move"}])


class Wrapper(unittest.TestCase):
    """core/session.sh, its paths moved into a temporary folder and the namespace stubbed."""

    def run_wrapper(self, tmp: Path, interfaces="lo:", route="", client_exit=0, more=(),
                    hold='{"account": "stockcap", "password": "0a1b2c3d4e5f"}'):
        script = core.SESSION_SCRIPT.read_text()
        for path, here in (("/core/client", tmp / "client"), ("/hold.json", tmp / "hold.json"),
                           ("/tmp/exit", tmp / "exit"), ("E=/out", f"E={tmp / 'out'}")):
            script = script.replace(path, str(here))
        stub = '''
cat(){ case "$1" in /proc/*) ;; *) command cat "$@" ;; esac; }
tail(){
  case "$3" in
    /proc/net/dev) printf '%s\\n' "$INTERFACES" ;;
    /proc/net/route) printf '%s' "$IPV4_ROUTE" ;;
  esac
}
'''
        (tmp / "out").mkdir()
        (tmp / "hold.json").write_text(hold)
        (tmp / "client").write_text(f'#!/bin/sh\necho "ran $* pw 0a1b2c3d4e5f 5e6f7a8b"\nexit {client_exit}\n')
        (tmp / "client").chmod(0o755)
        env = dict(os.environ, INTERFACES=interfaces, IPV4_ROUTE=route)
        return subprocess.run(["sh", "-c", stub + script, "sh", "127.0.0.1:5999", *more], env=env).returncode

    def test_a_namespace_with_more_than_loopback_is_refused_before_the_binary(self):
        for interfaces, route in (("lo:\neth0:", ""), ("lo:", "default route")):
            with self.subTest(interfaces=interfaces, route=route), tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(self.run_wrapper(Path(tmp), interfaces, route), 3)
                self.assertNotIn("ran", (Path(tmp) / "out/client.log").read_text())
                self.assertEqual((Path(tmp) / "out/exit.txt").read_text(), "3\n")

    def test_the_binary_runs_with_the_contracts_arguments_its_code_kept_and_the_password_scrubbed(self):
        for code in (0, 11):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(self.run_wrapper(Path(tmp), client_exit=code), code)
                hold = Path(tmp) / "hold.json"
                self.assertEqual((Path(tmp) / "out/client.log").read_text(),
                                 f"ran --hold {hold} --login 127.0.0.1:5999 --events {Path(tmp) / 'out'}/events.jsonl"
                                 f" --stream {Path(tmp) / 'out'}/stream.jsonl pw [REDACTED] 5e6f7a8b\n")
                self.assertEqual((Path(tmp) / "out/exit.txt").read_text(), f"{code}\n")

    def test_l1_arguments_reach_the_binary_and_both_follow_passwords_are_scrubbed(self):
        with tempfile.TemporaryDirectory() as tmp:
            hold = '{"account": "a", "password": "0a1b2c3d4e5f", "second": {"account": "b", "password": "5e6f7a8b"}}'
            self.assertEqual(self.run_wrapper(Path(tmp), more=("--install", "/eq", "--script", "follow"), hold=hold), 0)
            self.assertTrue((Path(tmp) / "out/client.log").read_text().endswith(
                "stream.jsonl --install /eq --script follow pw [REDACTED] [REDACTED]\n"))


if __name__ == "__main__":
    unittest.main()
