"""Compare two journey transcripts (``evidence/transcript.jsonl``).

``noise A B`` reports everything that differs between two runs of the same
journey on the same server: the noise floor (central-92xq). Each run's
application rows are split into phases by the journey's milestone marks:
``entry`` is everything before the ``move`` mark (login, world and zone
entry), ``relog`` everything from the ``relog`` mark (the second world and
zone entry), and ``gameplay`` what lies between. Within a phase, rows are
grouped by stream, direction and reliability.

* Rows are aligned in order in every phase, reliable and unreliable apart.
  The report lists order differences and per-opcode count differences, and,
  for each aligned opcode, the pairs whose lengths differ and the byte ranges
  of the body that differ in any aligned pair of equal length. Unreliable
  counts depend on timing, so their order differences are expected.

Session rows (ACK, keepalive, stats) are ignored, as are sequence numbers and
times. Redacted bodies compare by length only, and bodies of different
lengths are not compared byte by byte.
"""
from __future__ import annotations

import collections
import difflib
import json
import re
import struct
from pathlib import Path


def load(run: Path) -> list[dict]:
    """Rows from a run directory, its result.json, or a transcript.jsonl path."""
    run = Path(run)
    if run.is_dir():
        run = run / "output/evidence/transcript.jsonl"
    elif run.name == "result.json":
        run = run.parent / "output/evidence/transcript.jsonl"
    return [json.loads(line) for line in run.read_text().splitlines() if line]


def opcode_names(path: Path | None) -> dict[str, str]:
    """``0xabcd -> OP_Name`` from an EQEmu opcode patch file (``OP_Name=0xabcd``)."""
    names = {}
    for line in (Path(path).read_text().splitlines() if path else []):
        match = re.match(r"\s*(OP_\w+)\s*=\s*0x([0-9a-fA-F]+)", line)
        if match and int(match.group(2), 16):
            names.setdefault(f"0x{int(match.group(2), 16):04x}", match.group(1))
    return names


PHASES = ("entry", "gameplay", "relog")
PHASE_STARTS = {"move": "gameplay", "relog": "relog"}


def phases(rows: list[dict]) -> dict[str, list[dict]]:
    out, phase = {p: [] for p in PHASES}, "entry"
    for row in rows:
        if row["layer"] == "mark" and row["milestone"] in PHASE_STARTS:
            phase = PHASE_STARTS[row["milestone"]]
        if row["layer"] == "app":
            out[phase].append(row)
    return out


def groups(rows: list[dict]) -> dict[tuple, list[dict]]:
    out = collections.defaultdict(list)
    for row in rows:
        out[(row["stream"], row["dir"], "reliable" if row["reliable"] else "unreliable")].append(row)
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


def aligned(a: list[dict], b: list[dict]) -> tuple[list[tuple[dict, dict]], list[dict]]:
    """Pairs of rows with the same opcode in matching order, and the order differences."""
    ops_a, ops_b = [r["opcode"] for r in a], [r["opcode"] for r in b]
    pairs, differences = [], []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ops_a, ops_b, autojunk=False).get_opcodes():
        if tag == "equal":
            pairs += list(zip(a[i1:i2], b[j1:j2]))
        else:
            differences.append({"change": tag, "a": ops_a[i1:i2], "b": ops_b[j1:j2], "at_a": i1, "at_b": j1})
    return pairs, differences


def body_differences(pairs) -> dict[str, dict]:
    """Per opcode: how many pairs, the pairs whose lengths differ, and the body bytes that differ
    in any equal-length pair."""
    out = {}
    for x, y in pairs:
        entry = out.setdefault(x["opcode"], {"count": 0, "length_differences": [], "differing_bytes": set(),
                                             "redacted": False})
        entry["count"] += 1
        if x["len"] != y["len"]:
            entry["length_differences"].append([x["len"], y["len"]])
            continue
        if x.get("redacted") or y.get("redacted"):
            entry["redacted"] = True
            continue
        bx, by = bytes.fromhex(x["body"]), bytes.fromhex(y["body"])
        entry["differing_bytes"] |= {i for i in range(len(bx)) if bx[i] != by[i]}
    return {op: {**e, "differing_bytes": byte_ranges(e["differing_bytes"])} for op, e in out.items()}


def noise(rows_a: list[dict], rows_b: list[dict]) -> dict:
    report = {}
    pa, pb = phases(rows_a), phases(rows_b)
    for phase in PHASES:
        ga, gb = groups(pa[phase]), groups(pb[phase])
        for key in sorted(set(ga) | set(gb)):
            a, b = ga.get(key, []), gb.get(key, [])
            name = f"{phase}/{key[0]}/{key[1]}/{key[2]}"
            counts_a = collections.Counter(r["opcode"] for r in a)
            counts_b = collections.Counter(r["opcode"] for r in b)
            item = {"counts": {op: [counts_a[op], counts_b[op]] for op in sorted(set(counts_a) | set(counts_b))}}
            pairs, order = aligned(a, b)
            item["order_differences"] = order
            item["bodies"] = body_differences(pairs)
            report[name] = item
    return report


def table(report: dict, names: dict[str, str]) -> str:
    """Markdown rows for everything that differs: order, counts, lengths and body bytes."""
    lines = ["| Group | Opcode | What differs |", "| --- | --- | --- |"]
    for group, item in report.items():
        for difference in item.get("order_differences", []):
            lines.append(f"| {group} | | order: {difference['change']} {difference['a']} -> {difference['b']} |")
        for op, (ca, cb) in item["counts"].items():
            if ca != cb:
                lines.append(f"| {group} | {op} {names.get(op, '')} | count {ca} vs {cb} |")
        for op, body in item.get("bodies", {}).items():
            what = []
            if body["length_differences"]:
                what.append(f"length {body['length_differences']}")
            if body["differing_bytes"]:
                what.append("bytes " + ", ".join(f"{s}" if s == e else f"{s}-{e}" for s, e in body["differing_bytes"]))
            if what:
                lines.append(f"| {group} | {op} {names.get(op, '')} | {'; '.join(what)} (of {body['count']}) |")
    return "\n".join(lines) + "\n"


def command_noise(args) -> int:
    report = noise(load(args.a), load(args.b))
    names = opcode_names(args.opcodes)
    out = {"a": str(args.a), "b": str(args.b), "report": report}
    if args.output:
        Path(args.output).write_text(json.dumps(out, indent=1) + "\n")
    print(table(report, names), end="")
    return 0


# ---- native versus Rust (central-yzof.2) -----------------------------------
#
# ``compare NATIVE RUST --native-b NATIVE_B --differences FILE`` applies the
# central-yzof rules; README "Native comparison" is the full statement. In
# short: the native noise floor (NATIVE against NATIVE_B) is removed; entry and
# relog reliable rows are exact, with spawns paired by name, spawn IDs
# skipped and order compared over every shared copy; a count the native runs
# disagree on is a range; unreliable rows and gameplay are checked for
# missing and extra opcodes; positions, the client update count and the
# respawn delay are ranges against native (``gameplay``). Every remaining
# difference must match a row of the Rust repo's ``native-differences.json``,
# and anything unlisted fails.

EXACT_PHASES = ("entry", "relog")
KINDS = ("missing", "extra", "count", "length", "bytes")
RULES = ("deliberate", "range", "ignored")


def ranges_set(ranges) -> set[int]:
    return {i for start, end in ranges or [] for i in range(start, end + 1)}


SPAWN_OPCODES = ("0x5089", "0x6097")  # zone-entry/self and new spawns: a name, then the spawn ID (u32)
SELF_SPAWN_LENGTH = 430
POSITION_TOLERANCE = 1.0  # units on each axis, widened by the native runs' own spread
HEADING_TOLERANCE = 64  # of 4096 (about 5.6 degrees), widened likewise
RESPAWN_TOLERANCE = 3.0  # seconds, widened likewise


def is_spawn(op: str, rows: list[dict]) -> bool:
    """Server spawns only: the client's own 0x5089 (its zone-entry request) is an ordinary packet."""
    return op in SPAWN_OPCODES and all(r["dir"] == "s2c" for r in rows)


def spawn_name(row: dict) -> bytes:
    body = bytes.fromhex(row["body"])
    return body[:body.index(0)] if 0 in body else body


def spawn_base(row: dict) -> str:
    """A spawn's name without native's MakeNameUnique suffix (a_large_rat000 -> a_large_rat): the row selector."""
    return re.sub(rb"\d{3}$", b"", spawn_name(row)).decode("ascii", "replace")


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


def client_position(row: dict) -> list[float]:
    """A client OP_ClientUpdate body (observer.decode_client_update's layout)."""
    body = bytes.fromhex(row["body"])
    return [struct.unpack_from("<f", body, at)[0] for at in (18, 30, 26)]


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


def pairs_for(op: str, a: list[dict], b: list[dict]) -> tuple[list[tuple[dict, dict]], list[bytes], list[bytes]]:
    """Copies to compare: spawns by name (the epic's rule), everything else by order. Also returns the spawn
    names only ``a`` sends and only ``b`` sends, which are differences of their own."""
    xs, ys = [r for r in a if r["opcode"] == op], [r for r in b if r["opcode"] == op]
    if not is_spawn(op, xs + ys):
        return list(zip(xs, ys)), [], []
    by_name = collections.defaultdict(list)
    for y in ys:
        by_name[spawn_name(y)].append(y)
    out, only_a = [], []
    for x in xs:
        if by_name.get(spawn_name(x)):
            out.append((x, by_name[spawn_name(x)].pop(0)))
        else:
            only_a.append(spawn_name(x))
    only_b = [name for name, rows in by_name.items() for _ in rows]
    return out, only_a, only_b


def differences(native: list[dict], rust: list[dict], native_b: list[dict]) -> list[dict]:
    """Every native-versus-Rust difference left once the native noise floor is removed."""
    out = []
    pn, pr, pb = phases(native), phases(rust), phases(native_b)
    for phase in PHASES:
        gn, gr, gb = groups(pn[phase]), groups(pr[phase]), groups(pb[phase])
        for key in sorted(set(gn) | set(gr) | set(gb)):
            group = "/".join(key)
            a, b, c = gn.get(key, []), gr.get(key, []), gb.get(key, [])
            ca, cb, cc = (collections.Counter(r["opcode"] for r in rows) for rows in (a, b, c))
            exact = phase in EXACT_PHASES and key[2] == "reliable"
            base = {"phase": phase, "group": group}
            for op in sorted(set(ca) | set(cb)):
                low, high = min(ca[op], cc[op]), max(ca[op], cc[op])
                if low != high:  # the two native runs disagree: the native range bounds the Rust count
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
            def selector(op, row):  # spawns are compared per spawn (base name), everything else per opcode
                return spawn_base(row) if is_spawn(op, [row]) else None

            floor = collections.defaultdict(set)  # (opcode, spawn) -> bytes that differ between native runs
            for op in sorted(set(ca) & set(cc)):
                for x, y in pairs_for(op, a, c)[0]:
                    if x["len"] == y["len"] and not (x.get("redacted") or y.get("redacted")):
                        bx, by = bytes.fromhex(x["body"]), bytes.fromhex(y["body"])
                        floor[(op, selector(op, x))] |= {i for i in range(len(bx)) if bx[i] != by[i]}
            for op in sorted(shared):
                pairs, only_native, only_rust = pairs_for(op, a, b)
                _, native_a_only, native_b_only = pairs_for(op, a, c)
                for kind, names, noisy in (("missing", only_native, set(native_a_only)),
                                           ("extra", only_rust, set(native_b_only))):
                    for name in names:  # a spawn by a name the other server does not send
                        if name in noisy:  # one native run sends it and the other does not: noise
                            continue
                        spawn = re.sub(rb"\d{3}$", b"", name).decode("ascii", "replace")
                        out.append({**base, "opcode": op, "kind": kind, "spawn": spawn,
                                    "native": 1 if kind == "missing" else 0, "rust": 0 if kind == "missing" else 1})
                lengths, differing = collections.defaultdict(list), collections.defaultdict(set)
                for x, y in pairs:
                    key = selector(op, x)
                    if x["len"] != y["len"]:
                        lengths[key].append([x["len"], y["len"]])
                    elif not (x.get("redacted") or y.get("redacted")):
                        bx, by = bytes.fromhex(x["body"]), bytes.fromhex(y["body"])
                        skip = floor[(op, key)] | (spawn_volatile(x) if key is not None else set())
                        differing[key] |= {i for i in range(len(bx)) if bx[i] != by[i]} - skip
                for key in sorted(set(lengths) | set(differing), key=lambda k: k or ""):
                    who = {"spawn": key} if key is not None else {}
                    if lengths[key]:
                        out.append({**base, "opcode": op, "kind": "length", **who,
                                    "native": [n for n, _ in lengths[key]], "rust": [r for _, r in lengths[key]]})
                    if differing[key]:
                        out.append({**base, "opcode": op, "kind": "bytes", **who, "bytes": byte_ranges(differing[key])})
    return out


def self_spawn(rows: list[dict], phase: str, character: str = "Clientab") -> list[float] | None:
    for row in phases(rows)[phase]:
        if (row["opcode"] == "0x5089" and row["dir"] == "s2c" and row["len"] == SELF_SPAWN_LENGTH
                and spawn_name(row) == character.encode()):
            return spawn_position(row)
    return None


def last_client_position(rows: list[dict]) -> list[float] | None:
    updates = [r for r in phases(rows)["gameplay"] if r["opcode"] == "0x7dfc" and r["dir"] == "c2s"
               and r["len"] == 46]
    return client_position(updates[-1]) if updates else None


def client_updates(rows: list[dict]) -> int:
    return sum(1 for r in phases(rows)["gameplay"] if r["opcode"] == "0x7dfc" and r["dir"] == "c2s"
               and r["len"] == 46)


def respawn_seconds(result: dict) -> float | None:
    """The journey's own on-wire respawn delay (native: after OP_Death; Rust: after the delete)."""
    guest = result.get("_guest") or {}
    for m in guest.get("milestones", []):
        ev = m.get("evidence") or {}
        if m.get("name") == "respawn":
            native = (ev.get("respawn") or {}).get("seconds_after_death")
            return native if native is not None else ev.get("respawn_seconds_on_wire")
    return None


def gameplay(native, rust, native_b, results) -> list[str]:
    """The range rule for gameplay: positions and respawn timing against native, tolerances widened by the
    spread between the two native runs; the number of client position updates within half to twice the native
    range."""
    problems = []

    def within(what, n, b, r, tolerance, period=None):
        """Each axis of r within tolerance of n, widened by |n - b|; on a circle of ``period`` when given."""
        def distance(x, y):
            d = abs(x - y)
            return min(d, period - d) if period else d

        if n is None or r is None:
            if n != r:
                problems.append(f"{what}: native {n}, rust {r}")
            return
        spread = [distance(x, y) for x, y in zip(n, b)] if b is not None else [0.0] * len(n)
        for axis, (x, y, s) in enumerate(zip(n, r, spread)):
            if distance(x, y) > tolerance + s:
                problems.append(f"{what}: axis {axis} native {x} rust {y} (tolerance {tolerance + s})")

    for phase, what in (("entry", "entry spawn"), ("relog", "saved position (relog spawn)")):
        n, b, r = (self_spawn(rows, phase) for rows in (native, native_b, rust))
        within(what + " position", n and n[:3], b and b[:3], r and r[:3], POSITION_TOLERANCE)
        within(what + " heading", n and n[3:], b and b[3:], r and r[3:], HEADING_TOLERANCE, period=4096)
    within("client rest position", last_client_position(native), last_client_position(native_b),
           last_client_position(rust), POSITION_TOLERANCE)
    counts = sorted((client_updates(native), client_updates(native_b)))
    if not counts[0] / 2 <= client_updates(rust) <= counts[1] * 2:
        problems.append(f"client position updates: rust {client_updates(rust)}, native {counts}")
    if results["native"].get("variant") == "kill-respawn":
        n, b, r = (respawn_seconds(results[k]) for k in ("native", "native_b", "rust"))
        within("respawn seconds", [n] if n is not None else None, [b] if b is not None else None,
               [r] if r is not None else None, RESPAWN_TOLERANCE)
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


def outcome(results: dict) -> list[str]:
    """All three runs PASS the same journey; native and native_b are native, rust is Rust."""
    problems = []
    variants = {k: r.get("variant") for k, r in results.items()}
    if len(set(variants.values())) != 1:
        problems.append(f"variants differ: {variants}")
    for side, result in results.items():
        kind = "rust" if side == "rust" else "native"
        if result.get("server_kind", "rust") != kind:
            problems.append(f"{side} run {result.get('run_id')} is a {result.get('server_kind', 'rust')} run")
        if result.get("status") != "PASS":
            problems.append(f"{side} run {result.get('run_id')} is {result.get('status')} "
                            f"at {result.get('first_failed_milestone')}")
    return problems


def run_result(run: Path) -> dict:
    """A run's result.json, with its guest result (milestone evidence) as ``_guest``."""
    run = Path(run)
    path = run if run.name == "result.json" else run / "result.json"
    result = json.loads(path.read_text())
    guest = path.parent / "output/guest-result.json"
    result["_guest"] = json.loads(guest.read_text()) if guest.is_file() else {}
    return result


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


def compare(native, rust, native_b, rows, results: dict) -> dict:
    """``results`` maps native, native_b and rust to their run results."""
    diffs = []
    for d in differences(native, rust, native_b):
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
    problems = outcome(results)
    if not problems:
        problems = gameplay(native, rust, native_b, results)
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


def command_compare(args) -> int:
    try:
        rows = check_rows(json.loads(Path(args.differences).read_text()))
    except (OSError, ValueError) as error:
        print(f"differences file: {error}")
        return 2
    report = compare(load(args.native), load(args.rust), load(args.native_b), rows,
                     {"native": run_result(args.native), "native_b": run_result(args.native_b),
                      "rust": run_result(args.rust)})
    if args.output:
        Path(args.output).write_text(json.dumps(report, indent=1) + "\n")
    if args.emit:
        Path(args.emit).write_text(json.dumps(unlisted_rows(report), indent=1) + "\n")
    print(compare_table(report, opcode_names(args.opcodes)), end="")
    return 0 if report["passed"] else 1
