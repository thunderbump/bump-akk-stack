"""The movement comparison for the client core's L1 (central-00d6.4.7, central-00d6.4.8, central-00d6.4.10): core-diff against ``references-l1``.

A run and each reference are cut into the same steps by their ``inputs.jsonl`` (beside each transcript, on the
capture's clock; the stock client's from stock-run --l1, the core's from core-run). A step starts at each key down of
a movement key (``Up``, ``Left``, ``Right``), each run toggle (``Control_L`` down) and each typed command, and lasts
until the next one. It is named by its key, ``toggle`` or its command text, numbered in order (``Up 3``,
``/say Hello from L1 2``). The run's steps must be the references' (``steps`` row otherwise).

Only the client's zone rows ClientUpdate, SetRunMode and ChannelMessage are read. ClientUpdate is decoded by native's
RoF2 PlayerPositionUpdateClient_Struct (bf50825 ``common/patches/rof2_structs.h:1653-1671``); its sequence is never
read. Each step gives the figures in ``figures``; each figure is checked against the values of all the references
(each reference included, so a reference compared with the others passes):

* a number must be within the references' range, widened by ``SLACK`` (one frame for times, 0.5 units for distance)
  unless it is 0 in every reference, so a figure the references agree on is exact (the steady walk and run deltas);
* a word (animations, delta headings, SetRunMode bodies in order) must be one the references have; each Z at rest
  (``SETS``) must be one some reference has at rest in that step;
* a say must have the references' length, and its bytes must equal theirs wherever they agree; a 4-byte word with a
  byte where they differ (the targeted say's two floats that change every send) is listed in the report, not
  compared;
* ``ENVELOPES`` (central-00d6.4.10): ``events``, the step's event updates as ``classify`` finds them (its beats are
  ``cadence``'s), within the references' range plus or minus one;
* a first update after a key up that still has a moving animation (``TARGET``'s) and lies on the beat phase is a
  heartbeat inside the release lag
  (central-00d6.4.10): the step's ``stop_1_*`` figures are left out (``stop_1_beat``), the release event after it
  gives ``stop_2_anim``, and the beat's animation is not in ``after_anims``; a figure no reference has is not
  reported when every update the run has in that step is a beat (``beats_only``: classed a beat, or at rest on the
  beat phase though just after a command; a beat's phase decides whether one lands in a short step) and it is one
  a resting beat gives (``BEAT_FIGURES``). ``events`` counts each update after ``/camp`` (outside cadence) too. A
  stop 1 that is a beat must still come no later than the references' latest ``stop_1_lag`` plus FRAME_S.

Where an update lands against an input depends on the client's heartbeat phase, so the gaps, the second stop packet
and the ramp are checked against the real client's cadence rules (``cadence``, central-00d6.4.8; the rules are in
its docstring), not against per-step ranges.

A figure every reference has and the run lacks is reported with ``rust`` null; one the run has and no reference
has, with ``native`` null. A say the references have and the run lacks is ``missing``, one more is ``extra``.

The own check (``own_check``), given the core's stream: its ``own`` records and the transcript's client
ClientUpdates are paired in file order, one to one, and each pair must agree field for field (floats as f32, the
heading, delta heading and animation as the wire's bit fields). An unequal pair, an ``own`` without an update and
an update without an ``own`` are each a difference of kind ``own``, which the differences file cannot list.
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import compare as C

UPDATE, RUN_MODE, SAY = "0x7dfc", "0x009f", "0x2b2d"
MOVE_KEYS = ("Up", "Left", "Right")
FRAME_S = 0.05  # one frame at 20 fps: the real client's sends follow its frame rate
SLACK = {"moving_lag": FRAME_S, "stop_1_lag": FRAME_S, "run_mode_lag": FRAME_S, "say_lag": FRAME_S, "distance": 0.5}
FIGURES = ("events", "moving_lag", "anims", "steady", "held_last", "stop_1_lag", "stop_1_anim", "stop_1_delta",
           "stop_2_anim", "after_anims", "distance", "bearing", "heading", "turned", "dheadings", "z_rest",
           "run_modes", "run_mode_lag", "say_lag")
SETS = ("z_rest",)
BEAT_FIGURES = ("after_anims", "distance", "bearing", "heading", "turned", "z_rest")  # what a resting beat gives  # each value must be one some reference has in that step
ENVELOPES = {  # figure -> (whether the run's value fits, the bound as reported), given the references' values
    "events": (lambda v, refs: min(refs) - 1 <= v <= max(refs) + 1, lambda refs: [max(0, min(refs) - 1), max(refs) + 1]),
}
# The real client's cadence (``cadence``, central-00d6.4.8, agreed with the L1 thread 2026-12-08).
PERIOD, BEAT_GAP, PHASE_S = 1.02, (0.85, 1.17), 0.15  # beats: about 1.02 s apart, drifting
SKIP_S = 0.25  # a beat this soon after another update is skipped, and the phase kept
EVENT_AFTER_INPUT, EVENT_CHAIN = 0.65, (0.15, 0.5)  # what explains an update that is not a beat
STOP_2_S = (0.20, 0.40)  # the release follow-up after the first stop packet
GAP_FLOOR_S = 0.12  # no two updates closer (the references' closest pair: 0.131 s)
ONE_EVENT = ("command", "key")  # inputs that explain at most one event each, with the run toggle's keys
TOGGLE_KEYS = ("Control_L", "r")
DECAY, DECAY_TOL, RAMP_TOL = 0.625, 0.0005, 0.005  # per frame; speeds within these of their lattice
TARGET = {27: 1.4933, 12: 0.64}  # the ramp's top speed, by animation (run, walk)
CADENCE = ("gap_floor", "event_count", "event_order", "beat_gap", "skip", "beat_after_event", "stop_2_time",
           "stop_decay", "ramp")
PHASES = ("movement",)
KINDS = ("steps", "missing", "extra", "length", "bytes") + FIGURES + CADENCE  # an own difference cannot be listed
OWN_FIELDS = ("x", "y", "z", "heading", "dx", "dy", "dz", "dheading", "anim")
FLOATS = ("x", "y", "z", "dx", "dy", "dz")


def decode(body: str) -> dict:
    """One client ClientUpdate body (46 bytes): floats as sent, heading 12 bits, animation 10, delta heading a signed
    10."""
    b = bytes.fromhex(body)
    dx, = struct.unpack_from("<f", b, 10)
    heading, = struct.unpack_from("<I", b, 14)
    x, dz, z, y = struct.unpack_from("<ffff", b, 18)
    anim, = struct.unpack_from("<I", b, 34)
    dy, = struct.unpack_from("<f", b, 38)
    dheading, = struct.unpack_from("<I", b, 42)
    return {"x": x, "y": y, "z": z, "heading": heading & 0xfff, "dx": dx, "dy": dy, "dz": dz,
            "dheading": ((dheading & 0x3ff) ^ 0x200) - 0x200, "anim": anim & 0x3ff}


def client_rows(rows: list[dict]) -> list[dict]:
    """The client's zone rows of the three opcodes, in capture order."""
    return [r for r in rows if r["layer"] == "app" and r["dir"] == "c2s" and r["stream"] == "zone"
            and r["opcode"] in (UPDATE, RUN_MODE, SAY)]


def steps(inputs: list[dict]) -> list[dict]:
    """The steps (the module docstring): ``name``, ``t`` (its input), ``end`` (the next step's input, or None) and,
    for a movement key, ``up`` (that key's next key up)."""
    out, counts = [], {}
    for i, entry in enumerate(inputs):
        if entry["kind"] == "command":
            label = entry["text"]
        elif entry["kind"] == "key_down" and entry["key"] in MOVE_KEYS:
            label = entry["key"]
        elif entry["kind"] == "key_down" and entry["key"] == "Control_L":
            label = "toggle"
        else:
            continue
        counts[label] = counts.get(label, 0) + 1
        step = {"name": f"{label} {counts[label]}", "t": entry["t"], "end": None}
        if label in MOVE_KEYS:
            step["up"] = next((e["t"] for e in inputs[i + 1:] if e["kind"] == "key_up" and e["key"] == label), None)
        if out:
            out[-1]["end"] = entry["t"]
        out.append(step)
    return out


def speed(u: dict) -> float:
    return round(math.hypot(u["dx"], u["dy"]), 4)


def at_rest(u: dict) -> bool:
    return u["anim"] == 0 and speed(u) == 0


def word(values) -> str:
    return ",".join(str(v) for v in sorted(set(values)))


def figures(rows: list[dict], inputs: list[dict]) -> dict[str, dict]:
    """step name -> figure -> value (a number or a word), plus ``says`` -> step name -> the say's body (hex)."""
    client = client_rows(rows)
    updates = [(r["t"], decode(r["body"])) for r in client if r["opcode"] == UPDATE]
    times, owner, beats = classify(updates, inputs)
    classed = set(times)  # updates after /camp are outside cadence: each counts as an event
    out, says = {}, {}
    for step in steps(inputs):
        start, end = step["t"], step["end"] if step["end"] is not None else math.inf
        inside = [(t, u) for t, u in updates if start < t <= end]
        before = [(t, u) for t, u in updates if t <= start][-1:]
        f = {"events": sum(t in owner or t not in classed for t, _ in inside)}  # beats are cadence's (.4.10)
        if inside and all(t in classed and (t not in owner or (at_rest(u) and on_phase(t, beats))) for t, u in inside):
            f["beats_only"] = True  # every update here is a beat (classed so, or at rest on the beat phase just after
            # a command): whether one lands in a short step is phase
        if inside:
            moving = [(t, u) for t, u in inside if not at_rest(u)]
            if moving:
                f["moving_lag"] = round(moving[0][0] - start, 4)
            if before:
                path = before + inside
                dx, dy = path[-1][1]["x"] - path[0][1]["x"], path[-1][1]["y"] - path[0][1]["y"]
                f["distance"] = round(math.hypot(dx, dy), 3)
                f["turned"] = sum(((b["heading"] - a["heading"] + 1024) % 2048) - 1024
                                  for (_, a), (_, b) in zip(path, path[1:]))
                if f["distance"] >= 1:  # the way it went, against the way it faced at the end (0 is straight ahead)
                    way = math.atan2(dx, dy) / (2 * math.pi) * 2048
                    f["bearing"] = round(((way - path[-1][1]["heading"] + 1024) % 2048) - 1024)
            f["heading"] = inside[-1][1]["heading"]
            turning = [u["dheading"] for _, u in inside if u["dheading"]]
            if turning:
                f["dheadings"] = word(turning)
            resting = [u["z"] for _, u in inside if at_rest(u)]
            if resting:
                f["z_rest"] = word(round(z, 7) for z in resting)
        if step.get("up") is not None:
            held = [(t, u) for t, u in inside if t <= step["up"]]
            pressed = [u for _, u in held if not at_rest(u)]
            if pressed:
                f["anims"] = word(u["anim"] for u in pressed)
                f["steady"] = max(speed(u) for u in pressed)
                f["held_last"] = speed(held[-1][1])
            after = [(t, u) for t, u in inside if t > step["up"]]
            if after and after[0][1]["anim"] in TARGET and on_phase(after[0][0], beats):
                f["stop_1_beat"] = round(after[0][0] - step["up"], 4)  # a beat inside the release lag, still moving:
                after = after[1:]  # neither it nor the release event after it has the stop 1 figures (only its lag's
                # upper bound is checked); the event gives stop 2's anim
                if after:
                    f["stop_2_anim"] = str(after[0][1]["anim"])
            elif after:
                f.update(stop_1_lag=round(after[0][0] - step["up"], 4), stop_1_anim=str(after[0][1]["anim"]),
                         stop_1_delta=speed(after[0][1]))
                if len(after) > 1:
                    f["stop_2_anim"] = str(after[1][1]["anim"])
        later = [u for t, u in after] if step.get("up") is not None else [u for _, u in inside]
        if later:  # the stop packets and the heartbeats after them, or a step without movement
            f["after_anims"] = word(u["anim"] for u in later)
        modes = [r for r in client if r["opcode"] == RUN_MODE and start < r["t"] <= end]
        if modes:  # in order, each one: a second send shows
            f.update(run_modes=",".join(r["body"] for r in modes), run_mode_lag=round(modes[0]["t"] - start, 4))
        said = [r for r in client if r["opcode"] == SAY and start < r["t"] <= end]
        if said:
            f["say_lag"] = round(said[0]["t"] - start, 4)
            says[step["name"]] = [r["body"] for r in said]
        out[step["name"]] = f
    return {"steps": out, "says": says}


def ramp(top: float) -> list[float]:
    """The speeds a ramp to ``top`` passes through, frame by frame: top × (1 − DECAY^k), then top."""
    return [top * (1 - DECAY ** k) for k in range(1, 40)] + [top]


def classify(updates: list[tuple], inputs: list[dict]) -> tuple[list[float], dict, list[float]]:
    """(times, owner, beats): the update times cadence reads (from the last at or before the first input to the
    ``/camp`` input), each event's explaining input index, and the beats (``cadence``'s docstring)."""
    if not inputs or not updates:
        return [], {}, []
    first = inputs[0]["t"]
    end = next((i["t"] for i in inputs if i.get("text") == "/camp"), math.inf)
    anchor = max((i for i, (t, _) in enumerate(updates) if t <= first), default=0)
    times = [t for t, _ in updates[anchor:] if t <= end]
    owner, beats = {}, times[:1]
    for before, t in zip(times, times[1:]):
        source = max((k for k, i in enumerate(inputs) if 0 < t - i["t"] <= EVENT_AFTER_INPUT), default=None)
        if source is None and before in owner and EVENT_CHAIN[0] <= t - before <= EVENT_CHAIN[1]:
            source = owner[before]
        if source is None:
            beats.append(t)
        else:
            owner[t] = source
    return times, owner, beats


def on_phase(t: float, beats: list[float]) -> bool:
    """Within PHASE_S of k × PERIOD after the last beat before ``t``, k ≥ 1."""
    last = max((b for b in beats if b < t), default=None)
    return last is not None and t - last >= PERIOD - PHASE_S and (t - last + PHASE_S) % PERIOD <= 2 * PHASE_S


def cadence(rows: list[dict], inputs: list[dict]) -> list[dict]:
    """The run's client updates against the real client's cadence (central-00d6.4.8), from the last update at or
    before the first input to the ``/camp`` input (the end, without one). Differences name the step an update falls
    in (``group``) and the rule (``kind``).

    * ``gap_floor``: no two updates are closer than GAP_FLOOR_S.
    * An update is an event when it comes within EVENT_AFTER_INPUT after an input (the latest such input explains
      it), or EVENT_CHAIN after an explained event (explained by that event's input); every other update is a beat.
      ``event_count``: a command, a key press or a run toggle (its four key entries together) explains at most one
      event. ``event_order``: while a key is held, each event under 99 % of the top speed is faster than the moving
      update before it.
    * ``beat_gap``: consecutive beats are BEAT_GAP apart, or within PHASE_S of k × PERIOD (k 2 to 5) when beats were
      skipped; ``skip``: each skipped slot has another update from SKIP_S before it to PHASE_S after it (an event
      carries the beat), including the slots due after the last beat and before the end; ``beat_after_event``: a beat comes at least SKIP_S after the update before it (checked only
      when its gap passed, so one bad beat gives one row).
    * For each movement key with two updates after its key up: ``stop_2_time``: the second comes STOP_2_S after the
      first, or at least STOP_2_S[0] after it and on the beat phase (within PHASE_S of k × PERIOD after the last
      beat, k ≥ 1). ``stop_decay``: each update after the key up, until one is at rest, is at rest or slower than
      the one before and within DECAY_TOL of a × DECAY^m (m ≥ 1), a being the update before's speed when that has
      animation 0, else any speed on the ramp to the step's first moving animation (the release speed is unknown).
    * ``ramp``: each moving update while the key is held, up to wall contact (the first that advanced less than half
      its previous speed's travel), is within RAMP_TOL of the ramp to its first moving animation's TARGET, and not
      slower than the fastest before it by more than RAMP_TOL. The frame count is not taken from time: the real client's frames run 29-90 ms.
    """
    updates = [(r["t"], decode(r["body"])) for r in client_rows(rows) if r["opcode"] == UPDATE]
    cut = steps(inputs)
    times, owner, beats = classify(updates, inputs)
    end = next((i["t"] for i in inputs if i.get("text") == "/camp"), math.inf)
    out = []
    if not times:  # nothing before /camp: the figures report the missing updates
        return out

    def found(kind: str, t: float, native, rust) -> None:
        group = next((s["name"] for s in reversed(cut) if s["t"] < t), cut[0]["name"] if cut else "steps")
        out.append({"phase": "movement", "group": group, "opcode": UPDATE, "kind": kind, "native": native,
                    "rust": rust, "t": t})

    for before, t in zip(times, times[1:]):
        if t - before < GAP_FLOOR_S:
            found("gap_floor", t, f">= {GAP_FLOOR_S}", round(t - before, 4))
    events = set(owner)
    group, toggle = {}, None  # input index -> the input it counts with: a toggle's key entries count as its first
    for k, entry in enumerate(inputs):
        if entry.get("key") == TOGGLE_KEYS[0] and entry["kind"] == "key_down":
            toggle = k
        if entry.get("key") in TOGGLE_KEYS:
            group[k] = k if toggle is None else toggle
        elif entry["kind"] in ONE_EVENT:
            group[k] = k
    for g in sorted(set(group.values())):
        explained = sorted(t for t, o in owner.items() if group.get(o) == g)
        if len(explained) > 1:
            found("event_count", explained[1], "<= 1", len(explained))
    for a, b in zip(beats, beats[1:]):
        gap = b - a
        k = 1 if BEAT_GAP[0] <= gap <= BEAT_GAP[1] else next(
            (k for k in range(2, 6) if abs(gap - k * PERIOD) <= PHASE_S), None)
        if k is None:
            found("beat_gap", b, [list(BEAT_GAP), f"k x {PERIOD} +/- {PHASE_S}"], round(gap, 4))
            continue
        for j in range(1, k):
            slot = a + j * gap / k
            if not any(slot - SKIP_S <= t <= slot + PHASE_S for t in times if t not in (a, b)):
                found("skip", slot, f"an update from {SKIP_S} s before to {PHASE_S} s after", round(slot, 4))
        previous = max(t for t in times if t < b)
        if b - previous < SKIP_S:
            found("beat_after_event", b, f">= {SKIP_S}", round(b - previous, 4))
    slot = beats[-1] + PERIOD  # the beats due after the last one, before the end
    while math.isfinite(end) and slot + PHASE_S < end:
        if not any(slot - SKIP_S <= t <= slot + PHASE_S for t in times):
            found("skip", slot, f"an update from {SKIP_S} s before to {PHASE_S} s after", round(slot, 4))
        slot += PERIOD

    for step in cut:
        if step.get("up") is None:
            continue
        stop = step["end"] if step["end"] is not None else math.inf
        inside = [(t, u) for t, u in updates if step["t"] < t <= stop]
        held = [(t, u) for t, u in inside if t <= step["up"] and not at_rest(u)]
        moved = [u for _, u in inside if not at_rest(u)]  # a tap's first moving update can come after its key up
        top = TARGET.get(moved[0]["anim"]) if moved else None
        if top is None:
            continue
        after = [(t, u) for t, u in inside if t > step["up"]]
        if len(after) > 1:
            (t1, u1), (t2, u2) = after[:2]
            if not (STOP_2_S[0] <= t2 - t1 and (t2 - t1 <= STOP_2_S[1] or t2 in beats or on_phase(t2, beats))):
                found("stop_2_time", t2, [list(STOP_2_S), "or on the beat phase"], round(t2 - t1, 4))
        for (_, u1), (t2, u2) in zip(after, after[1:]):
            v1, v2 = speed(u1), speed(u2)
            if v1 == 0:
                break  # at rest: the stop is over
            starts = [v1] if u1["anim"] == 0 else ramp(top)
            if not (v2 == 0 or (v2 < v1 and any(abs(v2 - a * DECAY ** m) <= DECAY_TOL
                                                 for a in starts for m in range(1, 60)))):
                found("stop_decay", t2, f"{v1} x {DECAY}^m", v2)
        for (t, u), (_, w) in zip(held[1:], held):
            if t in events and speed(u) < 0.99 * top and speed(u) <= speed(w):
                found("event_order", t, f"> {speed(w)}", speed(u))
        speeds, fastest, previous = ramp(top), 0.0, None
        for t, u in held:
            if previous is not None:
                moved = math.hypot(u["x"] - previous[1]["x"], u["y"] - previous[1]["y"])
                if moved < speed(previous[1]) * 20 * (t - previous[0]) / 2:
                    break  # against a wall: the rest of the hold is exempt
            v = speed(u)
            if not any(abs(v - r) <= RAMP_TOL for r in speeds) or v < fastest - RAMP_TOL:
                found("ramp", t, f"{top} x (1 - {DECAY}^k), rising", v)
            fastest, previous = max(fastest, v), (t, u)
    return out


def say_differences(name: str, run: list[str], refs: list[list[str]]) -> tuple[list[dict], list[dict]]:
    """The run's says in one step against the references': (differences, varying), each say by its position."""
    out, varying = [], []
    base = {"phase": "movement", "group": name, "opcode": SAY}
    for i, body in enumerate(run):
        theirs = [bytes.fromhex(r[i]) for r in refs if len(r) > i]
        if not theirs:
            out.append({**base, "kind": "extra", "native": 0, "rust": 1})
            continue
        mine = bytes.fromhex(body)
        lengths = sorted({len(t) for t in theirs})
        if len(mine) not in lengths:
            out.append({**base, "kind": "length", "native": lengths, "rust": len(mine)})
            continue
        same = [t for t in theirs if len(t) == len(mine)]
        varies = {k for k in range(len(mine)) if len({t[k] for t in same}) > 1}
        varies = {w + i for w in {k // 4 * 4 for k in varies} for i in range(4) if w + i < len(mine)}  # whole words
        if varies:
            varying.append({"group": name, "say": i + 1, "bytes": C.byte_ranges(varies),
                            "references": [t.hex() for t in same]})
        wrong = {k for k in range(len(mine)) if k not in varies and mine[k] != same[0][k]}
        if wrong:
            out.append({**base, "kind": "bytes", "bytes": C.byte_ranges(wrong), "length": len(mine),
                        "native": same[0].hex(), "rust": mine.hex()})
    for i in range(len(run), max(map(len, refs), default=0)):
        if all(len(r) > i for r in refs):
            out.append({**base, "kind": "missing", "native": 1, "rust": 0})
    return out, varying


def movement_differences(run: dict, refs: list[dict]) -> tuple[list[dict], list[dict]]:
    """Every difference between the run's figures and the references' (the module docstring), and the say bytes
    that vary among the references."""
    out, varying = [], []
    names = list(run["steps"])
    expected = list(refs[0]["steps"])
    if names != expected:
        out.append({"phase": "movement", "group": "steps", "opcode": "", "kind": "steps",
                    "native": expected, "rust": names})
    for name in (n for n in names if n in expected):
        mine = run["steps"][name]
        theirs = [r["steps"][name] for r in refs]
        for figure in FIGURES:
            if figure.startswith("stop_1") and "stop_1_beat" in mine:  # the run's stop 1 is a beat: no later than
                values = [t["stop_1_lag"] for t in theirs if "stop_1_lag" in t]  # the references' releases
                if figure == "stop_1_lag" and values and mine["stop_1_beat"] > max(values) + FRAME_S:
                    out.append({"phase": "movement", "group": name, "kind": figure, "opcode": UPDATE,
                                "native": [0, round(max(values) + FRAME_S, 4)], "rust": mine["stop_1_beat"]})
                continue
            base = {"phase": "movement", "group": name, "kind": figure,
                    "opcode": RUN_MODE if figure.startswith("run_mode") else SAY if figure == "say_lag" else UPDATE}
            values = [t[figure] for t in theirs if figure in t]
            value = mine.get(figure)
            if value is None or not values:  # missing (every reference has it) or extra (none has it)
                if value is not None and mine.get("beats_only") and figure in BEAT_FIGURES:
                    continue  # only beats gave the run this figure (central-00d6.4.10)
                if (value is None) != (len(values) < len(theirs)):
                    out.append({**base, "native": values or None, "rust": value})
            elif figure in ENVELOPES:
                fits, bound = ENVELOPES[figure]
                if not fits(value, values):
                    out.append({**base, "native": bound(values), "rust": value})
            elif figure in SETS:
                known = {v for w in values for v in w.split(",")}
                if not set(value.split(",")) <= known:
                    out.append({**base, "native": ",".join(sorted(known)), "rust": value})
            elif isinstance(value, str):
                if value not in values:
                    out.append({**base, "native": sorted(set(values)), "rust": value})
            else:
                slack = SLACK.get(figure, 0) if max(values) or min(values) else 0  # still in every reference: exact
                low, high = round(min(values) - slack, 7), round(max(values) + slack, 7)
                if not low <= value <= high:
                    out.append({**base, "native": [low, high], "rust": value})
        found, varies = say_differences(name, run["says"].get(name, []), [r["says"].get(name, []) for r in refs])
        out += found
        varying += varies
    return out, varying


def same(field: str, recorded, sent) -> bool:
    """An ``own`` field against the update's: floats equal as f32, the bit fields as integers."""
    if field in FLOATS:
        return isinstance(recorded, (int, float)) and struct.pack("<f", recorded) == struct.pack("<f", sent)
    return isinstance(recorded, int) and recorded == sent


def own_check(records: list[dict], rows: list[dict]) -> list[dict]:
    """The core's ``own`` records against the client's captured ClientUpdates (the module docstring)."""
    own = [r for r in records if r.get("kind") == "own"]
    sent = [(r["t"], decode(r["body"])) for r in client_rows(rows) if r["opcode"] == UPDATE]
    out = []
    base = {"phase": "movement", "group": "own", "opcode": UPDATE, "kind": "own"}
    for i, (record, (t, update)) in enumerate(zip(own, sent)):
        wrong = [k for k in OWN_FIELDS if not same(k, record.get(k), update[k])]
        if wrong:
            out.append({**base, "native": {k: update[k] for k in wrong}, "rust": {k: record.get(k) for k in wrong},
                        "update": i + 1, "t": t})
    if len(own) != len(sent):
        out.append({**base, "native": len(sent), "rust": len(own),
                    "update": min(len(own), len(sent)) + 1})
    return out


def reference_dirs(directory: Path) -> list[Path]:
    """Every passing native l1 reference; a run that is one of them is still compared with all of them."""
    out = []
    for ref in sorted(p for p in Path(directory).iterdir() if p.is_dir()):
        manifest = json.loads((ref / "manifest.json").read_text())
        if (manifest.get("server_kind"), manifest.get("status"), manifest.get("stock_mode")) != ("native", "PASS", "l1"):
            raise ValueError(f"{ref}: need a passing native l1 reference")
        out.append(ref)
    if len(out) < 2:
        raise ValueError("the movement comparison requires at least two native l1 references")
    return out


def read_inputs(transcript: Path) -> list[dict]:
    path = Path(transcript).with_name("inputs.jsonl")
    if not path.is_file():
        raise ValueError(f"the movement comparison needs {path}")
    return [json.loads(line) for line in path.read_text().splitlines()]


def diff(transcript: Path, reference_dir: Path, rows: list[dict], load, stream: Path | None = None) -> dict:
    """The movement comparison as a core-diff report; ``load`` reads a transcript (core.load)."""
    refs = reference_dirs(reference_dir)
    run_rows = load(transcript)
    run = figures(run_rows, read_inputs(transcript))
    theirs = [figures(load(r / "transcript.jsonl"), read_inputs(r / "transcript.jsonl")) for r in refs]
    if any(list(t["steps"]) != list(theirs[0]["steps"]) for t in theirs):
        raise ValueError("the references' steps differ: they must play the same inputs")
    found, varying = movement_differences(run, theirs)
    found += cadence(run_rows, read_inputs(transcript))
    if stream is not None:
        found += own_check([json.loads(line) for line in Path(stream).read_text().splitlines()], run_rows)
    found, unused = C.verdicts(found, rows)
    return {"run": str(transcript), "references": [str(r) for r in refs], "steps": list(run["steps"]),
            "differences": found, "varying": varying, "outcome_problems": [], "unused_rows": unused,
            "own_checked": stream is not None,
            "passed": all(d["verdict"] not in ("UNLISTED", "AMBIGUOUS") for d in found)}
