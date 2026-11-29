"""The `ctl` variants: one session driven entirely through `eqoxide-headless-ctl` (bump-eqoxide 4e01bd7,
docs/headless-player.md "Local control CLI").

The CLI supervises its own client (the sibling `eqoxide-headless`), keeps a private run directory
and prints one JSON object per subcommand. These milestones use it for launch, commands, events,
state, packets, camp, wait-exit and stop, and check its output against the server trace, the
observer and the CLI's own records. Run directories live in the container's private /tmp: they
hold profile.json (credentials by design). Only listings, modes and scan results are kept.

Redaction (coordination's ruling, 2026-11-29): a secret must not appear in any JSON string value
or object key, nor in any non-JSON text, the CLI prints or writes (profile.json and
client.stderr.log at the top of a run directory excepted). Each is checked decoded (JSON, percent
and form decoding) and for the raw, JSON-escaped and percent-encoded forms. JSON numbers, booleans
and null are not secret-bearing: a scalar equal to a secret's spelling (a short password "true"
against "allow_short_password": true) says nothing about the secret. Instead, no scalar may
depend on the password: the same step with two different passwords must give the same scalars,
apart from declared volatile fields.
"""

from __future__ import annotations

import json
import os
import secrets as pysecrets
import signal
import stat
import string
import subprocess
import time
import urllib.request
from pathlib import Path

import checks
import fixture as F
from checks import CheckFailed, require

PRIVATE = Path("/tmp/journey")
EXEMPT = ("profile.json", "client.stderr.log")  # at a run directory's top level: credentials by design (docs)
VOLATILE = ("clock_ms", "at_ms", "pid", "start_time", "api_port", "updated_at_ms", "accepted_at_ms", "zone_epoch")


def short_password() -> str:
    """A per-run 7-character password of lowercase letters: short, and not a JSON literal."""
    while True:
        value = "".join(pysecrets.choice(string.ascii_lowercase) for _ in range(7))
        if value not in ("true", "false", "null"):
            return value


class CtlMilestones:
    """Mixed into guest.Journey; uses its server, trace, wire_source, wait, scrub and secrets."""

    # ---- plumbing ------------------------------------------------------------
    def ctl(self, *args: str, timeout: float = 60.0, check_json: bool = True, label: str = "") -> tuple[int, dict | None]:
        """Run one CLI subcommand; keep its raw output in memory for the redaction scan."""
        name = label or args[0]
        try:
            done = subprocess.run([self.ctl_bin, *args], capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired as error:  # partial output is scanned too
            self.ctl_outputs.append({"call": f"{name} (timed out)", "rc": None, "stdout": error.stdout or b"",
                                     "stderr": error.stderr or b""})
            raise CheckFailed(f"ctl {name} timed out after {timeout}s")
        self.ctl_outputs.append({"call": name, "rc": done.returncode, "stdout": done.stdout, "stderr": done.stderr})
        body = None
        if done.stdout.strip():
            try:
                body = json.loads(done.stdout)
            except ValueError:
                body = None
        if check_json:
            require(isinstance(body, dict), f"ctl {name} printed no JSON object (exit {done.returncode})")
        return done.returncode, body

    def account_file(self, name: str, password: str) -> Path:
        path = PRIVATE / name
        path.write_text(json.dumps({"username": self.ctl_user, "password": password}))
        path.chmod(0o600)
        return path

    def launch_args(self, account: Path, run_dir: Path, *extra: str) -> list[str]:
        e = self.endpoints
        return ["launch", "--account", str(account), "--login", f"127.0.0.1:{e.login}", "--world-port", str(e.world),
                "--world-name", F.WORLD_NAME, "--world-host", F.WORLD_HOST, "--character", F.CHARACTER,
                "--maps", str(self.maps), "--dir", str(run_dir), "--timeout-ms", str(F.CTL_LAUNCH_TIMEOUT_MS), *extra]

    def register_token(self, run_dir: Path) -> None:
        """Every attempted launch's API token is a secret, before anything is reported."""
        try:
            token = json.loads((run_dir / "profile.json").read_text()).get("control_token")
        except (OSError, ValueError):
            return
        if isinstance(token, str) and token and token not in self.secrets:
            self.secrets.append(token)
            self.ctl_tokens.append(token)

    def launch(self, run_dir: Path, account: Path, *extra: str, label: str) -> tuple[int, dict]:
        self.ctl_dirs.append(run_dir)  # tracked before the call, so cleanup finds a stuck supervisor
        try:
            return self.ctl(*self.launch_args(account, run_dir, *extra), timeout=F.CTL_LAUNCH_TIMEOUT_MS / 1000 + 30,
                            label=label)
        finally:
            self.register_token(run_dir)

    def ctl_launch(self, ev, run_dir: Path, account: Path, *extra: str, label: str = "launch") -> dict:
        rc, out = self.launch(run_dir, account, *extra, label=label)
        ev["launch_exit"] = rc
        ev["launch_keys"] = sorted(out)
        require(rc == 0, f"ctl launch exited {rc}: {self.scrub(json.dumps(out))[:400]}")
        for key in ("dir", "api_port", "session", "zone_epoch"):
            require(key in out, f"ctl launch output lacks {key}: {sorted(out)}")
        require(out["dir"] == str(run_dir), "launch dir is not the requested directory")
        ready = json.loads((run_dir / "ready.json").read_text())
        ev["ready_json_keys"] = sorted(ready)
        require({k: ready.get(k) for k in ("api_port", "session", "zone_epoch")}
                == {k: out[k] for k in ("api_port", "session", "zone_epoch")},
                "launch output disagrees with ready.json (EQOXIDE_READY)")
        data = self.ctl_data(run_dir)
        require((data.get("session"), data.get("zone_epoch")) == (out["session"], out["zone_epoch"]),
                "ctl state's session and zone epoch differ from launch's")
        return out

    def ctl_data(self, run_dir: Path) -> dict:
        rc, out = self.ctl("state", "--dir", str(run_dir))
        require(rc == 0, f"ctl state exited {rc}")
        return out

    def ctl_state(self, run_dir: Path) -> dict:
        out = self.ctl_data(run_dir)
        return out.get("state", out)

    def ctl_events(self, run_dir: Path, cursor: str, until, timeout: float) -> list[dict]:
        """Every event from ``cursor`` until ``until(events)`` holds; raises after ``timeout``."""
        deadline, seen = time.monotonic() + timeout, []
        while time.monotonic() < deadline:
            rc, page = self.ctl("events", "--dir", str(run_dir), "--after", cursor, "--wait", "2")
            require(rc == 0 and not page.get("gap"), f"ctl events exited {rc} or reported a gap")
            seen.extend((item.get("event") or {}) for item in page.get("events") or [])
            if until(seen):
                return seen
            cursor = page.get("cursor") or cursor
        raise CheckFailed(f"the expected events did not arrive within {timeout}s")

    @staticmethod
    def completed(command_id: str):
        return lambda events: next((e for e in events if e.get("kind") == "command_completed"
                                    and e.get("command_id") == command_id), None)

    def server_motion_since(self, mark: int) -> list:
        return [l for l in self.trace(self.server).lines[mark:]
                if l.kind == "gameplay" and l.outcome in ("moved", "stopped")]

    def client_identity(self, run_dir: Path) -> tuple[int, int]:
        # {pid, start_time} of the client child, or [pid, start_time] when redaction touched it.
        record = json.loads((run_dir / "process.json").read_text())
        pid, start = (record.get("pid"), record.get("start_time")) if isinstance(record, dict) else record[:2]
        require(isinstance(pid, int) and pid > 1 and isinstance(start, int), "process.json has no client identity")
        return pid, start

    @staticmethod
    def proc_start(pid: int):
        try:
            return int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
        except (OSError, ValueError, IndexError):
            return None

    def signal_client(self, run_dir: Path, sig: int) -> None:
        pid, start = self.client_identity(run_dir)
        require(self.proc_start(pid) == start, "the recorded client process is not the one running")
        os.kill(pid, sig)

    @staticmethod
    def processes_for(run_dir: Path) -> list[tuple[int, int]]:
        """(pid, start time) of every process whose command line names this run directory (the CLI's
        `__supervise` and the client it starts), found through /proc, not process.json."""
        out = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                argv = (entry / "cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            if any(str(run_dir).encode() in a for a in argv) and int(entry.name) != os.getpid():
                start = CtlMilestones.proc_start(int(entry.name))
                if start is not None:
                    out.append((int(entry.name), start))
        return out

    def stop_all_ctl(self) -> bool:
        """Stop every CLI session, then verify nothing that names its directory survives (SIGKILL any
        survivor: supervisor or client); True if none survived and every session ended cleanly."""
        report, clean = [], True
        for run_dir in getattr(self, "ctl_dirs", []):
            entry = {"dir": run_dir.name}
            try:
                pid, start = self.client_identity(run_dir)
            except (OSError, ValueError, CheckFailed, IndexError, TypeError):
                entry["client"] = "no process.json"
                report.append(entry)
                continue
            if self.proc_start(pid) == start:
                try:
                    rc, _ = self.ctl("stop", "--dir", str(run_dir), timeout=20, check_json=False, label="stop (cleanup)")
                    entry["stop_exit"] = rc
                except (OSError, subprocess.SubprocessError, CheckFailed) as error:
                    entry["stop_error"] = type(error).__name__
                deadline = time.monotonic() + 5
                while self.proc_start(pid) == start and time.monotonic() < deadline:
                    time.sleep(0.05)
                if self.proc_start(pid) == start:
                    os.kill(pid, signal.SIGKILL)
                    entry["killed"] = True
                    clean = False
            entry["client_gone"] = self.proc_start(pid) != start
            clean = clean and entry["client_gone"]
            report.append(entry)
        # Supervisors and clients found by command line, whether or not process.json exists.
        time.sleep(F.CTL_SUPERVISOR_EXIT)
        for run_dir, entry in zip(getattr(self, "ctl_dirs", []), report):
            left = self.processes_for(run_dir)
            for pid, start in left:
                if self.proc_start(pid) == start:
                    os.kill(pid, signal.SIGKILL)
            entry["survivors_killed"] = len(left)
            clean = clean and not left
        if report:
            self.result["ctl_processes"] = report
            # The scan again, after cleanup: it now covers cleanup's own CLI output and any launch
            # that failed before the redaction milestone. A hit fails the run.
            final = self.leak_scan()
            self.result["ctl_leak_scan_final"] = final
            if final["hits"]:
                self.result["ctl_leak"] = True
        return clean

    # ---- redaction -------------------------------------------------------------
    def known_secrets(self) -> list[str]:
        return [s for s in [getattr(self, "ctl_password", None)] + self.ctl_wrong_passwords + list(self.ctl_tokens) if s]

    def safe_name(self, name: str) -> str:
        """A file or path name for evidence: withheld if the scanner finds any secret in it."""
        return "[name withheld]" if any(checks.secret_in(name, s) for s in self.known_secrets()) else name

    def scan_sources(self) -> list[tuple[str, bytes]]:
        sources = [(f"stdout of ctl call {i} ({o['call']})", o["stdout"]) for i, o in enumerate(self.ctl_outputs)]
        sources += [(f"stderr of ctl call {i} ({o['call']})", o["stderr"]) for i, o in enumerate(self.ctl_outputs)]
        for d, run_dir in enumerate(self.ctl_dirs):
            if not run_dir.exists():
                continue
            k = 0
            for root, dirs, files in os.walk(run_dir):
                for name in dirs + files:  # names are scanned as well as contents
                    sources.append((f"a name under run dir {d}", name.encode()))
                for f in files:
                    if Path(root) == run_dir and f in EXEMPT:
                        continue
                    k += 1
                    sources.append((f"file {k} under run dir {d}", (Path(root) / f).read_bytes()))
        return sources

    def leak_scan(self) -> dict:
        found = {"password": [self.ctl_password] + self.ctl_wrong_passwords, "api_token": list(self.ctl_tokens)}
        hits, scanned = [], 0
        for where, data in self.scan_sources():
            scanned += 1
            for label, values in found.items():
                for value in values:
                    for form in checks.secret_in(data, value):
                        hits.append({"where": where, "secret": label, "form": form})
        return {"scanned": scanned, "hits": hits}

    # ---- milestones ------------------------------------------------------------
    def m_ctl_launch(self, ev):
        """`launch` brings a client to Ready; its output matches ready.json and the CLI's own state."""
        self.ctl_outputs, self.ctl_dirs, self.ctl_tokens = [], [], []
        self.ctl_user = self.profile["login"]["username"]
        self.ctl_password = self.profile["login"]["password"]
        account = self.account_file("account.json", self.ctl_password)
        self.ctl_run = PRIVATE / "ctl-run1"
        self.ctl_launch(ev, self.ctl_run, account)
        state = self.ctl_state(self.ctl_run)
        ev["state"] = {"phase": state.get("phase"), "zone": state.get("zone"), "self_id": state["self"]["id"]}
        require(state.get("phase") == "ready" and state["zone"]["name"] == F.ZONE_NAME, f"ctl state {ev['state']}")
        self.attempt = self.entry_stages(self.server, ev)
        self.player = state["self"]["id"]

    def m_ctl_goto(self, ev):
        """`command goto`, its completion through `events`, `state` and `packets`, against server and wire."""
        mark = len(self.trace(self.server).lines)
        rc, receipt = self.ctl("command", "--dir", str(self.ctl_run), "goto",
                               json.dumps({"x": F.CTL_GOTO_GOAL[0], "y": F.CTL_GOTO_GOAL[1], "tolerance": 1.0,
                                           "timeout_ms": 5000}), label="command goto")
        require(rc == 0 and receipt.get("id"), f"ctl command goto exited {rc}")
        name = receipt["id"]
        cursor = receipt.get("event_cursor")
        require(isinstance(cursor, str), f"ctl receipt has no event_cursor: {sorted(receipt)}")
        events = self.ctl_events(self.ctl_run, cursor, self.completed(name), F.CTL_EVENT_TIMEOUT)
        completion = self.completed(name)(events)["completion"]
        ev["completion"] = completion
        require(completion.get("result") == "arrived", f"goto completion {completion}")
        # State publication is not an event and can trail it: read until the snapshot shows the body at
        # rest, then it must hold the completion's final position exactly.
        reads, deadline = [], time.monotonic() + F.CTL_STATE_SETTLE
        while True:
            me = self.ctl_state(self.ctl_run)["self"]
            reads.append({"motion_active": me.get("motion_active"), "position": me.get("position")})
            if not me.get("motion_active") or time.monotonic() > deadline:
                break
            time.sleep(0.05)
        ev["state_reads_until_rest"] = len(reads)
        ev["state_position"] = reads[-1]["position"]
        require(reads[-1]["motion_active"] is False and reads[-1]["position"] == completion["final_position"],
                f"settled ctl state {reads[-1]} is not the completion's final position {completion['final_position']}")
        rc, page = self.ctl("packets", "--dir", str(self.ctl_run), "--command", name, label="packets goto")
        require(rc == 0, f"ctl packets exited {rc}")
        rows = [r for r in page.get("packets") or [] if r.get("opcode_name") == "OP_CLIENT_UPDATE" and r.get("dir") == "out"]
        rest = [r for r in rows if r.get("n") == (completion.get("rest_update") or {}).get("n")]
        require(len(rest) == 1 and rest[0]["fields"]["sequence"] == completion["rest_update"]["seq"],
                f"ctl packets do not hold the named rest {completion.get('rest_update')}")
        ev["packets_owned"] = len(rows)
        time.sleep(F.MOTION_SETTLE)
        stops = [l for l in self.server_motion_since(mark) if l.outcome == "stopped"]
        require(len(stops) == 1 and int(stops[0].fields["sequence"]) == completion["rest_update"]["seq"],
                f"server stops {[l.raw for l in stops]} for the named rest {completion['rest_update']}")
        ev["server_stop"] = stops[0].raw
        if self.evidence_mode == "observer":
            seen = [r for r in self.wire_source.rows if r.get("opcode") == "0x7dfc" and r["direction"] == "client_to_server"
                    and r.get("update_sequence") == completion["rest_update"]["seq"]]
            require(len(seen) == 1, f"observer saw {len(seen)} copies of the named rest")

    @staticmethod
    def api_connected(port: int) -> bool:
        """Whether an established connection to the client's API port exists (the CLI has connected)."""
        return CtlMilestones.api_connections(port) > 0

    @staticmethod
    def api_connections(port: int) -> int:
        """Established connections whose local port is the client's API port (server side)."""
        n = 0
        for table in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                rows = Path(table).read_text().splitlines()[1:]
            except OSError:
                continue
            for row in rows:
                cols = row.split()
                if int(cols[1].rsplit(":", 1)[1], 16) == port and cols[3] == "01":
                    n += 1
        return n

    def wait_quietly(self, probe, timeout: float):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = probe()
            if value is not None:
                return value
            time.sleep(0.02)
        return None

    def api_get(self, port: int, path: str):
        """The harness's own read of the CLI client's API (verification only), with its token."""
        request = urllib.request.Request(f"http://127.0.0.1:{port}/v2/player/{path}",
                                         headers={"Authorization": "Bearer " + self.ctl_tokens[0]})
        try:
            with urllib.request.urlopen(request, timeout=2) as response:
                return json.load(response)
        except (OSError, ValueError):
            return None

    def m_ctl_resume(self, ev):
        """An interrupted PUT that reached the client, then `command --resume`: replayed, run once.

        The CLI reads state, saves pending/ID.json, connects and sends the PUT. Once that file
        appears the client is frozen; once the CLI's connection exists (its request follows at once)
        and 100 ms pass, the CLI is killed before any reply and the client resumes. The attempt
        counts only if the client then holds that command's receipt (it got the PUT), before
        `--resume ID`, which must return that receipt without running it again. Observer mode only:
        the wire is the independent count of what the client sent.
        """
        require(self.evidence_mode == "observer", "the resume check needs the observer")
        port = json.loads((self.ctl_run / "ready.json").read_text())["api_port"]
        pending = self.ctl_run / "pending"
        before = set(os.listdir(pending)) if pending.exists() else set()

        def listed():
            names = set(os.listdir(pending)) if pending.exists() else set()
            return sorted(n for n in names - before if n.endswith(".json") and not n.startswith("."))
        attempt, new = {}, []
        for tries in range(1, F.CTL_RESUME_TRIES + 1):
            mark = len(self.trace(self.server).lines)
            cursor = self.ctl_data(self.ctl_run).get("event_cursor")
            require(isinstance(cursor, str), "ctl state has no event_cursor")
            proc = subprocess.Popen([self.ctl_bin, "command", "--dir", str(self.ctl_run), "move_for",
                                     json.dumps(F.CTL_MOVE)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            new, deadline, frozen = [], time.monotonic() + F.CTL_PENDING_TIMEOUT, False
            while not new and time.monotonic() < deadline and proc.poll() is None:
                new = listed()
                if not new:
                    time.sleep(0.0005)
            try:
                if new and proc.poll() is None:
                    self.signal_client(self.ctl_run, signal.SIGSTOP)
                    frozen = True
                    self.wait_quietly(lambda: True if proc.poll() is not None or self.api_connected(port) else None,
                                      F.CTL_PENDING_TIMEOUT)
                    time.sleep(F.CTL_SEND_GRACE)
                attempt = {"try": tries, "cli_finished_first": proc.poll() is not None,
                           "cli_connected": frozen and self.api_connected(port)}
                proc.kill()
                out, err = proc.communicate(timeout=5)
                self.ctl_outputs.append({"call": "command move_for (interrupted)", "rc": proc.returncode,
                                         "stdout": out, "stderr": err})
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                if frozen:
                    self.signal_client(self.ctl_run, signal.SIGCONT)
            attempt["cli_killed_without_reply"] = proc.returncode == -signal.SIGKILL and not out.strip()
            before |= set(new)
            if new and not attempt["cli_finished_first"] and attempt["cli_connected"] and attempt["cli_killed_without_reply"]:
                command_id = new[0][:-len(".json")]
                # The client handles the held PUT after SIGCONT; its reply goes to a closed socket.
                held = self.wait_quietly(lambda: self.api_get(port, f"commands/{command_id}"), 3.0)
                attempt["client_holds_receipt"] = held is not None
                held_receipt = held
                if held is not None:
                    break
            time.sleep(1.0)  # let any move from this attempt end before the next try
        ev["attempt"] = attempt
        require(attempt.get("client_holds_receipt"),
                f"could not deliver an interrupted PUT in {F.CTL_RESUME_TRIES} tries: {attempt}")
        ev["interrupted_put_reached_client"] = True
        rc, receipt = self.ctl("command", "--dir", str(self.ctl_run), "--resume", command_id, label="command --resume")
        require(rc == 0 and receipt.get("id") == command_id, f"resume exited {rc} with another id")
        # The resumed PUT got the receipt the client already held for this ID: a replay, not a new command.
        require(receipt.get("accepted_at_ms") == held_receipt.get("accepted_at_ms")
                and isinstance(receipt.get("accepted_at_ms"), int),
                "the resumed receipt is not the one the client held for the interrupted PUT")
        self.ctl_events(self.ctl_run, cursor, self.completed(command_id), F.CTL_EVENT_TIMEOUT)
        time.sleep(F.CTL_EVENT_DRAIN)  # anything a duplicate would add arrives after the completion
        events = self.ctl_events(self.ctl_run, cursor, lambda evs: self.completed(command_id)(evs) and True,
                                 F.CTL_EVENT_TIMEOUT)
        mine = [e for e in events if (e.get("command") or {}).get("id") == command_id or e.get("command_id") == command_id]
        accepted = [e for e in mine if e.get("kind") == "command" and e["command"].get("status") == "accepted"]
        done = [e for e in mine if e.get("kind") == "command_completed"]
        ev["events_for_id"] = {"accepted": len(accepted), "completed": len(done),
                               "states": [(e.get("kind"), (e.get("command") or {}).get("status")) for e in mine]}
        require(len(accepted) == 1 and len(done) == 1, f"events for the resumed ID: {ev['events_for_id']}")
        require(done[0]["completion"].get("result") == "expired", f"move_for completion {done[0]['completion']}")
        time.sleep(F.MOTION_SETTLE)
        motion = self.server_motion_since(mark)
        ev["server_motion"] = [l.raw for l in motion]
        stops = [l for l in motion if l.outcome == "stopped"]
        require(len(stops) == 1, f"server logged {len(stops)} stops for one resumed move: {ev['server_motion']}")
        before_lines = [l for l in self.trace(self.server).lines[:mark] if l.kind == "gameplay"
                        and l.outcome in ("moved", "stopped")]
        require(before_lines, "no server position before the resumed move")
        travel = abs(motion[-1].xyz()[0] - before_lines[-1].xyz()[0])
        bound = F.CTL_MOVE["duration_ms"] / 1000 * F.CTL_SPEED + F.CTL_TRAVEL_SLACK
        ev["server_travel"] = {"units": round(travel, 3), "bound": round(bound, 3)}
        require(travel <= bound, f"server travel {travel:.2f} exceeds one {F.CTL_MOVE['duration_ms']} ms move ({bound:.2f})")
        rc, page = self.ctl("packets", "--dir", str(self.ctl_run), "--command", command_id, label="packets resumed")
        require(rc == 0, f"ctl packets exited {rc}")
        owned = [r for r in page.get("packets") or [] if r.get("opcode_name") == "OP_CLIENT_UPDATE" and r.get("dir") == "out"]
        rests = [r for r in owned if r["fields"]["reason"] == "rest"]
        ev["owned_updates"] = [(r["fields"]["sequence"], r["fields"]["reason"]) for r in owned]
        require(len(rests) == 1, f"{len(rests)} rests owned by the resumed command: {ev['owned_updates']}")
        seqs = [r["fields"]["sequence"] for r in owned]
        require(len(set(seqs)) == len(seqs), f"the client trace owns a sequence twice: {seqs}")
        wire = [r["update_sequence"] for r in self.wire_source.rows if r.get("opcode") == "0x7dfc"
                and r["direction"] == "client_to_server" and r.get("update_sequence") in set(seqs)]
        require(sorted(wire) == sorted(seqs), f"observer saw sequences {sorted(wire)} for owned {sorted(seqs)}")
        require(int(stops[0].fields["sequence"]) == rests[0]["fields"]["sequence"], "the server stop is not the owned rest")

    def m_ctl_wait(self, ev):
        """`ctl wait` (from eb68b87): exit 0 with the route's result, satisfied or timeout; exit 2 for a
        predicate that is not JSON. The ctl-wait variant covers the route itself."""
        if not self.wait_route:  # a pinned client before the route (4e01bd7): the CLI answers locally
            rc, out = self.ctl("wait", "--dir", str(self.ctl_run))
            ev["exit"], ev["error"] = rc, out.get("error")
            require(rc == 8 and out.get("error") == "wait_not_available", f"ctl wait exited {rc}: {out.get('error')}")
            return
        cases = []
        for name, args, want in (
                ("satisfied", [json.dumps({"state": {"pointer": "/phase", "eq": "ready"}}), "--timeout-ms", "1000"],
                 (0, "satisfied")),
                ("timeout", [json.dumps({"state": {"pointer": "/phase", "eq": "never"}}), "--timeout-ms", "200"],
                 (0, "timeout")),
                ("not JSON", ["{not json"], (2, None))):
            rc, out = self.ctl("wait", "--dir", str(self.ctl_run), *args, label=f"wait {name}", check_json=False)
            cases.append({"case": name, "exit": rc, "result": (out or {}).get("result")})
            require((rc, (out or {}).get("result")) == want, f"ctl wait {name}: exit {rc}, {(out or {}).get('result')}")
        ev["cases"] = cases

    @staticmethod
    def exit_record(run_dir: Path) -> dict:
        record = json.loads((run_dir / "exit.json").read_text())
        require(isinstance(record, dict), "exit.json is not an object")
        return record

    def m_ctl_camp(self, ev):
        """`command camp`, then `wait-exit`: exit 0 with the A6 record for this camp."""
        rc, receipt = self.ctl("command", "--dir", str(self.ctl_run), "camp", label="command camp")
        require(rc == 0, f"ctl command camp exited {rc}")
        camp_id = receipt["id"]
        rc, record = self.ctl("wait-exit", "--dir", str(self.ctl_run), "--timeout-ms", "45000", timeout=60)
        ev["exit"], ev["status"] = rc, record.get("status")
        require(rc == 0 and record.get("status") == "camped" and record.get("command_id") == camp_id,
                f"wait-exit exited {rc} with status {record.get('status')}")
        saved = self.exit_record(self.ctl_run)
        require((saved.get("status"), saved.get("command_id")) == ("camped", camp_id), "exit.json disagrees with wait-exit")
        lines = [l.outcome for l in self.trace(self.server).gameplay("camp_started", "camp_completed")]
        require(lines == ["camp_started", "camp_completed"], f"server camp lines {lines}")

    def wrong_launch(self, ev, name: str, password: str) -> dict:
        self.secrets.append(password)
        self.ctl_wrong_passwords.append(password)
        account = self.account_file(f"account-{name}.json", password)
        run_dir = PRIVATE / f"ctl-{name}"
        rc, out = self.launch(run_dir, account, label=f"launch {name}")
        require(rc == 4 and out.get("status") == "login_failed" and out.get("dir") == str(run_dir),
                f"wrong-password launch exited {rc} with status {out.get('status')}")
        saved = self.exit_record(run_dir)
        require(saved.get("status") == "login_failed", "exit.json disagrees with launch")
        ev.setdefault("launches", []).append({"exit": rc, "status": out.get("status")})
        return {"stdout": out, "exit_json": saved}

    def m_ctl_bad_password(self, ev):
        """Two wrong passwords: exit 4 (login_failed) each, and no scalar depends on the password."""
        hexed = "wrong" + os.urandom(8).hex()
        awkward = "w\"r\\o/n g+%é" + os.urandom(4).hex()  # exercises the CLI's JSON and percent decoding
        first = self.wrong_launch(ev, "wrong1", hexed)
        second = self.wrong_launch(ev, "wrong2", awkward)
        ev["scalar_dependence"] = {}
        for part in ("stdout", "exit_json"):
            a, b = checks.json_scalars(first[part]), checks.json_scalars(second[part])
            require(set(a) == set(b), f"{part}: the scalar fields differ with the password: {sorted(set(a) ^ set(b))}")
            volatile = lambda path: any(isinstance(k, str) and k in VOLATILE for k in path)
            changed = sorted(".".join(map(str, p)) for p in a if a[p] != b[p] and not volatile(p))
            ev["scalar_dependence"][part] = {"scalars": len(a), "changed_outside_volatile": changed}
            require(not changed, f"{part}: scalars that change with the password: {changed}")

    def m_ctl_stop(self, ev):
        """A second session, ended by `stop` (SIGTERM): the A6 record for a signal logout."""
        account = self.account_file("account2.json", self.ctl_password)
        run_dir = PRIVATE / "ctl-run2"
        self.ctl_launch(ev, run_dir, account, label="launch 2")
        rc, record = self.ctl("stop", "--dir", str(run_dir), timeout=30)
        ev["exit"], ev["status"] = rc, record.get("status")
        require(rc == 0 and record.get("status") == "signal_logout", f"ctl stop exited {rc}: {record.get('status')}")
        require(self.exit_record(run_dir).get("status") == "signal_logout", "exit.json disagrees with stop")

    def check_modes(self, ev, expected: dict) -> None:
        found, bad, missing = 0, [], []
        for run_dir, names in expected.items():
            missing += [f"{run_dir.name}/{n}" for n in names if not (run_dir / n).exists()]
            for root, dirs, files in os.walk(run_dir):
                for d in [root] + [os.path.join(root, x) for x in dirs]:
                    if stat.S_IMODE(os.lstat(d).st_mode) != 0o700:
                        bad.append((self.safe_name(os.path.relpath(d, PRIVATE)), oct(stat.S_IMODE(os.lstat(d).st_mode))))
                for f in files:
                    found += 1
                    p = os.path.join(root, f)
                    if stat.S_IMODE(os.lstat(p).st_mode) != 0o600:
                        bad.append((self.safe_name(os.path.relpath(p, PRIVATE)), oct(stat.S_IMODE(os.lstat(p).st_mode))))
        ev["files"] = found
        ev["listing"] = sorted(self.safe_name(os.path.relpath(os.path.join(r, f), PRIVATE))
                               for d in expected for r, _, fs in os.walk(d) for f in fs)
        require(not missing, f"expected run files missing: {missing}")
        require(found and not bad, f"run directory modes: {bad}")

    def m_ctl_files(self, ev):
        """Every run directory (and pending/) 0700, every file 0600, the expected records present."""
        session = ("ready.json", "process.json", "profile.json", "client.stderr.log", "exit.json")
        failed = ("process.json", "profile.json", "client.stderr.log", "exit.json")
        self.check_modes(ev, {self.ctl_run: session + ("pending",), PRIVATE / "ctl-run2": session,
                              PRIVATE / "ctl-wrong1": failed, PRIVATE / "ctl-wrong2": failed})
        ev["account_files"] = {p.name: oct(stat.S_IMODE(p.stat().st_mode)) for p in PRIVATE.glob("account*.json")}
        require(all(m == "0o600" for m in ev["account_files"].values()), f"account files {ev['account_files']}")

    def m_ctl_redaction(self, ev):
        """No password or API token in any CLI output or record string, key or text (module notes)."""
        ev.update(self.leak_scan())
        require(not ev["hits"], f"credential leak: {ev['hits']}")

    def m_ctl_short(self, ev):
        """`--allow-short-password`: refused without it; with it, launch, a command, events, packets, stop."""
        self.ctl_outputs, self.ctl_dirs, self.ctl_tokens, self.ctl_wrong_passwords = [], [], [], []
        self.ctl_user = self.profile["login"]["username"]
        self.ctl_password = self.profile["login"]["password"]
        ev["password_length"] = len(self.ctl_password)
        account = self.account_file("account.json", self.ctl_password)
        rc, refused = self.launch(PRIVATE / "ctl-refused", account, label="launch without the flag")
        ev["without_flag"] = {"exit": rc, "error": refused.get("error")}
        require(rc == 2 and refused.get("error") == "password_too_short", f"short password launch {ev['without_flag']}")
        run_dir = PRIVATE / "ctl-short"
        out = self.ctl_launch(ev, run_dir, account, "--allow-short-password")
        require(out.get("allow_short_password") is True, "launch output lacks allow_short_password: true")
        rc, receipt = self.ctl("command", "--dir", str(run_dir), "face", json.dumps({"heading": 180}), label="command face")
        require(rc == 0, f"ctl command face exited {rc}")
        self.ctl_events(run_dir, receipt["event_cursor"], self.completed(receipt["id"]), F.CTL_EVENT_TIMEOUT)
        rc, _ = self.ctl("packets", "--dir", str(run_dir), "--command", receipt["id"], label="packets face")
        require(rc == 0, f"ctl packets exited {rc}")
        rc, record = self.ctl("stop", "--dir", str(run_dir), timeout=30)
        ev["stop"] = {"exit": rc, "status": record.get("status")}
        require(rc == 0 and record.get("status") == "signal_logout", f"stop {ev['stop']}")
        self.check_modes(ev, {run_dir: ("ready.json", "process.json", "profile.json", "client.stderr.log", "exit.json",
                                        "pending")})
        markers = []
        for where, data in self.scan_sources():
            text = data.decode("utf-8", "replace")
            for marker in ("[redacted]", "[hidden]"):
                if marker in text:
                    markers.append({"where": where, "marker": marker, "count": text.count(marker)})
        ev["over_redaction"] = markers
        ev["sidecars"] = sorted(p.name for p in run_dir.glob("*.json") if p.name in ("api-port.json", "exit-code.json"))
        ev["leak_scan"] = self.leak_scan()
        require(not ev["leak_scan"]["hits"], f"credential leak: {ev['leak_scan']['hits']}")
