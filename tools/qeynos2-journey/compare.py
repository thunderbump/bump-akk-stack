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
# central-yzof rules. The native noise floor (``noise NATIVE NATIVE_B``) is
# removed first: a count or a byte that differs between two native runs is
# never compared. Then:
#
# * entry and relog, reliable rows: exact. An opcode native sends and Rust
#   does not is ``missing``, the reverse ``extra``; ``count``, ``length`` and
#   ``bytes`` compare the k-th copy of each opcode on both sides. Order is
#   compared on the first copies of the opcodes both send; an order
#   difference cannot be listed.
# * entry and relog, unreliable rows, and all of gameplay: ``missing`` and
#   ``extra`` only. Gameplay is otherwise judged by outcome: both runs PASS
#   the same journey's milestones.
#
# Every remaining difference must match a row of the Rust repo's
# ``native-differences.json`` (format agreed with its owner): ``phases``,
# ``group``, ``opcode``, ``kind`` (and ``bytes`` covering every differing
# byte), with ``rule`` ``deliberate`` or ``ignored``, or ``range`` with
# ``range`` holding the Rust value. Anything unlisted fails.

EXACT_PHASES = ("entry", "relog")
KINDS = ("missing", "extra", "count", "length", "bytes")
RULES = ("deliberate", "range", "ignored")


def ranges_set(ranges) -> set[int]:
    return {i for start, end in ranges or [] for i in range(start, end + 1)}


def first_copies(rows: list[dict], keep: set[str]) -> list[str]:
    seen, out = set(), []
    for row in rows:
        if row["opcode"] in keep and row["opcode"] not in seen:
            seen.add(row["opcode"])
            out.append(row["opcode"])
    return out


def differences(native: list[dict], rust: list[dict], native_b: list[dict]) -> list[dict]:
    """Every native-versus-Rust difference left once the native noise floor is removed."""
    floor = noise(native, native_b)
    out = []
    pn, pr = phases(native), phases(rust)
    for phase in PHASES:
        gn, gr = groups(pn[phase]), groups(pr[phase])
        for key in sorted(set(gn) | set(gr)):
            group = "/".join(key)
            a, b = gn.get(key, []), gr.get(key, [])
            fl = floor.get(f"{phase}/{group}", {})
            ca = collections.Counter(r["opcode"] for r in a)
            cb = collections.Counter(r["opcode"] for r in b)
            noisy_counts = {op for op, (x, y) in fl.get("counts", {}).items() if x != y}
            exact = phase in EXACT_PHASES and key[2] == "reliable"
            base = {"phase": phase, "group": group}
            for op in sorted(set(ca) | set(cb)):
                if not cb[op]:
                    out.append({**base, "opcode": op, "kind": "missing", "native": ca[op], "rust": 0})
                elif not ca[op]:
                    out.append({**base, "opcode": op, "kind": "extra", "native": 0, "rust": cb[op]})
                elif exact and ca[op] != cb[op] and op not in noisy_counts:
                    out.append({**base, "opcode": op, "kind": "count", "native": ca[op], "rust": cb[op]})
            if not exact:
                continue
            shared = set(ca) & set(cb)
            order_a, order_b = first_copies(a, shared), first_copies(b, shared)
            if order_a != order_b:
                out.append({**base, "opcode": None, "kind": "order", "native": order_a, "rust": order_b})
            for op in sorted(shared):
                noisy = ranges_set((fl.get("bodies", {}).get(op) or {}).get("differing_bytes"))
                lengths, differing = [], set()
                for x, y in zip([r for r in a if r["opcode"] == op], [r for r in b if r["opcode"] == op]):
                    if x["len"] != y["len"]:
                        lengths.append([x["len"], y["len"]])
                    elif not (x.get("redacted") or y.get("redacted")):
                        bx, by = bytes.fromhex(x["body"]), bytes.fromhex(y["body"])
                        differing |= {i for i in range(len(bx)) if bx[i] != by[i]} - noisy
                if lengths:
                    out.append({**base, "opcode": op, "kind": "length", "native": [n for n, _ in lengths],
                                "rust": [r for _, r in lengths]})
                if differing:
                    out.append({**base, "opcode": op, "kind": "bytes", "bytes": byte_ranges(differing)})
    return out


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
        if not isinstance(row.get("reason"), str) or not row["reason"]:
            raise ValueError(f"{where}: reason is required")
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
                or row["opcode"] != difference["opcode"] or row["kind"] != difference["kind"]):
            continue
        if difference["kind"] == "bytes" and not ranges_set(difference["bytes"]) <= ranges_set(row["bytes"]):
            continue
        if row["rule"] == "range":
            low, high = row["range"]
            if not all(isinstance(v, (int, float)) and low <= v <= high for v in rust_values(difference)):
                continue
        return i
    return None


def outcome(native_result: dict, rust_result: dict) -> list[str]:
    """Gameplay outcome: both runs PASS the same journey."""
    problems = []
    if native_result.get("variant") != rust_result.get("variant"):
        problems.append(f"variants differ: {native_result.get('variant')} vs {rust_result.get('variant')}")
    for side, result in (("native", native_result), ("rust", rust_result)):
        if result.get("status") != "PASS":
            problems.append(f"{side} run {result.get('run_id')} is {result.get('status')} "
                            f"at {result.get('first_failed_milestone')}")
    return problems


def run_result(run: Path) -> dict:
    run = Path(run)
    return json.loads((run if run.name == "result.json" else run / "result.json").read_text())


def compare(native, rust, native_b, rows, native_result, rust_result) -> dict:
    diffs = differences(native, rust, native_b)
    used = set()
    for d in diffs:
        index = None if d["kind"] == "order" else covering(d, rows)
        d["row"] = index
        if index is not None:
            used.add(index)
            d["verdict"] = rows[index]["rule"]
        else:
            d["verdict"] = "UNLISTED"
    problems = outcome(native_result, rust_result)
    return {"differences": diffs, "outcome_problems": problems,
            "unused_rows": [i for i in range(len(rows)) if i not in used],
            "passed": not problems and all(d["verdict"] != "UNLISTED" for d in diffs)}


def compare_table(report: dict, names: dict[str, str]) -> str:
    lines = ["| Phase | Group | Opcode | Kind | Native | Rust | Verdict |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for d in report["differences"]:
        native = d.get("native", "")
        rust = d.get("rust", d.get("bytes", ""))
        op = f"{d['opcode']} {names.get(d['opcode'], '')}".strip() if d["opcode"] else ""
        lines.append(f"| {d['phase']} | {d['group']} | {op} | {d['kind']} | {native} | {rust} | {d['verdict']} |")
    for problem in report["outcome_problems"]:
        lines.append(f"| gameplay | | | outcome | | | FAIL: {problem} |")
    for i in report["unused_rows"]:
        lines.append(f"| | | | | | | unused differences row {i} |")
    lines.append(f"\n{'PASS' if report['passed'] else 'FAIL'}: "
                 f"{sum(d['verdict'] == 'UNLISTED' for d in report['differences'])} unlisted, "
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
        out.append(row)
    return out


def command_compare(args) -> int:
    try:
        rows = check_rows(json.loads(Path(args.differences).read_text()))
    except (OSError, ValueError) as error:
        print(f"differences file: {error}")
        return 2
    report = compare(load(args.native), load(args.rust), load(args.native_b), rows,
                     run_result(args.native), run_result(args.rust))
    if args.output:
        Path(args.output).write_text(json.dumps(report, indent=1) + "\n")
    if args.emit:
        Path(args.emit).write_text(json.dumps(unlisted_rows(report), indent=1) + "\n")
    print(compare_table(report, opcode_names(args.opcodes)), end="")
    return 0 if report["passed"] else 1
