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


STOP_2 = round(0.4 * 0.625 ** 8, 4)  # the walk's second stop packet, on the decay from 0.4


def l1_run(steady=0.64, stop_2=True, say=SAY_BODY, lag=0.3, toggle=True, period=1.02):
    """(transcript rows, inputs): a say, a run toggle, a Left turn of 250, a walk along it and a camp, as the real
    client sends them: heartbeats every ``period`` from 9.5 s carrying the current pose, skipped near an event, and
    events for the turn (30.3, 30.6, 30.9), the walk's first moving update (40 + ``lag``) and its two stop packets
    (42.2, 42.55)."""
    rows, inputs = [], []

    def update(t, y=0.0, dy=0.0, heading=0, **fields):  # y and dy along the heading
        a = heading / 2048 * 2 * math.pi
        rows.append({"layer": "app", "t": t, "stream": "zone", "dir": "c2s", "client": 3, "reliable": False,
                     "opcode": M.UPDATE, "len": 46, "body": body(math.sin(a) * y, math.cos(a) * y, heading=heading,
                                                                 dx=math.sin(a) * dy, dy=math.cos(a) * dy, **fields)})

    def packet(t, opcode, data: bytes):
        rows.append({"layer": "app", "t": t, "stream": "zone", "dir": "c2s", "client": 3, "reliable": True,
                     "opcode": opcode, "len": len(data), "body": data.hex()})

    events = [(30.3, dict(heading=20, dheading=60)), (30.6, dict(heading=220, dheading=200)),
              (30.9, dict(heading=250)), (40.0 + lag, dict(y=0.2, heading=250, anim=12, dy=0.24)),
              (42.2, dict(y=19.0, heading=250, dy=0.4))]
    if stop_2:
        events.append((42.55, dict(y=19.5, heading=250, dy=STOP_2)))

    def pose(t):  # a heartbeat's fields at t
        if t < 30.3:
            return {}
        if t < 40.0 + lag:
            return dict(heading=250)
        if t <= 42.0:
            return dict(y=round(0.2 + 12.8 * (t - 40.0 - lag), 3), heading=250, anim=12, dy=steady)
        return dict(y=19.5, heading=250)

    for n in range(42):
        slot = round(9.5 + period * n, 4)
        if not any(slot - 0.25 <= t <= slot + 0.15 for t, _ in events):
            update(slot, **pose(slot))
    for t, fields in events:
        update(t, **fields)
    inputs.append({"t": 10.0, "kind": "command", "text": "/say Hi"})
    packet(10.2, M.SAY, say)
    if toggle:
        inputs += [{"t": 20.0, "kind": "key_down", "key": "Control_L"}, {"t": 20.01, "kind": "key_down", "key": "r"},
                   {"t": 20.3, "kind": "key_up", "key": "r"}, {"t": 20.31, "kind": "key_up", "key": "Control_L"}]
        packet(20.2, M.RUN_MODE, bytes(4))
    inputs += [{"t": 30.0, "kind": "key_down", "key": "Left"}, {"t": 30.7, "kind": "key_up", "key": "Left"},
               {"t": 40.0, "kind": "key_down", "key": "Up"}, {"t": 42.0, "kind": "key_up", "key": "Up"},
               {"t": 50.0, "kind": "command", "text": "/camp"}]
    rows.sort(key=lambda r: r["t"])
    return rows, inputs


def speed_of(u: dict) -> float:
    return math.hypot(u["dx"], u["dy"])


def figures(**more):
    return M.figures(*l1_run(**more))


def own_records(rows):
    return [{"t": r["t"], "kind": "own", "id": 1, **M.decode(r["body"])} for r in rows if r.get("opcode") == M.UPDATE]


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
        self.assertEqual((walk["events"], walk["moving_lag"], walk["anims"], walk["steady"], walk["held_last"]),
                         (4, 0.3, "12", 0.64, 0.64))  # events: 40.1, 40.3, 42.2, 42.55; the rest are beats
        self.assertEqual((walk["stop_1_lag"], walk["stop_1_anim"], walk["stop_1_delta"]), (0.2, "0", 0.4))
        self.assertEqual(walk["stop_2_anim"], "0")
        self.assertEqual((walk["distance"], walk["bearing"], walk["turned"], walk["z_rest"]), (19.5, 0, 0, "3.7519984"))
        self.assertFalse({"gap_min", "first_lag", "stop_gap", "stop_2_delta", "held_min"} & set(walk))  # cadence's
        turn = found["steps"]["Left 1"]
        self.assertEqual((turn["turned"], turn["dheadings"], turn["distance"]), (250, "60,200", 0.0))
        self.assertEqual(found["steps"]["toggle 1"]["run_modes"], "00000000")
        self.assertEqual(found["steps"]["/say Hi 1"]["say_lag"], 0.2)
        self.assertEqual(found["says"], {"/say Hi 1": [SAY_BODY.hex()]})

    def test_a_turn_through_north_is_counted_the_short_way(self):
        rows, inputs = l1_run()
        for r in rows:
            if r["opcode"] == M.UPDATE and 30 < r["t"] < 40:
                fields = M.decode(r["body"])
                r["body"] = body(0.0, 0.0, heading=(fields["heading"] - 100) % 2048, dheading=fields["dheading"])
        for r in rows:  # before the turn: 100 west of north
            if r["opcode"] == M.UPDATE and r["t"] < 30:
                r["body"] = body(0.0, 0.0, heading=1948)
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
        self.assertEqual({(d["group"], d["kind"]) for d in found}, {("Up 1", "steady"), ("Up 1", "held_last")})
        self.assertEqual(found[0]["native"], [0.64, 0.64])
        self.assertEqual(self.compare(figures(lag=0.34))[0], [])  # one frame of slack on times
        late, _ = self.compare(figures(lag=0.36))
        self.assertEqual([(d["group"], d["kind"], d["native"], d["rust"]) for d in late],
                         [("Up 1", "moving_lag", [0.25, 0.35], 0.36)])

    def test_a_missing_figure_and_different_steps_are_named(self):
        missing = figures()
        del missing["steps"]["Up 1"]["stop_2_anim"]
        self.assertEqual([(d["kind"], d["native"], d["rust"]) for d in self.compare(missing)[0]],
                         [("stop_2_anim", ["0", "0"], None)])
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

    @staticmethod
    def rules(change) -> set:
        """The cadence rows of the walk with ``change`` applied to its update rows (and their list)."""
        rows, inputs = l1_run()
        change(rows)
        rows.sort(key=lambda r: r["t"])
        return {(d["group"], d["kind"]) for d in M.cadence(rows, inputs)}

    @staticmethod
    def at(rows, t):
        return next(r for r in rows if r["opcode"] == M.UPDATE and r["t"] == t)


class Round1(Changed, unittest.TestCase):
    """What summaries alone let through (PR #126 round 1): each change of a walk that matches the references in
    largest speed, gap bounds and last Z still fails."""

    def test_the_wrong_way_with_the_same_heading_fails_on_bearing(self):
        self.assertIn(("Up 1", "bearing"), self.kinds(lambda r, u: u.update(x=-u["x"], dx=-u["dx"])))

    def test_a_slow_update_a_still_anim_and_a_late_packet_while_held_fail(self):
        def slow(rows):  # the held heartbeat at 41.12, half its speed
            self.at(rows, 41.12)["body"] = body(0.0, 10.6, heading=0, anim=12, dy=0.32)
        self.assertEqual(self.rules(slow), {("Up 1", "ramp")})
        self.assertIn(("Up 1", "anims"), self.kinds(lambda r, u: u.update(anim=0) if r["t"] == 41.12 else None))

        def late(rows):
            self.at(rows, 41.12)["t"] = 41.52
        self.assertIn(("Up 1", "beat_gap"), self.rules(late))

    def test_every_z_at_rest_must_be_one_a_reference_has_there(self):
        self.assertIn(("Up 1", "z_rest"), self.kinds(lambda r, u: u.update(z=0.0) if r["t"] == 43.16 else None))
        self.assertEqual(self.kinds(lambda r, u: None), set())

    def test_a_second_run_mode_and_drift_while_turning_fail(self):
        rows, inputs = l1_run()
        mode = next(r for r in rows if r["opcode"] == M.RUN_MODE)
        rows.append({**mode, "t": mode["t"] + 0.05})
        rows.sort(key=lambda r: r["t"])
        found, _ = M.movement_differences(M.figures(rows, inputs), [figures(), figures()])
        self.assertEqual([(d["kind"], d["rust"]) for d in found], [("run_modes", "00000000,00000000")])
        drift = self.kinds(lambda r, u: u.update(x=u["x"] + 0.4) if 30 < r["t"] < 40 else None)
        self.assertIn(("Left 1", "distance"), drift)  # the references did not move: no slack

    def test_a_varying_byte_frees_its_whole_word(self):
        refs = [figures(), figures(say=SAY_BODY[:25] + b"\x09" + SAY_BODY[26:])]  # byte 25 of the word 24-27
        found, varying = M.movement_differences(figures(say=SAY_BODY[:24] + bytes(4) + SAY_BODY[28:]), refs)
        self.assertEqual((found, [v["bytes"] for v in varying]), ([], [[[24, 27]]]))


class Round2(Changed, unittest.TestCase):
    """PR #126 round 2: a walk turned as a whole, a late update just under full speed, and a later anim."""

    def test_a_walk_facing_another_way_fails_on_heading(self):
        self.assertIn(("/say Hi 1", "heading"), self.kinds(lambda r, u: u.update(heading=(u["heading"] + 512) % 2048)))

    def test_an_anim_after_the_key_up_fails(self):
        self.assertIn(("Up 1", "after_anims"), self.kinds(lambda r, u: u.update(anim=27) if r["t"] == 43.16 else None))


class Cadence(Changed, unittest.TestCase):
    """central-00d6.4.8: the real client's heartbeat and event rules, on the run itself."""

    def test_a_run_on_the_real_clients_cadence_passes(self):
        for change in (dict(), dict(lag=0.45), dict(period=0.98), dict(period=1.06), dict(stop_2=False)):
            with self.subTest(change=change):
                self.assertEqual(M.cadence(*l1_run(**change)), [])

    def test_a_beat_off_its_cadence_fails(self):
        self.assertEqual(self.rules(lambda rows: rows.remove(self.at(rows, 44.18))), {("Up 1", "skip")})
        self.assertEqual(self.rules(lambda rows: rows.remove(self.at(rows, 49.28))), {("Up 1", "skip")})  # before /camp
        held_gap = self.rules(lambda rows: self.at(rows, 41.12).update(t=41.42))  # a 1.3 s gap while held
        self.assertIn(("Up 1", "beat_gap"), held_gap)
        extra = self.rules(lambda rows: rows.append({**self.at(rows, 45.2), "t": 45.3}))  # 100 ms after a beat
        self.assertEqual(extra, {("Up 1", "gap_floor"), ("Up 1", "beat_gap")})
        self.assertIn("beat_gap", {d["kind"] for d in M.cadence(*l1_run(period=1.25))})

    def test_a_beat_just_after_an_event_fails(self):
        rows, _ = l1_run()
        still = [r for r in rows if r["opcode"] == M.UPDATE][0]
        times = (0.0, 1.02, 2.04, 2.3, 2.65, 2.92, 3.06, 4.08)  # Up held from 2.0: events 2.3, 2.65, 2.92; beat 3.06
        found = M.cadence([{**still, "t": t} for t in times],
                          [{"t": 2.0, "kind": "key_down", "key": "Up"}, {"t": 4.5, "kind": "key_up", "key": "Up"},
                           {"t": 5.0, "kind": "command", "text": "/camp"}])
        self.assertEqual([(d["kind"], d["t"], d["rust"]) for d in found], [("beat_after_event", 3.06, 0.14)])

    def test_updates_too_close_together_fail(self):
        self.assertEqual(self.rules(lambda rows: rows.append({**self.at(rows, 40.3), "t": 40.4})),
                         {("Up 1", "gap_floor"), ("Up 1", "event_order")})

    def test_a_toggle_explains_one_event_across_its_keys(self):
        two = self.rules(lambda rows: rows.append({**self.at(rows, 20.72), "t": 20.45}))  # r down, then Control_L up
        self.assertEqual(two, {("toggle 1", "event_count")})

    def test_a_command_explains_one_event(self):
        self.assertEqual(self.rules(lambda rows: None), set())  # /say at 10.0 explains the update at 10.52
        second = self.rules(lambda rows: rows.append({**self.at(rows, 9.5), "t": 10.25}))
        self.assertEqual(second, {("/say Hi 1", "event_count")})

    def test_the_second_stop_packet_is_the_follow_up_or_a_beat_and_on_the_decay(self):
        self.assertEqual(self.rules(lambda rows: self.at(rows, 42.55).update(t=42.65)), {("Up 1", "stop_2_time")})
        self.assertEqual(self.rules(lambda rows: self.at(rows, 42.55).update(t=42.35)), {("Up 1", "stop_2_time")})
        self.assertEqual(self.rules(lambda rows: self.at(rows, 42.55).update(t=42.75)), {("Up 1", "beat_gap")})
        off = self.rules(lambda rows: self.at(rows, 42.55).update(body=body(0.0, 19.5, heading=0, dy=0.05)))
        self.assertEqual(off, {("Up 1", "stop_decay")})
        rising = self.rules(lambda rows: self.at(rows, 42.55).update(body=body(0.0, 19.5, heading=0, dy=0.5)))
        self.assertEqual(rising, {("Up 1", "stop_decay")})
        third = self.rules(lambda rows: rows.append({**self.at(rows, 42.55), "t": 42.9}))  # stop 2 again, 0.35 s later
        self.assertEqual(third, {("Up 1", "stop_decay")})

        def slow_third(rows):  # a third stop packet just under the second, off its decay (Sol's round 2)
            u = M.decode(self.at(rows, 42.55)["body"])
            rows.append({**self.at(rows, 42.55), "t": 42.9,
                         "body": body(u["x"], u["y"], heading=u["heading"], dx=u["dx"] * 0.99, dy=u["dy"] * 0.99)})
        self.assertEqual(self.rules(slow_third), {("Up 1", "stop_decay")})

        def tap(rows, second=STOP_2):  # nothing moving while held, the first moving update late (Sol's round 3)
            for r in [r for r in rows if 40.0 < r["t"] <= 42.0]:
                rows.remove(r)
            late = M.decode(self.at(rows, 42.2)["body"])
            self.at(rows, 42.2)["body"] = body(late["x"], late["y"], heading=late["heading"], anim=12,
                                                dx=late["dx"] * 1.6, dy=late["dy"] * 1.6)  # 0.64, still walking
            u = M.decode(self.at(rows, 42.55)["body"])
            scale = second / speed_of(u)
            self.at(rows, 42.55)["body"] = body(u["x"], u["y"], heading=u["heading"], dx=u["dx"] * scale,
                                                dy=u["dy"] * scale)
        self.assertEqual(self.rules(lambda rows: tap(rows, 0.4)), {("Up 1", "skip")})  # 0.64 × 0.625: on the decay
        self.assertEqual(self.rules(lambda rows: tap(rows, 0.6)), {("Up 1", "skip"), ("Up 1", "stop_decay")})
        self.assertEqual(M.cadence([r for r in l1_run()[0] if r["t"] > 50], l1_run()[1]), [])  # none before /camp

    def test_the_ramp_rises_on_its_curve_until_a_wall(self):
        def slowing(rows):  # held speeds 0.24, then 0.16 while moving on
            r = self.at(rows, 41.12)
            u = M.decode(r["body"])
            r["body"] = body(u["x"], u["y"], heading=u["heading"], anim=12, dx=u["dx"] / 4, dy=u["dy"] / 4)
        self.assertEqual(self.rules(slowing), {("Up 1", "ramp")})

        def wall(rows):  # the same speed, standing where the walk began: against a wall
            r, first = self.at(rows, 41.12), M.decode(self.at(rows, 40.3)["body"])
            u = M.decode(r["body"])
            r["body"] = body(first["x"], first["y"], heading=u["heading"], anim=12, dx=u["dx"] / 4, dy=u["dy"] / 4)
        self.assertEqual(self.rules(wall), set())


class StopAndEvents(Changed, unittest.TestCase):
    """central-00d6.4.10: a beat inside the release lag as stop 1, and events (not beats) counted per step."""

    @staticmethod
    def beat_first(rows, at=42.14):
        """The walk released with its next beat (``at``, on phase at 42.14) still moving, then the release event at
        42.35 (0.4, the first decay step) and the second stop packet as before."""
        rows.remove(Changed.at(rows, 42.2))
        moving = M.decode(Changed.at(rows, 41.12)["body"])
        rows.append({**Changed.at(rows, 41.12), "t": at,
                     "body": body(moving["x"], moving["y"] + 13.0, heading=moving["heading"], anim=12,
                                  dx=moving["dx"], dy=moving["dy"])})
        stop = M.decode(Changed.at(rows, 42.55)["body"])
        rows.append({**Changed.at(rows, 42.55), "t": 42.35,
                     "body": body(stop["x"], stop["y"] - 0.5, heading=stop["heading"], dx=stop["dx"] / STOP_2 * 0.4,
                                  dy=stop["dy"] / STOP_2 * 0.4)})
        rows.sort(key=lambda r: r["t"])

    def figures_of(self, change):
        rows, inputs = l1_run()
        change(rows)
        rows.sort(key=lambda r: r["t"])
        return M.figures(rows, inputs), M.movement_differences(M.figures(rows, inputs), [figures(), figures()])[0]

    def test_a_moving_beat_inside_the_release_lag_is_not_stop_1(self):
        found, differences = self.figures_of(self.beat_first)
        walk = found["steps"]["Up 1"]
        self.assertEqual(walk["stop_1_beat"], 0.14)  # its lag
        self.assertFalse({"stop_1_lag", "stop_1_anim", "stop_1_delta"} & set(walk))
        self.assertEqual((walk["stop_2_anim"], walk["after_anims"]), ("0", "0"))  # the beat's 12 is left out
        self.assertEqual([d for d in differences if d["group"] == "Up 1"], [])
        self.assertEqual(self.rules(self.beat_first), set())

    def test_a_beat_as_stop_1_is_no_later_than_the_references_releases(self):
        rows, inputs = l1_run()
        self.beat_first(rows)
        run = M.figures(rows, inputs)
        run["steps"]["Up 1"]["stop_1_beat"] = 0.26  # the references released at 0.2: 0.25 is the latest
        found = M.movement_differences(run, [figures(), figures()])[0]
        self.assertEqual([(d["kind"], d["native"], d["rust"]) for d in found], [("stop_1_lag", [0, 0.25], 0.26)])

    def test_only_a_moving_animation_makes_stop_1_a_beat(self):
        def odd(rows):
            self.beat_first(rows)
            r = self.at(rows, 42.14)
            u = M.decode(r["body"])
            r["body"] = body(u["x"], u["y"], heading=u["heading"], anim=123, dx=u["dx"], dy=u["dy"])
        found, differences = self.figures_of(odd)
        self.assertNotIn("stop_1_beat", found["steps"]["Up 1"])
        self.assertIn(("Up 1", "stop_1_anim"), {(d["group"], d["kind"]) for d in differences})

    def test_updates_after_camp_count_as_events(self):
        _, differences = self.figures_of(lambda rows: rows.extend({**self.at(rows, 51.32), "t": 51.0 + 0.021 * k}
                                                                    for k in range(3)))
        self.assertIn(("/camp 1", "events"), {(d["group"], d["kind"]) for d in differences})

    def test_a_moving_stop_1_off_the_beat_phase_is_compared(self):
        _, differences = self.figures_of(lambda rows: self.beat_first(rows, at=42.3))
        self.assertIn(("Up 1", "stop_1_anim"), {(d["group"], d["kind"]) for d in differences})

    def test_events_not_beats_are_counted(self):
        two = self.figures_of(lambda rows: rows.extend([{**self.at(rows, 9.5), "t": 10.25},
                                                        {**self.at(rows, 9.5), "t": 10.8}]))[1]
        self.assertIn(("/say Hi 1", "events"), {(d["group"], d["kind"]) for d in two})
        self.assertEqual(self.figures_of(lambda rows: rows.append({**self.at(rows, 9.5), "t": 10.25}))[1], [])


class BeatsOnly(unittest.TestCase):
    def test_a_beat_in_a_step_no_reference_has_updates_in_is_not_extra(self):
        rows, inputs = l1_run()
        inputs.insert(-1, {"t": 45.5, "kind": "command", "text": "/loc"})  # its step holds only beats (46.22, ...)
        run = M.figures(rows, inputs)
        self.assertTrue(run["steps"]["/loc 1"]["beats_only"])
        refs = [M.figures(rows, inputs) for _ in range(2)]
        for figs in refs:  # the references have nothing in the /loc step
            figs["steps"]["/loc 1"] = {"events": 0}
        self.assertEqual(M.movement_differences(run, refs)[0], [])
        run["steps"]["/loc 1"].update(run_modes="00000000", dheadings="5")  # no resting beat gives these
        self.assertEqual({d["kind"] for d in M.movement_differences(run, refs)[0]}, {"run_modes", "dheadings"})
        del run["steps"]["/loc 1"]["run_modes"], run["steps"]["/loc 1"]["dheadings"]
        run["steps"]["/loc 1"]["beats_only"] = False  # had one been an event, its figures are extra
        self.assertIn("z_rest", {d["kind"] for d in M.movement_differences(run, refs)[0]})


class Own(unittest.TestCase):
    def test_own_records_equal_the_updates_one_to_one_as_f32(self):
        rows, _ = l1_run()
        records = own_records(rows)
        for r in records:
            r["dy"] = float(f"{r['dy']:.9g}")  # what a JSON writer of f32 prints (9 digits round-trip an f32)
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
                         {("Up 1", kind, "UNLISTED") for kind in ("steady", "held_last", "ramp")})
        self.assertTrue(report["own_checked"])
        self.listed.write_text(json.dumps([{"phases": ["movement"], "group": "Up 1", "opcode": M.UPDATE, "kind": kind,
                                            "rule": "range", "range": [0.6, 0.71], "reason": "r"}
                                           for kind in ("steady", "held_last")]
                                          + [{"phases": ["movement"], "group": "Up 1", "opcode": M.UPDATE,
                                              "kind": "ramp", "rule": "ignored", "reason": "r"}]))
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
