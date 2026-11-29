"""The `ctl` variants: one session driven entirely through `eqoxide-headless-ctl` (bump-eqoxide 4e01bd7,
docs/headless-player.md "Local control CLI").

The CLI supervises its own client (the sibling `eqoxide-headless`), keeps a private run directory
and prints one JSON object per subcommand. These milestones use it for launch, commands, events,
state, packets, camp, wait-exit and stop, and check its output against the server trace, the
observer and the CLI's own records. Run directories live in the container's private /tmp: they
hold profile.json (credentials by design). Only scrubbed copies of the other files are kept.

Redaction is checked by searching every CLI stdout and stderr, and every file the CLI wrote
except profile.json and client.stderr.log, for the password and the API token in raw,
JSON-escaped and percent-encoded form. A hit fails with its location and form, never the value.
"""

from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import time
import urllib.parse
from pathlib import Path

import checks
import fixture as F
from checks import CheckFailed, require

PRIVATE = Path("/tmp/journey")
EXEMPT = {"profile.json", "client.stderr.log"}  # hold credentials by design (docs)


class CtlMilestones:
    """Mixed into guest.Journey; uses its server, trace, wire_source, wait, scrub and secrets."""

    # ---- plumbing ------------------------------------------------------------
    def ctl(self, *args: str, timeout: float = 60.0, check_json: bool = True) -> tuple[int, dict | None]:
        """Run one CLI subcommand; keep its raw output in memory for the redaction scan."""
        argv = [self.ctl_bin, *args]
        done = subprocess.run(argv, capture_output=True, timeout=timeout)
        self.ctl_outputs.append({"args": list(args[:2]), "rc": done.returncode, "stdout": done.stdout,
                                 "stderr": done.stderr})
        body = None
        if done.stdout.strip():
            try:
                body = json.loads(done.stdout)
            except ValueError:
                body = None
        if check_json:
            require(isinstance(body, dict), f"ctl {args[0]} printed no JSON object (exit {done.returncode})")
        return done.returncode, body

    def ctl_evidence(self, name: str, value) -> str:
        """Save CLI output as evidence, scrubbed of every known secret."""
        return self.save_evidence(name, json.loads(self.scrub(json.dumps(value))))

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

    def ctl_launch(self, ev, run_dir: Path, account: Path, *extra: str, dir_may_redact: bool = False) -> dict:
        rc, out = self.ctl(*self.launch_args(account, run_dir, *extra), timeout=F.CTL_LAUNCH_TIMEOUT_MS / 1000 + 30)
        self.ctl_dirs.append(run_dir)
        ev["launch_exit"] = rc
        ev["launch_keys"] = sorted(out)
        require(rc == 0, f"ctl launch exited {rc}: {self.scrub(json.dumps(out))[:400]}")
        for key in ("dir", "api_port", "session", "zone_epoch"):
            require(key in out, f"ctl launch output lacks {key}: {sorted(out)}")
        if dir_may_redact and out["dir"] != str(run_dir):
            ev["launch_dir_printed"] = out["dir"]  # the short password is part of the path
            require(out["dir"] in ("[redacted]", "[hidden]", ""), f"launch dir neither the path nor a marker")
        else:
            require(out["dir"] == str(run_dir), f"launch dir {self.scrub(str(out['dir']))} != {self.scrub(str(run_dir))}")
        ready = json.loads((run_dir / "ready.json").read_text())
        ev["ready_json_keys"] = sorted(ready)
        require({k: ready.get(k) for k in ("api_port", "session", "zone_epoch")}
                == {k: out[k] for k in ("api_port", "session", "zone_epoch")},
                "launch output disagrees with ready.json (EQOXIDE_READY)")
        profile = json.loads((run_dir / "profile.json").read_text())
        token = profile.get("control_token")
        require(isinstance(token, str) and len(token) >= 16, "profile.json has no control token")
        if token not in self.secrets:
            self.secrets.append(token)
            self.ctl_tokens.append(token)
        return out

    def ctl_state(self, run_dir: Path) -> dict:
        rc, out = self.ctl("state", "--dir", str(run_dir))
        require(rc == 0, f"ctl state exited {rc}")
        return out.get("state", out)

    def ctl_event_for(self, run_dir: Path, cursor: str, kind: str, command_id: str, timeout: float) -> tuple[dict, list]:
        """Page events from ``cursor`` until ``kind`` for ``command_id`` appears; returns it and every event read."""
        deadline, seen = time.monotonic() + timeout, []
        while time.monotonic() < deadline:
            rc, page = self.ctl("events", "--dir", str(run_dir), "--after", cursor, "--wait", "2")
            require(rc == 0 and not page.get("gap"), f"ctl events exited {rc} or reported a gap")
            for item in page.get("events") or []:
                event = item.get("event") or {}
                seen.append(event)
                if event.get("kind") == kind and (event.get("command_id") == command_id
                                                  or (event.get("command") or {}).get("id") == command_id):
                    return event, seen
            cursor = page.get("cursor") or cursor
        raise CheckFailed(f"no {kind} event for {command_id} within {timeout}s")

    def server_motion_since(self, mark: int) -> list:
        return [l for l in self.trace(self.server).lines[mark:]
                if l.kind == "gameplay" and l.outcome in ("moved", "stopped")]

    def client_pid(self, run_dir: Path) -> int:
        # {pid, start_time} of the client child, or [pid, start_time] when redaction touched it.
        record = json.loads((run_dir / "process.json").read_text())
        pid = record.get("pid") if isinstance(record, dict) else record[0]
        require(isinstance(pid, int) and pid > 1, f"process.json has no client pid: {type(record).__name__}")
        return pid

    def stop_all_ctl(self) -> None:
        for run_dir in getattr(self, "ctl_dirs", []):
            if (run_dir / "exit.json").exists():
                continue
            try:
                self.ctl("stop", "--dir", str(run_dir), timeout=20, check_json=False)
            except (OSError, subprocess.SubprocessError):
                pass

    # ---- milestones ------------------------------------------------------------
    def m_ctl_launch(self, ev):
        """`launch` brings a client to Ready; its output matches ready.json and the CLI's own state."""
        self.ctl_outputs, self.ctl_dirs, self.ctl_tokens = [], [], []
        self.ctl_user = self.profile["login"]["username"]
        self.ctl_password = self.profile["login"]["password"]
        account = self.account_file("account.json", self.ctl_password)
        self.ctl_run = PRIVATE / "ctl-run1"
        out = self.ctl_launch(ev, self.ctl_run, account)
        state = self.ctl_state(self.ctl_run)
        ev["state"] = {"phase": state.get("phase"), "zone": state.get("zone"), "self_id": state["self"]["id"]}
        require(state.get("phase") == "ready" and state["zone"]["name"] == F.ZONE_NAME, f"ctl state {ev['state']}")
        self.attempt = self.entry_stages(self.server, ev)
        self.player = state["self"]["id"]
        self.ctl_session = out["session"]
        ev["session_matches_launch"] = True

    def m_ctl_goto(self, ev):
        """`command goto`, its completion through `events`, `state` and `packets`, against server and wire."""
        mark = len(self.trace(self.server).lines)
        rc, receipt = self.ctl("command", "--dir", str(self.ctl_run), "goto",
                               json.dumps({"x": F.CTL_GOTO_GOAL[0], "y": F.CTL_GOTO_GOAL[1], "tolerance": 1.0,
                                           "timeout_ms": 5000}))
        require(rc == 0 and receipt.get("id"), f"ctl command goto exited {rc}")
        name = receipt["id"]
        ev["receipt"] = {k: receipt.get(k) for k in ("status", "terminal", "completion_pending")}
        cursor = receipt.get("event_cursor")
        require(isinstance(cursor, str), f"ctl receipt has no event_cursor: {sorted(receipt)}")
        event, seen = self.ctl_event_for(self.ctl_run, cursor, "command_completed", name, F.CTL_EVENT_TIMEOUT)
        completion = event["completion"]
        ev["completion"] = completion
        require(completion.get("result") == "arrived", f"goto completion {completion}")
        state = self.ctl_state(self.ctl_run)
        ev["state_position"] = state["self"]["position"]
        rc, page = self.ctl("packets", "--dir", str(self.ctl_run), "--command", name)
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
            seen_updates = [r for r in self.wire_source.rows if r.get("opcode") == "0x7dfc"
                            and r["direction"] == "client_to_server" and r.get("update_sequence") == completion["rest_update"]["seq"]]
            require(len(seen_updates) == 1, f"observer saw {len(seen_updates)} copies of the named rest")
            ev["observer_rest"] = seen_updates[0]["position"]

    def m_ctl_resume(self, ev):
        """An interrupted PUT, then `command --resume`: the same ID, and the server sees one command.

        The CLI reads state, saves pending/ID.json, then sends the PUT. The harness waits for that
        file, then at once freezes the client and kills the CLI, so the PUT is cut off in flight.
        Whether its bytes reached the client first is recorded; either way the resumed ID must run once.
        """
        mark = len(self.trace(self.server).lines)
        pending = self.ctl_run / "pending"
        before = set(os.listdir(pending)) if pending.exists() else set()
        pid = self.client_pid(self.ctl_run)
        proc = subprocess.Popen([self.ctl_bin, "command", "--dir", str(self.ctl_run), "move_for",
                                 json.dumps(F.CTL_MOVE)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        new, deadline = [], time.monotonic() + F.CTL_PENDING_TIMEOUT
        while not new and time.monotonic() < deadline and proc.poll() is None:
            new = sorted(set(os.listdir(pending)) - before) if pending.exists() else []
            if not new:
                time.sleep(0.001)
        frozen_at = time.monotonic()
        os.kill(pid, signal.SIGSTOP)
        try:
            ev["cli_finished_before_interrupt"] = proc.poll() is not None
            proc.kill()  # the interrupted PUT
            out, err = proc.communicate(timeout=5)
            self.ctl_outputs.append({"args": ["command", "interrupted"], "rc": proc.returncode, "stdout": out,
                                     "stderr": err})
            time.sleep(F.CTL_INTERRUPT_AFTER)
        finally:
            os.kill(pid, signal.SIGCONT)
        ev["frozen_s"] = round(time.monotonic() - frozen_at, 3)
        require(not ev["cli_finished_before_interrupt"], "the CLI finished its PUT before it could be interrupted")
        require(len(new) == 1 and new[0].endswith(".json"), f"pending files {new}")
        command_id = new[0][:-len(".json")]
        ev["interrupted_exit"] = proc.returncode
        rc, data = self.ctl("state", "--dir", str(self.ctl_run))
        resume_clock = data.get("clock_ms")
        rc, receipt = self.ctl("command", "--dir", str(self.ctl_run), "--resume", command_id)
        require(rc == 0 and receipt.get("id") == command_id, f"resume exited {rc} with id "
                                                              f"{self.scrub(str(receipt.get('id')))}")
        ev["interrupted_put_reached_client"] = (isinstance(receipt.get("accepted_at_ms"), int) and isinstance(resume_clock, int)
                                                and receipt["accepted_at_ms"] < resume_clock)
        event, seen = self.ctl_event_for(self.ctl_run, receipt["event_cursor"], "command_completed", command_id,
                                         F.CTL_EVENT_TIMEOUT)
        ev["completion"] = event["completion"]
        require(event["completion"].get("result") == "expired", f"move_for completion {event['completion']}")
        time.sleep(F.MOTION_SETTLE)
        motion = self.server_motion_since(mark)
        ev["server_motion"] = [l.raw for l in motion]
        stops = [l for l in motion if l.outcome == "stopped"]
        require(len(stops) == 1, f"server logged {len(stops)} stops for one resumed move: {ev['server_motion']}")
        # The client owns one command's packets: one walk, ending in one rest.
        rc, page = self.ctl("packets", "--dir", str(self.ctl_run), "--command", command_id)
        owned = [r for r in page.get("packets") or [] if r.get("opcode_name") == "OP_CLIENT_UPDATE" and r.get("dir") == "out"]
        rests = [r for r in owned if r["fields"]["reason"] == "rest"]
        ev["owned_updates"] = [(r["fields"]["sequence"], r["fields"]["reason"]) for r in owned]
        require(len(rests) == 1, f"{len(rests)} rests owned by the resumed command: {ev['owned_updates']}")
        if self.evidence_mode == "observer":
            seqs = {r["fields"]["sequence"] for r in owned}
            seen_wire = [r for r in self.wire_source.rows if r.get("opcode") == "0x7dfc"
                         and r["direction"] == "client_to_server" and r.get("update_sequence") in seqs]
            ev["observer_owned_updates"] = len(seen_wire)
            require(len(seen_wire) == len(owned), f"observer saw {len(seen_wire)} of the {len(owned)} owned updates")

    def m_ctl_wait(self, ev):
        rc, out = self.ctl("wait", "--dir", str(self.ctl_run))
        ev["exit"], ev["error"] = rc, out.get("error")
        require(rc == 8 and out.get("error") == "wait_not_available", f"ctl wait exited {rc}: {out.get('error')}")

    def m_ctl_camp(self, ev):
        """`command camp`, then `wait-exit`: exit 0 with the A6 record for this camp."""
        rc, receipt = self.ctl("command", "--dir", str(self.ctl_run), "camp")
        require(rc == 0, f"ctl command camp exited {rc}")
        camp_id = receipt["id"]
        rc, record = self.ctl("wait-exit", "--dir", str(self.ctl_run), "--timeout-ms", "45000", timeout=60)
        ev["exit"], ev["status"] = rc, record.get("status")
        require(rc == 0 and record.get("status") == "camped" and record.get("command_id") == camp_id,
                f"wait-exit exited {rc} with status {record.get('status')}")
        lines = [l.outcome for l in self.trace(self.server).gameplay("camp_started", "camp_completed")]
        require(lines == ["camp_started", "camp_completed"], f"server camp lines {lines}")

    def m_ctl_bad_password(self, ev):
        """A wrong password: `launch` exits with the client's A6 code 4 (login_failed)."""
        wrong = "wrong" + os.urandom(8).hex()
        self.secrets.append(wrong)
        self.ctl_wrong_passwords.append(wrong)
        account = self.account_file("account-wrong.json", wrong)
        run_dir = PRIVATE / "ctl-run-wrong"
        rc, out = self.ctl(*self.launch_args(account, run_dir), timeout=F.CTL_LAUNCH_TIMEOUT_MS / 1000 + 30)
        self.ctl_dirs.append(run_dir)
        ev["exit"], ev["status"] = rc, out.get("status")
        require(rc == 4 and out.get("status") == "login_failed" and out.get("dir") == str(run_dir),
                f"wrong-password launch exited {rc} with status {out.get('status')}")

    def m_ctl_stop(self, ev):
        """A second session, ended by `stop` (SIGTERM): the A6 record for a signal logout."""
        account = self.account_file("account2.json", self.ctl_password)
        run_dir = PRIVATE / "ctl-run2"
        self.ctl_launch(ev, run_dir, account)
        rc, record = self.ctl("stop", "--dir", str(run_dir), timeout=30)
        ev["exit"], ev["status"] = rc, record.get("status")
        require(rc == 0 and record.get("status") == "signal_logout", f"ctl stop exited {rc}: {record.get('status')}")

    def m_ctl_files(self, ev):
        """Every run directory 0700 and every file 0600."""
        found, bad = 0, []
        for run_dir in self.ctl_dirs:
            for root, dirs, files in os.walk(run_dir):
                for d in [root] + [os.path.join(root, x) for x in dirs]:
                    mode = stat.S_IMODE(os.lstat(d).st_mode)
                    if mode != 0o700:
                        bad.append((os.path.relpath(d, PRIVATE), oct(mode)))
                for f in files:
                    p = os.path.join(root, f)
                    found += 1
                    mode = stat.S_IMODE(os.lstat(p).st_mode)
                    if mode != 0o600:
                        bad.append((os.path.relpath(p, PRIVATE), oct(mode)))
        ev["files"] = found
        ev["listing"] = sorted(os.path.relpath(os.path.join(r, f), PRIVATE)
                               for d in self.ctl_dirs for r, _, fs in os.walk(d) for f in fs)
        require(found and not bad, f"run directory modes: {bad}")

    def m_ctl_redaction(self, ev):
        """No password or API token in any CLI output or record (raw, JSON-escaped, percent-encoded)."""
        secrets = {"password": [self.ctl_password] + self.ctl_wrong_passwords, "api_token": self.ctl_tokens}
        hits, scanned = [], 0
        sources = [(f"stdout of ctl {' '.join(o['args'])}", o["stdout"]) for o in self.ctl_outputs]
        sources += [(f"stderr of ctl {' '.join(o['args'])}", o["stderr"]) for o in self.ctl_outputs]
        for run_dir in self.ctl_dirs:
            for root, _, files in os.walk(run_dir):
                for f in files:
                    if f in EXEMPT:
                        continue
                    p = Path(root) / f
                    sources.append((str(p.relative_to(PRIVATE)), p.read_bytes()))
        for where, data in sources:
            scanned += 1
            text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
            for label, values in secrets.items():
                for value in values:
                    for form, needle in checks.secret_forms(value):
                        if needle in text:
                            hits.append({"where": where, "secret": label, "form": form})
        ev["scanned"] = scanned
        ev["hits"] = hits
        require(not hits, f"credential leak: {hits}")

    def m_ctl_short(self, ev):
        """`--allow-short-password`: launch, state and stop; record what the redaction removed."""
        self.ctl_outputs, self.ctl_dirs, self.ctl_tokens, self.ctl_wrong_passwords = [], [], [], []
        self.ctl_user = self.profile["login"]["username"]
        self.ctl_password = self.profile["login"]["password"]
        ev["password_length"] = len(self.ctl_password)
        account = self.account_file("account.json", self.ctl_password)
        rc, refused = self.ctl(*self.launch_args(account, PRIVATE / "ctl-refused"))
        ev["without_flag"] = {"exit": rc, "error": refused.get("error")}
        require(rc == 2 and refused.get("error") == "password_too_short", f"short password launch {ev['without_flag']}")
        # The password is part of the run directory's name, so the over-redaction shows in every
        # output that names the directory.
        run_dir = PRIVATE / f"ctl-short-{self.ctl_password}"
        out = self.ctl_launch(ev, run_dir, account, "--allow-short-password", dir_may_redact=True)
        ev["launch_flag_recorded"] = out.get("allow_short_password")
        self.ctl_state(run_dir)
        rc, record = self.ctl("stop", "--dir", str(run_dir), timeout=30)
        ev["stop"] = {"exit": rc, "status": record.get("status")}
        markers = []
        for o in self.ctl_outputs:
            for marker in ("[redacted]", "[hidden]"):
                n = (o["stdout"] + o["stderr"]).decode("utf-8", "replace").count(marker)
                if n:
                    markers.append({"ctl": " ".join(o["args"]), "marker": marker, "count": n})
        for root, _, files in os.walk(run_dir):
            for f in files:
                if f in EXEMPT:
                    continue
                n = (Path(root) / f).read_text(errors="replace").count("[redacted]")
                if n:
                    markers.append({"file": f, "marker": "[redacted]", "count": n})
        ev["over_redaction"] = markers
        self.m_ctl_redaction(ev.setdefault("leak_scan", {}))
