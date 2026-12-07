"""The movement comparison (central-00d6.4.7): core-diff against the real client's L1 references."""
import contextlib
import io
import json
import math
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import core  # noqa: E402
import host  # noqa: E402
import movement as M  # noqa: E402

SAY_BODY = b"Clientab\0\0" + bytes(8) + b"Hi\0" + bytes(4) + b"\x01\x02\x03\x04"


def body(x, y, heading=0, anim=0, dx=0.0, dy=0.0, dheading=0, z=3.7519984) -> str:
    b = bytearray(46)
    struct.pack_into("<f", b, 10, dx)
    struct.pack_into("<I", b, 14, heading)
    struct.pack_into("<ffff", b, 18, x, 0.0, z, y)
    struct.pack_into("<I", b, 34, anim)
    struct.pack_into("<f", b, 38, dy)
    struct.pack_into("<I", b, 42, dheading & 0x3ff)
    return b.hex()


def l1_run(steady=0.64, stop_2=True, say=SAY_BODY, lag=0.3, toggle=True):
    """(transcript rows, inputs): a say, a run toggle, a Left turn of 250, a walk north and a camp."""
    rows, inputs = [], []

    def update(t, y=0.0, dy=0.0, heading=0, **fields):  # y and dy along the heading
        a = heading / 2048 * 2 * math.pi
        rows.append({"layer": "app", "t": t, "stream": "zone", "dir": "c2s", "client": 3, "reliable": False,
                     "opcode": M.UPDATE, "len": 46, "body": body(math.sin(a) * y, math.cos(a) * y, heading=heading,
                                                                 dx=math.sin(a) * dy, dy=math.cos(a) * dy, **fields)})

    def packet(t, opcode, data: bytes):
        rows.append({"layer": "app", "t": t, "stream": "zone", "dir": "c2s", "client": 3, "reliable": True,
                     "opcode": opcode, "len": len(data), "body": data.hex()})

    update(9.5)
    inputs.append({"t": 10.0, "kind": "command", "text": "/say Hi"})
    packet(10.2, M.SAY, say)
    update(11.0)
    if toggle:
        inputs += [{"t": 20.0, "kind": "key_down", "key": "Control_L"}, {"t": 20.01, "kind": "key_down", "key": "r"},
                   {"t": 20.3, "kind": "key_up", "key": "r"}, {"t": 20.31, "kind": "key_up", "key": "Control_L"}]
        packet(20.2, M.RUN_MODE, bytes(4))
        update(21.0)
    inputs += [{"t": 30.0, "kind": "key_down", "key": "Left"}, {"t": 30.7, "kind": "key_up", "key": "Left"}]
    update(30.3, heading=20, dheading=60)
    update(30.6, heading=220, dheading=200)
    update(30.9, heading=250)
    inputs += [{"t": 40.0, "kind": "key_down", "key": "Up"}, {"t": 42.0, "kind": "key_up", "key": "Up"}]
    update(40.0 + lag, y=0.2, heading=250, anim=12, dy=0.24)
    update(41.0, y=6.0, heading=250, anim=12, dy=steady)
    update(41.9, y=17.0, heading=250, anim=12, dy=steady)
    update(42.2, y=19.0, heading=250, dy=0.4)
    if stop_2:
        update(42.6, y=19.5, heading=250, dy=0.01)
    update(43.6, y=19.5, heading=250)
    inputs.append({"t": 50.0, "kind": "command", "text": "/camp"})
    update(50.5, y=19.5, heading=250)
    return rows, inputs


def figures(**more):
    return M.figures(*l1_run(**more))


def own_records(rows):
    return [{"t": r["t"], "kind": "own", "id": 1, **M.decode(r["body"])} for r in rows if r["opcode"] == M.UPDATE]


def write_l1(directory: Path, rows, inputs, mode="l1") -> Path:
    directory.mkdir(parents=True)
    (directory / "transcript.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (directory / "inputs.jsonl").write_text("".join(json.dumps(i) + "\n" for i in inputs))
    (directory / "manifest.json").write_text(json.dumps({"server_kind": "native", "status": "PASS", "stock_mode": mode}))
    return directory / "transcript.jsonl"


class Figures(unittest.TestCase):
    def test_steps_are_cut_by_the_inputs_and_named_in_order(self):
        found = figures()
        self.assertEqual(list(found["steps"]), ["/say Hi 1", "toggle 1", "Left 1", "Up 1", "/camp 1"])
        walk = found["steps"]["Up 1"]
        self.assertEqual((walk["updates"], walk["moving_lag"], walk["anims"], walk["steady"], walk["held_last"]),
                         (6, 0.3, "12", 0.64, 0.64))
        self.assertEqual((walk["stop_1_lag"], walk["stop_1_anim"], walk["stop_1_delta"]), (0.2, "0", 0.4))
        self.assertEqual((walk["stop_gap"], walk["stop_2_anim"], walk["stop_2_delta"]), (0.4, "0", 0.01))
        self.assertEqual((walk["distance"], walk["bearing"], walk["turned"], walk["z_rest"]), (19.5, 0, 0, "3.7519984"))
        self.assertEqual((walk["held_min"], walk["steady_gap_min"], walk["steady_gap_max"]), (0.64, 0.9, 0.9))
        self.assertNotIn("rest_gap_min", walk)  # one update at rest: no heartbeat gap
        turn = found["steps"]["Left 1"]
        self.assertEqual((turn["turned"], turn["dheadings"], turn["distance"]), (250, "60,200", 0.0))
        self.assertEqual(found["steps"]["toggle 1"]["run_modes"], "00000000")
        self.assertEqual(found["steps"]["/say Hi 1"]["say_lag"], 0.2)
        self.assertEqual(found["says"], {"/say Hi 1": [SAY_BODY.hex()]})

    def test_a_turn_through_north_is_counted_the_short_way(self):
        rows, inputs = l1_run()
        for r in rows:
            if r["opcode"] == M.UPDATE and 30 < r["t"] < 31:
                fields = M.decode(r["body"])
                r["body"] = body(0.0, 0.0, heading=(fields["heading"] - 100) % 2048, dheading=fields["dheading"])
        rows[0]["body"] = body(0.0, 0.0, heading=1948)  # before the turn: 100 west of north
        rows[2]["body"] = body(0.0, 0.0, heading=1948)
        rows[4]["body"] = body(0.0, 0.0, heading=1948)
        self.assertEqual(M.figures(rows, inputs)["steps"]["Left 1"]["turned"], 250)


class Differences(unittest.TestCase):
    def compare(self, run, *refs):
        return M.movement_differences(run, list(refs) or [figures(), figures(steady=0.6400001)])

    def test_each_reference_passes_against_ranges_that_include_it(self):
        refs = [figures(lag=0.3), figures(lag=0.45)]
        for ref in refs:
            self.assertEqual(self.compare(ref, *refs), ([], []))

    def test_a_run_that_walks_differently_fails_with_a_named_row(self):
        found, _ = self.compare(figures(steady=0.7))
        self.assertEqual({(d["group"], d["kind"]) for d in found},
                         {("Up 1", "steady"), ("Up 1", "held_min"), ("Up 1", "held_last")})
        self.assertEqual(found[0]["native"], [0.64, 0.64])
        self.assertEqual(self.compare(figures(lag=0.34))[0], [])  # one frame of slack on times
        late, _ = self.compare(figures(lag=0.36))
        self.assertEqual([(d["group"], d["kind"], d["native"], d["rust"]) for d in late],
                         [("Up 1", "first_lag", [0.25, 0.35], 0.36), ("Up 1", "moving_lag", [0.25, 0.35], 0.36)])

    def test_a_missing_figure_and_different_steps_are_named(self):
        found, _ = self.compare(figures(stop_2=False))  # the next update at rest stands in for the second stop packet
        self.assertEqual([(d["kind"], d["rust"]) for d in found],
                         [("updates", 5), ("gap_max", 1.4), ("stop_gap", 1.4), ("stop_2_delta", 0.0)])
        missing = figures()
        del missing["steps"]["Up 1"]["stop_2_delta"]
        self.assertEqual([(d["kind"], d["native"], d["rust"]) for d in self.compare(missing)[0]],
                         [("stop_2_delta", [0.01, 0.01], None)])
        found, _ = self.compare(figures(toggle=False))
        self.assertEqual(found[0]["kind"], "steps")
        self.assertEqual(found[0]["native"], ["/say Hi 1", "toggle 1", "Left 1", "Up 1", "/camp 1"])
        self.assertEqual(found[0]["rust"], ["/say Hi 1", "Left 1", "Up 1", "/camp 1"])
        extra = figures()
        extra["steps"]["Up 1"]["dheadings"] = "60"
        self.assertEqual([(d["kind"], d["native"]) for d in self.compare(extra)[0]], [("dheadings", None)])

    def test_say_bytes_the_references_disagree_on_are_listed_not_compared(self):
        varied = SAY_BODY[:-1] + b"\x09"
        refs = [figures(), figures(say=varied)]
        found, varying = self.compare(figures(say=SAY_BODY[:-1] + b"\x07"), *refs)
        self.assertEqual(found, [])
        self.assertEqual([(v["group"], v["bytes"]) for v in varying], [("/say Hi 1", [[28, 28]])])
        found, _ = self.compare(figures(say=b"Clientcd" + SAY_BODY[8:]), *refs)
        self.assertEqual([(d["kind"], d["bytes"]) for d in found], [("bytes", [[6, 7]])])
        found, _ = self.compare(figures(say=SAY_BODY + bytes(2)), *refs)
        self.assertEqual([(d["kind"], d["native"], d["rust"]) for d in found], [("length", [29], 31)])


class Changed:
    """A walk changed update by update, against two unchanged references."""

    def walk(self, change) -> list[dict]:
        rows, inputs = l1_run()
        for r in rows:
            if r["opcode"] == M.UPDATE:
                fields = M.decode(r["body"])
                change(r, fields)
                r["body"] = body(**{k: fields[k] for k in ("x", "y", "heading", "anim", "dx", "dy", "dheading", "z")})
        return M.movement_differences(M.figures(rows, inputs), [figures(), figures()])[0]

    def kinds(self, change) -> set:
        return {(d["group"], d["kind"]) for d in self.walk(change)}


class Round1(Changed, unittest.TestCase):
    """What summaries alone let through (PR #126 round 1): each change of a walk that matches the references in
    largest speed, gap bounds and last Z still fails."""

    def test_the_wrong_way_with_the_same_heading_fails_on_bearing(self):
        self.assertIn(("Up 1", "bearing"), self.kinds(lambda r, u: u.update(x=-u["x"], dx=-u["dx"])))

    def test_a_slow_update_a_still_anim_and_a_late_packet_while_held_fail(self):
        def slow(r, u):
            if r["t"] == 41.0:
                u["dy"] = 0.32
        self.assertIn(("Up 1", "held_min"), self.kinds(slow))
        self.assertIn(("Up 1", "anims"), self.kinds(lambda r, u: u.update(anim=0) if r["t"] == 41.0 else None))

        def late(r, u):
            if r["t"] == 41.0:
                r["t"] = 41.4
        self.assertIn(("Up 1", "steady_gap_max"), {(d["group"], d["kind"]) for d in self.walk(late)} | set())

    def test_every_z_at_rest_must_be_one_a_reference_has_there(self):
        self.assertIn(("Up 1", "z_rest"), self.kinds(lambda r, u: u.update(z=0.0) if r["t"] == 43.6 else None))
        self.assertEqual(self.kinds(lambda r, u: None), set())

    def test_a_second_run_mode_and_drift_while_turning_fail(self):
        rows, inputs = l1_run()
        mode = next(r for r in rows if r["opcode"] == M.RUN_MODE)
        rows.append({**mode, "t": mode["t"] + 0.05})
        rows.sort(key=lambda r: r["t"])
        found, _ = M.movement_differences(M.figures(rows, inputs), [figures(), figures()])
        self.assertEqual([(d["kind"], d["rust"]) for d in found], [("run_modes", "00000000,00000000")])
        drift = self.kinds(lambda r, u: u.update(x=0.4) if 30 < r["t"] < 31 else None)
        self.assertIn(("Left 1", "distance"), drift)  # the references did not move: no slack

    def test_a_varying_byte_frees_its_whole_word(self):
        refs = [figures(), figures(say=SAY_BODY[:25] + b"\x09" + SAY_BODY[26:])]  # byte 25 of the word 24-27
        found, varying = M.movement_differences(figures(say=SAY_BODY[:24] + bytes(4) + SAY_BODY[28:]), refs)
        self.assertEqual((found, [v["bytes"] for v in varying]), ([], [[[24, 27]]]))


class Round2(Changed, unittest.TestCase):
    """PR #126 round 2: a walk turned as a whole, a late update just under full speed, and a later anim."""

    def test_a_walk_facing_another_way_fails_on_heading(self):
        self.assertIn(("/say Hi 1", "heading"), self.kinds(lambda r, u: u.update(heading=(u["heading"] + 512) % 2048)))

    def test_cadence_counts_updates_within_one_percent_of_full_speed(self):
        rows, inputs = l1_run(steady=0.64)
        rows[[r["t"] for r in rows].index(41.9)]["body"] = body(0.0, 17.0, heading=0, anim=12, dy=0.635)
        walk = M.figures(rows, inputs)["steps"]["Up 1"]
        self.assertEqual((walk["steady"], walk["steady_gap_min"], walk["steady_gap_max"]), (0.64, 0.9, 0.9))

    def test_an_anim_after_the_key_up_fails(self):
        self.assertIn(("Up 1", "after_anims"), self.kinds(lambda r, u: u.update(anim=27) if r["t"] == 43.6 else None))


class Own(unittest.TestCase):
    def test_own_records_equal_the_updates_one_to_one_as_f32(self):
        rows, _ = l1_run()
        records = own_records(rows)
        for r in records:
            r["dy"] = float(f"{r['dy']:.7g}")  # what a JSON writer of f32 prints
        self.assertEqual(M.own_check([{"kind": "stream"}] + records, rows), [])
        records[3]["anim"] = 27
        records[4]["y"] += 0.01
        found = M.own_check(records, rows)
        self.assertEqual([(d["update"], list(d["rust"])) for d in found], [(4, ["anim"]), (5, ["y"])])
        found = M.own_check(own_records(rows)[:-1], rows)
        self.assertEqual([(d["native"], d["rust"], d["update"]) for d in found], [(len(records), len(records) - 1,
                                                                                 len(records))])
        self.assertEqual(M.own_check([{**own_records(rows)[0], "heading": None}], rows[:1]), [
            {"phase": "movement", "group": "own", "opcode": M.UPDATE, "kind": "own", "native": {"heading": 0},
             "rust": {"heading": None}, "update": 1, "t": 9.5}])


class CoreDiff(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.refs = self.tmp / "references-l1"
        for name, lag in (("a", 0.3), ("b", 0.45)):
            write_l1(self.refs / name, *l1_run(lag=lag))
        self.listed = self.tmp / "listed.json"
        self.listed.write_text("[]")

    def run_diff(self, transcript, *more):
        out = self.tmp / "out"
        argv = ["core-diff", str(transcript), "--references", str(self.refs), "--differences", str(self.listed),
                "--output", str(out), *more]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as stderr:
            code = host.main(argv)
        return code, out, stderr.getvalue()

    def test_l1_references_get_the_movement_comparison_and_each_passes(self):
        for name in ("a", "b"):
            code, out, _ = self.run_diff(self.refs / name / "transcript.jsonl")
            self.assertEqual(code, host.EXIT_PASS)
            report = json.loads((out / "core-diff.json").read_text())
            self.assertEqual((report["steps"][-1], report["own_checked"]), ("/camp 1", False))
            self.assertIn("L1 references", (out / "core-diff.md").read_text())
            self.assertIn("own records: not checked", (out / "core-diff.md").read_text())

    def test_a_core_run_that_walks_differently_fails_unless_listed_and_its_own_records_are_checked(self):
        rows, inputs = l1_run(steady=0.7)
        run = write_l1(self.tmp / "run", rows, inputs)
        stream = self.tmp / "stream.jsonl"
        stream.write_text("".join(json.dumps(r) + "\n" for r in own_records(rows)))
        code, out, _ = self.run_diff(run, "--stream", str(stream))
        self.assertEqual(code, host.EXIT_FAIL)
        report = json.loads((out / "core-diff.json").read_text())
        self.assertEqual({(d["group"], d["kind"], d["verdict"]) for d in report["differences"]},
                         {("Up 1", kind, "UNLISTED") for kind in ("steady", "held_min", "held_last")})
        self.assertTrue(report["own_checked"])
        self.listed.write_text(json.dumps([{"phases": ["movement"], "group": "Up 1", "opcode": M.UPDATE, "kind": kind,
                                            "rule": "range", "range": [0.6, 0.71], "reason": "r"}
                                           for kind in ("steady", "held_min", "held_last")]))
        self.assertEqual(self.run_diff(run, "--stream", str(stream))[0], host.EXIT_PASS)
        stream.write_text("")
        self.assertEqual(self.run_diff(run, "--stream", str(stream))[0], host.EXIT_FAIL)
        self.listed.write_text(json.dumps([{"phases": ["movement"], "group": "own", "opcode": M.UPDATE, "kind": "own",
                                            "rule": "ignored", "reason": "r"}]))
        self.assertIn("kind must be one of", self.run_diff(run, "--stream", str(stream))[2])  # own is never listed

    def test_the_inputs_mode_and_differences_file_are_checked(self):
        (self.tmp / "bare").mkdir()
        (self.tmp / "bare/transcript.jsonl").write_text("")
        self.assertIn("inputs.jsonl", self.run_diff(self.tmp / "bare/transcript.jsonl")[2])
        write_l1(self.refs / "c", *l1_run(), mode="l0")
        self.assertIn("passing native l1", self.run_diff(self.refs / "a/transcript.jsonl")[2])
        self.listed.write_text(json.dumps([{"phases": ["gameplay"], "group": "g", "opcode": "o", "kind": "count",
                                            "rule": "ignored", "reason": "r"}]))
        code, _, error = self.run_diff(self.refs / "a/transcript.jsonl")
        self.assertEqual(code, host.EXIT_USAGE)
        self.assertIn("phases", error)

    def test_stream_goes_with_l1_references_only(self):
        l0 = self.tmp / "references-l0/a"
        l0.mkdir(parents=True)
        (l0 / "manifest.json").write_text(json.dumps({"stock_mode": "l0"}))
        self.refs = self.tmp / "references-l0"
        code, _, error = self.run_diff(l0 / "transcript.jsonl", "--stream", "x")
        self.assertEqual((code, "--stream goes with l1" in error), (host.EXIT_USAGE, True))
        self.assertEqual(core.stock_mode(self.tmp / "references-l1"), "l1")


if __name__ == "__main__":
    unittest.main()
