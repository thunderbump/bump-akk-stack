"""Headless Qeynos2 journey, run inside the disposable container.

Invoked by the host as ``python3 -B -s -E /journey/guest.py ...``. The script
directory (the read-only harness copy) is the only import location used.
Writes ``guest-result.json`` and raw logs under ``--output``; never exits
without attempting to stop every process it started.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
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
import transcript as T
from checks import CheckFailed, require
from servertrace import startup

API_PORT = 18766
# The hold variant (central-9lwd, central-ojv4.3): one hand-played stock client session, no headless journey.
HOLD_FILE = Path("/inputs/hold.json")  # {"account", "password"}: the stock client's throwaway login
HOLD_FILE_2 = Path("/inputs/hold2.json")  # {"account", "password", "character"}: a second stock client's login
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

class Journey:
    def __init__(self, args):
        self.out = Path(args.output)
        self.logs = self.out / "logs"
        self.evidence_dir = self.out / "evidence"
        self.server_bin = args.server
        self.client_bin = args.client
        self.maps = Path(args.maps)
        self.variant = getattr(args, "variant", "hold")
        self.zoning = getattr(args, "zoning", False)
        self.hold_address = getattr(args, "hold_address", F.HOLD_ADDRESS)  # a --sealed hold: 127.0.0.1
        self.server_mode = F.VARIANTS.get(self.variant, {}).get("server_mode")  # None for native-only variants
        self.milestones = F.VARIANTS.get(self.variant, {}).get("milestones")  # native.py sets its own
        self.result = {
            "schema": "qeynos2-journey-guest/v1",
            "variant": getattr(args, "variant", "hold"),
            "started_utc": utc(),
            "milestones": [],
            "first_failed_milestone": None,
            "failure": None,
            "processes": {},
        }
        self.children: list[Child] = []
        self.launcher_contract = getattr(args, "launcher_contract", "auto")
        self.secrets: list[str] = []
        self.api = None
        self.capture = None  # the application-layer transcript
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
                "PASS" if all(F.passing(m) for m in self.result["milestones"]) and not verdict else "FAIL"
            )
            self.write_json(self.out / "guest-result.json", self.result)
        return self.result

    def start_transcript(self, endpoints) -> None:
        """Capture every datagram on the server's ports for evidence/transcript.jsonl."""
        ports = {endpoints.login: "login", endpoints.world: "world", endpoints.zone: "zone"}
        if self.zoning:
            ports[F.HILLS_PORT] = F.HILLS_ZONE_NAME
        self.capture = T.Capture(ports, HOLD_MAX_DATAGRAMS)

    def save_transcript(self) -> None:
        capture, self.capture = self.capture, None
        rows = capture.stop()
        path = self.evidence_dir / "transcript.jsonl"
        path.write_text(self.scrub("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)))
        undecoded = sum(1 for r in rows if r["layer"] == "undecoded")
        self.result["transcript"] = {"file": str(path.relative_to(self.out)), "rows": len(rows),
                                     "datagrams": len(capture.datagrams), "undecoded": undecoded,
                                     "dropped": capture.dropped, "rcvbuf": capture.rcvbuf,
                                     "error": capture.error}

    def cleanup(self):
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
            return startup(server.text())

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

    @staticmethod
    def hold_login():
        hold = json.loads(HOLD_FILE.read_text())
        return hold["account"], hold["password"]

    def credentials_text(self, user: str, password: str) -> str:
        """The Rust server's credentials file: a username line and a password line per account, account N the Nth
        pair. A hold run for a second stock client (``hold2.json``) adds its account as account 2, which plays the
        Clientcd the Rust fixture seeds (central-obxs). Servers before central-obxs refuse a second pair."""
        text = user + "\n" + password + "\n"
        if self.variant == "hold" and HOLD_FILE_2.is_file():
            second = json.loads(HOLD_FILE_2.read_text())
            self.secrets += [second["account"], second["password"]]
            text += second["account"] + "\n" + second["password"] + "\n"
        return text

    def m_hold(self, ev):
        """Capture a hand-played session until the host creates the stop file (central-9lwd, central-ojv4.3)."""
        ev["address"] = self.hold_address
        ev["ready_utc"] = utc()
        def finished():
            if (self.out / "hold-restart").exists() and "restart" not in ev:
                self.capture.mark("restart")
                restart = ev["restart"] = {"started_utc": utc()}
                self.restart_server(restart)
                restart["ready_utc"] = utc()
                self.save_evidence("restart", restart)
            return HOLD_STOP.exists()

        self.wait(finished, HOLD_TIMEOUT, "the host's hold-stop file", interval=1.0, watch=self.hold_watch)
        ev["stop_utc"] = utc()

    def m_server_start(self, ev):
        user, password = self.hold_login()
        self.secrets = [user, password]
        private = Path("/tmp/journey")
        private.mkdir(mode=0o700)
        self.credentials = private / "credentials"
        self.credentials.write_text(self.credentials_text(user, password))
        self.credentials.chmod(0o600)
        self.state_dir = self.out / "state"
        self.state_dir.mkdir(mode=0o700)
        start, heading, outcome = F.SEED_XYZ, F.SEED_HEADING, "seeded"
        if self.zoning:
            start, heading, outcome = F.ZONING_START_XYZ, F.ZONING_START_HEADING, "ok"
            x, y, z = start
            pose = self.state_dir / F.POSE_FILE
            pose.write_text(f"{F.POSE_FORMATS[-1]} {F.CHARACTER} {F.ZONE_ID} {x:g} {y:g} {z:g} {heading} 0\n")
            pose.chmod(0o600)
        server, trace = self.start_server("server1")
        self.server = server
        endpoints, load = trace
        ev["endpoints"] = endpoints.raw
        require(endpoints.zone_id == F.ZONE_ID, f"zone_id {endpoints.zone_id}")
        if self.variant == "hold":  # the host publishes these ports; the stock client always uses world 9000
            ports = (endpoints.login, endpoints.world, endpoints.zone)
            require(ports == F.NATIVE_PORTS, f"hold ports {ports}, want {F.NATIVE_PORTS}")
            self.hold_watch = [server]
        ev["load"] = load.raw
        require(load.outcome == outcome,
                "zoning pose file did not report load ok" if self.zoning else
                "empty state directory did not report load seeded")
        require(load.character == F.CHARACTER and load.zone == F.ZONE_ID
                and load.xyz == start and load.heading == heading,
                f"seed pose {load.raw}")
        self.endpoints = endpoints
        self.start_transcript(endpoints)

    def restart_server(self, ev):
        self.server.exit = self.server.stop(F.SERVER_STOP_TIMEOUT)
        ev["server1_exit"] = self.server.exit
        require(self.server.exit["exit"] in (0, -signal.SIGTERM), f"server1 exit {self.server.exit['exit']}")
        require(self.server.exit["group_absent"], "first processes remain")
        server, trace = self.start_server("server2")
        self.server = server
        endpoints, load = trace
        ev["endpoints"] = endpoints.raw
        ev["load"] = load.raw
        require(load.outcome == "ok", f"load {load.raw}")
        require(endpoints == self.endpoints, "server ports changed on restart")
        self.hold_watch[:] = [server]

def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument("--client", required=True)
    parser.add_argument("--maps", required=True)
    parser.add_argument("--variant", choices=sorted(F.VARIANTS), default="hold")
    parser.add_argument("--hold-address", default=F.HOLD_ADDRESS,
                        help="hold only: the address the server advertises (127.0.0.1 for a sealed hold)")
    parser.add_argument("--zoning", action="store_true")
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
