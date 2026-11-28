"""The headless client's launcher contract (bump-eqoxide 1097f46, PR 11).

docs/headless-player.md at 1097f4689e4889c59fba7a1244d962c353406b31: stdout
carries only launcher records, one per line; logs go to stderr.

* ``API_PORT=<port>`` as soon as the port is bound;
* ``EQOXIDE_READY {"api_port","session","zone_epoch"}`` once, at first Ready;
* ``EQOXIDE_EXIT {"status","reason","command_id","observed","clock_ms"}``
  last, exactly once.

The exit code follows the status (``EXIT_CODES``). This module only parses
and checks; guest.py decides when a contract is required.
"""

from __future__ import annotations

import json
import re

EXIT_CODES = {
    "camped": 0, "signal_logout": 0,
    "internal_error": 1, "network_panic": 1,
    "usage_error": 2, "profile_error": 2,
    "bind_failed": 3,
    "login_failed": 4,
    "session_lost": 5,
    "logout_incomplete": 6, "signal_forced": 6,
    "never_ready": 7,
}
API_PORT_RE = re.compile(r"API_PORT=(\d{1,5})")  # u16: never convert an unbounded digit run
U64_MAX = 2**64 - 1
MAX_PROBLEMS = 20
READY_KEYS = ("api_port", "session", "zone_epoch")
EXIT_KEYS = ("status", "reason", "command_id", "observed", "clock_ms")


def _uint(value, maximum=None) -> bool:
    return type(value) is int and value >= 0 and (maximum is None or value <= maximum)


def _opt_str(value) -> bool:
    return value is None or isinstance(value, str)


# Field types of the Rust records (crates/eqoxide-headless/src/process.rs at 1097f46):
# Readiness {api_port: u16, session: &str, zone_epoch: u64};
# Exit {status: Status, reason/observed: Option<&str>, command_id: Option<String>, clock_ms: u64}.
READY_TYPES = {"api_port": lambda v: _uint(v, 65535) and v > 0, "session": lambda v: isinstance(v, str) and v != "",
               "zone_epoch": lambda v: _uint(v, U64_MAX)}
EXIT_TYPES = {"status": lambda v: isinstance(v, str) and v in EXIT_CODES, "reason": _opt_str,
              "command_id": _opt_str, "observed": _opt_str, "clock_ms": lambda v: _uint(v, U64_MAX)}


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
    out = {"api_port": None, "ready": None, "exit": None, "problems": [], "lines": len(complete)}
    if partial:
        out["problems"].append(f"unterminated stdout line {partial[:120]!r}")
    for i, line in enumerate(complete):
        match = API_PORT_RE.fullmatch(line)
        if match:
            if out["api_port"] is not None or out["ready"] or out["exit"]:
                out["problems"].append(f"API_PORT not first and once (line {i})")
            out["api_port"] = int(match[1])
            continue
        kind, _, body = line.partition(" ")
        if kind not in ("EQOXIDE_READY", "EQOXIDE_EXIT"):
            out["problems"].append(f"non-launcher stdout line {i}: {line[:120]!r}")
            continue
        try:
            record = _strict_json(body)
        except (ValueError, RecursionError) as error:
            out["problems"].append(f"{kind} body is not strict JSON (line {i}): {error}")
            continue
        keys = READY_KEYS if kind == "EQOXIDE_READY" else EXIT_KEYS
        types = READY_TYPES if kind == "EQOXIDE_READY" else EXIT_TYPES
        if not isinstance(record, dict) or tuple(sorted(record)) != tuple(sorted(keys)):
            out["problems"].append(f"{kind} keys {sorted(record) if isinstance(record, dict) else record}")
            continue
        wrong = [k for k in keys if not types[k](record[k])]
        if wrong:
            out["problems"].append(f"{kind} field types {[(k, record[k]) for k in wrong]} (line {i})")
            continue
        if kind == "EQOXIDE_READY":
            if out["ready"] is not None or out["exit"] is not None:
                out["problems"].append(f"EQOXIDE_READY repeated or after EXIT (line {i})")
            out["ready"] = record
        else:
            if out["exit"] is not None:
                out["problems"].append(f"EQOXIDE_EXIT repeated (line {i})")
            if i != len(complete) - 1:
                out["problems"].append(f"EQOXIDE_EXIT is not the last line (line {i})")
            out["exit"] = record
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


def exit_problems(parsed: dict, returncode: int, *, status: str, command_id=None, reason=None,
                  observed=None, check_reason: bool = False, check_observed: bool = False) -> list[str]:
    """Problems with a finished process's EXIT record and exit code.

    ``command_id``/``reason``/``observed`` are compared when given (or when the
    matching ``check_*`` flag asks for an exact None).
    """
    problems = list(parsed["problems"])
    record = parsed["exit"]
    if record is None:
        return problems + ["no EQOXIDE_EXIT line"]
    if record["status"] != status:
        problems.append(f"EQOXIDE_EXIT status {record['status']} != {status} ({record})")
    if EXIT_CODES.get(record["status"]) != returncode:
        problems.append(f"exit code {returncode} does not match status {record['status']} "
                        f"(expected {EXIT_CODES.get(record['status'])})")
    if command_id is not None and record["command_id"] != command_id:
        problems.append(f"EQOXIDE_EXIT command_id {record['command_id']} != {command_id}")
    if (reason is not None or check_reason) and record["reason"] != reason:
        problems.append(f"EQOXIDE_EXIT reason {record['reason']} != {reason}")
    if (observed is not None or check_observed) and record["observed"] != observed:
        problems.append(f"EQOXIDE_EXIT observed {record['observed']} != {observed}")
    return problems
