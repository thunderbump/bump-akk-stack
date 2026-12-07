"""Qeynos2 stock-client hold, run inside the disposable container.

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
from pathlib import Path

import checks
import fixture as F
import transcript as T
from checks import require
from servertrace import startup

# The hold (central-9lwd, central-ojv4.3): one hand-played stock client session, no headless journey.
HOLD_FILE = Path("/inputs/hold.json")  # {"account", "password"}: the stock client's throwaway login
HOLD_FILE_2 = Path("/inputs/hold2.json")  # {"account", "password", "character"}: a second stock client's login
HOLD_STOP = Path("/output/hold-stop")  # the host creates it when the session is over
HOLD_TIMEOUT = 2700.0  # 45 minutes for one hand-played session


def utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


class Child:
    """One owned process."""

    def __init__(self, name: str, argv: list[str], log: Path, cwd=None, env=None):
        self.name = name
        self.log = log
        self.handle = log.open("xb", buffering=0)
        self.started = time.monotonic()
        self.process = subprocess.Popen(
            argv, stdout=self.handle, stderr=subprocess.STDOUT, start_new_session=True, cwd=cwd, env=env
        )
        self.exit = None
        self.signal_sent = None

    def alive(self) -> bool:
        return self.process.poll() is None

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
        return {
            "pid": self.process.pid,
            "exit": code,
            "signal_sent": self.signal_sent,
            "was_running": was_live,
            "stop_seconds": round(time.monotonic() - at, 3),
            "group_absent": group_absent,
        }


class Journey:
    def __init__(self, args):
        self.out = Path(args.output)
        self.logs = self.out / "logs"
        self.evidence_dir = self.out / "evidence"
        self.server_bin = args.server
        self.maps = args.maps
        self.merchant = getattr(args, "merchant", False)
        self.zoning = getattr(args, "zoning", False)
        self.single_client_zoning = self.zoning and not HOLD_FILE_2.is_file()
        self.raw_datagrams = getattr(args, "raw_datagrams", False)  # also write evidence/raw-datagrams.jsonl
        self.hold_address = getattr(args, "hold_address", F.HOLD_ADDRESS)  # a --sealed hold: 127.0.0.1
        self.result = {
            "schema": "qeynos2-journey-guest/v1",
            "variant": "hold",
            "started_utc": utc(),
            "milestones": [],
            "first_failed_milestone": None,
            "failure": None,
            "processes": {},
        }
        self.children: list[Child] = []
        self.secrets: list[str] = []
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
            value = predicate()
            if value:
                return value
            require(time.monotonic() < deadline, f"timed out after {timeout}s: {message}")
            time.sleep(interval)

    def run(self):
        self.logs.mkdir(mode=0o700)
        self.evidence_dir.mkdir(mode=0o700)
        steps = [getattr(self, "m_" + name) for name in F.GUEST]
        try:
            for name, step in zip(F.GUEST, steps):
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
            for name in F.GUEST:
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
        self.capture = T.Capture(ports, copies=self.raw_datagrams)

    def save_transcript(self) -> None:
        capture, self.capture = self.capture, None
        rows = capture.stop()
        path = self.evidence_dir / "transcript.jsonl"
        path.write_text(self.scrub("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)))
        undecoded = sum(1 for r in rows if r["layer"] == "undecoded")
        self.result["transcript"] = {"file": str(path.relative_to(self.out)), "rows": len(rows),
                                     "datagrams": len(capture.datagrams), "undecoded": undecoded,
                                     "dropped": capture.dropped, "rcvbuf": capture.rcvbuf,
                                     "error": capture.error, "started_unix": capture.started_unix}
        if self.raw_datagrams:  # unscrubbed by design (transcript.raw_lines)
            raw = self.evidence_dir / "raw-datagrams.jsonl"
            raw.write_text(T.raw_lines(capture.datagrams))
            self.result["transcript"]["raw"] = str(raw.relative_to(self.out))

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
        env = {**os.environ, F.RUST_PUBLIC_HOST_ENV: self.hold_address, "BUMP_EQEMU_RUST_MAPS": self.maps}
        mode = F.ZONING_SERVER_MODE if self.single_client_zoning else F.SERVER_MODE
        server = Child(name, [self.server_bin, mode, str(self.credentials), str(self.state_dir)],
                       self.logs / f"{name}.log", env=env)
        self.children.append(server)

        def ready():
            return startup(server.log.read_text(errors="replace"))

        trace = self.wait(ready, F.SERVER_START_TIMEOUT, f"{name} endpoint and load lines", watch=[server])
        return server, trace

    @staticmethod
    def hold_login():
        hold = json.loads(HOLD_FILE.read_text())
        return hold["account"], hold["password"]

    def credentials_text(self, user: str, password: str) -> str:
        """The Rust server's credentials file: a username line and a password line per account, account N the Nth
        pair. A hold run for a second stock client (``hold2.json``) adds its account as account 2, which plays the
        Clientcd the Rust fixture seeds (central-obxs). Servers before central-obxs refuse a second pair."""
        text = user + "\n" + password + "\n"
        if HOLD_FILE_2.is_file():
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
            start, heading = F.ZONING_START_XYZ, F.ZONING_START_HEADING
        if self.merchant:
            start, heading = F.MERCHANT_XYZ, 0
        if self.merchant or (self.zoning and not self.single_client_zoning):
            outcome = "ok"
            x, y, z = start
            pose = self.state_dir / F.POSE_FILE
            position = f"{F.CHARACTER} {F.ZONE_ID} {x:g} {y:g} {z:g} {heading}"
            if self.merchant:
                # v4 restores level, XP, food, minutes, last save, coins, HP, endurance, rest and extra inventory.
                pose.write_text(f"qeynos2-pose-v4 {position} 1 0 6000 0 {int(time.time())} "
                                f"0 0 0 0 31 0 0 28,{F.MERCHANT_ITEM},1,23\n")
            else:
                pose.write_text(f"{F.POSE_FORMAT} {position} 0\n")
            pose.chmod(0o600)
        server, trace = self.start_server("server1")
        self.server = server
        endpoints, load = trace
        ev["endpoints"] = endpoints.raw
        require(endpoints.zone_id == F.ZONE_ID, f"zone_id {endpoints.zone_id}")
        ports = (endpoints.login, endpoints.world, endpoints.zone)
        require(ports == F.NATIVE_PORTS, f"hold ports {ports}, want {F.NATIVE_PORTS}")
        self.hold_watch = [server]
        ev["load"] = load.raw
        require(load.outcome == outcome,
                "seed pose file did not report load ok" if outcome == "ok" else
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
    parser.add_argument("--maps", required=True)
    parser.add_argument("--hold-address", default=F.HOLD_ADDRESS,
                        help="hold only: the address the server advertises (127.0.0.1 for a sealed hold)")
    parser.add_argument("--merchant", action="store_true")
    parser.add_argument("--zoning", action="store_true")
    parser.add_argument("--raw-datagrams", action="store_true", help="also write evidence/raw-datagrams.jsonl")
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
