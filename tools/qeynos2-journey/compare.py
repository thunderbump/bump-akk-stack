"""Compare two journey transcripts (``evidence/transcript.jsonl``).

``noise A B`` reports everything that differs between two runs of the same
journey on the same server: the noise floor (central-92xq). Each run's
application rows are split into phases by the journey's milestone marks:
``entry`` is everything before the ``move`` mark (login, world and zone
entry), ``relog`` everything from the ``relog`` mark (the second world and
zone entry), and ``gameplay`` what lies between. Within a phase, rows are
grouped by stream, direction and reliability.

* Reliable rows are aligned in order in every phase. The report lists order
  differences and, for each aligned opcode, its count, the pairs whose
  lengths differ and the byte ranges of the body that differ in any aligned
  pair of equal length.
* Unreliable rows are compared by count per opcode only, since timing
  decides how many there are.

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
            if key[2] == "reliable":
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
