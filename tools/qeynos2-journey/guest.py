"""Headless Qeynos2 journey, run inside the disposable container.

Invoked by the host as ``python3 -B -s -E /journey/guest.py ...``. The script
directory (the read-only harness copy) is the only import location used.
Writes ``guest-result.json`` and raw logs under ``--output``; never exits
without attempting to stop every process it started.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import secrets
import signal
import subprocess
import sys
import time
import traceback
import urllib.request
from pathlib import Path

import checks
import fixture as F
import launcher as L
import observer as obs
import transcript as T
import wire as W
from checks import CheckFailed, require
from servertrace import Trace

API_PORT = 18766
# The player's resolved swings. The Rust server logs a miss from central-yzof.13 (native misses about 15 %);
# the rat's own swings are npc_hit and npc_miss and are never counted as the player's.
SWINGS = ("melee_hit", "melee_miss")
# The hold variant (central-9lwd, central-ojv4.3): one hand-played stock client session, no headless journey.
HOLD_FILE = Path("/inputs/hold.json")  # {"account", "password"}: the stock client's throwaway login
HOLD_STOP = Path("/output/hold-stop")  # the host creates it when the session is over
HOLD_TIMEOUT = 2700.0  # 45 minutes for one hand-played session
HOLD_MAX_DATAGRAMS = 400000  # the routine journey captures about 900


def utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


class Child:
    """One owned process. With ``stdout_log`` its stdout and stderr go to separate files."""

    def __init__(self, name: str, argv: list[str], log: Path, stdout_log: Path | None = None, cwd=None, env=None):
        self.name = name
        self.log = log
        self.stdout_log = stdout_log
        self.handle = log.open("xb", buffering=0)
        self.out_handle = stdout_log.open("xb", buffering=0) if stdout_log else None
        self.started = time.monotonic()
        self.process = subprocess.Popen(
            argv, stdout=self.out_handle or self.handle,
            stderr=self.handle if self.out_handle else subprocess.STDOUT, start_new_session=True, cwd=cwd, env=env
        )
        self.exit = None
        self.signal_sent = None

    def stdout(self, limit: int | None = None) -> str:
        if not self.stdout_log:
            return ""
        with self.stdout_log.open("rb") as handle:
            data = handle.read(limit + 1 if limit else -1)
        if limit and len(data) > limit:
            raise CheckFailed(f"{self.name} stdout exceeds {limit} bytes; the launcher contract allows three records")
        return data.decode("utf-8", "replace")

    def alive(self) -> bool:
        return self.process.poll() is None

    def text(self) -> str:
        """All output: stderr log plus stdout. Clients before 1097f46 log on stdout."""
        err = self.log.read_bytes().decode("utf-8", "replace")
        if not self.stdout_log:
            return err  # one merged stream: never alter its partial last line
        if err and not err.endswith("\n"):
            err += "\n"
        return err + self.stdout()

    def stop(self, timeout: float) -> dict:
        was_live = self.alive()
        at = time.monotonic()
        if was_live:
            self.signal_sent = "SIGTERM"
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            code = self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.signal_sent = "SIGKILL"
            os.killpg(self.process.pid, signal.SIGKILL)
            code = self.process.wait(timeout=5)
        try:
            os.killpg(self.process.pid, 0)
            group_absent = False
        except ProcessLookupError:
            group_absent = True
        except PermissionError:
            group_absent = False
        self.handle.close()
        if self.out_handle:
            self.out_handle.close()
        return {
            "pid": self.process.pid,
            "exit": code,
            "signal_sent": self.signal_sent,
            "was_running": was_live,
            "stop_seconds": round(time.monotonic() - at, 3),
            "group_absent": group_absent,
        }


class Api:
    def __init__(self, token: str):
        self.token = token
        self.fence = None
        self.receipts = []

    def call(self, path: str, body=None, timeout=2.0):
        request = urllib.request.Request(
            f"http://127.0.0.1:{API_PORT}/v2/player/{path}",
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
            data=None if body is None else json.dumps(body).encode(),
            method="GET" if body is None else "PUT",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)

    def state(self) -> dict:
        data = self.call("state")
        self.fence = data
        return data.get("state", data)

    def command(self, name: str, operation: dict) -> dict:
        require(self.fence is not None, "no state fence before command")
        payload = {
            "session": self.fence["session"],
            "zone_epoch": self.fence["zone_epoch"],
            "operation": operation,
        }
        at = time.monotonic()
        response = self.call("commands/" + name, payload)
        self.receipts.append({"id": name, "operation": operation, "monotonic": at, "response": response})
        return response


class Journey:
    def __init__(self, args):
        self.out = Path(args.output)
        self.logs = self.out / "logs"
        self.evidence_dir = self.out / "evidence"
        self.server_bin = args.server
        self.client_bin = args.client
        self.maps = Path(args.maps)
        self.variant = getattr(args, "variant", "routine")
        self.hold_address = getattr(args, "hold_address", F.HOLD_ADDRESS)  # a --sealed hold: 127.0.0.1
        self.server_mode = F.VARIANTS.get(self.variant, {}).get("server_mode")  # None for native-only variants
        self.milestones = F.VARIANTS.get(self.variant, {}).get("milestones")  # native.py sets its own
        self.result = {
            "schema": "qeynos2-journey-guest/v1",
            "variant": getattr(args, "variant", "routine"),
            "evidence_mode": getattr(args, "evidence", "observer"),
            "known_traffic_control": getattr(args, "evidence", "observer") == "observer",
            "started_utc": utc(),
            "milestones": [],
            "first_failed_milestone": None,
            "failure": None,
            "processes": {},
            "trace_contract_violations": [],
        }
        self.children: list[Child] = []
        self.wire_source = None
        self.evidence_mode = getattr(args, "evidence", "observer")
        self.launcher_contract = getattr(args, "launcher_contract", "auto")
        self.secrets: list[str] = []
        self.api = None
        self.facts = {}
        self.capture = None  # the application-layer transcript (observer mode)
        hold = self.variant == "hold"
        self.max_datagrams = HOLD_MAX_DATAGRAMS if hold else T.MAX_DATAGRAMS
        self.undecoded_fails = not hold  # a hold run keeps undecoded datagrams as findings
        self.hold_watch: list = []  # the server processes a hold run requires alive

    # ---- plumbing -------------------------------------------------------
    def scrub(self, text: str) -> str:
        """Replace every known secret, in each of its encoded forms (checks.secret_forms)."""
        needles = sorted({n for s in self.secrets if s for _, n in checks.secret_forms(s)}, key=len, reverse=True)
        for needle in needles:
            text = text.replace(needle, "[REDACTED]")
        return text

    def write_json(self, path: Path, data) -> None:
        path.write_text(self.scrub(json.dumps(data, indent=2, default=str)))

    def checkpoint(self) -> None:
        """Progress for the host if the guest dies before writing its result."""
        rows = [{"name": m["name"], "status": m["status"]} for m in self.result["milestones"]]
        self.write_json(self.out / "progress.json", {"milestones": rows})

    def save_evidence(self, name: str, data) -> str:
        path = self.evidence_dir / (name + ".json")
        self.write_json(path, data)
        return str(path.relative_to(self.out))

    def wait(self, predicate, timeout: float, message: str, interval=0.05, watch=()):
        deadline = time.monotonic() + timeout
        while True:
            for child in watch:
                require(child.alive(), f"{child.name} exited (code {child.process.poll()}) while waiting: {message}")
                require(child.log.stat().st_size < F.LOG_LIMIT_BYTES, f"{child.name} log over budget")
                if child.stdout_log:
                    require(child.stdout_log.stat().st_size < F.LOG_LIMIT_BYTES, f"{child.name} stdout over budget")
            value = predicate()
            if value:
                return value
            require(time.monotonic() < deadline, f"timed out after {timeout}s: {message}")
            time.sleep(interval)

    def trace(self, server: Child) -> Trace:
        trace = Trace(server.text())
        bad = trace.malformed()
        if bad:
            self.result["trace_contract_violations"] = [l.as_dict() for l in bad]
            raise CheckFailed(f"server trace contract violation: {bad[0].raw!r} ({bad[0].problem})")
        rejected = trace.rejections()
        corrected = trace.gameplay("position_corrected")
        if corrected:  # no journey sends a position the server should correct
            raise CheckFailed(f"server corrected a position: {corrected[0].raw!r}")
        if rejected:
            self.result["server_rejections"] = [l.raw for l in rejected]
            raise CheckFailed(f"server rejected gameplay input: {rejected[0].raw!r}")
        return trace

    def wire(self, predicate, message: str) -> list[dict]:
        """Wait until the selected rows are all ACKed by the client peer."""
        source = self.wire_source
        require(source is not None, "no wire evidence source is running")

        def attempt():
            error = source.error
            if error:
                raise obs.ObserverError(f"{source.mode} evidence error: {error}")
            try:
                rows = source.rows
            except OSError:  # a transient client API error: retry until the deadline
                return None
            selected = predicate(rows)
            if not selected:
                return None
            try:
                return source.correlate(selected)
            except obs.ObserverError:
                return None
        return self.wait(attempt, F.WIRE_ACK_TIMEOUT, message)

    def run(self):
        steps = [getattr(self, "m_" + name) for name in self.milestones]
        try:
            for name, step in zip(self.milestones, steps):
                record = {"name": name, "status": "running", "evidence": {}}
                self.result["milestones"].append(record)
                self.checkpoint()
                at = time.monotonic()
                if self.capture:
                    self.capture.mark(name)
                try:
                    outcome = step(record["evidence"])
                    record["status"] = outcome or "pass"
                except BaseException as error:
                    record["status"] = "fail"
                    self.result["first_failed_milestone"] = name
                    self.result["failure"] = {
                        "milestone": name,
                        "type": type(error).__name__,
                        "message": str(error),
                        "traceback": traceback.format_exc(),
                        "last_command_receipt": self.api.receipts[-1] if self.api and self.api.receipts else None,
                    }
                    if not isinstance(error, Exception):
                        raise
                    break
                finally:
                    record["seconds"] = round(time.monotonic() - at, 3)
        finally:
            try:
                self.cleanup()
            except Exception as error:  # never lose the result
                self.result["cleanup_error"] = repr(error)
                self.result["guest_processes_reaped"] = False
            done = {m["name"] for m in self.result["milestones"]}
            for name in self.milestones:
                if name not in done:
                    self.result["milestones"].append({"name": name, "status": "not_run"})
            self.result["finished_utc"] = utc()
            # Run-level checks outside any milestone; the host fails its `guest_verdict` row on them.
            verdict = []
            transcript = self.result.get("transcript") or {}
            if self.result.get("transcript_error") or transcript.get("error"):
                verdict.append(f"transcript incomplete: {self.result.get('transcript_error') or transcript['error']}")
            self.result["verdict_failures"] = verdict
            self.result["status"] = (
                "PASS" if all(F.passing(m, self.evidence_mode)
                              for m in self.result["milestones"]) and not verdict else "FAIL"
            )
            self.result["command_receipts"] = self.api.receipts if self.api else []
            self.write_json(self.out / "guest-result.json", self.result)
        return self.result

    def start_transcript(self, endpoints) -> None:
        """Capture every datagram on the server's ports for evidence/transcript.jsonl (observer mode only)."""
        ports = {endpoints.login: "login", endpoints.world: "world", endpoints.zone: "zone"}
        if self.evidence_mode != "observer":
            return
        if self.capture:
            self.capture.add_ports(ports)
        else:
            self.capture = T.Capture(ports, self.max_datagrams)

    def save_transcript(self) -> None:
        capture, self.capture = self.capture, None
        rows = capture.stop()
        path = self.evidence_dir / "transcript.jsonl"
        path.write_text(self.scrub("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)))
        undecoded = sum(1 for r in rows if r["layer"] == "undecoded")
        self.result["transcript"] = {"file": str(path.relative_to(self.out)), "rows": len(rows),
                                     "datagrams": len(capture.datagrams), "undecoded": undecoded,
                                     "error": capture.error or (f"{undecoded} undecoded datagrams"
                                                                if undecoded and self.undecoded_fails else None)}

    def cleanup(self):
        if self.wire_source:
            try:
                alive = self.client is not None and self.client.alive() if hasattr(self, "client") else False
                snap = (self.wire_source.snapshot(refresh=alive) if isinstance(self.wire_source, W.ApiSource)
                        else self.wire_source.snapshot())
                self.save_evidence("wire-final", snap)
            except Exception as error:  # evidence only
                self.result["wire_snapshot_error"] = repr(error)
            self.wire_source = None
        for child in reversed(self.children):
            if child.exit is None:
                try:
                    child.exit = child.stop(F.CHILD_STOP_TIMEOUT)
                except Exception as error:  # keep going: other children and the result
                    child.exit = {"pid": child.process.pid, "error": repr(error), "group_absent": False}
            self.result["processes"][child.name] = child.exit
        if self.capture:
            try:
                self.save_transcript()
            except Exception as error:  # evidence only
                self.result["transcript_error"] = repr(error)
        self.result["guest_processes_reaped"] = all(
            c.exit and c.exit["group_absent"] for c in self.children
        )
        redactions = {}
        for path in sorted(self.logs.glob("*.log")) if self.logs.is_dir() else []:
            raw = path.read_bytes()
            count = 0
            for secret in self.secrets:
                count += raw.count(secret.encode())
                raw = raw.replace(secret.encode(), b"[REDACTED]")
            if count:
                path.write_bytes(raw)
            redactions[path.name] = count
        self.result["log_redactions"] = redactions

    # ---- helpers for journey steps --------------------------------------
    def start_server(self, name: str) -> tuple[Child, object]:
        env = {**os.environ, F.RUST_PUBLIC_HOST_ENV: self.hold_address} if self.variant == "hold" else None
        server = Child(name, [self.server_bin, self.server_mode, str(self.credentials), str(self.state_dir)],
                       self.logs / f"{name}.log", env=env)
        self.children.append(server)

        def ready():
            trace = self.trace(server)
            return trace if trace.endpoints() and len(trace.lines) >= 2 else None

        trace = self.wait(ready, F.SERVER_START_TIMEOUT, f"{name} endpoint and load lines", watch=[server])
        return server, trace

    def start_client(self, name: str, endpoints) -> Child:
        self.profile["login"]["login_port"] = endpoints.login
        self.profile["login"]["world_port"] = endpoints.world
        self.profile_path.write_text(json.dumps(self.profile))
        self.profile_path.chmod(0o600)
        client = Child(name, [self.client_bin, "--profile", str(self.profile_path)], self.logs / f"{name}.log",
                       stdout_log=self.logs / f"{name}.stdout.log")
        self.children.append(client)
        return client

    def await_ready(self, server: Child, client: Child) -> dict:
        def ready():
            try:
                state = self.api.state()
            except (OSError, ValueError):
                return None
            require(state.get("phase") != "failed", f"headless phase failed: {state.get('failure') or state.get('error')}")
            return state if state.get("phase") == "ready" else None

        state = self.wait(ready, F.READY_TIMEOUT, "client Ready", interval=0.1, watch=[server, client])
        require(state["zone"]["id"] == F.ZONE_ID and state["zone"]["name"] == F.ZONE_NAME, f"zone {state['zone']}")
        require(state["geometry"]["digest"] == self.geometry_digest, f"geometry {state['geometry']['digest']}")
        require(state["geometry"]["region"]["status"] == "ready", "client region data not ready")
        self.check_ready_line(client)
        return state

    def contract_required(self) -> bool:
        return self.launcher_contract == "required"

    def check_ready_line(self, client: Child) -> None:
        """EQOXIDE_READY must agree with the state poll (contract clients only)."""
        def line():
            parsed = L.parse(client.stdout(F.STDOUT_LIMIT) if self.contract_required() else client.stdout()[:F.STDOUT_LIMIT])
            return parsed if parsed["ready"] is not None else None
        if self.contract_required():
            parsed = self.wait(line, F.READY_LINE_TIMEOUT, "EQOXIDE_READY on client stdout", watch=[client])
        else:
            parsed = L.parse(client.stdout()[:F.STDOUT_LIMIT])
        fence = self.api.fence or {}
        problems = L.ready_problems(parsed, api_port=API_PORT, session=fence.get("session"),
                                    zone_epoch=fence.get("zone_epoch"))
        self.result.setdefault("launcher", {})[client.name + "_ready"] = {
            "ready": parsed["ready"], "api_port": parsed["api_port"], "problems": problems}
        if self.contract_required():
            require(not problems, f"{client.name} launcher readiness: {problems}")

    def check_exit_line(self, client: Child, code: int, *, status: str, command_id=None, reason=None,
                        observed=None, check_reason=False) -> None:
        parsed = L.parse(client.stdout(F.STDOUT_LIMIT) if self.contract_required() else client.stdout()[:F.STDOUT_LIMIT])
        problems = L.exit_problems(parsed, code, status=status, command_id=command_id, reason=reason,
                                   observed=observed, check_reason=check_reason)
        self.result.setdefault("launcher", {})[client.name + "_exit"] = {
            "exit": parsed["exit"], "code": code, "problems": problems}
        if self.contract_required():
            require(not problems, f"{client.name} launcher exit: {problems}")

    def entry_stages(self, server: Child, evidence: dict) -> str:
        # Client Ready can precede the server's final entry line by a tick.
        def complete():
            trace = self.trace(server)
            return trace if trace.of("entry", stage="client_ready") else None

        trace = self.wait(complete, 2.0, "server entry stage client_ready", watch=[server])
        entries = trace.entry()
        evidence["server_entry"] = [l.raw for l in entries]
        require([l.stage for l in entries] == list(F.ENTRY_STAGES), f"entry stages {[l.stage for l in entries]}")
        require(len({l.attempt for l in entries}) == 1, "entry stages span attempts")
        require(all(l.outcome == "ok" for l in entries), "entry stage not ok")
        return entries[0].attempt

    def self_spawn(self, message: str) -> dict:
        def spawn(rows):
            return [r for r in checks.unique_replies(rows, "0x5089") if not r.get("npc")]  # not an NPC spawn
        proof = self.wire(spawn, message)
        require(len(proof) == 1, f"{len(proof)} self spawns")
        return proof[0]

    # ---- milestones ------------------------------------------------------
    def m_observer_self_check(self, ev):
        self.logs.mkdir(mode=0o700)
        self.evidence_dir.mkdir(mode=0o700)
        if self.evidence_mode == "client-api":
            ev["evidence_mode"] = "client-api"
            ev["known_traffic_control"] = False
            ev["note"] = ("client-api mode takes wire evidence from the client's packet trace; "
                          "it has no known-traffic control (offline controls only)")
            return "not_applicable"
        result = obs.self_check(F.CHARACTER)
        ev["status"] = result["status"]
        ev["file"] = self.save_evidence("observer-self-check", result)

    def hold_login(self, user: str, password: str) -> tuple[str, str]:
        """A hold run's account and password, which the host chose for the stock client; else the given ones."""
        if self.variant != "hold":
            return user, password
        hold = json.loads(HOLD_FILE.read_text())
        return hold["account"], hold["password"]

    def m_hold(self, ev):
        """Capture a hand-played session until the host creates the stop file (central-9lwd, central-ojv4.3)."""
        ev["address"] = self.hold_address
        ev["ready_utc"] = utc()
        self.wait(HOLD_STOP.exists, HOLD_TIMEOUT, "the host's hold-stop file", interval=1.0, watch=self.hold_watch)
        ev["stop_utc"] = utc()

    def m_server_start(self, ev):
        user, password = self.hold_login(
            "jrny" + secrets.token_hex(8),
            secrets.token_hex(24))
        token = secrets.token_hex(32)
        self.secrets = [user, password, token]
        private = Path("/tmp/journey")
        private.mkdir(mode=0o700)
        self.credentials = private / "credentials"
        self.credentials.write_text(user + "\n" + password + "\n")
        self.credentials.chmod(0o600)
        self.state_dir = self.out / "state"
        self.state_dir.mkdir(mode=0o700)
        map_bytes = (self.maps / "qeynos2.map").read_bytes()
        self.geometry_digest = "sha256:" + hashlib.sha256(map_bytes).hexdigest()
        self.profile_path = private / "client-profile.json"
        self.profile = {
            "login": {"login_host": "127.0.0.1", "login_port": 0, "world_port": 0,
                      "username": user, "password": password, "character_name": F.CHARACTER},
            "expected_world": {"name": F.WORLD_NAME, "host": F.WORLD_HOST},
            "api_port": API_PORT,
            "control_token": token,
            "maps_dir": str(self.maps),
        }
        self.api = Api(token)
        server, trace = self.start_server("server1")
        self.server = server
        endpoints = trace.endpoints()
        ev["endpoints"] = endpoints.raw
        require(endpoints.zone_id == F.ZONE_ID, f"zone_id {endpoints.zone_id}")
        if self.variant == "hold":  # the host publishes these ports; the stock client always uses world 9000
            ports = (endpoints.login, endpoints.world, endpoints.zone)
            require(ports == F.NATIVE_PORTS, f"hold ports {ports}, want {F.NATIVE_PORTS}")
            self.hold_watch = [server]
        load = trace.lines[1]
        ev["load"] = load.raw
        require(load.kind == "persistence" and load.stage == "load" and load.outcome == "seeded",
                "empty state directory did not report load seeded")
        require(load.fields["character"] == F.CHARACTER and int(load.fields["zone"]) == F.ZONE_ID
                and load.xyz() == list(F.SEED_XYZ) and int(load.fields["heading"]) == F.SEED_HEADING,
                f"seed pose {load.raw}")
        self.endpoints = endpoints
        self.start_observer()
        self.start_transcript(endpoints)

    def start_observer(self):
        if self.evidence_mode == "observer":
            self.wire_source = W.ObserverSource(self.endpoints.zone, F.CHARACTER)
            require(self.wire_source.error is None, f"observer: {self.wire_source.error}")

    def start_client_evidence(self):
        # The client's own packet trace (GET /v2/player/packets) is the wire source in client-api mode only.
        # In observer mode no milestone reads it (central-yzof.5): server evidence is the observer and the
        # server trace, and the journey runs on clients without the route (d034b7e).
        self.client_trace = None
        if self.evidence_mode == "client-api":
            self.client_trace = self.wire_source = W.ApiSource(self.api, F.CHARACTER)

    def m_entry(self, ev):
        self.client = self.start_client("client1", self.endpoints)
        state = self.await_ready(self.server, self.client)
        self.start_client_evidence()  # after Ready: the state fence now names this session
        ev["client_ready"] = {k: state.get(k) for k in ("phase", "zone", "geometry", "self")}
        self.attempt = self.entry_stages(self.server, ev)
        ev["attempt"] = self.attempt
        self.player = state["self"]["id"]
        spawn = self.self_spawn("first self spawn ACKed")
        ev["self_spawn"] = spawn
        require(spawn["reply"]["entity"] == state["self"]["id"], f"self spawn entity {spawn['reply']['entity']}")
        x, y, z = F.SEED_XYZ
        require(spawn["reply"]["position"] == [x, y, z + F.SELF_SPAWN_Z_LIFT], f"spawn {spawn['reply']['position']}")
        require(spawn["reply"]["heading"] == F.SEED_HEADING, "spawn heading")
        self.start_state = state

    def m_move(self, ev):
        require(self.start_state["self"]["position"][:2] == list(F.SEED_XYZ[:2]),
                f"client start {self.start_state['self']['position']}")
        self.api.command("journey-move-1", F.MOVE)
        moved_at = time.monotonic()
        seen_active = False

        # Never truncate the lease: wait for the client to start and then end
        # the movement on its own before the explicit stop.
        def expired():
            nonlocal seen_active
            active = self.api.state()["self"]["motion_active"]
            seen_active = seen_active or active
            lease_over = time.monotonic() - moved_at >= F.MOVE["duration_ms"] / 1000
            return lease_over and not active

        self.wait(expired, F.MOTION_EXPIRE_TIMEOUT + F.MOVE["duration_ms"] / 1000,
                  "client movement lease expiry", interval=0.02, watch=[self.server, self.client])
        ev["lease_seconds"] = round(time.monotonic() - moved_at, 3)
        ev["client_motion_observed_active"] = seen_active
        require(seen_active, "client never reported the movement active")
        trace = self.wait(lambda: (t := self.trace(self.server)).gameplay("moved") and t,
                          F.STOP_TIMEOUT, "server moved sample", watch=[self.server, self.client])
        ev["first_moved"] = trace.gameplay("moved")[0].raw
        # A client that reports its resting position itself can make the
        # server report stop before the explicit stop command.
        ev["stopped_before_stop_command"] = bool(self.trace(self.server).gameplay("stopped"))

    def m_stop(self, ev):
        self.api.command("journey-stop-1", {"kind": "stop"})
        stop_at = time.monotonic()
        self.wait(lambda: self.trace(self.server).gameplay("stopped"), F.STOP_TIMEOUT,
                  "server stopped sample", watch=[self.server, self.client])
        ev["stop_seconds"] = round(time.monotonic() - stop_at, 3)
        time.sleep(F.STOP_QUIET)
        trace = self.trace(self.server)
        lines = trace.gameplay("moved", "stopped")
        ev["server_samples"] = [l.raw for l in lines]
        # Observation (bump-eqoxide PR 8): the client's own reason per outbound
        # update the move command drove, ending with the rest update.
        try:
            require(self.client_trace is not None, "not read: no client packet trace in observer mode")
            updates = [r for r in self.client_trace.outbound("OP_CLIENT_UPDATE")
                       if r.get("command_id") == "journey-move-1"]
            ev["move_to_rest_reasons"] = [{"sequence": (r.get("fields") or {}).get("sequence"),
                                           "reason": (r.get("fields") or {}).get("reason")} for r in updates]
        except Exception as error:  # an observation never fails the milestone
            ev["move_to_rest_reasons_error"] = repr(error)
        moves, stop = checks.ordered_movement(lines, self.attempt, F.SEED_XYZ)
        self.stop_line = stop
        self.stop_samples = [l.raw for l in lines]
        # Accepted samples draw no reply (native, and bump-eqemu-rust from PR 22): none may be on the wire.
        require(self.wire_source.error is None, f"observer: {self.wire_source.error}")
        echoes = checks.no_self_updates(self.wire_source.rows, self.player)
        ev["self_updates"] = echoes
        require(not echoes, f"server sent the player {len(echoes)} reliable OP_ClientUpdate for accepted samples")
        state = self.api.state()
        ev["client_prediction"] = state["self"]
        require(not state["self"]["motion_active"], "client still moving after stop")
        self.stopped_state = state

    def m_target(self, ev):
        rats = F.fixture_rats(self.stopped_state["nearby"]["entities"])
        require(len(rats) == 1, f"{len(rats)} live rats in received roster")
        rat = rats[0]
        self.rat = rat["id"]
        ev["roster_target"] = rat
        self.api.command("journey-target-1", {"kind": "target", "entity_id": rat["id"]})
        line = self.wait(lambda: self.trace(self.server).gameplay("targeted"), F.TARGET_TIMEOUT,
                         "server targeted line", watch=[self.server, self.client])[0]
        ev["server"] = line.raw
        require(line.attempt == self.attempt and int(line.fields["entity_id"]) == rat["id"]
                and int(line.fields["incarnation"]) == F.RAT_INCARNATION
                and int(line.fields["spawn_id"]) == F.RAT_SPAWN_ID
                and int(line.fields["npc_type"]) == F.RAT_NPC_TYPE, f"target identity {line.raw}")
        rat_id = rat["id"]
        # Native answers OP_TargetMouse without OP_TargetCommand (native run 052320Z-24e45f), and from
        # bump-eqemu-rust PR 23 so does the Rust zone: the client keeps its own target.
        self.wait(lambda: self.api.state()["self"]["target_id"] == rat_id, F.TARGET_TIMEOUT, "client target set",
                  watch=[self.server, self.client])
        self.require_no_target_command(ev)

    def require_no_target_command(self, ev) -> None:
        """The server sent no OP_TargetCommand (0x58e2) this session, by a healthy observer."""
        require(self.wire_source.error is None, f"{self.wire_source.mode} evidence error: {self.wire_source.error}")
        sent = [r["sequence"] for r in checks.unique_replies(self.wire_source.rows, "0x58e2")]
        ev["target_commands"] = sent
        require(not sent, f"server sent OP_TargetCommand (sequences {sent}); native sends none")

    def m_hit(self, ev):
        attack_at = time.monotonic()
        self.api.command("journey-attack-1", {"kind": "attack", "lease_ms": F.ATTACK_LEASE_MS})
        try:
            try:
                self.wait(lambda: self.trace(self.server).gameplay(*SWINGS), F.HIT_TIMEOUT,
                          "server melee_hit or melee_miss", interval=0.02, watch=[self.server, self.client])
            except CheckFailed:
                pass  # verdict below; attack_off is still sent
        finally:
            self.api.command("journey-attack-off-1", {"kind": "attack_off"})
        time.sleep(max(0.0, attack_at + F.ATTACK_OBSERVE - time.monotonic()))
        ev["observation_seconds"] = round(time.monotonic() - attack_at, 3)
        trace = self.trace(self.server)
        melee = trace.gameplay("attack_armed", *SWINGS, "melee_refused", "attack_off")
        ev["server"] = [l.raw for l in melee]
        swings = trace.gameplay(*SWINGS)
        # One resolved swing: native (and the Rust server from central-yzof.13) can miss it.
        require(len(swings) == 1, f"{len(swings)} resolved swings "
                                  f"(refused: {[l.raw for l in trace.gameplay('melee_refused')]})")
        swing = swings[0]
        require(swing.attempt == self.attempt and int(swing.fields["source_entity"]) == self.player
                and int(swing.fields["target_entity"]) == self.rat
                and int(swing.fields["incarnation"]) == F.RAT_INCARNATION, f"swing attribution {swing.raw}")
        hits = [swing] if swing.outcome == "melee_hit" else []
        misses = [swing] if swing.outcome == "melee_miss" else []
        expected = None
        if hits:
            damage = int(swing.fields["damage"])
            before, after = int(swing.fields["hp_before"]), int(swing.fields["hp_after"])
            require(int(swing.fields["spawn_id"]) == F.RAT_SPAWN_ID
                    and int(swing.fields["npc_type"]) == F.RAT_NPC_TYPE, f"hit attribution {swing.raw}")
            low, high = F.DAMAGE_RANGE
            require(low <= damage <= high and before == F.RAT_MAX_HP and after == before - damage,
                    f"hit arithmetic {swing.raw}")
            expected = checks.hp_percent(after, F.RAT_MAX_HP)
        ev["swing"] = swing.outcome
        require([l for l in trace.gameplay("attack_off") if l.index > swing.index],
                "server logged no attack_off after the swing")
        state = self.api.state()
        require(not state["self"]["attack_on"], "client attack still on")
        def effects(rows):
            damage_rows = [r for r in checks.player_damage(rows, self.player) if r["target"] == self.rat]
            health_rows = [r for r in checks.unique_replies(rows, "0x37b1") if r["entity"] == self.rat]
            landed = expected is None or any(h["percent"] == expected for h in health_rows)
            return damage_rows + health_rows if damage_rows and landed else None

        proof = self.wire(effects, "the swing's replies ACKed")
        checks.melee_wire(hits, proof, player=self.player, rat=self.rat, max_hp=F.RAT_MAX_HP, misses=misses)
        ev["wire"] = proof
        # A target reply the server queued before its trace line is on the wire by the later ACKed swing.
        self.require_no_target_command(ev)
        if not hits:
            return
        needle = f"EQ: combat: {F.CHARACTER} hits "
        applied = self.wait(lambda: [l for l in self.client.text().splitlines()
                                     if needle in l and f"for {damage} damage" in l],
                            F.TARGET_TIMEOUT, "client combat log hit")
        ev["client_application"] = applied

    def m_camp(self, ev):
        if self.evidence_mode == "client-api":
            # The client's packet history ends with its process: read session 1 now.
            self.wire_source.refresh()
            require(not self.wire_source.gap, "packet trace reported gap:true before camp")
            ev["session1_trace_rows_before_camp"] = len(self.wire_source.raw)
        # Final session-1 combat count in both modes: a late duplicate reply fails here.
        trace = self.trace(self.server)
        checks.combat_replies_match(self.wire_source.rows, trace.gameplay("melee_hit"), trace.gameplay("melee_miss"),
                                    player=self.player)
        # End of session 1: no inventory transaction is blocked, read just before
        # the camp and again once the camp has started.
        ev["transactions_at_session_end"] = checks.transactions_unblocked(self.api.state())
        camp_at = time.monotonic()
        self.api.command("journey-camp-1", {"kind": "camp"})
        try:
            during = self.api.state()
        except (OSError, ValueError) as error:  # the client may already be logging out
            ev["transactions_during_camp"] = {"read_error": repr(error)[:200]}
        else:
            ev["transactions_during_camp"] = checks.transactions_unblocked(during)
        deadline = camp_at + F.CAMP_TIMEOUT
        while True:
            code = self.client.process.poll()
            if code is not None:
                break
            if time.monotonic() > deadline:
                raise CheckFailed(f"client did not exit within {F.CAMP_TIMEOUT}s of camp")
            time.sleep(0.1)
        exit_at = time.monotonic()
        self.client.exit = self.client.stop(F.CHILD_STOP_TIMEOUT)
        ev["client_exit"] = {"exit": code, "seconds": round(exit_at - camp_at, 3), "signal_sent": None}
        require(code == 0, f"client exited {code} after camp")
        # The server closes the session right after OP_Logout, as native does (bump-eqemu-rust PR 37,
        # central-ojv4.1), so the client records server_disconnect, as in the native journey.
        self.check_exit_line(self.client, code, status="camped", command_id="journey-camp-1",
                             observed="server_disconnect", check_reason=True)
        require(self.server.alive(), "server exited during camp")
        trace = self.wait(lambda: (t := self.trace(self.server)).persistence("save") and t, 2.0,
                          "server save line", watch=[self.server])
        ev["server"] = [l.raw for l in trace.lines if l.kind == "persistence" or (l.outcome or "").startswith("camp")]
        camp = trace.gameplay("camp_started", "camp_completed", "camp_canceled", "camp_incomplete",
                              "camp_interrupted", "logout_without_camp")
        saves = trace.persistence("save")
        require([l.outcome for l in camp] == ["camp_started", "camp_completed"],
                f"camp sequence {[l.raw for l in camp]}")
        require(len(saves) == 1 and saves[0].outcome == "ok", f"save {[l.raw for l in saves]}")
        require(camp[0].index < camp[1].index < saves[0].index, "camp/save lines out of order")
        require(all(l.attempt == self.attempt for l in camp + saves), "camp/save on another attempt")
        # The movement record must be unchanged since stop (no late duplicate stop or move).
        samples = [l.raw for l in trace.gameplay("moved", "stopped")]
        require(samples == self.stop_samples, f"server samples changed after stop: {samples}")
        pose_file = self.state_dir / F.POSE_FILE
        raw = pose_file.read_bytes()
        pose = checks.parse_pose(raw)
        ev["saved_pose"] = {"raw_ascii": raw.decode(), "sha256": hashlib.sha256(raw).hexdigest(),
                            "mode": oct(pose_file.stat().st_mode & 0o777)}
        require(pose["format"] in F.POSE_FORMATS and pose["character"] == F.CHARACTER and pose["zone"] == F.ZONE_ID,
                "pose record identity")
        require(checks.pose_line_matches(saves[0], pose), "save line differs from pose file")
        require(pose["xyz"] == self.stop_line.xyz(), f"saved {pose['xyz']} != stop {self.stop_line.xyz()}")
        require(pose["xyz"] != list(F.SEED_XYZ), "saved pose equals seed")
        self.pose, self.pose_raw = pose, raw

    def m_restart(self, ev):
        snapshot = (self.wire_source.snapshot() if self.evidence_mode == "observer"
                    else self.wire_source.snapshot(refresh=False))
        ev["first_observation"] = self.save_evidence("wire-session1", snapshot)
        self.wire_source = None
        self.server.exit = self.server.stop(F.SERVER_STOP_TIMEOUT)
        ev["server1_exit"] = self.server.exit
        require(self.server.exit["exit"] in (0, -signal.SIGTERM), f"server1 exit {self.server.exit['exit']}")
        require(self.server.exit["group_absent"] and self.client.exit["group_absent"], "first processes remain")
        server, trace = self.start_server("server2")
        self.server = server
        endpoints = trace.endpoints()
        ev["endpoints"] = endpoints.raw
        load = trace.lines[1]
        ev["load"] = load.raw
        require(load.kind == "persistence" and load.stage == "load" and load.outcome == "ok", f"load {load.raw}")
        require(checks.pose_line_matches(load, self.pose), "loaded pose differs from saved pose")
        self.endpoints = endpoints
        self.start_observer()
        self.start_transcript(endpoints)

    def m_relog(self, ev):
        self.client = self.start_client("client2", self.endpoints)
        state = self.await_ready(self.server, self.client)
        self.start_client_evidence()  # after Ready: the state fence now names the new session
        ev["client_ready"] = {k: state.get(k) for k in ("phase", "zone", "geometry", "self")}
        ev["attempt"] = self.entry_stages(self.server, ev)
        spawn = self.self_spawn("relog self spawn ACKed")
        ev["self_spawn"] = spawn
        require(spawn["reply"]["entity"] == state["self"]["id"], f"relog self spawn entity {spawn['reply']['entity']}")
        x, y, z = self.pose["xyz"]
        require(spawn["reply"]["position"] == [x, y, z + F.SELF_SPAWN_Z_LIFT]
                and spawn["reply"]["heading"] == self.pose["heading"],
                f"relog spawn {spawn['reply']['position']} heading {spawn['reply']['heading']}")
        # With the lifted spawn the client settles on the ground itself: feet at 0.45 over Qeynos2's field, as on
        # native (run 20261130T064844Z-592e84). X and Y are the saved pose exactly; z within a unit of its feet.
        feet = state["self"]["position"]
        require(feet[:2] == [x, y] and abs(feet[2] - (z - F.CLIENT_FEET_OFFSET)) <= 1.0, f"client feet {feet}")
        require((self.state_dir / F.POSE_FILE).read_bytes() == self.pose_raw, "pose file changed after reload")
        ev["transactions_at_session_end"] = checks.transactions_unblocked(self.api.state())
        # Fast logout for a disposable fixture: SIGTERM -> exit 0, signal_logout.
        # Read the session-2 trace first: it is gone once the client exits.
        if self.client_trace is not None:
            try:
                self.client_trace.refresh()
            except (OSError, obs.ObserverError) as error:
                ev["trace_refresh_before_sigterm_error"] = repr(error)
        before_sigterm = len(self.trace(self.server).lines)
        self.client.exit = self.client.stop(F.CHILD_STOP_TIMEOUT)
        ev["client2_sigterm_exit"] = self.client.exit
        require(self.client.exit["signal_sent"] == "SIGTERM", f"client2 needed {self.client.exit['signal_sent']}")
        # OP_Logout closes the session at once, as native's Handle_OP_Logout does (bump-eqemu-rust PR 37).
        self.check_exit_line(self.client, self.client.exit["exit"], status="signal_logout",
                             observed="server_disconnect", check_reason=True)
        if self.contract_required():
            require(self.client.exit["exit"] == 0, f"client2 SIGTERM exit {self.client.exit['exit']}")
            # The server saw the logout the client says it sent.
            logout = self.wait(lambda: [l for l in self.trace(self.server).gameplay("logout_without_camp")
                                        if l.index >= before_sigterm and l.attempt == ev["attempt"]], F.TARGET_TIMEOUT,
                               "server logout_without_camp after SIGTERM", watch=[self.server])
            ev["server_logout"] = [l.raw for l in logout]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument("--client", required=True)
    parser.add_argument("--maps", required=True)
    parser.add_argument("--variant", choices=sorted(F.VARIANTS), default="routine")
    parser.add_argument("--hold-address", default=F.HOLD_ADDRESS,
                        help="hold only: the address the server advertises (127.0.0.1 for a sealed hold)")
    parser.add_argument("--evidence", choices=("observer", "client-api"), default="observer")
    parser.add_argument("--launcher-contract", choices=("auto", "required"), default="auto")
    args = parser.parse_args(argv)
    os.umask(0o077)

    def terminate(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    result = Journey(args).run()
    print(json.dumps({"status": result["status"], "first_failed_milestone": result["first_failed_milestone"]}))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
