"""The client core's L0 in the sealed hold (central-00d6.2.6): ``core-run`` and ``core-diff``.

``core-run`` starts a sealed hold (``run --sealed --raw-datagrams``, native or Rust) and joins one container to its
network namespace, as stock-run joins the stock client. The container runs the journey image, read-only, with no
game files: the core binary at ``/core/client`` (read-only), the hold's ``/hold.json`` (read-only) and ``/out``.
``core/session.sh`` refuses anything but a loopback-only namespace (exit 3), then runs
``/core/client --hold /hold.json --login 127.0.0.1:5999 --events /out/events.jsonl --stream /out/stream.jsonl``.
The binary's contract (central-00d6.2.7) is in the README. The run passes when the binary exits 0, the hold passes,
the transcript has two Qeynos2 sessions that camped (``stockcompare.l0_complete``), core-diff passes and the stream
check passes.

The stream check (``stream_check``, central-00d6.3.3) holds the core's stream (central-00d6.3.2) against the
observer's transcript: every server packet the transcript has in a zone session before the server's disconnect
(the core leaves the zone on it), with an opcode the stream's header lists, must have one record with the same ``op``
and ``crc`` (``zlib.crc32`` of the body) in the same zone session, counting duplicates. Records without a captured
packet are listed but do not fail the check. The transcript's Nth zone session (a session request starts one, even on
a reused port) pairs with the stream's ``entry`` N: its records up to that ``zone_left``, in file order.

``core-diff`` compares one transcript's client-to-server rows with ``references-l0``, under compare's rules and
differences file (``compare.differences``, ``compare.verdicts``). Its phases (``c2s_phases``) are compare's plus
``quit``: ``entry`` (login, world, the first zone-in up to ClientReady), ``gameplay`` (both idles and camps),
``relog`` (the second world login and zone-in up to ClientReady) and ``quit`` (the world login after the second
camp, and what follows); all but gameplay are exact. On top of compare's rules it checks:

* app counts outside compare's exact groups (the gameplay phase, unreliable rows), each within the references'
  range (compare itself checks only that they are present);
* session-layer counts (phase ``session``, group ``STREAM/c2s/session``, opcode the session kind, ``resent`` for
  reliable rows sent more than once, ``undecoded`` for client datagrams the transcript could not decode,
  ``crc_bad`` for client rows whose CRC failed, ``combined`` for combined datagrams (``00 03``) or
  ``app_combined`` for application groups (``00 19``), the last two read from the raw dump that must sit beside
  each transcript (``framing_counts``)), each within the references' range;
* send intervals (kind ``interval``): the median gap of each client opcode every reference sends at least
  ``PERIODIC_MIN`` times in the gameplay phase, and every gap between statistics requests
  (``session_stats_request_first``, the first gap of each session, and ``session_stats_request``, the later ones),
  within the references' range widened by ``INTERVAL_SLACK_S``.

``core-run --script l1`` (central-00d6.4.6) replays a references-l1 run's inputs (``replay_inputs``, timed from
``entry_anchor``) with the prepared client mounted read-only at ``/eq``, and passes on the movement comparison;
``--script follow`` runs two cores on the hold's second account and checks the follower kept up (``follow_check``).
The README has both pass rules.

Against ``references-l1`` (stock mode l1), ``core-diff`` runs the movement comparison instead (``movement.py``,
central-00d6.4.7), with its own differences file and, given ``--stream``, the own check.
"""
from __future__ import annotations

import collections
import json
import math
import shutil
import statistics
import subprocess
import sys
import time
import zlib
from pathlib import Path

import compare as C
import fixture as F
import host as H
import movement as M
import stock
import stockcompare as SC
import transcript as T

APP_PHASES = C.PHASES + ("quit",)
EXACT_PHASES = C.EXACT_PHASES + ("quit",)
PHASES = APP_PHASES + ("session",)
KINDS = C.KINDS + ("interval",)
PERIODIC_MIN = 10
INTERVAL_SLACK_S = 0.05  # one frame at 20 fps: the real client's sends follow its frame rate
LOGIN = "127.0.0.1:5999"
CLIENT_TIMEOUT = 600
EXIT_NAMES = {0: "complete", 1: "failure", 2: "usage", 3: "network refused", 10: "login refused",
              11: "missing server packet", 12: "lost session", 101: "panic", 124: "timeout"}
SESSION_SCRIPT = H.HERE / "core/session.sh"
RAW = "raw-datagrams.jsonl"
SCRIPTS = ("l0", "l1", "follow")
HP_UPDATE = "0x2828"
ZONE_ENTRY = "0x5089"
FOLLOW_REACH = 10 + 5  # the follow script's range, plus 5 units
FOLLOW_SETTLE_S = 3.0  # the follower gets this long after the walker starts moving
RELIABLE = tuple(bytes([op]) for op in range(0x09, 0x0d))  # reliable packets, 00 09 to 00 0c
FRAGMENT = tuple(bytes([op]) for op in range(0x0d, 0x11))  # fragment pieces, 00 0d to 00 10


def load(path: Path) -> list[dict]:
    return [r for r in map(json.loads, Path(path).read_text().splitlines()) if r["layer"] != "mark"]


def c2s_phases(rows: list[dict]) -> dict[str, list[dict]]:
    """Client-to-server app rows by phase (the module docstring). As in ``compare.phases``, the world session request
    after a camp starts the next phase, and rows of sessions that began before it stay in gameplay."""
    out = {phase: [] for phase in APP_PHASES}
    phase, camps, active, previous = "entry", 0, set(), set()
    for r in rows:
        if r["dir"] != "c2s":
            continue
        session = (r["stream"], r["client"])
        if r.get("kind") == "session_request":
            if phase == "gameplay" and camps and r["stream"] == "world":
                phase, previous = ("relog" if camps == 1 else "quit"), set(active)
            previous.discard(session)
        active.add(session)
        if r["layer"] == "app":
            out["gameplay" if session in previous else phase].append(r)
            if r["stream"] == "zone" and r["opcode"] == C.READY:
                phase = "gameplay"
            if r["stream"] == "zone" and r["opcode"] == C.CAMP:
                camps += 1
    return out


def session_counts(rows: list[dict]) -> collections.Counter:
    counts = collections.Counter((r["stream"], r["kind"]) for r in rows
                                 if r["layer"] == "session" and r["dir"] == "c2s")
    counts.update((r["stream"], "resent") for r in rows if r["dir"] == "c2s" and r.get("copies", 1) > 1)
    counts.update((r["stream"], "undecoded") for r in rows if r["layer"] == "undecoded" and r["dir"] == "c2s")
    counts.update((r["stream"], "crc_bad") for r in rows if r["dir"] == "c2s" and r.get("crc") == "bad")
    return counts


def framing_counts(raw: Path) -> collections.Counter:
    """(stream, kind) -> the client's combined datagrams (``combined``, 00 03) as they went on the wire, resends
    included, and its application groups (``app_combined``, 00 19), each reliable one once by its sequence as the
    transcript sees it: alone, in a combined datagram, in a reliable packet or at the start of fragments. Read from the
    hold's raw dump (``transcript.raw_lines``), decoded as ``transcript.decode`` does: a session request with a new
    connect code starts a session, the session response sets the CRC and compression, and a datagram that does not
    inflate is skipped (``decode`` makes it an undecoded row) unless it is the client's unencoded disconnect."""
    streams = dict(zip(F.NATIVE_PORTS, ("login", "world", "zone")))
    sessions, counts = {}, collections.Counter()

    def walk(stream, session, data):
        if data[:2] == b"\x00\x03":
            at = 2
            while at < len(data):
                walk(stream, session, data[at + 1:at + 1 + data[at]])
                at += 1 + data[at]
        elif data[:2] == b"\x00\x19":
            counts[(stream, "app_combined")] += 1
        elif data[:1] == b"\x00" and data[1:2] in RELIABLE + FRAGMENT and len(data) >= 4:
            channel, seq = (data[1] - 0x09) % 4, int.from_bytes(data[2:4], "big")
            seen, left = session["seen"].setdefault(channel, set()), session["left"]
            if seq in seen:
                return  # a resend: counted under resent
            seen.add(seq)
            if data[1:2] in RELIABLE:
                body = data[4:]
            elif left.get(channel, 0) > 0:  # a later piece of a fragmented packet
                left[channel] -= len(data) - 4
                return
            else:  # the first piece: a u32 total length, then the packet's start
                left[channel] = int.from_bytes(data[4:8], "big") - len(data[8:])
                body = data[8:]
            if body[:2] == b"\x00\x19":
                counts[(stream, "app_combined")] += 1

    for line in Path(raw).read_text().splitlines():
        r = json.loads(line)
        payload, to_server = bytes.fromhex(r["payload"]), r["dst"] in streams
        key = (r["src"], r["dst"]) if to_server else (r["dst"], r["src"])
        if payload[:2] == b"\x00\x01":
            if key not in sessions or sessions[key]["code"] != payload[6:10]:  # a retry keeps its session
                sessions[key] = {"code": payload[6:10], "crc": 0, "passes": (0, 0), "seen": {}, "left": {}}
            continue
        session = sessions.setdefault(key, {"code": b"", "crc": 0, "passes": (0, 0), "seen": {}, "left": {}})
        if payload[:2] == b"\x00\x02" and len(payload) >= 15:
            session.update(crc=payload[10], passes=(payload[11], payload[12]))
        elif to_server:
            crc = session["crc"]
            data = payload[:len(payload) - crc] if crc and payload[:2] != b"\x00\x1d" else payload
            if 1 in session["passes"]:
                try:
                    data = T._decompress(data, 2 if data[:1] == b"\x00" else 1, [])
                except zlib.error:
                    if not (data[:2] == b"\x00\x05" and data[2:6] == session["code"]):
                        continue
            stream = streams[r["dst"]]
            if data[:2] == b"\x00\x03":
                counts[(stream, "combined")] += 1
            walk(stream, session, data)
    return counts


def gaps_median(times: list[float]) -> float | None:
    gaps = [b - a for a, b in zip(times, times[1:])]
    return round(statistics.median(gaps), 4) if gaps else None


def intervals(rows: list[dict], phases: dict[str, list[dict]], periodic: set[tuple] | None) -> dict[tuple, tuple]:
    """(phase, group, opcode) -> (shortest, longest) send gap: the median gap twice for an app opcode, and every
    gap's bounds for the statistics requests, so no session's gap can hide behind another's. ``periodic`` limits the
    app opcodes; None keeps those sent at least PERIODIC_MIN times (a reference's own)."""
    out = {}
    times = collections.defaultdict(list)
    for r in phases["gameplay"]:
        times[("gameplay", C.group_name(r), r["opcode"])].append(r["t"])
    for key, ts in times.items():
        if len(ts) > 1 and ((key in periodic) if periodic is not None else len(ts) >= PERIODIC_MIN):
            out[key] = (gaps_median(ts),) * 2  # a run that sent it once has no interval: reported as None
    stats, sessions = collections.defaultdict(list), collections.Counter()
    for r in rows:  # one list per session: a session request starts the next, even on a reused port
        if r["layer"] == "session" and r["dir"] == "c2s" and r["kind"] == "session_request":
            sessions[(r["stream"], r["client"])] += 1
        if r["layer"] == "session" and r["dir"] == "c2s" and r["kind"] == "session_stats_request":
            stats[(r["stream"], r["client"], sessions[(r["stream"], r["client"])])].append(r["t"])
    first, later = collections.defaultdict(list), collections.defaultdict(list)
    for (stream, *_), ts in stats.items():
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        first[stream] += gaps[:1]
        later[stream] += gaps[1:]
    for name, found in (("session_stats_request_first", first), ("session_stats_request", later)):
        for stream, gaps in found.items():
            if gaps:
                out[("session", f"{stream}/c2s/session", name)] = (round(min(gaps), 4), round(max(gaps), 4))
    return out


def counted(base: dict, op: str, value: int, samples: list[int]) -> dict | None:
    """compare's count rule for one value against the references' samples."""
    low, high = min(samples), max(samples)
    if value == 0 and low > 0:
        return {**base, "opcode": op, "kind": "missing", "native": [low, high], "rust": 0}
    if high == 0 and value > 0:
        return {**base, "opcode": op, "kind": "extra", "native": 0, "rust": value}
    if not low <= value <= high:
        return {**base, "opcode": op, "kind": "count", "native": [low, high], "rust": value}
    return None


def core_differences(run_rows: list[dict], references: list[list[dict]], run_framing: collections.Counter,
                     ref_framing: list[collections.Counter]) -> list[dict]:
    """Every client-to-server difference between the run and the references (the run's values in ``rust``), with
    each one's ``framing_counts``."""
    run, refs = c2s_phases(run_rows), [c2s_phases(rows) for rows in references]
    out = C.differences(refs[0], run, refs[1:], APP_PHASES, EXACT_PHASES)
    for phase in APP_PHASES:  # counts compare leaves unchecked: in the run and a reference, out of the range
        mine = collections.Counter((C.group_name(r), r["opcode"]) for r in run[phase])
        theirs = [collections.Counter((C.group_name(r), r["opcode"]) for r in ref[phase]) for ref in refs]
        for group, op in sorted(mine):
            samples = [t[(group, op)] for t in theirs]
            exact = phase in EXACT_PHASES and group.endswith("/reliable")
            if not exact and max(samples) > 0:  # compare reports the run's missing and all-zero extra ones
                found = counted({"phase": phase, "group": group}, op, mine[(group, op)], samples)
                if found:
                    out.append(found)
    mine = session_counts(run_rows) + run_framing
    theirs = [session_counts(rows) + framing for rows, framing in zip(references, ref_framing)]
    for stream, kind in sorted(set(mine).union(*theirs)):
        found = counted({"phase": "session", "group": f"{stream}/c2s/session"}, kind, mine[(stream, kind)],
                        [t[(stream, kind)] for t in theirs])
        if found:
            out.append(found)
    ref_intervals = [intervals(rows, phases, None) for rows, phases in zip(references, refs)]
    shared = set.intersection(*(set(i) for i in ref_intervals))
    run_intervals = intervals(run_rows, run, {k for k in shared if k[0] == "gameplay"})
    for key in sorted(shared):
        phase, group, op = key
        low = min(i[key][0] for i in ref_intervals) - INTERVAL_SLACK_S
        high = max(i[key][1] for i in ref_intervals) + INTERVAL_SLACK_S
        value = run_intervals.get(key)
        if value is None or not low <= value[0] <= value[1] <= high:
            shown = value and (value[0] if value[0] == value[1] else list(value))
            out.append({"phase": phase, "group": group, "opcode": op, "kind": "interval",
                        "native": [round(low, 4), round(high, 4)], "rust": shown})
    return out


def reference_dirs(directory: Path, run_transcript: Path) -> list[Path]:
    """Passing native l0 references, leaving out the run itself (a reference can be compared with the others)."""
    out = []
    for ref in sorted(p for p in Path(directory).iterdir() if p.is_dir()):
        if (ref / "transcript.jsonl").resolve() == Path(run_transcript).resolve():
            continue
        manifest = json.loads((ref / "manifest.json").read_text())
        if (manifest.get("server_kind"), manifest.get("status"), manifest.get("stock_mode")) != ("native", "PASS", "l0"):
            raise ValueError(f"{ref}: need a passing native l0 reference")
        out.append(ref)
    if len(out) < 2:
        raise ValueError("core-diff requires at least two native l0 references")
    return out


def diff(transcript: Path, reference_dir: Path, rows: list[dict]) -> dict:
    refs = reference_dirs(reference_dir, transcript)
    raws = [Path(transcript).with_name(RAW)] + [r / RAW for r in refs]
    if missing := [str(p) for p in raws if not p.is_file()]:
        raise ValueError(f"core-diff needs each transcript's {RAW} beside it: missing {missing}")
    run_framing, *ref_framing = map(framing_counts, raws)
    found, unused = C.verdicts(core_differences(load(transcript), [load(r / "transcript.jsonl") for r in refs],
                                                run_framing, ref_framing), rows)
    return {"run": str(transcript), "references": [str(r) for r in refs], "differences": found,
            "outcome_problems": [], "unused_rows": unused,
            "passed": all(d["verdict"] not in ("UNLISTED", "AMBIGUOUS") for d in found)}


def stream_sessions(records: list[dict], ops: set[str]) -> dict[int, list[dict]]:
    """entry -> the records with a listed ``op``, in file order, each zone session ending at its ``zone_left``.
    Records after the last ``zone_left`` (a binary that stopped mid-session) belong to the next entry."""
    out, current = {}, []
    for record in records:
        if record.get("kind") == "zone_left":
            out[record["entry"]] = current
            current = []
        elif record.get("op") in ops:
            current.append(record)
    if current:
        out[max(out, default=0) + 1] = current
    return out


def captured_sessions(rows: list[dict], ops: set[str]) -> list[list[dict]]:
    """The transcript's zone sessions in order, as the core could see them: the server's app rows with a listed
    opcode, up to the session's first server ``session_disconnect`` (the core leaves the zone on it). A client
    session request starts a session, even on a reused port, unless it retries one the server has not answered."""
    out, answered, ended = [], False, False
    for r in rows:
        if r["stream"] != "zone":
            continue
        if r.get("kind") == "session_request" and r["dir"] == "c2s":
            if not out or answered:
                out.append([])
                answered = ended = False
        elif out and r["dir"] == "s2c":
            answered = True
            if r.get("kind") == "session_disconnect":
                ended = True
            elif r["layer"] == "app" and r["opcode"] in ops and not ended:
                out[-1].append(r)
    return out


def first(items: list[dict], key, budget: collections.Counter) -> list[dict]:
    """The items whose key still has budget, in order, each spending one: which copies a count difference is."""
    out = []
    for item in items:
        if budget[key(item)] > 0:
            budget[key(item)] -= 1
            out.append(item)
    return out


def stream_check(transcript: Path, stream: Path) -> dict:
    """Each zone session's recorded server packets against the transcript's (the module docstring). It passes when
    no captured packet lacks its record (``missing``); records without a captured packet are listed (``extra``)."""
    records = [json.loads(line) for line in Path(stream).read_text().splitlines() if line.strip()]
    header = next((r for r in records if r.get("kind") == "stream"), None)
    if header is None:
        raise ValueError(f"{stream} has no stream header")
    ops = set(header["ops"])
    captured, recorded = captured_sessions(load(transcript), ops), stream_sessions(records, ops)
    packet = lambda r: (r["opcode"], f"{zlib.crc32(bytes.fromhex(r['body'])):08x}")
    record = lambda r: (r["op"], r["crc"])
    sessions = []
    for entry in range(1, max(len(captured), max(recorded, default=0)) + 1):
        rows = captured[entry - 1] if entry <= len(captured) else []
        mine = recorded.get(entry, [])
        seen, kept = collections.Counter(map(packet, rows)), collections.Counter(map(record, mine))
        sessions.append({
            "entry": entry, "captured": len(rows), "recorded": len(mine),
            "missing": [{"t": r["t"], "op": r["opcode"], "len": r["len"]} for r in first(rows, packet, seen - kept)],
            "extra": [{"t": r["t"], "op": r["op"], "kind": r["kind"]} for r in first(mine, record, kept - seen)]})
    return {"transcript": str(transcript), "stream": str(stream), "ops": sorted(ops), "sessions": sessions,
            "passed": bool(sessions) and not any(s["missing"] for s in sessions)}


def write_stream_check(report: dict, names: dict[str, str], output: Path) -> None:
    H.write_json(output / "stream-check.json", report)
    lines = ["# The core's stream against the observer's capture", "", f"Stream `{report['stream']}`", "",
             "| Entry | Captured | Recorded | Missing | Extra |", "| --- | --- | --- | --- | --- |"]
    for s in report["sessions"]:
        lines.append(f"| {s['entry']} | {s['captured']} | {s['recorded']} | {len(s['missing'])} | {len(s['extra'])} |")
    for s in report["sessions"]:
        for what in ("missing", "extra"):
            for r in s[what]:
                lines.append(f"- entry {s['entry']} {what}: t {r['t']} {r['op']} {names.get(r['op'], '')}"
                             + (f" ({r['kind']})" if "kind" in r else f", {r['len']} bytes"))
    lines += ["", "PASS" if report["passed"] else "FAIL"]
    (output / "stream-check.md").write_text("\n".join(lines) + "\n")


def write_diff(report: dict, names: dict[str, str], output: Path) -> None:
    H.write_json(output / "core-diff.json", report)
    level = "L1" if "steps" in report else "L0"
    lines = [f"- {v['group']} say {v['say']}: bytes {v['bytes']} vary among the references" for v in
             report.get("varying", [])]
    if "steps" in report and not report["own_checked"]:
        lines.append("- own records: not checked (no --stream)")
    (output / "core-diff.md").write_text(f"# Client core against the real client's {level} references\n\n"
                                         f"Run `{report['run']}`\n\n" + C.compare_table(report, names, "Core")
                                         + "".join(f"{line}\n" for line in lines))


def read_rows(path, movement: bool = False) -> list[dict]:
    """The core's differences file: L0's phases and kinds, or the movement comparison's (a file of its own)."""
    rows = json.loads(Path(path).read_text())
    phases, kinds = (M.PHASES, M.KINDS) if movement else (PHASES, KINDS)
    return C.check_rows(rows, phases, kinds, allow_modes=False)


def stock_mode(directory: Path) -> str | None:
    """The stock mode of the references in a directory (its first reference's manifest), or None."""
    for ref in sorted(p for p in Path(directory).iterdir() if p.is_dir()):
        return json.loads((ref / "manifest.json").read_text()).get("stock_mode")
    return None


def command_core_diff(args) -> int:
    try:
        references = Path(args.references)
        if stock_mode(references) == "l1":
            report = M.diff(Path(args.transcript), references, read_rows(args.differences, movement=True), load,
                            Path(args.stream) if args.stream else None)
        else:
            if args.stream:
                raise ValueError("--stream goes with l1 references only (the own check)")
            report = diff(Path(args.transcript), references, read_rows(args.differences))
    except (OSError, ValueError, KeyError) as error:
        print(f"core-diff: {error}", file=sys.stderr)
        return H.EXIT_USAGE
    names = SC.opcode_names(args.opcodes) if args.opcodes else {}
    Path(args.output).mkdir(parents=True, exist_ok=True)
    write_diff(report, names, Path(args.output))
    print(C.compare_table(report, names, "Core"), end="")
    return H.EXIT_PASS if report["passed"] else H.EXIT_FAIL


def core_binary(args) -> tuple[Path, dict]:
    """The binary core-run mounts and where it came from: ``--build``'s ``core_binary`` (a build-server folder or its
    build.json), refused unless the file still has the recorded hash, or ``--binary`` as given."""
    if args.binary:
        return Path(args.binary).resolve(), {}
    record_path = Path(args.build).expanduser()
    record_path = record_path if record_path.is_file() else record_path / "build.json"
    try:
        build = json.loads(record_path.read_text())
    except (OSError, ValueError) as error:
        raise H.UsageError(f"--build: {error}") from error
    found = build.get("core_binary")
    if not found:
        raise H.UsageError(f"--build {record_path}: build-server built no {H.CORE_PACKAGE} at {build.get('commit')}")
    path = Path(found["path"])
    if not path.is_file() or H.sha256(path) != found["sha256"]:
        raise H.UsageError(f"--build {record_path}: {path} is missing or no longer matches its recorded sha256")
    return path, {"build": str(record_path), "commit": build["commit"]}


def client_command(args, binary: Path, ready: dict, name: str, evidence: Path, hold: Path,
                   more: tuple = ()) -> list[str]:
    """The core's container: the hold's namespace, read-only, no game files but L1's ``more`` mounts (see the
    module docstring). ``more`` is (source, destination) pairs, mounted read-only."""
    argv = ["docker", "--host", ready["docker_host"], "run", "--rm", "--name", name, "--label", ready["join_label"],
            "--pull", "never", "--network", f"container:{ready['container']}", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", *stock.CLIENT_LIMITS, "--cpus", "2", "--read-only",
            "--tmpfs", "/tmp:rw,nosuid,nodev,mode=1777"]
    mounts = ((binary, "/core/client", True), (SESSION_SCRIPT, "/session.sh", True), (hold, "/hold.json", True),
              (evidence, "/out", False), *((src, dst, True) for src, dst in more))
    for src, dst, readonly in mounts:
        argv += ["--mount", f"type=bind,src={src},dst={dst}" + (",readonly" if readonly else "")]
    script = [] if args.script == "l0" else ["--install", "/eq", "--script", args.script]
    if args.script == "l1":
        script += ["--inputs", "/inputs.jsonl"]
    return argv + ["--entrypoint", "/bin/sh", args.image, "/session.sh", LOGIN, *script]


def entry_anchor(rows: list[dict]) -> float:
    """The capture time the L1 script's inputs are timed from: the server's first HPUpdate after the client's
    ClientReady that names the player's own spawn (the ID in the client's own ClientUpdate), when the core reports
    its zone entry."""
    zone = [r for r in rows if r.get("layer") == "app" and r["stream"] == "zone"]
    own = next(r for r in zone if r["dir"] == "c2s" and r["opcode"] == M.UPDATE)
    spawn = bytes.fromhex(own["body"])[2:4]
    ready = next(r["t"] for r in zone if r["dir"] == "c2s" and r["opcode"] == C.READY)
    return next(r["t"] for r in zone if r["dir"] == "s2c" and r["opcode"] == HP_UPDATE and r["t"] >= ready
                and bytes.fromhex(r["body"])[:2] == spawn)


def replay_inputs(reference: Path) -> list[dict]:
    """A reference's inputs for the core's L1 script, each ``t`` rewritten as seconds after its entry anchor."""
    at = entry_anchor(load(reference / "transcript.jsonl"))
    return [{**i, "t": round(i["t"] - at, 4)}
            for i in map(json.loads, (reference / "inputs.jsonl").read_text().splitlines())]


def core_inputs(events: Path, started_unix: float) -> list[dict]:
    """The core's ``input`` events as ``inputs.jsonl``, on the capture's clock (``unix`` less its start)."""
    out = []
    for event in map(json.loads, events.read_text().splitlines()):
        if event.get("event") == "input":
            out.append({"t": round(event["unix"] - started_unix, 4), "kind": event["kind"],
                        **{k: event[k] for k in ("key", "text") if k in event}})
    return out


def follow_check(rows: list[dict]) -> dict:
    """The follow script's outside check: at each of the walker's (Clientcd's) client updates from FOLLOW_SETTLE_S
    after its first moving one to its last, the follower (Clientab) is within FOLLOW_REACH of it, the follower taken
    where its last update says it is by then: that update's position moved on by its own velocity (the deltas × 20
    units a second) to the walker's time, as other clients show it. At the real client's cadence a moving player
    sends about one update a second, so its last packet alone can be some 13 units behind at walking speed (Sol's
    stock-cadence measurement for central-00d6.4.4: the packet distance's p95 15.6, the extrapolated one's 13.5
    against the true 13.4). Each sample reports both distances. Each core's updates are its zone session's, the
    session named by the client's ZoneEntry."""
    names, updates = {}, collections.defaultdict(list)
    for r in rows:
        if r.get("layer") != "app" or r["stream"] != "zone" or r["dir"] != "c2s":
            continue
        if r["opcode"] == ZONE_ENTRY:
            names[r["client"]] = bytes.fromhex(r["body"])[4:].split(b"\0")[0].decode(errors="replace")
        elif r["opcode"] == M.UPDATE:
            updates[r["client"]].append((r["t"], M.decode(r["body"])))
    by_name = {name: updates[port] for port, name in names.items()}
    walker, follower = by_name.get(H.HOLD_CHARACTER_2, []), by_name.get("Clientab", [])
    moving = [t for t, u in walker if not M.at_rest(u)]
    report = {"walker": H.HOLD_CHARACTER_2, "follower": "Clientab", "reach": FOLLOW_REACH, "checked": 0,
              "too_far": [], "samples": [], "passed": False}
    if not moving or not follower:
        report["error"] = "no walker movement" if not moving else "no follower updates"
        return report
    for t, u in walker:
        if moving[0] + FOLLOW_SETTLE_S <= t <= moving[-1]:
            behind = [(ft, f) for ft, f in follower if ft <= t]
            if behind:
                ft, f = behind[-1]
                packet = math.hypot(u["x"] - f["x"], u["y"] - f["y"])
                x, y = f["x"] + f["dx"] * 20 * (t - ft), f["y"] + f["dy"] * 20 * (t - ft)
                distance = math.hypot(u["x"] - x, u["y"] - y)
            else:
                packet = distance = math.inf
            report["checked"] += 1
            report["samples"].append({"t": t, "distance": round(distance, 3), "packet": round(packet, 3)})
            if distance > FOLLOW_REACH:
                report["too_far"].append({"t": t, "distance": round(distance, 3), "packet": round(packet, 3)})
    report["passed"] = report["checked"] > 0 and not report["too_far"]
    return report


def follow_hold(ready: dict, path: Path) -> Path:
    """The follow script's ``/hold.json``: the hold's login with the second account's as ``second``."""
    hold = json.loads(Path(ready["hold"]).read_text())
    hold["second"] = json.loads(Path(ready["hold2"]).read_text())
    path.touch(mode=0o600)
    path.write_text(json.dumps(hold))
    return path


def command_core_run(args) -> int:
    if bool(args.native) == bool(args.server) or bool(args.server) != bool(args.server_revision):
        raise H.UsageError("pass --native BUNDLE, or --server BIN --server-revision SHA")
    if args.inputs and args.script != "l1":
        raise H.UsageError("--inputs goes with --script l1")
    rows = None  # follow compares nothing: no differences file
    if args.script != "follow":
        if not args.differences:
            raise H.UsageError(f"--script {args.script} needs --differences (the file it compares with)")
        try:  # a bad file fails before the hold starts
            rows = read_rows(args.differences, movement=args.script == "l1")
        except (OSError, ValueError) as error:
            raise H.UsageError(f"--differences: {error}") from error
    binary, built = core_binary(args)
    root = stock.stock_root(args)
    replay = None
    if args.script == "l1":
        try:
            reference = Path(args.inputs) if args.inputs else M.reference_dirs(root / "references-l1")[0]
            replay = replay_inputs(reference)
        except (OSError, ValueError, KeyError, StopIteration) as error:
            raise H.UsageError(f"--inputs: no L1 reference to replay: {error}") from error
    names = SC.opcode_names(root / "patch_RoF2.conf")
    out = root / "core-runs" / f"{H.stamp()}-{'native' if args.native else 'rust'}"
    evidence = out / "client"
    evidence.mkdir(parents=True, mode=0o700)
    name = "eqemu-core-" + out.name
    server = (["--native", args.native] if args.native else
              ["--server", args.server, "--server-revision", args.server_revision])
    # run requires a stock client directory, which it only hashes for the manifest; nothing of it is mounted here.
    hold_argv = [sys.executable, "-I", "-B", str(H.REPO / "scripts/qeynos2-journey"), "--state-root", args.state_root,
                 "run", *server, "--maps", args.maps, "--sealed", "--raw-datagrams", "--stock-client", str(root / "game"),
                 "--label", f"core-run-{out.name}"] + (["--second-account"] if args.script == "follow" else [])
    result = {"schema": "qeynos2-core-run/v1", "started_utc": H.utc(), "dir": str(out), "image": args.image,
              "server": "native" if args.native else "rust", "server_revision": args.server_revision,
              "binary": str(binary), "binary_sha256": H.sha256(binary), "binary_build": built or None,
              "script": args.script, "differences_file": str(Path(args.differences).resolve()) if rows is not None else None, "status": "FAIL"}
    more = () if args.script == "l0" else ((root / "game", "/eq"),)
    if replay is not None:
        (out / "replay-inputs.jsonl").write_text("".join(json.dumps(i) + "\n" for i in replay))
        result["replayed"] = str(reference)
        more += ((out / "replay-inputs.jsonl", "/inputs.jsonl"),)
    combined = out / "hold.json"  # the follow script's two logins, removed when the binary ends
    hold = subprocess.Popen(hold_argv, stdout=subprocess.PIPE, stderr=open(out / "hold.stderr", "wb"), text=True)
    run_dir = docker = None
    try:
        ready = json.loads(hold.stdout.readline() or "{}")
        if "docker_host" not in ready:
            raise H.EnvironmentFailure("the hold printed no sealed ready line; see hold.stderr")
        run_dir = Path(ready["hold"]).parent.parent
        result["hold_run"] = str(run_dir)
        docker = ["docker", "--host", ready["docker_host"]]
        stock.wait_for(lambda: stock.hold_running(run_dir), stock.HOLD_READY_TIMEOUT, "the hold milestone", hold)
        login = follow_hold(ready, combined) if args.script == "follow" else Path(ready["hold"])
        argv = client_command(args, binary, ready, name, evidence, login, more)
        result["client_argv"] = argv
        at = time.monotonic()
        try:
            code = subprocess.run(argv, timeout=CLIENT_TIMEOUT).returncode
        except subprocess.TimeoutExpired:
            code = 124
        result.update(client_exit=code, client_exit_name=EXIT_NAMES.get(code, "unknown"),
                      client_seconds=round(time.monotonic() - at, 3))
    except (H.EnvironmentFailure, KeyError) as error:  # KeyError: a follow hold without its second login
        result["error"] = str(error)
    finally:
        combined.unlink(missing_ok=True)
        if docker:
            try:
                subprocess.run([*docker, "rm", "-f", name], capture_output=True, timeout=60)
            except subprocess.TimeoutExpired:
                result["client_cleanup"] = "docker rm timed out"  # the hold's daemon stop removes it
        if run_dir:
            (run_dir / "output/hold-stop").touch()
        try:
            hold.communicate(timeout=stock.HOLD_EXIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            hold.terminate()
            hold.communicate(timeout=120)
        result["hold_exit"] = hold.returncode
    hold_result = H.read_guest_json(run_dir / "result.json") if run_dir else None
    result["hold_status"] = (hold_result or {}).get("status")
    transcript = run_dir / "output/evidence/transcript.jsonl" if run_dir else None
    events = evidence / "events.jsonl"
    try:  # the contract's last line, as evidence: the binary's exit code decides
        last = json.loads(events.read_text().splitlines()[-1])
        result["exit_event"] = last if last.get("event") == "exit" else None
    except (OSError, ValueError, IndexError, AttributeError):
        result["exit_event"] = None
    if transcript and transcript.is_file():
        shutil.copyfile(transcript, out / "transcript.jsonl")
        if transcript.with_name(RAW).is_file():  # core-diff reads it beside the copy too
            shutil.copyfile(transcript.with_name(RAW), out / RAW)
        result["facts"] = SC.l0_facts(transcript, names)
        if args.script == "l1":  # the core's inputs beside the copy, for the movement comparison
            try:
                started = H.read_guest_json(run_dir / "output/guest-result.json")["transcript"]["started_unix"]
                inputs = core_inputs(events, started)
            except (OSError, ValueError, KeyError, TypeError, H.EnvironmentFailure) as error:
                result["inputs_error"] = str(error)
            else:
                (out / "inputs.jsonl").write_text("".join(json.dumps(i) + "\n" for i in inputs))
                result["inputs"] = len(inputs)
        if args.script == "follow":
            check = follow_check(load(transcript))
            H.write_json(out / "follow-check.json", check)
            result["follow_check_passed"] = check["passed"]
        else:  # one stream and one script to compare; follow has neither
            try:
                report = (M.diff(out / "transcript.jsonl", root / "references-l1", rows, load, evidence / "stream.jsonl")
                          if args.script == "l1" else diff(transcript, root / "references-l0", rows))
            except (OSError, ValueError, KeyError) as error:
                result["diff_error"] = str(error)
            else:
                write_diff(report, names, out)
                result["diff_passed"] = report["passed"]
            try:
                check = stream_check(transcript, evidence / "stream.jsonl")
            except (OSError, ValueError, KeyError) as error:
                result["stream_check_error"] = str(error)
            else:
                write_stream_check(check, names, out)
                result["stream_check_passed"] = check["passed"]
    complete = SC.l1_complete if args.script == "l1" else SC.l0_complete  # follow: both cores' sessions camped
    compared = (result.get("follow_check_passed") if args.script == "follow"
                else result.get("diff_passed") and result.get("stream_check_passed"))
    if (result.get("client_exit") == 0 and result["hold_status"] == "PASS"
            and complete(result.get("facts") or {}) and compared):
        result["status"] = "PASS"
    result["finished_utc"] = H.utc()
    H.write_json(out / "core-result.json", result)
    print(json.dumps({k: result.get(k) for k in ("status", "dir", "hold_run", "client_exit", "client_exit_name",
                                                 "hold_status", "diff_passed", "stream_check_passed")}, indent=1))
    return H.EXIT_PASS if result["status"] == "PASS" else H.EXIT_FAIL
