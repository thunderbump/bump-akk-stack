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
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

import checks
import fixture as F
import launcher as L
import ctl as C
import waits as WT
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

    def receipt(self, name: str) -> dict:
        return self.call("commands/" + name)


class LeaseKeeper(threading.Thread):
    """Renews the client's attack lease every F.HOLD_RENEW seconds until stopped.

    Each renewal is settled before the next command: the keeper polls the
    receipt until it is terminal and requires `applied_local` with
    `lease_extended` evidence extending the re-arm. Commands from the main
    thread take `lock` too, so the variant's commands stay sequential with
    every supported client: older clients refused an overlap with 409
    `busy`; from ca15a39 renewals and unrelated commands may overlap. Any failure is kept in
    `error` and ends the keeper.
    """

    def __init__(self, journey):
        super().__init__(daemon=True)
        self.journey = journey
        self.halt = threading.Event()
        self.lock = threading.Lock()
        self.answers = []
        self.error = None

    def renew(self, name: str) -> dict:
        """One settled renewal (caller holds `lock`). Raises CheckFailed on any problem."""
        j = self.journey
        answer = j.try_command(name, {"kind": "attack", "lease_ms": F.KILL_LEASE_MS})
        record = {"id": name, "t": round(time.monotonic() - j.died_seen_at, 3), **answer}
        self.answers.append(record)
        require(answer["accepted_by_client"], f"lease renewal {name} refused at admission: {answer}")
        receipt = j.settle(name)
        record["final_receipt"] = receipt
        problem = checks.renewal_ok(receipt, F.REARM_COMMAND)
        require(problem is None, f"lease renewal {name}: {problem}")
        return record

    def run(self):
        try:
            while not self.halt.is_set():
                with self.lock:
                    if self.halt.is_set():
                        break
                    self.renew(f"journey-attack-hold-{len(self.answers) + 1}")
                self.halt.wait(F.HOLD_RENEW)
        except BaseException as error:  # surfaced by the main thread
            self.error = f"{type(error).__name__}: {error}"

    def stop(self):
        self.halt.set()
        if self.is_alive():
            self.join(timeout=F.RECEIPT_SETTLE + 5)
        require(not self.is_alive(), "lease keeper did not stop")


class Journey(C.CtlMilestones, WT.CtlWaitMilestones):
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
        # Exact `entry ... stage=gameplay outcome=rejected <detail>` texts a
        # milestone currently expects; any other rejection still fails.
        self.allowed_rejections: set[str] = set()
        self.tolerated_rejections: set[tuple] = set()  # (server, line index, raw) read while allowed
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
        self.attack_confirmation = getattr(args, "attack_confirmation", "auto")
        self.ctl_bin = getattr(args, "ctl", None)
        self.parked_waits = getattr(args, "parked_waits", 0) or 0
        self.wait_route = not getattr(args, "no_wait_route", False)
        self.parker = None
        self.ctl_wrong_passwords = []
        self.secrets: list[str] = []
        self.api = None
        self.facts = {}
        self.capture = None  # the application-layer transcript (observer mode)
        hold = self.variant == "hold"
        self.max_datagrams = HOLD_MAX_DATAGRAMS if hold else T.MAX_DATAGRAMS
        self.undecoded_fails = not hold  # a hold run keeps undecoded datagrams as findings
        self.hold_watch: list = []  # the server processes a hold run requires alive
        self.hit_misses: list = []  # the routine swing, when it missed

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
        # A rejection is tolerated only if it was first read while its reason was
        # allowed; it stays tolerated after the allowance ends, and nothing else does.
        for l in trace.rejections():
            if l.detail in self.allowed_rejections:
                self.tolerated_rejections.add((server.name, l.index, l.raw))
        rejected = [l for l in trace.rejections() if (server.name, l.index, l.raw) not in self.tolerated_rejections]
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
                    if self.parker is None and self.parked_waits and self.api is not None:
                        self.parker = WT.WaitParker(API_PORT, self.api.token, self.parked_waits)
                        self.parker.start()  # after server_start: it parks on each client as it comes up
                    elif self.parker is not None:
                        record["parked_probe"] = self.parker.probe(name, self.journey_client_up())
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
            if self.result.get("ctl_leak"):
                verdict.append("credential leak in the final scan after cleanup")
            verdict += (self.result.get("parked_waits") or {}).get("problems") or []
            transcript = self.result.get("transcript") or {}
            if self.result.get("transcript_error") or transcript.get("error"):
                verdict.append(f"transcript incomplete: {self.result.get('transcript_error') or transcript['error']}")
            self.result["verdict_failures"] = verdict
            self.result["status"] = (
                "PASS" if all(F.passing(m, self.evidence_mode, self.attack_confirmation)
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
        if self.parker is not None:
            try:
                summary = self.parker.stop()
                summary["problems"] = WT.WaitParker.problems(summary)
            except Exception as error:
                summary = {"problems": [f"parker stop: {error!r}"]}
            self.result["parked_waits"] = summary
        self.ctl_reaped = True
        try:
            self.ctl_reaped = self.stop_all_ctl()  # sessions the CLI supervises are not this guest's children
        except Exception as error:
            self.result["ctl_stop_error"] = repr(error)
            self.ctl_reaped = False
        keeper = getattr(self, "lease_keeper", None)
        if keeper:
            try:
                keeper.stop()
            except Exception as error:  # keep cleaning up; the failure is recorded
                self.result["lease_keeper_stop_error"] = repr(error)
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
        ) and getattr(self, "ctl_reaped", True)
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
        if self.parker is not None:  # every waiting slot re-parked on this client
            # At Ready the API has just answered: the full set is required here, a refusal is not a logout.
            self.parker.probe(f"{client.name} ready", True, until_full=F.PARKED_READY_TIMEOUT, required=True)
        return state

    def journey_client_up(self) -> bool:
        """The journey's current client process is running (so its API must answer)."""
        client = getattr(self, "client", None)
        return client is not None and client.alive()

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
                        observed=None, check_reason=False, check_observed=False, extra=()) -> None:
        parsed = L.parse(client.stdout(F.STDOUT_LIMIT) if self.contract_required() else client.stdout()[:F.STDOUT_LIMIT])
        problems = L.exit_problems(parsed, code, status=status, command_id=command_id, reason=reason,
                                   observed=observed, check_reason=check_reason,
                                   check_observed=check_observed) + list(extra(parsed) if extra else [])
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
            C.short_password() if self.variant == "ctl-short" else secrets.token_hex(24))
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

    def auto_attack_rows(self, start: float, end: float, *, trace: bool = True) -> dict:
        """Client OP_AutoAttack packets between two host-monotonic moments, per source.

        observer: reliable packets seen on the wire, first copy per sequence.
        client_trace: the client's own outbound send records, windowed by the
        trace's delivery index `n` (no clock is shared with the guest).
        """
        out = {}
        if self.evidence_mode == "observer":
            seen, rows = set(), []
            for r in self.wire_source.rows:
                # Drop only byte-identical retransmissions; a different body under
                # the same sequence is kept (and fails if undecodable).
                key = (r.get("sequence"), r.get("payload_hex"))
                if r.get("opcode") == "0x109d" and r["direction"] == "client_to_server" and key not in seen:
                    seen.add(key)
                    if start <= r["monotonic"] <= end:
                        rows.append({"on": r["on"], "sequence": r["sequence"], "t": r["monotonic"]})
            out["observer"] = rows
        if not trace:
            return out
        rows = []
        for r in self.client_trace.outbound("OP_AUTO_ATTACK"):
            if r.get("n") is not None and self.api_window[0] <= r["n"] <= self.api_window[1]:
                rows.append({"on": r["first_byte"], "n": r["n"], "at_ms": r["at_ms"], "wire_seq": r.get("wire_seq"),
                             "command_id": r.get("command_id")})
        out["client_trace"] = rows
        return out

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

    def npc_spawns_after(self, sequence: int, rows=None) -> list[dict]:
        """NPC spawn rows (0x5089, as native sends a respawn, or 0x6097) after a reliable sequence."""
        rows = self.wire_source.rows if rows is None else rows
        return [r for op in ("0x5089", "0x6097") for r in checks.unique_replies(rows, op)
                if r.get("npc") and checks.forward(sequence, r["sequence"])]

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
        self.hit_misses = misses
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
        self.first_damage_sequence = min(p["reply"]["sequence"] for p in proof if p["reply"]["opcode"] == "0x6f15")
        # A target reply the server queued before its trace line is on the wire by the later ACKed swing.
        self.require_no_target_command(ev)
        if not hits:
            return
        needle = f"EQ: combat: {F.CHARACTER} hits "
        applied = self.wait(lambda: [l for l in self.client.text().splitlines()
                                     if needle in l and f"for {damage} damage" in l],
                            F.TARGET_TIMEOUT, "client combat log hit")
        ev["client_application"] = applied

    # ---- kill-respawn variant ---------------------------------------------
    def try_command(self, name: str, operation: dict) -> dict:
        """Send a command; return the client's answer, including an admission refusal."""
        try:
            return {"accepted_by_client": True, "response": self.api.command(name, operation)}
        except urllib.error.HTTPError as error:
            # Keep only structured, bounded fields; never arbitrary response text.
            out = {"accepted_by_client": False, "http_status": error.code}
            try:
                body = json.loads(error.read(65536))
                for key in ("reason", "journaled", "status"):
                    if isinstance(body.get(key), (str, bool, int)) and len(str(body[key])) <= 80:
                        out[key] = body[key]
            except (ValueError, AttributeError):
                pass
            return out

    def settle(self, name: str, deadline: float | None = None) -> dict:
        """Poll one command's receipt until it is terminal or F.RECEIPT_SETTLE (or ``deadline``) passes."""
        deadline = time.monotonic() + F.RECEIPT_SETTLE if deadline is None else deadline
        while True:
            receipt = self.api.receipt(name)
            if receipt.get("terminal") or time.monotonic() > deadline:
                return receipt
            time.sleep(0.02)

    def live_rat(self, state: dict):
        return [e for e in state["nearby"]["entities"]
                if e["id"] == self.rat and e["npc"] and not e["dead"]]

    def m_kill(self, ev):
        """Re-arm after the routine hit and keep the lease alive until the rat dies."""
        renewals = []
        attack_at = time.monotonic()
        deadline = attack_at + F.KILL_TIMEOUT

        # The re-arm's receipt, sampled while the kill runs: from bump-eqoxide
        # a297c1a it is `sent` until its confirming swing (`attack_receipt`).
        self.rearm_states, self.rearm_next_read, self.rearm_read_errors = [], 0.0, []

        def watch_rearm(force=False):
            now = time.monotonic()
            last = self.rearm_states[-1] if self.rearm_states else None
            if not force and ((last and last["terminal"]) or now < self.rearm_next_read):
                return last
            self.rearm_next_read = now + F.REARM_POLL
            try:
                receipt = self.api.receipt(F.REARM_COMMAND)
            except (OSError, ValueError) as error:  # sampling is evidence for attack_receipt, never fatal here
                self.rearm_read_errors.append({"t": round(now - attack_at, 3), "error": repr(error)[:200]})
                return last
            if last is None or receipt.get("status") != last["status"]:
                self.rearm_states.append({"t": round(now - attack_at, 3), "status": receipt.get("status"),
                                          "terminal": receipt.get("terminal") is True})
            return self.rearm_states[-1]

        def renew():
            name = F.REARM_COMMAND if not renewals else f"journey-attack-k{len(renewals) + 1}"
            before = (watch_rearm(force=True) or {}).get("status") if renewals else None
            answer = self.try_command(name, {"kind": "attack", "lease_ms": F.KILL_LEASE_MS})
            record = {"id": name, "t": round(time.monotonic() - attack_at, 3), **answer}
            if renewals:
                record["rearm_status_before"] = before
            renewals.append(record)
            if not answer["accepted_by_client"]:
                raise CheckFailed(f"client refused an attack command while the rat lived: {answer}")
            if name != F.REARM_COMMAND:  # a renewal: its receipt is the client's claim, recorded, not evidence
                record["final_receipt"] = self.settle(name)
                record["renewal_problem"] = checks.renewal_ok(record["final_receipt"], F.REARM_COMMAND)

        # Re-arm, then renew only at fixed offsets after each observed hit, so a
        # renewal never races the next due swing (repeat 3.5 s, melee.rs:10).
        if self.client_trace is not None:
            self.client_trace.refresh()
        # Host time, and in client-api mode the last API row before the re-arm.
        self.rearm_mark = (attack_at, self.client_trace.after if self.client_trace is not None else None)
        renew()
        seen_hits, due = 0, []
        while True:
            watch_rearm()
            trace = self.trace(self.server)
            if trace.gameplay("npc_died"):
                self.died_seen_at = time.monotonic()
                # Keep attack on through the death and respawn: a renewal while
                # on sends nothing and needs no target (eqoxide 74394d3).
                self.lease_keeper = LeaseKeeper(self)
                self.lease_keeper.start()
                break
            require(time.monotonic() < deadline, f"rat not dead {F.KILL_TIMEOUT}s after re-arm")
            require(self.server.alive() and self.client.alive(), "a process exited during the kill")
            hits = len(trace.gameplay(*SWINGS))
            if hits > seen_hits:
                seen_hits = hits
                now = time.monotonic()
                due = [now + offset for offset in F.RENEW_AFTER_HIT]
            if due and time.monotonic() >= due[0]:
                due.pop(0)
                renew()
            time.sleep(0.02)
        ev["kill_seconds_after_rearm"] = round(time.monotonic() - attack_at, 3)
        ev["attack_renewals"] = len(renewals)
        ev["attack_renewals_refused"] = [r for r in renewals if not r["accepted_by_client"]]
        ev["kill_renewal_receipts"] = [{"id": r["id"], "final": r.get("final_receipt"),
                                        "renewal_problem": r.get("renewal_problem")} for r in renewals]
        watch_rearm(force=True)
        ev["rearm_receipt_states"] = self.rearm_states
        ev["rearm_receipt_read_errors"] = self.rearm_read_errors[:20]
        self.kill_renewals = renewals
        trace = self.trace(self.server)
        died = trace.gameplay("npc_died")[0]
        hits = trace.gameplay("melee_hit")
        misses = [l for l in trace.gameplay("melee_miss") if l.index < died.index]
        ev["server_hits"] = [l.raw for l in hits]
        ev["server_misses"] = len(misses)
        ev["damages"] = checks.hit_chain(
            hits, died, attempt=self.attempt, player=self.player, rat=self.rat,
            incarnation=F.RAT_INCARNATION, spawn_id=F.RAT_SPAWN_ID, npc_type=F.RAT_NPC_TYPE,
            max_hp=F.RAT_MAX_HP, damage_range=F.DAMAGE_RANGE, hit_range=F.KILL_HITS)
        refused = [l for l in trace.gameplay("melee_refused") if l.index < died.index]
        require(not refused, f"swing refused before death: {[l.raw for l in refused]}")
        count = len(hits)

        def effects(rows):
            # The kill is on the wire once its OP_DeleteSpawn is: the rat's (the Rust server before
            # central-yzof.14) or native's id 0 at the end of the death set.
            damage_rows = [r for r in checks.player_damage(rows, self.player)
                           if checks.forward(self.first_damage_sequence, r["sequence"])
                           or r["sequence"] == self.first_damage_sequence]
            deleted = [r for r in checks.unique_replies(rows, "0x7280") if r["entity"] in (self.rat, 0)
                       and checks.forward(self.first_damage_sequence, r["sequence"])]
            health_rows = checks.unique_replies(rows, "0x37b1")
            return damage_rows + health_rows + deleted if deleted and len(damage_rows) >= count - 1 else None

        proof = self.wire(effects, "the kill's replies ACKed")
        damage_rows, health_rows = checks.melee_wire(hits, proof, player=self.player, rat=self.rat,
                                                     max_hp=F.RAT_MAX_HP, misses=self.hit_misses + misses)
        ev["wire_health_percents"] = [h["percent"] for h in health_rows]
        ev["wire_evidence"] = self.wire_source.mode
        pattern = re.compile(rf"EQ: combat: {F.CHARACTER} hits (\S+) for (\d+) damage")

        def client_hits():
            found = [m.groups() for m in map(pattern.search, self.client.text().splitlines()) if m]
            return found if len(found) >= len(damage_rows) else None

        applied = self.wait(client_hits, F.TARGET_TIMEOUT, "client combat log hits")
        # The client logs a hit from its OP_Damage; native's killing blow sends none.
        expected = [(F.RAT_NAME_PREFIX, l.fields["damage"]) for l in hits[:len(damage_rows)]]
        require([(name.startswith(F.RAT_NAME_PREFIX) and F.RAT_NAME_PREFIX, dmg) for name, dmg in applied]
                == expected, f"client combat log {applied} != trace {expected}")
        ev["client_hits"] = applied
        self.died = died
        self.kill_hits, self.kill_damage_rows = hits, damage_rows

    def m_attack_receipt(self, ev):
        """The re-arm's receipt goes sent -> confirmed by an attributed swing, checked independently.

        From bump-eqoxide a297c1a (PR 13) the attack that turns attack on
        stays `sent` until its first attributed swing, then becomes
        `confirmed` (docs/headless-player.md "Attack receipts"). `kill`
        sampled the receipt while the rat lived: `sent` must be seen before
        `confirmed`. The client's claim is then cross-checked. The swing it
        names is a reliable inbound OP_Damage in its own trace, and the same
        sequence and body as one ACKed OP_Damage in the wire evidence, with
        no conflicting copy (checked again at camp). That reply pairs with a
        server `melee_hit` on incarnation 1 (this server logs no misses).
        The receipt confirmed at least the 250 ms riposte hold after the
        swing arrived (receipts and trace share the client's clock origin,
        a297c1a control.rs:340,391). In observer mode the observer's own
        capture of the server's ACK of the on and of the swing bounds the
        claim, and no earlier swing may already have qualified. In
        client-api mode there is no independent ACK time: the implied ACK
        must be within F.MAX_SEND_TO_ACK_MS of the on's send, a fixture
        assumption, and only the server pairing is independent. A mismatch
        is a finding against the client. Lease renewals stay `applied_local`
        (checked as they settle) and `target` ends `unknown`. Asserted only
        when attack confirmation is required; the timings are recorded
        first, and in `auto` a read error is recorded, never fatal.
        """
        required = self.attack_confirmation == "required"
        ev["required"] = required
        ev["timing_independent"] = self.evidence_mode == "observer"
        ev["receipt_states_during_kill"] = self.rearm_states
        ev["receipt_read_errors_during_kill"] = self.rearm_read_errors[:20]
        if not required:  # client qualification, on request only: no client receipt or trace read
            return "not_applicable"
        # The receipt names client-trace rows: read them for this check only, never for later milestones.
        self.receipt_trace = self.client_trace or W.ApiSource(self.api, F.CHARACTER)
        try:
            context = self.attack_receipt_record(ev)
        except (OSError, ValueError, obs.ObserverError) as error:
            if required:
                raise
            ev["record_error"] = repr(error)[:300]
            return "not_applicable"
        if not required:
            return "not_applicable"
        self.attack_receipt_assert(ev, **context)

    def attack_receipt_record(self, ev) -> dict:
        """Read the receipts and the evidence rows; record timings before any assertion."""
        deadline = time.monotonic() + F.RECEIPT_SETTLE  # one bound for every settle here
        receipt = self.settle(F.REARM_COMMAND, deadline)
        ev["receipt"] = receipt
        evidence = receipt.get("evidence") if isinstance(receipt.get("evidence"), dict) else {}
        packets = evidence.get("packets") if isinstance(evidence.get("packets"), list) else []
        self.receipt_trace.refresh()
        outbound = self.receipt_trace.outbound("OP_AUTO_ATTACK")
        rows = outbound + [r for r in self.receipt_trace.raw if r.get("opcode_name") != "OP_AUTO_ATTACK"]
        on_rows = [r for r in outbound if r.get("command_id") == F.REARM_COMMAND and r.get("first_byte") == 1]
        on = on_rows[0] if len(on_rows) == 1 else None

        def self_swing(r):
            f = r.get("fields") or {}
            return (r.get("dir") == "in" and r.get("opcode_name") == "OP_DAMAGE" and f.get("source") == self.player
                    and f.get("target") == self.rat and f.get("type") in F.MELEE_DAMAGE_TYPES
                    and f.get("spell") == F.NO_SPELL and type(f.get("damage")) is int and f["damage"] >= 0)

        # Client clock. `at_ms` is the arrival the client's own ACK-to-swing uses.
        swings = [r for r in self.receipt_trace.raw if on is not None and r.get("n", -1) > on["n"] and self_swing(r)]
        ev["self_swings_after_on"] = [
            {"n": r["n"], "wire_seq": r.get("wire_seq"), "at_ms": r.get("at_ms"),
             "after_on_sent_ms": r["at_ms"] - on["at_ms"] if isinstance(r.get("at_ms"), int) else None,
             "damage": r["fields"]["damage"], "command_id": r.get("command_id")} for r in swings]
        ev["evidence_rows"] = [{k: r.get(k) for k in ("n", "dir", "opcode_name", "wire_seq", "at_ms", "arrived_at_ms",
                                                     "acked_at_ms", "command_id", "fields", "first_byte")}
                               for r in rows if r.get("n") in packets]
        observed = None
        if self.evidence_mode == "observer" and on is not None and isinstance(on.get("wire_seq"), int):
            observed = checks.observer_on_ack(self.wire_source.rows, on["wire_seq"])
            if observed is not None:
                ack = observed["ack"]
                ev["observer_on"] = {
                    "sequence": on["wire_seq"], "copies": observed["copies"], "ack": ack["ACK"] if ack else None,
                    "send_to_ack_s": round(ack["monotonic"] - observed["on"]["monotonic"], 4) if ack else None,
                    "swings_after_ack_s": [round(d["monotonic"] - ack["monotonic"], 4) for d in self.kill_damage_rows
                                           if ack and d["monotonic"] > observed["on"]["monotonic"]]}
        # Observation only; a read error is recorded, never fatal.
        try:
            ev["routine_attack_receipt"] = self.settle("journey-attack-1", deadline)
        except (OSError, ValueError) as error:
            ev["routine_attack_receipt_error"] = repr(error)[:200]
        ev["renewals_while_rearm_sent"] = [r["id"] for r in getattr(self, "kill_renewals", [])
                                           if r.get("rearm_status_before") == "sent"]
        ev["target_receipt"] = self.settle(F.TARGET_COMMAND, deadline)
        return {"receipt": receipt, "rows": rows, "swings": swings, "observed": observed}

    def attack_receipt_assert(self, ev, *, receipt, rows, swings, observed):
        checks.rearm_states([s["status"] for s in self.rearm_states])
        target = ev["target_receipt"]
        require(target.get("terminal") is True and target.get("status") == "unknown",
                f"{F.TARGET_COMMAND} receipt {target.get('status')} ({target.get('reason')}), expected unknown")
        packets = checks.attack_confirmed(receipt, rat=self.rat, target_command=F.TARGET_COMMAND,
                                          min_ack_to_swing_ms=F.MIN_ACK_TO_SWING_MS)
        on, swing = checks.confirming_rows(packets, rows, on_command=F.REARM_COMMAND, player=self.player,
                                           rat=self.rat, melee_types=F.MELEE_DAMAGE_TYPES, no_spell=F.NO_SPELL)
        claimed = receipt["evidence"]["ack_to_swing_ms"]
        missing = [r["n"] for r in swings + [swing, on] if not isinstance(r.get("at_ms"), int)]
        require(not missing, f"client trace rows {missing} have no integer at_ms")
        # Client clock: the implied ACK is after the send and close to it, and no earlier swing qualified.
        ev["client_implied_send_to_ack_ms"] = swing["at_ms"] - claimed - on["at_ms"]
        ack_ms = checks.implied_ack_ms(on_at=on["at_ms"], swing_at=swing["at_ms"], claimed_ms=claimed,
                                       max_send_to_ack_ms=F.MAX_SEND_TO_ACK_MS)
        ev["client_clock"] = checks.attack_timing(
            ack_t=ack_ms / 1000, swing_t=swing["at_ms"] / 1000, claimed_ms=claimed,
            min_ms=F.MIN_ACK_TO_SWING_MS, slack=F.CLIENT_TIME_SLACK, max_understate=F.CLIENT_TIME_SLACK,
            earlier_ts=[r["at_ms"] / 1000 for r in swings if r["n"] < swing["n"]])
        hold = receipt.get("updated_at_ms")
        ev["confirmed_after_swing_ms"] = hold - swing["at_ms"] if type(hold) is int else None
        require(type(hold) is int and hold - swing["at_ms"] >= F.RIPOSTE_HOLD_MS,
                f"receipt confirmed at {hold} ms, under {F.RIPOSTE_HOLD_MS} ms after the swing at {swing['at_ms']} ms")
        match = checks.swing_matches_wire(swing, self.kill_damage_rows, self.kill_hits, player=self.player,
                                          rat=self.rat, incarnation=F.RAT_INCARNATION, all_rows=self.wire_source.rows)
        require(match["index"] > 0, f"the evidence swing is the routine hit before the re-arm: {match['server']}")
        match["evidence"] = "wire_observed" if self.evidence_mode == "observer" else "client_reported"
        ev["wire_and_server_match"] = match
        self.confirming_damage = (match["wire"]["sequence"], match["wire"].get("dst_port"))
        if self.evidence_mode == "observer":
            require(observed is not None, f"observer saw no OP_AutoAttack 1 with the on's sequence {on['wire_seq']}")
            require(observed["ack"] is not None, f"observer saw no server ACK covering the on's sequence {on['wire_seq']}")
            ev["observer_clock"] = checks.attack_timing(
                ack_t=observed["ack"]["monotonic"], swing_t=match["wire"]["monotonic"], claimed_ms=claimed,
                min_ms=F.MIN_ACK_TO_SWING_MS, slack=F.OBSERVER_TIME_SLACK, max_understate=F.MAX_CLAIM_UNDERSTATE,
                earlier_ts=[d["monotonic"] for d in self.kill_damage_rows[:match["index"]]
                            if d["monotonic"] > observed["on"]["monotonic"]])

    def m_death(self, ev):
        trace = self.trace(self.server)
        deaths = trace.gameplay("npc_died")
        ev["server"] = [l.raw for l in deaths]
        require(len(deaths) == 1, f"{len(deaths)} npc_died lines")
        died = deaths[0]
        require(died.attempt == self.attempt and int(died.fields["entity_id"]) == self.rat
                and int(died.fields["incarnation"]) == F.RAT_INCARNATION
                and int(died.fields["spawn_id"]) == F.RAT_SPAWN_ID
                and int(died.fields["npc_type"]) == F.RAT_NPC_TYPE, f"death identity {died.raw}")
        rat = self.rat
        # The rat's OP_DeleteSpawn: in the death burst (the Rust server before central-yzof.14), or the empty
        # corpse's, 1 s after native's death set, which ends with an OP_DeleteSpawn for id 0.
        proof = self.wire(lambda rows: [r for r in checks.unique_replies(rows, "0x7280")]
                          if any(r["entity"] == rat for r in checks.unique_replies(rows, "0x7280")) else None,
                          "the rat's delete spawn ACKed")
        mine = [p for p in proof if p["reply"]["entity"] == rat]
        others = [p for p in proof if p["reply"]["entity"] != rat]
        require(len(mine) == 1 and len(others) <= 1 and all(p["reply"]["entity"] == 0 for p in others),
                f"delete spawn replies {proof}")
        proof = mine
        ev["wire_delete"] = proof
        self.delete_row = proof[0]["reply"]
        # No rat spawn between the first hit and its death (the zone-entry spawns come before the hit). Any ID:
        # a respawn may take a new ID from native's spawn-ID queue (bump-eqemu-rust PR 42).
        early = [r for r in self.npc_spawns_after(self.first_damage_sequence)
                 if r["entity"] == rat or r["name"].startswith(F.RAT_NAME_PREFIX)]
        require(not early, f"rat spawn before its respawn: {early}")
        def roster_without_rat():
            st = self.api.state()
            nearby = st["nearby"]
            if st.get("phase") != "ready" or not nearby.get("available") or nearby.get("truncated"):
                return None
            return None if any(e["id"] == rat for e in nearby["entities"]) else st

        gone = self.wait(roster_without_rat, F.ROSTER_TIMEOUT, "client roster drops the rat's entry")
        ev["client_target_after_death"] = gone["self"].get("target_id")

    def m_no_swing_after_death(self, ev):
        """No action resolves against the dead incarnation.

        The server's kill path clears every attacker's target silently; at
        75e8ffd it also cancelled auto-attack (src/rof2/zone.rs:524-531), and
        from b395aee it keeps auto-attack waiting with no target (zone.rs:535),
        so no swing resolves against the dead incarnation and
        `melee_refused reason=stale_target` is unreachable from the client. The black-box check is therefore: while
        the client still holds auto-attack on for one full swing interval after
        the death, the server resolves no swing (no attack_armed, melee_hit or
        melee_refused). The server-side stale_target paths stay with the
        server's own tests.
        """
        died = self.died
        start = self.died_seen_at  # the server's death, not this milestone's start
        attack_on_samples = []
        swings = ("attack_armed", *SWINGS, "melee_refused")  # the rat's npc_* lines stop at its death

        def check_after_death():
            trace = self.trace(self.server)
            require(not trace.zone("npc_respawned"), "respawned inside the no-swing window")
            lines = [l for l in trace.lines if l.index > died.index and l.kind == "gameplay"]
            bad = [l.raw for l in lines if l.outcome in swings]
            require(not bad, f"swing resolved after death: {bad}")
            return lines

        while time.monotonic() - start < F.STALE_OBSERVE:
            check_after_death()
            attack_on_samples.append((round(time.monotonic() - start, 3), self.api.state()["self"]["attack_on"]))
            require(self.server.alive() and self.client.alive(), "a process exited in the no-swing window")
            time.sleep(0.1)
        ev["server_after_death"] = [l.raw for l in check_after_death()]  # final snapshot is checked too
        ev["client_attack_on_samples"] = attack_on_samples[::5]
        held = [t for t, on in attack_on_samples if on and t >= F.REPEAT_DELAY]
        require(held, "client released auto-attack before one swing interval passed; the window proves nothing")
        ev["client_attack_on_through_s"] = max(held)
        # Observation: a target for the dead ID. Headless is expected to refuse it
        # locally (recorded, not a pass condition). If the client reports it sent,
        # the server must reject it. After the kill the peer's binding is gone
        # (front/zone.rs:437-439), so the wire ID resolves to nothing
        # (front/zone.rs:486-493) and the exact correct rejection is
        # `unpublished_target` (play.rs:159-161).
        expected = "unpublished_target opcode=0x075d"
        if time.monotonic() - start + F.STALE_TARGET_WAIT > F.FAST_RESPAWN - F.RESPAWN_MARGIN:
            ev["observation_dead_id_target"] = {"skipped": "too close to the respawn"}
            return
        self.allowed_rejections.add(expected)
        try:
            require(self.lease_keeper.error is None, f"lease keeper failed: {self.lease_keeper.error}")
            with self.lease_keeper.lock:  # held until the probe settles: no second pending command
                answer = self.try_command("journey-target-stale", {"kind": "target", "entity_id": self.rat})
                if answer["accepted_by_client"]:
                    answer["settled_receipt"] = self.settle("journey-target-stale")
            time.sleep(F.STALE_TARGET_WAIT)
            if answer["accepted_by_client"]:
                answer["final_receipt"] = self.api.receipt("journey-target-stale")
            trace = self.trace(self.server)
            rejected = [l for l in trace.rejections() if l.index > died.index]
            targeted = [l.raw for l in trace.gameplay("targeted") if l.index > died.index]
            require(not targeted, f"a target succeeded for the dead ID: {targeted}")
            sent = answer["accepted_by_client"] and answer["final_receipt"].get("status") != "refused"
            if sent:
                require([(l.detail, l.attempt) for l in rejected] == [(expected, self.attempt)],
                        f"client reports the dead-ID target sent; server answered {[l.raw for l in rejected]}")
            else:
                require(not rejected, f"client refused the dead-ID target; server logged {[l.raw for l in rejected]}")
            ev["observation_dead_id_target"] = {"client": answer, "client_sent": sent,
                                                "server_rejections": [l.raw for l in rejected]}
        finally:
            self.allowed_rejections.discard(expected)

    def m_respawn(self, ev):
        died = self.died
        swings = ("attack_armed", *SWINGS, "melee_refused")

        def respawned():
            lines = self.trace(self.server).zone("npc_respawned")
            return lines or None

        remaining = max(0.0, self.died_seen_at + F.RESPAWN_TIMEOUT - time.monotonic())
        lines = self.wait(respawned, remaining, "server npc_respawned", watch=[self.server, self.client])
        ev["server"] = [l.raw for l in lines]
        require(len(lines) == 1, f"{len(lines)} respawn lines")
        line = lines[0]
        incarnation = int(line.fields["incarnation"])
        # Native gives the respawn a new spawn ID from its queue (freed IDs go to the back), as the Rust server does
        # from bump-eqemu-rust PR 42; before that the Rust rat kept its ID with incarnation + 1. Either is a new rat.
        new_rat = int(line.fields["entity_id"])
        require(line.index > died.index and (new_rat != self.rat or incarnation > F.RAT_INCARNATION)
                and int(line.fields["spawn_id"]) == F.RAT_SPAWN_ID
                and int(line.fields["npc_type"]) == F.RAT_NPC_TYPE, f"respawn identity {line.raw}")
        ev["incarnation"], ev["entity_before"], ev["entity_after"] = incarnation, self.rat, new_rat
        rat = self.rat = new_rat
        after = self.delete_row["sequence"]
        proof = self.wire(lambda rows: self.npc_spawns_after(after, rows), "respawn spawn ACKed")
        require(len(proof) == 1, f"{len(proof)} NPC spawns after the delete")
        spawn = proof[0]["reply"]
        require(spawn["entity"] == rat and spawn["npc"] and spawn["hp_percent"] == 100
                and spawn["name"].startswith(F.RAT_NAME_PREFIX), f"new spawn {spawn}")
        require(checks.forward(self.delete_row["sequence"], spawn["sequence"]), "new spawn before delete")
        gap = spawn["monotonic"] - self.delete_row["monotonic"]
        ev["respawn_seconds_on_wire"] = round(gap, 3)
        low, high = F.RESPAWN_DELAY_RANGE
        require(low <= gap <= high, f"respawn {gap:.1f}s after delete")
        ev["wire_new_spawn"] = {k: spawn[k] for k in ("sequence", "entity", "name", "hp_percent", "position")}
        ev["wire_new_spawn"]["evidence"] = proof[0].get("evidence")
        ev["respawn_seconds_basis"] = ("client-reported socket arrival (arrived_at_ms)"
                                       if self.evidence_mode == "client-api" else "observer capture time")
        self.wait(lambda: self.live_rat(self.api.state()), F.ROSTER_TIMEOUT, "client roster regains the rat")
        # Stop the keeper (surfacing any failure), then one settled renewal so the
        # lease covers the re-target and the resumed swing, then the target.
        self.lease_keeper.stop()
        require(self.lease_keeper.error is None, f"lease keeper failed: {self.lease_keeper.error}")
        with self.lease_keeper.lock:
            self.lease_keeper.renew("journey-attack-hold-final")
        attack_on_at_retarget = self.api.state()["self"]["attack_on"]
        self.api.command("journey-target-respawned", {"kind": "target", "entity_id": rat})
        targeted = self.wait(lambda: [l for l in self.trace(self.server).gameplay("targeted")
                                      if int(l.fields["incarnation"]) == incarnation
                                      and int(l.fields["entity_id"]) == rat],
                             F.TARGET_TIMEOUT, "server targets the new incarnation", watch=[self.server, self.client])
        ev["server_target"] = targeted[0].raw
        require(len(targeted) == 1 and targeted[0].attempt == self.attempt
                and int(targeted[0].fields["entity_id"]) == rat, f"retarget {targeted[0].raw}")
        trace = self.trace(self.server)
        early = [l.raw for l in trace.lines if died.index < l.index < targeted[0].index
                 and l.kind == "gameplay" and l.outcome in swings + ("targeted",)]
        require(not early, f"swing or target after the death and before the re-target: {early}")
        after_spawn = spawn["sequence"]
        self.wait(lambda: self.api.state()["self"]["target_id"] == rat, F.TARGET_TIMEOUT, "client re-target set",
                  watch=[self.server, self.client])
        self.require_no_target_command(ev)
        # Swings resume on the new incarnation with no new attack-on: the client
        # held attack on through the kill (lease renewals send nothing), the
        # server kept auto-attack waiting (b395aee zone.rs `attack.wait`), and
        # the re-target resumes it (play.rs `attack.resume`), as native does.
        ev["client_attack_on_at_retarget"] = attack_on_at_retarget
        require(attack_on_at_retarget, "client no longer reports attack on at the re-target")
        resumed = self.wait(lambda: [l for l in self.trace(self.server).gameplay(*SWINGS)
                                     if int(l.fields["incarnation"]) == incarnation
                                     and int(l.fields["target_entity"]) == rat],
                            F.RESUME_TIMEOUT, "server swing on the new incarnation after the re-target",
                            interval=0.02, watch=[self.server, self.client])
        hit = resumed[0]
        ev["server_resumed_hit"] = hit.raw
        require(hit.index > targeted[0].index and hit.attempt == self.attempt
                and int(hit.fields["source_entity"]) == self.player and int(hit.fields["target_entity"]) == rat,
                f"resumed swing attribution {hit.raw}")
        expected = None
        if hit.outcome == "melee_hit":
            damage = int(hit.fields["damage"])
            require(int(hit.fields["spawn_id"]) == F.RAT_SPAWN_ID and int(hit.fields["npc_type"]) == F.RAT_NPC_TYPE
                    and F.DAMAGE_RANGE[0] <= damage <= F.DAMAGE_RANGE[1]
                    and int(hit.fields["hp_before"]) == F.RAT_MAX_HP
                    and int(hit.fields["hp_after"]) == F.RAT_MAX_HP - damage, f"resumed hit arithmetic {hit.raw}")
            expected = checks.hp_percent(F.RAT_MAX_HP - damage, F.RAT_MAX_HP)
        between = [l.raw for l in self.trace(self.server).lines if targeted[0].index < l.index < hit.index
                   and l.kind == "gameplay" and l.outcome in ("attack_armed", "melee_refused", "attack_off")]
        require(not between, f"server lines between the re-target and the resumed hit: {between}")

        def effects(rows):  # only replies after the respawn's OP_NewSpawn: no swing comes before the re-target
            d = [r for r in checks.player_damage(rows, self.player)
                 if r["target"] == rat and checks.forward(after_spawn, r["sequence"])]
            h = [r for r in checks.unique_replies(rows, "0x37b1")
                 if r["entity"] == rat and checks.forward(after_spawn, r["sequence"])]
            landed = expected is None or any(r["percent"] == expected for r in h)
            return d + h if d and landed else None

        proof = self.wire(effects, "the resumed swing's replies ACKed")
        hits, misses = ([hit], []) if expected is not None else ([], [hit])
        checks.melee_wire(hits, proof, player=self.player, rat=rat, max_hp=F.RAT_MAX_HP, misses=misses)
        self.require_no_target_command(ev)  # again after the ACKed resumed swing: the re-target's reply included
        resumed_damage = [p["reply"] for p in proof if p["reply"]["opcode"] == "0x6f15"][0]
        ev["lease_renewals_after_kill"] = self.lease_keeper.answers
        require(len(self.lease_keeper.answers) >= 2, "the lease keeper made no renewal before the final one")
        api_damage = []
        if self.client_trace is not None:  # client-api mode: the window is the client trace's own row index
            self.client_trace.refresh()
            api_damage = [r for r in self.client_trace.raw if r.get("dir") == "in"
                          and r.get("opcode_name") == "OP_DAMAGE" and r.get("wire_seq") == resumed_damage["sequence"]]
            require(api_damage, "client trace lacks the resumed OP_Damage row")
            self.api_window = (self.rearm_mark[1] + 1, api_damage[0]["n"])
        end = resumed_damage["monotonic"] if self.evidence_mode == "observer" else time.monotonic()
        attacks = self.auto_attack_rows(self.rearm_mark[0], end, trace=self.client_trace is not None)
        ev["auto_attack_from_rearm_to_resumed_damage"] = attacks
        checks.auto_attack_window(attacks, died_at=self.died_seen_at, rearm_command=F.REARM_COMMAND)
        # Observation only: what the re-arm's receipt and the client trace say
        # about swings on the new incarnation.
        try:
            ev["rearm_receipt_after_resume"] = self.api.receipt(F.REARM_COMMAND)
        except (OSError, ValueError) as error:
            ev["rearm_receipt_after_resume_error"] = repr(error)
        if api_damage:
            ev["resumed_damage_trace_row"] = {k: api_damage[0].get(k) for k in ("n", "wire_seq", "command_id", "fields")}
        target = self.settle("journey-target-respawned")
        ev["retarget_receipt"] = target
        if self.attack_confirmation == "required":
            require(target.get("terminal") is True and target.get("status") == "unknown",
                    f"journey-target-respawned receipt {target.get('status')} ({target.get('reason')}), expected unknown")
        # Attack stays on: `camp` then checks that camping with attack on sends
        # exactly one OP_AutoAttack 0.
        self.attack_held_into_camp = True

    def m_camp(self, ev):
        camp_at = time.monotonic()
        if self.evidence_mode == "client-api":
            # The client's packet history ends with its process: read session 1 now.
            self.wire_source.refresh()
            require(not self.wire_source.gap, "packet trace reported gap:true before camp")
            ev["session1_trace_rows_before_camp"] = len(self.wire_source.raw)
        # Final session-1 combat count in both modes: a late duplicate reply fails here.
        trace = self.trace(self.server)
        checks.combat_replies_match(self.wire_source.rows, trace.gameplay("melee_hit"), trace.gameplay("melee_miss"),
                                    player=self.player)
        if getattr(self, "confirming_damage", None):  # a conflicting late copy of the confirming swing fails
            checks.one_damage_body(self.wire_source.rows, *self.confirming_damage)
        attack_on = getattr(self, "attack_held_into_camp", False)
        if attack_on:
            # A settled renewal so the lease cannot lapse before the camp, then
            # confirm the client still holds attack on.
            renew_at = time.monotonic()  # before the request: the lease cannot expire before renew_at + KILL_LEASE_MS
            with self.lease_keeper.lock:
                self.lease_keeper.renew("journey-attack-hold-camp")
            require(self.api.state()["self"]["attack_on"], "client attack not on at camp")
        trace_cursor = None
        read_trace = attack_on and self.client_trace is not None  # client-api mode only
        if read_trace:
            self.client_trace.refresh()
            trace_cursor = self.client_trace.after
        # End of session 1: no inventory transaction is blocked, read just before
        # the camp and again once the camp has started.
        ev["transactions_at_session_end"] = checks.transactions_unblocked(self.api.state())
        camp_at = time.monotonic()
        if attack_on:  # keep the camp command close to the renewal, so the attack-off bound below has margin
            ev["camp_command_after_renewal_s"] = round(camp_at - renew_at, 3)
            require(camp_at - renew_at <= F.CAMP_COMMAND_AFTER_RENEWAL_S,
                    f"camp command {camp_at - renew_at:.3f} s after the lease renewal: the attack-off bound has no margin")
        self.api.command("journey-camp-1", {"kind": "camp"})
        try:
            during = self.api.state()
        except (OSError, ValueError) as error:  # the client may already be logging out
            ev["transactions_during_camp"] = {"read_error": repr(error)[:200]}
        else:
            ev["transactions_during_camp"] = checks.transactions_unblocked(during)
        trace_rows = None
        trace_last_read = None
        code = None
        deadline = camp_at + F.CAMP_TIMEOUT
        # Read the client's camp-time OP_AutoAttack throughout the camp: its
        # packet history dies with the process, so keep refreshing until exit.
        while True:
            if read_trace:
                try:
                    self.client_trace.refresh()
                    trace_rows = [{"on": r["first_byte"], "n": r["n"], "wire_seq": r.get("wire_seq"),
                                   "command_id": r.get("command_id")}
                                  for r in self.client_trace.outbound("OP_AUTO_ATTACK") if r["n"] > trace_cursor]
                    trace_last_read = time.monotonic()
                except OSError:
                    pass  # the client is logging out
            code = self.client.process.poll()
            if code is not None:
                break
            if time.monotonic() > deadline:
                raise CheckFailed(f"client did not exit within {F.CAMP_TIMEOUT}s of camp")
            time.sleep(F.CAMP_TRACE_POLL)
        exit_at = time.monotonic()
        self.client.exit = self.client.stop(F.CHILD_STOP_TIMEOUT)
        ev["client_exit"] = {"exit": code, "seconds": round(exit_at - camp_at, 3), "signal_sent": None}
        require(code == 0, f"client exited {code} after camp")
        # The server closes the session right after OP_Logout, as native does (bump-eqemu-rust PR 37,
        # central-ojv4.1), so the client records server_disconnect, as in the native journey.
        self.check_exit_line(self.client, code, status="camped", command_id="journey-camp-1",
                             observed="server_disconnect", check_reason=True)
        ev["attack_on_at_camp"] = attack_on
        if attack_on:
            sources = {}
            if read_trace:
                require(trace_rows is not None, "client trace was never read during the camp")
                ev["client_trace_last_read_before_exit_s"] = round(exit_at - trace_last_read, 3)
                sources["client_trace"] = trace_rows
            if self.evidence_mode == "observer":
                time.sleep(F.OBSERVER_SETTLE)  # let the capture thread drain what was queued at exit
                require(self.wire_source.error is None, f"observer error during camp: {self.wire_source.error}")
                sources["observer"] = self.auto_attack_rows(camp_at, time.monotonic(), trace=False)["observer"]
                # Without the client trace's command attribution, time bounds it: the camp's attack-off comes
                # promptly, while the lease renewed just before the camp cannot expire for KILL_LEASE_MS.
                expiry = renew_at + F.KILL_LEASE_MS / 1000
                late = [r for r in sources["observer"] if r["on"] == 0
                        and (r["t"] - camp_at > F.CAMP_ATTACK_OFF_S or r["t"] >= expiry)]
                if late:
                    raise CheckFailed(f"camp attack-off {round(late[0]['t'] - camp_at, 3)} s after the camp command: "
                                      f"not the camp's (a lease expiry?)")
            ev["auto_attack_during_camp"] = sources
            checks.camp_attack_off(sources, command_id="journey-camp-1")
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
        require(pose["format"] == F.POSE_FORMAT and pose["character"] == F.CHARACTER and pose["zone"] == F.ZONE_ID,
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

    def m_login_failure(self, ev):
        """A wrong password ends the client with exit 4, `login_failed` (launcher contract)."""
        # The client never reaches Ready, so there is no session-end transaction state to check.
        ev["transactions_at_session_end"] = "not_applicable: the client never reaches Ready"
        require(self.contract_required(), "the login-failure variant needs a launcher-contract client (1097f46+)")
        good = self.profile["login"]["password"]
        self.profile["login"]["password"] = "wrong" + secrets.token_hex(12)
        self.secrets.append(self.profile["login"]["password"])
        try:
            client = self.start_client("client-badlogin", self.endpoints)
        finally:
            self.profile["login"]["password"] = good
        try:
            code = client.process.wait(timeout=F.LOGIN_FAILURE_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise CheckFailed(f"client still running {F.LOGIN_FAILURE_TIMEOUT}s after a wrong password")
        client.exit = client.stop(F.CHILD_STOP_TIMEOUT)
        ev["client_exit"] = client.exit
        def sequence(parsed):
            out = []
            if parsed["api_port"] != API_PORT:
                out.append(f"API_PORT {parsed['api_port']} != {API_PORT}")
            if parsed["ready"] is not None:
                out.append(f"EQOXIDE_READY printed before login_failed: {parsed['ready']}")
            if parsed["lines"] != 2:
                out.append(f"expected exactly API_PORT then EQOXIDE_EXIT, got {parsed['lines']} lines")
            return out

        self.check_exit_line(client, code, status="login_failed", check_reason=True, check_observed=True,
                             extra=sequence)
        require(code == L.EXIT_CODES["login_failed"], f"exit {code}, expected 4")
        trace = self.trace(self.server)
        rejected = trace.of("entry", stage="credentials", outcome="rejected")
        ev["server"] = [l.raw for l in trace.entry()]
        require(len(rejected) == 1 and rejected[0].detail == "bad_credentials",
                f"server credential rejection {[l.raw for l in rejected]}")
        later = [l.raw for l in trace.entry() if l.index > rejected[0].index and l.attempt == rejected[0].attempt]
        require(not later, f"entry continued after the rejection: {later}")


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
    parser.add_argument("--attack-confirmation", choices=("auto", "required"), default="auto")
    parser.add_argument("--ctl", help="eqoxide-headless-ctl, beside a copy of the client named eqoxide-headless")
    parser.add_argument("--parked-waits", type=int, default=0, help="hold this many predicate waits for the journey")
    parser.add_argument("--no-wait-route", action="store_true",
                        help="a pinned client before POST /v2/player/wait: `ctl wait` exits 8 (wait_not_available)")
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
