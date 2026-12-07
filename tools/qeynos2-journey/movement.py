"""The movement comparison for the client core's L1 (central-00d6.4.7): core-diff against ``references-l1``.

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
  compared.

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
NEAR_STEADY = 0.99  # an update this close to the step's top speed counts toward its steady cadence
GAPS = ("gap_min", "gap_max", "steady_gap_min", "steady_gap_max", "rest_gap_min", "rest_gap_max")
SLACK = {"first_lag": FRAME_S, "moving_lag": FRAME_S, "stop_1_lag": FRAME_S, "stop_gap": FRAME_S,
         "run_mode_lag": FRAME_S, "say_lag": FRAME_S, "distance": 0.5, **{g: FRAME_S for g in GAPS}}
FIGURES = ("updates", "gap_min", "gap_max", "steady_gap_min", "steady_gap_max", "rest_gap_min", "rest_gap_max",
           "first_lag", "moving_lag", "anims", "steady", "held_min", "held_last", "stop_1_lag", "stop_1_anim",
           "stop_1_delta", "stop_gap", "stop_2_anim", "stop_2_delta", "after_anims", "distance", "bearing", "heading",
           "turned", "dheadings",
           "z_rest", "run_modes", "run_mode_lag", "say_lag")
SETS = ("z_rest",)  # each value must be one some reference has in that step
PHASES = ("movement",)
KINDS = ("steps", "missing", "extra", "length", "bytes") + FIGURES  # an own difference cannot be listed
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


def still(u: dict) -> bool:
    return at_rest(u) and u["dheading"] == 0


def word(values) -> str:
    return ",".join(str(v) for v in sorted(set(values)))


def gaps(updates: list[tuple], keep=lambda u: True) -> list[float]:
    """The gaps between consecutive (time, update) pairs that ``keep`` accepts both of."""
    return [b[0] - a[0] for a, b in zip(updates, updates[1:]) if keep(a[1]) and keep(b[1])]


def bounds(f: dict, name: str, found: list[float]) -> None:
    """``NAME_min`` and ``NAME_max``, the shortest and longest of ``found``."""
    if found:
        f[f"{name}_min"], f[f"{name}_max"] = round(min(found), 4), round(max(found), 4)


def figures(rows: list[dict], inputs: list[dict]) -> dict[str, dict]:
    """step name -> figure -> value (a number or a word), plus ``says`` -> step name -> the say's body (hex)."""
    client = client_rows(rows)
    updates = [(r["t"], decode(r["body"])) for r in client if r["opcode"] == UPDATE]
    out, says = {}, {}
    for step in steps(inputs):
        start, end = step["t"], step["end"] if step["end"] is not None else math.inf
        inside = [(t, u) for t, u in updates if start < t <= end]
        before = [(t, u) for t, u in updates if t <= start][-1:]
        f = {"updates": len(inside)}
        bounds(f, "gap", gaps(inside))
        bounds(f, "rest_gap", gaps(inside, still))  # the at-rest heartbeats
        if inside:
            f["first_lag"] = round(inside[0][0] - start, 4)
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
            if len(pressed) > 1:  # past the first moving update, the start of the ramp
                f["held_min"] = min(speed(u) for u in pressed[1:])
                bounds(f, "steady_gap", gaps(held, lambda u, top=f["steady"]: speed(u) >= NEAR_STEADY * top))
            after = [(t, u) for t, u in inside if t > step["up"]]
            if after:
                f.update(stop_1_lag=round(after[0][0] - step["up"], 4), stop_1_anim=str(after[0][1]["anim"]),
                         stop_1_delta=speed(after[0][1]))
            if len(after) > 1:
                f.update(stop_gap=round(after[1][0] - after[0][0], 4), stop_2_anim=str(after[1][1]["anim"]),
                         stop_2_delta=speed(after[1][1]))
        later = [u for t, u in inside if t > step["up"]] if step.get("up") is not None else [u for _, u in inside]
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
            base = {"phase": "movement", "group": name, "kind": figure,
                    "opcode": RUN_MODE if figure.startswith("run_mode") else SAY if figure == "say_lag" else UPDATE}
            values = [t[figure] for t in theirs if figure in t]
            value = mine.get(figure)
            if value is None or not values:  # missing (every reference has it) or extra (none has it)
                if (value is None) != (len(values) < len(theirs)):
                    out.append({**base, "native": values or None, "rust": value})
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
    if stream is not None:
        found += own_check([json.loads(line) for line in Path(stream).read_text().splitlines()], run_rows)
    found, unused = C.verdicts(found, rows)
    return {"run": str(transcript), "references": [str(r) for r in refs], "steps": list(run["steps"]),
            "differences": found, "varying": varying, "outcome_problems": [], "unused_rows": unused,
            "own_checked": stream is not None,
            "passed": all(d["verdict"] not in ("UNLISTED", "AMBIGUOUS") for d in found)}
