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
API_PORT_RE = re.compile(r"API_PORT=(\d+)")
READY_KEYS = ("api_port", "session", "zone_epoch")
EXIT_KEYS = ("status", "reason", "command_id", "observed", "clock_ms")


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
            record = json.loads(body)
        except ValueError:
            out["problems"].append(f"{kind} body is not JSON (line {i})")
            continue
        keys = READY_KEYS if kind == "EQOXIDE_READY" else EXIT_KEYS
        if not isinstance(record, dict) or tuple(sorted(record)) != tuple(sorted(keys)):
            out["problems"].append(f"{kind} keys {sorted(record) if isinstance(record, dict) else record}")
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


def exit_problems(parsed: dict, returncode: int, *, status: str, command_id=None) -> list[str]:
    """Problems with a finished process's EXIT record and exit code."""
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
    return problems
