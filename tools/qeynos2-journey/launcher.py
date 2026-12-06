"""Validate the native character seed's launcher output through EQOXIDE_READY."""
from __future__ import annotations

import json
import re

API_PORT_RE = re.compile(r"API_PORT=(\d{1,5})")  # u16: never convert an unbounded digit run
U64_MAX = 2**64 - 1
MAX_PROBLEMS = 20
READY_KEYS = ("api_port", "session", "zone_epoch")


def _uint(value, maximum=None) -> bool:
    return type(value) is int and value >= 0 and (maximum is None or value <= maximum)


READY_TYPES = {"api_port": lambda v: _uint(v, 65535) and v > 0, "session": lambda v: isinstance(v, str) and v != "",
               "zone_epoch": lambda v: _uint(v, U64_MAX)}


def _strict_json(body: str):
    """JSON object with no duplicate keys and no NaN/Infinity constants."""
    def pairs(items):
        keys = [k for k, _ in items]
        if len(keys) != len(set(keys)):
            raise ValueError(f"duplicate keys {keys}")
        return dict(items)

    def constant(name):
        raise ValueError(f"non-standard constant {name}")

    return json.loads(body, object_pairs_hook=pairs, parse_constant=constant)


def parse(stdout: str) -> dict:
    """Parse complete stdout lines. Returns records plus any contract problems."""
    lines = stdout.split("\n")
    complete, partial = lines[:-1], lines[-1]
    out = {"api_port": None, "ready": None, "problems": []}
    if partial:
        out["problems"].append(f"unterminated stdout line {partial[:120]!r}")
    for i, line in enumerate(complete):
        match = API_PORT_RE.fullmatch(line)
        if match:
            if out["api_port"] is not None or out["ready"]:
                out["problems"].append(f"API_PORT not first and once (line {i})")
            out["api_port"] = int(match[1])
            continue
        kind, _, body = line.partition(" ")
        if kind != "EQOXIDE_READY":
            out["problems"].append(f"non-launcher stdout line {i}: {line[:120]!r}")
            continue
        try:
            record = _strict_json(body)
        except (ValueError, RecursionError) as error:
            out["problems"].append(f"{kind} body is not strict JSON (line {i}): {error}")
            continue
        if not isinstance(record, dict) or tuple(sorted(record)) != tuple(sorted(READY_KEYS)):
            out["problems"].append(f"{kind} keys {sorted(record) if isinstance(record, dict) else record}")
            continue
        wrong = [k for k in READY_KEYS if not READY_TYPES[k](record[k])]
        if wrong:
            out["problems"].append(f"{kind} field types {[(k, record[k]) for k in wrong]} (line {i})")
            continue
        if out["ready"] is not None:
            out["problems"].append(f"EQOXIDE_READY repeated (line {i})")
        out["ready"] = record
    if len(out["problems"]) > MAX_PROBLEMS:  # bounded evidence, with the total kept
        total = len(out["problems"])
        out["problems"] = out["problems"][:MAX_PROBLEMS] + [f"... {total - MAX_PROBLEMS} more problems"]
    return out


def ready_problems(parsed: dict, *, api_port: int, session: str, zone_epoch) -> list[str]:
    problems = list(parsed["problems"])
    if parsed["api_port"] != api_port:
        problems.append(f"API_PORT {parsed['api_port']} != {api_port}")
    ready = parsed["ready"]
    if ready is None:
        problems.append("no EQOXIDE_READY line")
    elif (ready["api_port"], ready["session"], ready["zone_epoch"]) != (api_port, session, zone_epoch):
        problems.append(f"EQOXIDE_READY {ready} disagrees with state (port {api_port}, session {session}, "
                        f"epoch {zone_epoch})")
    return problems
