"""Compare stock RoF2 transcripts with a native reference set."""
from __future__ import annotations

import collections
import json
import re
import struct
from pathlib import Path

import stockcompare as SC

PHASES = ("entry", "gameplay", "relog")
# RoF2 opcodes needed to identify sessions even without an optional names file.
ZONE_ENTRY = "0x5089"
READY = "0x345d"
CAMP = "0x28ec"


def phases(rows, second_round=False, restart_at=None):
    """Split one stock client's rows at its ClientReady and return to world after camp."""
    out = {phase: [] for phase in PHASES}
    phase = "entry"
    camped = False
    previous_sessions = set()
    active_sessions = set()
    for r in rows:
        session = (r["stream"], r.get("client"))
        if second_round and camped and r.get("kind") == "session_request":
            if (restart_at is None and r["stream"] == "world" or
                    restart_at is not None and r["t"] >= restart_at and r["stream"] == "login"):
                previous_sessions = active_sessions.copy()
                phase = "relog"
                second_round = False
        if r.get("kind") == "session_request":
            previous_sessions.discard(session)
        active_sessions.add(session)
        if r["layer"] == "app":
            out["gameplay" if session in previous_sessions else phase].append(r)
            if r["dir"] == "c2s" and r["stream"] == "zone":
                if r["opcode"] == READY:
                    phase = "gameplay"
                if r["opcode"] == CAMP:
                    camped = True
    return out


def groups(rows: list[dict]) -> dict[tuple, list[dict]]:
    out = collections.defaultdict(list)
    for row in rows:
        out[(row["stream"], row["dir"], "reliable" if row["reliable"] else "unreliable", row.get("character", ""))].append(row)
    return out


def byte_ranges(offsets: set[int]) -> list[list[int]]:
    """Sorted offsets as inclusive [start, end] ranges."""
    out = []
    for at in sorted(offsets):
        if out and at == out[-1][1] + 1:
            out[-1][1] = at
        else:
            out.append([at, at])
    return out


EXACT_PHASES = ("entry", "relog")
KINDS = ("missing", "extra", "count", "length", "bytes")
RULES = ("deliberate", "range", "ignored")


def ranges_set(ranges) -> set[int]:
    return {i for start, end in ranges or [] for i in range(start, end + 1)}


SPAWN_OPCODES = ("0x5089", "0x6097")  # zone-entry/self and new spawns: a name, then the spawn ID (u32)
SELF_SPAWN_LENGTH = 430
POSITION_TOLERANCE = 1.0  # units on each axis, widened by the native runs' own spread
HEADING_TOLERANCE = 64  # of 4096 (about 5.6 degrees), widened likewise


def is_spawn(op: str, rows: list[dict]) -> bool:
    """Server spawns only: the client's own 0x5089 (its zone-entry request) is an ordinary packet."""
    return op in SPAWN_OPCODES and all(r["dir"] == "s2c" for r in rows)


def spawn_name(row: dict) -> bytes:
    body = bytes.fromhex(row["body"])
    return body[:body.index(0)] if 0 in body else body


def spawn_base(name: bytes) -> str:
    """A spawn's name without native's MakeNameUnique suffix (a_large_rat000 -> a_large_rat): the row selector."""
    return re.sub(rb"\d{3}$", b"", name).decode("ascii", "replace")


def spawn_volatile(row: dict) -> set[int]:
    """The spawn ID (ignored, the epic's rule) of a spawn body, and the self spawn's position words (compared by
    range in ``gameplay``). NPC positions stay exact, apart from the native noise floor."""
    n = len(spawn_name(row))
    out = set(range(n + 1, n + 5))
    if row["len"] == SELF_SPAWN_LENGTH:
        out |= set(range(347, 367))
    return out


def spawn_position(row: dict) -> list[float]:
    """x, y, z and heading (0..4095, observer.py's decoding) of a spawn body."""
    body = bytes.fromhex(row["body"])
    # bf50825 ENCODE(OP_ZoneSpawns). Titles and suffixes follow the position.
    n = body.index(0)
    flags = body[n + 15]
    properties = n + 24
    if flags & 4 or flags & 0xe1 == 0xe1:  # LDoN chest or destructible object
        for _ in range(3):
            properties = body.index(0, properties) + 1
        properties += 53
    appearance = properties + 1 + 4 * body[properties]
    race = struct.unpack_from("<I", body, appearance + 36)[0]
    last_name_end = body.index(0, appearance + 58)
    full_equipment = body[n + 10] == 0 or race <= 12 or race in (128, 130, 330, 522)
    position = last_name_end + 1 + 35 + (216 if full_equipment else 60)
    words = struct.unpack_from("<5I", body, position)
    signed = lambda v: ((v & 0x7ffff) - (1 << 19) if v & (1 << 18) else v & 0x7ffff) / 8
    return [signed(words[2]), signed(words[0] >> 12), signed(words[3] >> 10), (words[2] >> 19) & 0xfff]


def occurrences(rows: list[dict], keep: dict[str, int]) -> list[tuple[str, int]]:
    """(opcode, k) in order, for the first ``keep[opcode]`` copies of each kept opcode."""
    seen = collections.Counter()
    out = []
    for row in rows:
        op = row["opcode"]
        if op in keep and seen[op] < keep[op]:
            out.append((op, seen[op]))
        seen[op] += 1
    return out


def body_copies(rows, op):
    copies = collections.defaultdict(list)
    for row in rows:
        if row["opcode"] == op:
            name = spawn_name(row) if is_spawn(op, [row]) else None
            copies[name].append(row)
    return copies


def differences(native, rust, others) -> list[dict]:
    """Every native-versus-Rust difference left once the native noise floor is removed."""
    out = []
    for phase in PHASES:
        gn, gr = groups(native[phase]), groups(rust[phase])
        other_groups = [groups(ref[phase]) for ref in others]
        for group_key in sorted(set(gn) | set(gr)):
            group = "/".join(group_key[:3])
            a, b = gn.get(group_key, []), gr.get(group_key, [])
            samples = [g.get(group_key, []) for g in other_groups]
            ca, cb, *counts = [collections.Counter(r["opcode"] for r in rows) for rows in (a, b, *samples)]
            exact = phase in EXACT_PHASES and group_key[2] == "reliable"
            base = {"phase": phase, "group": group}
            if group_key[3]:
                base["character"] = group_key[3]
            for op in sorted(set(ca) | set(cb)):
                observed = [c[op] for c in [ca, *counts]]
                low, high = min(observed), max(observed)
                if low != high:  # native runs disagree: the native range bounds the Rust count
                    if cb[op] == 0 and low > 0:
                        out.append({**base, "opcode": op, "kind": "missing", "native": [low, high], "rust": 0})
                    elif exact and not low <= cb[op] <= high:
                        out.append({**base, "opcode": op, "kind": "count", "native": [low, high], "rust": cb[op]})
                elif not cb[op]:
                    out.append({**base, "opcode": op, "kind": "missing", "native": ca[op], "rust": 0})
                elif not ca[op]:
                    out.append({**base, "opcode": op, "kind": "extra", "native": 0, "rust": cb[op]})
                elif exact and ca[op] != cb[op]:
                    out.append({**base, "opcode": op, "kind": "count", "native": ca[op], "rust": cb[op]})
            if not exact:
                continue
            shared = {op: min(ca[op], cb[op]) for op in set(ca) & set(cb)}
            order_a, order_b = occurrences(a, shared), occurrences(b, shared)
            if order_a != order_b:
                out.append({**base, "opcode": None, "kind": "order", "native": [op for op, _ in order_a],
                            "rust": [op for op, _ in order_b]})

            for op in sorted(set(cb) & set().union(ca, *counts)):
                refs = [body_copies(rows, op) for rows in (a, *samples)]
                actual = body_copies(b, op)
                lengths, differing = collections.defaultdict(list), collections.defaultdict(set)
                for name in sorted(set().union(actual, *refs)):
                    copies = [ref.get(name, []) for ref in refs]
                    rust_copies = actual.get(name, [])
                    if name is not None:
                        spawn = spawn_base(name)
                        low, high = min(map(len, copies)), max(map(len, copies))
                        for _ in range(len(rust_copies), low):
                            out.append({**base, "opcode": op, "kind": "missing", "spawn": spawn, "native": 1, "rust": 0})
                        for _ in range(high, len(rust_copies)):
                            out.append({**base, "opcode": op, "kind": "extra", "spawn": spawn, "native": 0, "rust": 1})
                    else:
                        spawn = None
                    for k, y in enumerate(rust_copies):
                        matches = [rows[k] for rows in copies if k < len(rows)]
                        if not matches:
                            break
                        x = matches[0]
                        if x["len"] != y["len"]:
                            lengths[spawn].append([x["len"], y["len"]])
                        elif not (x.get("redacted") or y.get("redacted")):
                            bx, by = bytes.fromhex(x["body"]), bytes.fromhex(y["body"])
                            offsets = {i for i in range(len(bx)) if bx[i] != by[i]}
                            for ref in matches[1:]:
                                if ref["len"] == x["len"] and not ref.get("redacted"):
                                    body = bytes.fromhex(ref["body"])
                                    offsets = {i for i in offsets if bx[i] == body[i]}
                            if spawn is not None:
                                offsets -= spawn_volatile(x)
                            differing[spawn].update(offsets)
                for key in sorted(set(lengths) | set(differing), key=lambda k: k or ""):
                    who = {"spawn": key} if key is not None else {}
                    if lengths[key]:
                        out.append({**base, "opcode": op, "kind": "length", **who,
                                    "native": [n for n, _ in lengths[key]], "rust": [r for _, r in lengths[key]]})
                    if differing[key]:
                        out.append({**base, "opcode": op, "kind": "bytes", **who, "bytes": byte_ranges(differing[key])})
    return out


def self_spawn(rows: dict, phase: str, character: str = "Clientab") -> list[float] | None:
    for row in rows[phase]:
        if (row["opcode"] == "0x5089" and row["dir"] == "s2c" and row["len"] == SELF_SPAWN_LENGTH
                and row.get("character", character) == character and spawn_name(row) == character.encode()):
            return spawn_position(row)
    return None


def gameplay(native, rust, others):
    problems = []
    for phase in EXACT_PHASES:
        characters = {r.get("character", "Clientab") for r in native[phase] + rust[phase]}
        for character in sorted(characters):
            n, r, *samples = [self_spawn(rows, phase, character) for rows in (native, rust, *others)]
            if n is None or r is None:
                if n != r:
                    problems.append(f"{phase} {character} self spawn: native {n}, rust {r}")
                continue
            for axis, (x, y) in enumerate(zip(n, r)):
                def distance(value):
                    delta = abs(x - value)
                    return min(delta, 4096 - delta) if axis == 3 else delta
                tolerance = HEADING_TOLERANCE if axis == 3 else POSITION_TOLERANCE
                spread = max((distance(v[axis]) for v in samples if v), default=0)
                if distance(y) > tolerance + spread:
                    problems.append(f"{phase} {character} self spawn axis {axis}: native {x}, rust {y}, tolerance {tolerance + spread}")
    return problems


def check_rows(rows) -> list[dict]:
    """The differences file, validated against the agreed format; raises ValueError on a bad row."""
    if not isinstance(rows, list):
        raise ValueError("the differences file must hold one JSON array")
    for i, row in enumerate(rows):
        where = f"row {i}"
        if not isinstance(row, dict):
            raise ValueError(f"{where} is not an object")
        if not (isinstance(row.get("phases"), list) and set(row["phases"]) <= set(PHASES) and row["phases"]):
            raise ValueError(f"{where}: phases must list {PHASES}")
        if row.get("kind") not in KINDS or row.get("rule") not in RULES:
            raise ValueError(f"{where}: kind must be one of {KINDS} and rule one of {RULES}")
        if not isinstance(row.get("group"), str) or not isinstance(row.get("opcode"), str):
            raise ValueError(f"{where}: group and opcode are strings")
        if "spawn" in row and not isinstance(row["spawn"], str):
            raise ValueError(f"{where}: spawn is a name")
        if not isinstance(row.get("reason"), str) or not row["reason"]:
            raise ValueError(f"{where}: reason is required")
        if row["kind"] == "bytes" and row.get("rule") == "range":
            raise ValueError(f"{where}: a bytes row cannot be a range (bytes are matched one by one)")
        if row["kind"] == "bytes" and not row.get("bytes"):
            raise ValueError(f"{where}: kind bytes needs bytes")
        if row["rule"] == "range" and not (isinstance(row.get("range"), list) and len(row["range"]) == 2):
            raise ValueError(f"{where}: rule range needs range [lo, hi]")
        if row["rule"] == "deliberate" and not row.get("way_back"):
            raise ValueError(f"{where}: a deliberate row needs way_back")
    return rows


def rust_values(difference: dict) -> list:
    value = difference.get("rust")
    return value if isinstance(value, list) else [value]


def covering(difference: dict, rows: list[dict]) -> int | None:
    """Index of the first row that accepts this difference, or None."""
    for i, row in enumerate(rows):
        if (difference["phase"] not in row["phases"] or row["group"] != difference["group"]
                or row["opcode"] != difference["opcode"] or row["kind"] != difference["kind"]
                or ("spawn" in row and row["spawn"] != difference.get("spawn"))):
            continue
        if difference["kind"] == "bytes" and not ranges_set(difference["bytes"]) <= ranges_set(row["bytes"]):
            continue
        if row["rule"] == "range":
            low, high = row["range"]
            if not all(isinstance(v, (int, float)) and low <= v <= high for v in rust_values(difference)):
                continue
        return i
    return None


def split_bytes(difference: dict, rows: list[dict]) -> list[dict]:
    """A bytes difference matched byte by byte: each byte to exactly one matching row (the epic's one rule per
    item). Returns one part per covering row, one UNLISTED part for bytes no row covers, and one AMBIGUOUS part
    for bytes more than one row covers."""
    owners = collections.defaultdict(list)  # byte -> matching row indexes
    for i, row in enumerate(rows):
        if (difference["phase"] in row["phases"] and row["group"] == difference["group"]
                and row["opcode"] == difference["opcode"] and row["kind"] == "bytes"
                and ("spawn" not in row or row["spawn"] == difference.get("spawn"))):
            for b in ranges_set(difference["bytes"]) & ranges_set(row["bytes"]):
                owners[b].append(i)
    parts = collections.defaultdict(set)
    for b in ranges_set(difference["bytes"]):
        who = owners.get(b, [])
        parts[who[0] if len(who) == 1 else ("UNLISTED" if not who else "AMBIGUOUS")].add(b)
    out = []
    for key, found in sorted(parts.items(), key=lambda kv: str(kv[0])):
        part = {**difference, "bytes": byte_ranges(found)}
        if isinstance(key, int):
            part.update(row=key, verdict=rows[key]["rule"])
        else:
            part.update(row=None, verdict=key)
        out.append(part)
    return out


def compare(native, rust, others, rows) -> dict:
    diffs = []
    for d in differences(native, rust, others):
        diffs += split_bytes(d, rows) if d["kind"] == "bytes" else [d]
    used = {d["row"] for d in diffs if d.get("row") is not None}
    for d in diffs:
        if d["kind"] == "bytes":
            continue
        index = None if d["kind"] == "order" else covering(d, rows)
        d["row"] = index
        if index is not None:
            used.add(index)
            d["verdict"] = rows[index]["rule"]
        else:
            d["verdict"] = "UNLISTED"
    problems = gameplay(native, rust, others)
    return {"differences": diffs, "outcome_problems": problems,
            "unused_rows": [i for i in range(len(rows)) if i not in used],
            "passed": not problems and all(d["verdict"] not in ("UNLISTED", "AMBIGUOUS") for d in diffs)}


def compare_table(report: dict, names: dict[str, str]) -> str:
    lines = ["| Phase | Group | Opcode | Kind | Native | Rust | Verdict |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for d in report["differences"]:
        native = d.get("native", "")
        rust = d.get("rust", d.get("bytes", ""))
        op = f"{d['opcode']} {names.get(d['opcode'], '')}".strip() if d["opcode"] else ""
        if d.get("spawn"):
            op += f" ({d['spawn']})"
        if d.get("character"):
            op = f"{d['character']} {op}"
        lines.append(f"| {d['phase']} | {d['group']} | {op} | {d['kind']} | {native} | {rust} | {d['verdict']} |")
    for problem in report["outcome_problems"]:
        lines.append(f"| gameplay | | | outcome | | | FAIL: {problem} |")
    for i in report["unused_rows"]:
        lines.append(f"| | | | | | | unused differences row {i} |")
    lines.append(f"\n{'PASS' if report['passed'] else 'FAIL'}: "
                 f"{sum(d['verdict'] == 'UNLISTED' for d in report['differences'])} unlisted, "
                 f"{sum(d['verdict'] == 'AMBIGUOUS' for d in report['differences'])} ambiguous, "
                 f"{len(report['outcome_problems'])} outcome problems")
    return "\n".join(lines) + "\n"


def unlisted_rows(report: dict) -> list[dict]:
    """The unlisted differences as rows in the file's format, for the Rust owner to fill in."""
    out = []
    for d in report["differences"]:
        if d["verdict"] != "UNLISTED" or d["kind"] == "order":
            continue
        row = {"phases": [d["phase"]], "group": d["group"], "opcode": d["opcode"], "kind": d["kind"],
               "rule": None, "reason": "", "native_ref": None, "way_back": None, "bead": None,
               "native": d.get("native"), "rust": d.get("rust")}
        if d["kind"] == "bytes":
            row["bytes"] = d["bytes"]
        if "spawn" in d:
            row["spawn"] = d["spawn"]
        out.append(row)
    return out


def legacy_mode(rows):
    """Older manifests omit the script mode. Identify its actions on the native wire."""
    if any(r.get("milestone") == "restart" for r in rows):
        return "restart"
    split = SC.split(rows, {ZONE_ENTRY: "OP_ZoneEntry"}, ["Clientab", "Clientcd"])

    def actions(mine):
        return {r["opcode"] for r in mine if r.get("layer") == "app" and r["dir"] == "c2s"
                and r["stream"] == "zone"}

    first = actions(split["Clientab"])
    two = ZONE_ENTRY in actions(split["Clientcd"])
    zoning = any(r["stream"] == "qeytoqrg" for r in split["Clientab"])
    if zoning:
        return "two-zoning" if two else "zoning"
    if two:
        return "two-shared" if CAMP in first else "two"
    if "0x3eba" in first:  # OP_CombatAbility
        return "kick"
    if "0x58e2" in first:  # OP_TargetCommand, the scripted /target switch
        return "target-change"
    return "default"


def stock_phases(path, clients, second_round, restart, reference=False, legacy_expected=None):
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if legacy_expected is not None and legacy_mode(rows) != legacy_expected:
        raise ValueError(f"{path}: native transcript does not play {legacy_expected}")
    mark = next((r["t"] for r in rows if r.get("milestone") == "restart"), None)
    if (mark is not None) != restart:
        raise ValueError(f"{path}: restart mark disagrees with requested mode")
    names = ["Clientab", "Clientcd"][:clients]
    split = SC.split(rows, {ZONE_ENTRY: "OP_ZoneEntry"}, names)
    combined = {phase: [] for phase in PHASES}
    for name, mine in split.items():
        relog = second_round and name == names[0]
        # A zoning path can enter more than once before camp. Count entries after the first camp.
        camp = next((r["t"] for r in mine if r.get("opcode") == CAMP and r["dir"] == "c2s"), None)
        ready = [r for r in mine if r.get("opcode") == READY and r["dir"] == "c2s" and r["stream"] == "zone"]
        later = [r for r in ready if camp is not None and r["t"] > camp]
        if not ready or (len(later) != int(relog) and not (reference and not relog)):
            raise ValueError(f"{path}: {name} played different rounds")
        if not relog and camp is not None:
            end = next((i for i, r in enumerate(mine) if r["t"] > camp and r["stream"] == "world"
                        and r.get("kind") == "session_request"), len(mine))
            mine = mine[:end]
        for phase, app in phases(mine, relog, mark).items():
            if clients == 2:
                for r in app:
                    r["character"] = name
            combined[phase].extend(app)
    for app in combined.values():
        app.sort(key=lambda r: r["t"])
    return combined


def stock_mode(result):
    # Older stock results recorded the combat mode only in the client's environment.
    argv = result.get("client_argv", [])
    if result.get("restart"):
        return "restart"
    if result.get("shared_fight"):
        return "two-shared"
    if result.get("kick") or "KICK=1" in argv:
        return "kick"
    if result.get("target_change") or "TARGET_CHANGE=1" in argv:
        return "target-change"
    parts = ["two"] if result.get("clients") == 2 else []
    if result.get("zoning"):
        parts.append("zoning")
    return "-".join(parts) or "default"


def command_compare(args) -> int:
    try:
        rows = check_rows(json.loads(Path(args.differences).read_text()))
        run = json.loads((Path(args.rust) / "stock-result.json").read_text())
        if run["server"] != "rust" or run["status"] != "PASS":
            raise ValueError("compare requires a passing Rust stock run")
        mode = stock_mode(run)
        options = (run["clients"], bool(run["relog"] or run.get("restart")), mode == "restart")
        rust = stock_phases(Path(run["hold_run"]) / "output/evidence/transcript.jsonl", *options)
        directory = Path(args.references)
        references = []
        for ref in sorted(p for p in directory.iterdir() if p.is_dir()):
            manifest = json.loads((ref / "manifest.json").read_text())
            declared = manifest.get("stock_mode")
            if (manifest["server_kind"] != "native" or manifest["status"] != "PASS"
                    or declared is not None and declared.removesuffix("-relog") != mode):
                raise ValueError(f"{ref}: need a passing native reference for {mode}")
            references.append(stock_phases(ref / "transcript.jsonl", *options, reference=True,
                                           legacy_expected=mode if declared is None else None))
        if len(references) < 2:
            raise ValueError("compare requires at least two native references")
        names = SC.opcode_names(Path(args.opcodes)) if args.opcodes else {}
        report = compare(references[0], rust, references[1:], rows)
    except (OSError, ValueError, KeyError, TypeError, StopIteration, struct.error) as error:
        print(f"compare: {error}")
        return 2
    if args.output:
        Path(args.output).write_text(json.dumps(report, indent=1) + "\n")
    if args.emit:
        Path(args.emit).write_text(json.dumps(unlisted_rows(report), indent=1) + "\n")
    print(compare_table(report, names), end="")
    return 0 if report["passed"] else 1
