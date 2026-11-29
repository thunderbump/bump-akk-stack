"""Predicate waits (bump-eqoxide eb68b87, `POST /v2/player/wait`, docs/headless-player.md
"Waiting for a predicate").

Two uses:

* `WaitParker`: holds N waits on the journey's own client for a whole journey (`--parked-waits N`),
  re-registering each one when it times out or its client goes away. The journey runs unchanged
  beside them; after every milestone a 17th wait probes that all N are still parked (429
  `wait_limit_reached`). The figures to compare with and without parked waits are the journey's
  own: its verdict, the stop flush and the renewal settle times.
* `CtlWaitMilestones` (variant `ctl-wait`): the journey's hand-polled steps through `ctl wait`
  (bump-eqoxide docs/headless-qeynos2-journey.md), each satisfied wait timed against its cause
  as the observer saw it on the wire, the concurrency limit, and the redaction scan.

Clocks: every time here is the guest's `time.monotonic()`. Observer rows carry the same clock.
The client's own packet trace is on the client clock; `client_offset()` maps it, with the
uncertainty of one API round trip, and such a cause is labelled client-reported.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import threading
import time
from collections import Counter
from pathlib import Path

import fixture as F
from checks import CheckFailed, require

NEVER = "parked-never"


def wait_request(port: int, token: str, body: dict) -> bytes:
    data = json.dumps(body).encode()
    return (f"POST /v2/player/wait HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(data)}\r\nConnection: close\r\n\r\n").encode() + data


def parse_reply(raw: bytes) -> tuple[int | None, dict | None]:
    head, _, body = raw.partition(b"\r\n\r\n")
    try:
        status = int(head.split(b" ", 2)[1])
    except (IndexError, ValueError):
        return None, None
    if b"transfer-encoding: chunked" in head.lower():
        out, rest = b"", body
        while rest:
            size, _, rest = rest.partition(b"\r\n")
            try:
                n = int(size, 16)
            except ValueError:
                break
            if n == 0:
                break
            out, rest = out + rest[:n], rest[n + 2:]
        body = out
    try:
        return status, json.loads(body)
    except ValueError:
        return status, None


def parked_predicate(i: int) -> dict:
    """Never decided before its timeout: state, event and unknown-command leaves (9 nodes, depth 3)."""
    return {"any": [
        {"state": {"pointer": "/self/position/0", "lt": -100000}},
        {"state": {"pointer": "/zone/name", "eq": NEVER}},
        {"event": {"kind": f"{NEVER}-{i}"}},
        {"command": f"{NEVER}-{i}", "completed": True},
        {"all": [{"state": {"pointer": "/phase", "exists": True}}, {"event": {"kind": NEVER}},
                 {"command": f"{NEVER}-all-{i}", "terminal": True}]},
    ]}


def probe_full(port: int, token: str, timeout: float = 2.0) -> dict:
    """One extra wait (1 ms): 429 `wait_limit_reached` means every slot is taken."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(wait_request(port, token, {"timeout_ms": 1, "until": {"state": {"pointer": "/phase",
                                                                                          "eq": NEVER}}}))
            raw = b""
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                raw += data
    except OSError as error:
        return {"status": None, "error": type(error).__name__}
    status, body = parse_reply(raw)
    return {"status": status, "error": (body or {}).get("error"), "result": (body or {}).get("result")}


class WaitParker:
    """N threads, each holding one wait on the client at API_PORT until halted."""

    def __init__(self, port: int, token: str, count: int):
        self.port, self.token, self.count = port, token, count
        self.halt = threading.Event()
        self.lock = threading.Lock()
        self.registrations = 0
        self.results = Counter()
        self.statuses = Counter()
        self.connect_failures = 0
        self.unexpected = []  # bounded descriptions of any reply but a 200 timeout
        self.threads = [threading.Thread(target=self.hold, args=(i,), daemon=True) for i in range(count)]
        self.probes = []

    def start(self):
        for t in self.threads:
            t.start()

    def hold(self, i: int):
        request = wait_request(self.port, self.token, {"timeout_ms": F.PARKED_WAIT_TIMEOUT_MS,
                                                       "until": parked_predicate(i)})
        while not self.halt.is_set():
            try:
                sock = socket.create_connection(("127.0.0.1", self.port), timeout=1)
            except OSError:
                with self.lock:
                    self.connect_failures += 1
                self.halt.wait(F.PARKED_RETRY)
                continue
            raw = b""
            try:
                sock.sendall(request)
                with self.lock:
                    self.registrations += 1
                sock.settimeout(F.PARKED_RETRY)
                while not self.halt.is_set():
                    try:
                        data = sock.recv(65536)
                    except socket.timeout:
                        continue
                    if not data:
                        break
                    raw += data
            except OSError:
                pass
            finally:
                sock.close()
            if self.halt.is_set():
                break
            status, body = parse_reply(raw) if raw else (None, None)
            result = (body or {}).get("result")
            with self.lock:
                self.statuses[str(status)] += 1
                self.results[str(result)] += 1
                if not (status == 200 and result == "timeout") and raw and len(self.unexpected) < 20:
                    self.unexpected.append({"status": status, "result": result, "error": (body or {}).get("error")})
            if not raw:
                self.halt.wait(F.PARKED_RETRY)  # the client went away: wait for the next one

    def probe(self, where: str) -> dict:
        """After a milestone: are all N parked? Retried briefly, since a timed-out wait re-registers."""
        for attempt in range(F.PARKED_PROBE_TRIES):
            found = probe_full(self.port, self.token)
            if found["status"] in (429, None):
                break
            time.sleep(0.05)
        found.update({"after": where, "tries": attempt + 1})
        self.probes.append(found)
        return found

    def probe_until_full(self, where: str, timeout: float) -> dict:
        """At a client's Ready: probe until all N have re-parked on it, or ``timeout`` passes."""
        deadline = time.monotonic() + timeout
        while True:
            found = probe_full(self.port, self.token)
            if found["status"] == 429 or time.monotonic() > deadline:
                break
            time.sleep(F.PARKED_RETRY)
        found.update({"after": where, "tries": None})
        self.probes.append(found)
        return found

    def stop(self) -> dict:
        self.halt.set()
        for t in self.threads:
            t.join(timeout=F.PARKED_RETRY + 2)
        with self.lock:
            return {"count": self.count, "timeout_ms": F.PARKED_WAIT_TIMEOUT_MS,
                    "registrations": self.registrations, "replies": dict(self.statuses),
                    "results": dict(self.results), "connect_failures": self.connect_failures,
                    "unexpected": self.unexpected, "probes": self.probes,
                    "threads_stopped": not any(t.is_alive() for t in self.threads)}

    @staticmethod
    def problems(summary: dict) -> list[str]:
        out = []
        if summary["unexpected"]:
            out.append(f"parked waits got replies other than a timeout: {summary['unexpected'][:3]}")
        partial = [p for p in summary["probes"] if p["status"] not in (429, None)]
        if partial:
            out.append(f"not every wait was parked after {[p['after'] for p in partial]}")
        if not any(p["status"] == 429 and p["error"] == "wait_limit_reached" for p in summary["probes"]):
            out.append("no probe found all waits parked")
        if not summary["threads_stopped"]:
            out.append("parker threads did not stop")
        return out


class CtlWaitMilestones:
    """Mixed into guest.Journey after ctl.CtlMilestones: the `ctl-wait` variant."""

    # ---- plumbing ------------------------------------------------------------
    def api_port(self) -> int:
        return json.loads((self.ctl_run / "ready.json").read_text())["api_port"]

    def client_offset(self) -> dict:
        """client clock_ms - guest monotonic ms, from the tightest of a few state reads."""
        best = None
        for _ in range(5):
            a = time.monotonic()
            data = self.api_get(self.api_port(), "state")
            b = time.monotonic()
            if data and isinstance(data.get("clock_ms"), int) and (best is None or b - a < best[1]):
                best = (data["clock_ms"] - (a + b) / 2 * 1000, b - a)
        require(best is not None, "no client clock reading")
        return {"offset_ms": best[0], "uncertainty_ms": round(best[1] * 500, 3)}

    def receipt(self, command_id: str) -> dict:
        found = self.api_get(self.api_port(), f"commands/{command_id}")
        require(isinstance(found, dict), f"no receipt for {command_id}")
        return found

    def submit(self, kind: str, body: dict | None = None, label: str = "") -> tuple[dict, float]:
        args = ["command", "--dir", str(self.ctl_run), kind] + ([json.dumps(body)] if body is not None else [])
        at = time.monotonic()  # before the CLI runs: no consequence of the command can precede it
        rc, receipt = self.ctl(*args, label=label or f"command {kind}")
        require(rc == 0 and receipt.get("id") and isinstance(receipt.get("event_cursor"), str),
                f"ctl command {kind} exited {rc}")
        return receipt, at

    def ctl_wait(self, step: str, predicate: dict, timeout_ms: int = 30000, *, want: str = "satisfied") -> dict:
        start = time.monotonic()
        rc, out = self.ctl("wait", "--dir", str(self.ctl_run), json.dumps(predicate), "--timeout-ms", str(timeout_ms),
                           timeout=timeout_ms / 1000 + 15, label=f"wait {step}")
        end = time.monotonic()
        record = {"step": step, "timeout_ms": timeout_ms, "exit": rc, "result": out.get("result"),
                  "wall_ms": round((end - start) * 1000, 1), "start": start, "end": end, "flags": []}
        if end - start > timeout_ms / 1000 + F.WAIT_DEADLINE_SLACK:
            record["flags"].append("after_deadline")
        self.wait_log.append(record)
        require(rc == 0, f"ctl wait {step} exited {rc}: {out.get('error')}")
        require(out.get("result") == want, f"wait {step}: {out.get('result')} (wanted {want}); "
                                           f"notes {out.get('notes')}, detail {out.get('detail')}")
        record["out"] = out
        return record

    def first_row(self, select, after: float, timeout: float = F.WAIT_CAUSE_TIMEOUT):
        """The first observer row matching ``select`` captured after ``after`` (guest monotonic)."""
        deadline = time.monotonic() + timeout
        while True:
            rows = [r for r in self.wire_source.rows if r["monotonic"] >= after and select(r)]
            if rows:
                return min(rows, key=lambda r: r["monotonic"])
            if time.monotonic() > deadline:
                return None
            time.sleep(0.02)

    def caused(self, record: dict, cause: float | None, source: str, *, consequence: bool = False) -> None:
        """Time a satisfied wait against the wire packet for its condition.

        ``consequence``: the packet is one the client sends because of the condition (its own rest,
        OP_AutoAttack), so the client can publish the condition first. A return before such a packet
        is flagged `before_wire_consequence`, a finding that does not fail the run. A return before a
        server packet that causes the condition is flagged `before_cause` and fails it.
        """
        record["cause_source"] = source
        record["cause_kind"] = "client consequence" if consequence else "cause"
        if cause is None:
            record["after_cause_ms"] = None
            return
        record["after_cause_ms"] = round((record["end"] - cause) * 1000, 1)
        record["cause_before_wait_start"] = cause < record["start"]
        if record["end"] < cause:
            record["flags"].append("before_wire_consequence" if consequence else "before_cause")

    def wire_update(self, seq: int):
        return lambda r: (r.get("opcode") == "0x7dfc" and r["direction"] == "client_to_server"
                          and r.get("update_sequence") == seq)

    def completion(self, receipt: dict) -> dict:
        """The command_completed event's completion (the receipt keeps only its result and time)."""
        event = self.completed(receipt["id"])(self.ctl_events(self.ctl_run, receipt["event_cursor"],
                                                              self.completed(receipt["id"]), F.CTL_EVENT_TIMEOUT))
        completion = event.get("completion")
        require(isinstance(completion, dict), f"{receipt['id']} has no completion")
        return completion

    def named_rest(self, completion: dict) -> int:
        named = completion.get("rest_update") or completion.get("update") or {}
        require(isinstance(named.get("seq"), int), f"completion names no update: {sorted(completion)}")
        return named["seq"]

    def leg(self, step: str, kind: str, body: dict, result: str) -> dict:
        receipt, sent = self.submit(kind, body, label=f"command {step}")
        rec = self.ctl_wait(step, {"command": receipt["id"], "completed": True, "result": result})
        rec["id"] = receipt["id"]
        completion = self.completion(receipt)
        rec["completion"] = {k: completion.get(k) for k in ("result", "final_position", "heading", "rest_update",
                                                             "update")}
        if (completion.get("rest_update") or completion.get("update")) is None:
            # move_for names no update: its rest is the owned OP_ClientUpdate with reason rest.
            rests = [r for r in self.client_rows(receipt["id"]) if r.get("opcode_name") == "OP_CLIENT_UPDATE"
                     and (r.get("fields") or {}).get("reason") == "rest"]
            require(len(rests) == 1, f"{step}: {len(rests)} owned rest updates")
            seq, source = rests[0]["fields"]["sequence"], "observer: the owned rest (from the client trace) on the wire"
        else:
            seq, source = self.named_rest(completion), "observer: the named update on the wire"
        row = self.first_row(self.wire_update(seq), sent)
        self.caused(rec, row and row["monotonic"], source, consequence=True)
        return rec

    def client_rows(self, command_id: str) -> list[dict]:
        rc, page = self.ctl("packets", "--dir", str(self.ctl_run), "--command", command_id,
                            label=f"packets {command_id[:8]}")
        require(rc == 0, f"ctl packets exited {rc}")
        return [r for r in page.get("packets") or [] if r.get("dir") == "out"]

    # ---- milestones ------------------------------------------------------------
    def m_wait_launch(self, ev):
        """`launch`, then a state-leaf wait for a ready, dry, grounded body in Qeynos2."""
        self.wait_log = []
        self.m_ctl_launch(ev)
        rec = self.ctl_wait("ready", {"all": [{"state": {"pointer": "/phase", "eq": "ready"}},
                                              {"state": {"pointer": "/zone/name", "eq": F.ZONE_NAME}},
                                              {"state": {"pointer": "/self/on_ground", "eq": True}},
                                              {"state": {"pointer": "/self/in_water", "eq": False}}]})
        self.caused(rec, None, "already true when the wait was registered (launch returns at Ready)")
        ev["wait"] = self.public(rec)

    def m_wait_motion(self, ev):
        """Goto legs and a movement lease to the rat's side, a goto that cannot arrive, and a face."""
        legs = []
        legs.append(self.leg("goto 1", "goto", {"x": F.CTL_GOTO_GOAL[0], "y": F.CTL_GOTO_GOAL[1], "tolerance": 1.0,
                                                "timeout_ms": 8000}, "arrived"))
        # A goto that times out: the wait for `arrived` must come back impossible, promptly.
        receipt, sent = self.submit("goto", {"x": F.WAIT_FAR_GOAL[0], "y": F.WAIT_FAR_GOAL[1], "tolerance": 1.0,
                                             "timeout_ms": F.WAIT_FAR_TIMEOUT_MS}, label="command goto (times out)")
        rec = self.ctl_wait("goto timeout", {"command": receipt["id"], "completed": True, "result": "arrived"},
                            want="impossible")
        completion = self.completion(receipt)
        rec["completion"] = {k: completion.get(k) for k in ("result", "final_position", "rest_update")}
        require(completion.get("result") == "timeout", f"the short goto completed {completion.get('result')}")
        row = self.first_row(self.wire_update(self.named_rest(completion)), sent)
        self.caused(rec, row and row["monotonic"], "observer: the timeout's rest on the wire", consequence=True)
        rec["after_goto_deadline_ms"] = round((rec["end"] - sent) * 1000 - F.WAIT_FAR_TIMEOUT_MS, 1)
        require(rec["wall_ms"] < F.WAIT_PROMPT_MS, f"the impossible wait took {rec['wall_ms']} ms")
        legs.append(rec)
        legs.append(self.leg("goto 2", "goto", {"x": F.WAIT_LEG2[0], "y": F.WAIT_LEG2[1], "tolerance": 1.0,
                                                "timeout_ms": 8000}, "arrived"))
        legs.append(self.leg("move_for", "move_for", F.WAIT_MOVE, "expired"))
        legs.append(self.leg("goto rat", "goto", {"x": F.APPROACH_RAT_GOAL[0], "y": F.APPROACH_RAT_GOAL[1],
                                                  "tolerance": 1.0, "timeout_ms": 8000}, "arrived"))
        legs.append(self.leg("face", "face", {"heading": F.WAIT_FACE_HEADING}, "heading_sent"))
        ev["waits"] = [self.public(r) for r in legs]

    def m_wait_combat(self, ev):
        """Target, attack on and confirmed, a renewal, lease expiry by event, attack off, sit, stand."""
        state = self.ctl_state(self.ctl_run)
        rats = [e for e in state["nearby"]["entities"]
                if e["name"].startswith(F.RAT_NAME_PREFIX) and e["npc"] and not e["dead"]]
        require(len(rats) == 1, f"{len(rats)} live rats in the roster")
        rat = rats[0]["id"]
        waits = []
        receipt, sent = self.submit("target", {"entity_id": rat}, label="command target")
        rec = self.ctl_wait("target", {"all": [{"command": receipt["id"], "terminal": True},
                                               {"state": {"pointer": "/self/target_id", "eq": rat}}]})
        row = self.first_row(lambda r: r.get("opcode") == "0x58e2" and r["direction"] == "server_to_client"
                             and r.get("entity") == rat, sent)
        self.caused(rec, row and row["monotonic"], "observer: the server's target reply")
        waits.append(rec)

        attack, sent = self.submit("attack", {"lease_ms": F.KILL_LEASE_MS}, label="command attack")
        rec = self.ctl_wait("attack on", {"state": {"pointer": "/self/attack_on", "eq": True}})
        on = self.first_row(lambda r: r.get("opcode") == "0x109d" and r.get("on") == 1, sent)
        self.caused(rec, on and on["monotonic"], "observer: OP_AutoAttack 1 from the client", consequence=True)
        waits.append(rec)
        rec = self.ctl_wait("attack confirmed", {"command": attack["id"], "status": ["confirmed"]})
        hits = sorted(r["monotonic"] for r in self.wire_source.rows if r.get("opcode") == "0x6f15"
                      and r["direction"] == "server_to_client" and sent <= r["monotonic"])
        before = [h for h in hits if h <= rec["end"]]
        rec["damage_packets_before_return"] = len(before)
        rec["after_first_damage_ms"] = round((rec["end"] - hits[0]) * 1000, 1) if hits else None
        self.caused(rec, before[-1] if before else (hits[0] if hits else None),
                    "observer: the server's last damage packet before the return (the qualifying swing is held "
                    f"{F.RIPOSTE_HOLD_MS} ms before it confirms)")
        rec["hold_ms"] = F.RIPOSTE_HOLD_MS
        waits.append(rec)

        cursor = self.ctl_data(self.ctl_run).get("event_cursor")  # before the renewal's PUT
        require(isinstance(cursor, str), "ctl state has no event_cursor")
        renewal, sent = self.submit("attack", {"lease_ms": F.WAIT_RENEWAL_LEASE_MS}, label="command renewal")
        rec = self.ctl_wait("renewal", {"command": renewal["id"], "status": ["applied_local"]})
        rec["after_submit_ms"] = round((rec["end"] - sent) * 1000, 1)
        self.caused(rec, None, "local: a renewal sends nothing")
        waits.append(rec)
        rec = self.ctl_wait("lease expiry", {"event": {"kind": "attack_lease_expired"}, "after": cursor})
        off = self.first_row(lambda r: r.get("opcode") == "0x109d" and r.get("on") == 0, sent)
        self.caused(rec, off and off["monotonic"], "observer: OP_AutoAttack 0 from the client at expiry",
                    consequence=True)
        rec["event"] = (rec["out"].get("matches") or [{}])[0].get("event")
        rec["after_renewal_ms"] = round((rec["end"] - sent) * 1000, 1)
        waits.append(rec)
        rec = self.ctl_wait("attack off state", {"state": {"pointer": "/self/attack_on", "eq": False}})
        self.caused(rec, off and off["monotonic"], "observer: OP_AutoAttack 0 from the client at expiry",
                    consequence=True)
        waits.append(rec)
        stop, sent = self.submit("attack_off", None, label="command attack_off")
        rec = self.ctl_wait("attack_off", {"command": stop["id"], "terminal": True})
        late = self.first_row(lambda r: r.get("opcode") == "0x109d", sent, timeout=0.3)
        rec["wire_after_attack_off"] = late and {"on": late.get("on")}
        self.caused(rec, late and late["monotonic"], "observer: OP_AutoAttack sent for attack_off (attack was "
                                                     "already off)" if late else "none on the wire", consequence=True)
        rec["status"] = (rec["out"].get("matches") or [{}])[0].get("status")
        waits.append(rec)

        for step, kind, sitting in (("sit", "sit", True), ("stand", "stand", False)):
            posture, sent = self.submit(kind, None, label=f"command {kind}")
            rec = self.ctl_wait(step, {"all": [{"command": posture["id"], "terminal": True},
                                               {"state": {"pointer": "/self/sitting", "eq": sitting}}]})
            rows = self.client_rows(posture["id"])
            offset = self.client_offset()
            first = min(rows, key=lambda r: r["at_ms"]) if rows else None
            cause = None if first is None else (first["at_ms"] - offset["offset_ms"]) / 1000
            self.caused(rec, cause, consequence=True, source=f"client-reported: its own {first and first.get('opcode_name')} send record "
                                    f"(clock offset ±{offset['uncertainty_ms']} ms); the observer does not decode it")
            rec["status"] = (rec["out"].get("matches") or [{}])[0].get("status")
            waits.append(rec)
        ev["waits"] = [self.public(r) for r in waits]
        ev["trace_since_target"] = [l.raw for l in self.trace(self.server).gameplay(
            "targeted", "attack_armed", "melee_hit", "melee_refused", "attack_off")]
        require(self.trace(self.server).gameplay("melee_hit"), "no server melee_hit behind the confirmation")

    def m_wait_timeout(self, ev):
        """A plain timeout on a state leaf: on time, with the level-triggered note."""
        rec = self.ctl_wait("timeout", {"state": {"pointer": "/self/sitting", "eq": True}},
                            timeout_ms=F.WAIT_PLAIN_TIMEOUT_MS, want="timeout")
        out = rec["out"]
        rec["notes"] = out.get("notes")
        rec["unknown_commands"] = out.get("unknown_commands")
        early = rec["wall_ms"] < F.WAIT_PLAIN_TIMEOUT_MS
        if early:
            rec["flags"].append("before_deadline")
        self.caused(rec, rec["start"] + F.WAIT_PLAIN_TIMEOUT_MS / 1000, "the wait's own deadline")
        notes = " ".join(n if isinstance(n, str) else json.dumps(n) for n in (out.get("notes") or []))
        ev["wait"] = self.public(rec)
        require(not early, f"timeout returned after {rec['wall_ms']} ms, before its {F.WAIT_PLAIN_TIMEOUT_MS} ms")
        require("level" in notes.lower() or "state" in notes.lower(), f"timeout notes {out.get('notes')}")

    def m_wait_limit(self, ev):
        """16 concurrent `ctl wait`s parked; the 17th gets 429 `wait_limit_reached`; killing them frees slots."""
        port = self.api_port()
        before = self.api_connections(port)
        procs = [subprocess.Popen([self.ctl_bin, "wait", "--dir", str(self.ctl_run),
                                   json.dumps(parked_predicate(i)), "--timeout-ms", "60000"],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for i in range(F.WAIT_LIMIT)]
        try:
            parked = self.wait_quietly(lambda: True if self.api_connections(port) - before >= F.WAIT_LIMIT else None,
                                       F.WAIT_PARK_TIMEOUT)
            ev["parked_connections"] = self.api_connections(port) - before
            require(parked, f"only {ev['parked_connections']} of {F.WAIT_LIMIT} waits connected")
            time.sleep(F.WAIT_PARK_SETTLE)
            require(all(p.poll() is None for p in procs), "a parked ctl wait ended early")
            rc, out = self.ctl("wait", "--dir", str(self.ctl_run), json.dumps({"state": {"pointer": "/phase",
                                                                                           "eq": "ready"}}),
                               "--timeout-ms", "1000", label="wait 17th")
            ev["seventeenth"] = {"exit": rc, "error": out.get("error"), "status": out.get("status"),
                                 "keys": sorted(out)}
            require(out.get("error") == "wait_limit_reached", f"the 17th wait: {ev['seventeenth']}")
        finally:
            for p in procs:
                p.kill()
            for i, p in enumerate(procs):
                o, e = p.communicate(timeout=5)
                self.ctl_outputs.append({"call": f"wait parked {i} (killed)", "rc": p.returncode, "stdout": o, "stderr": e})
        killed = time.monotonic()
        freed, tries = None, 0
        while time.monotonic() - killed < F.WAIT_FREE_TIMEOUT:
            tries += 1
            rc, out = self.ctl("wait", "--dir", str(self.ctl_run), json.dumps({"state": {"pointer": "/phase",
                                                                                           "eq": "ready"}}),
                               "--timeout-ms", "1000", label="wait after kill", check_json=False)
            if rc == 0 and (out or {}).get("result") == "satisfied":
                freed = round((time.monotonic() - killed) * 1000, 1)
                break
            time.sleep(0.01)
        ev["freed_after_kill_ms"], ev["tries"] = freed, tries
        require(freed is not None, "no wait slot came free after the parked CLIs were killed")

    def m_wait_cli(self, ev):
        """`ctl wait` exit codes: 0 for each route result, 2 for local usage errors, 4 for a refused predicate."""
        cases = []

        def case(name, args, want_rc, check):
            rc, out = self.ctl("wait", "--dir", str(self.ctl_run), *args, timeout=20, label=f"wait {name}",
                               check_json=False)
            got = {"case": name, "exit": rc, "result": (out or {}).get("result"), "error": (out or {}).get("error")}
            cases.append(got)
            require(rc == want_rc and check(out or {}), f"ctl wait {name}: {got}")
        ready = json.dumps({"state": {"pointer": "/phase", "eq": "ready"}})
        case("satisfied", [ready, "--timeout-ms", "1000"], 0, lambda o: o.get("result") == "satisfied")
        case("timeout", [json.dumps({"state": {"pointer": "/phase", "eq": NEVER}}), "--timeout-ms", "200"], 0,
             lambda o: o.get("result") == "timeout")
        gone = next((r.get("id") for r in self.wait_log if r["step"] == "goto 1"), None)
        require(isinstance(gone, str), "no goto id from the first leg")
        case("impossible", [json.dumps({"command": gone, "completed": True, "result": "blocked"}),
                            "--timeout-ms", "1000"], 0, lambda o: o.get("result") == "impossible")
        case("not JSON", ["{not json", "--timeout-ms", "1000"], 2, lambda o: True)
        case("timeout 0", [ready, "--timeout-ms", "0"], 2, lambda o: True)
        case("timeout 120001", [ready, "--timeout-ms", "120001"], 2, lambda o: True)
        case("no predicate", [], 2, lambda o: True)
        case("refused pointer", [json.dumps({"state": {"pointer": "/clock_ms", "gt": 0}}), "--timeout-ms", "1000"],
             4, lambda o: o.get("error") == "invalid_predicate")
        ev["cases"] = cases

    def m_wait_report(self, ev):
        """Every wait's timing, flags, and the redaction scan over every CLI output, wait output included."""
        ev["waits"] = [self.public(r) for r in self.wait_log]
        flagged = [(r["step"], r["flags"]) for r in self.wait_log if r["flags"]]
        ev["flagged"] = flagged
        failing = [(s, f) for s, f in flagged if set(f) - {"before_wire_consequence"}]
        timed = [r["after_cause_ms"] for r in self.wait_log if r.get("after_cause_ms") is not None
                 and r["result"] == "satisfied"]
        ev["satisfied_after_cause_ms"] = {"n": len(timed), "min": min(timed, default=None),
                                          "max": max(timed, default=None)}
        rc, record = self.ctl("stop", "--dir", str(self.ctl_run), timeout=30)
        require(rc == 0 and record.get("status") == "signal_logout", f"ctl stop exited {rc}")
        ev["scan"] = self.leak_scan()
        require(not ev["scan"]["hits"], f"credential leak: {ev['scan']['hits']}")
        require(not failing, f"flagged waits: {failing}")

    # ---- helpers ---------------------------------------------------------------
    @staticmethod
    def public(rec: dict) -> dict:
        """A wait record for evidence: timings and outcome, not the whole state copy."""
        out = {k: v for k, v in rec.items() if k not in ("out", "start", "end")}
        reply = rec.get("out") or {}
        out["reply_keys"] = sorted(reply)
        out["matches"] = [{k: m.get(k) for k in ("path", "status", "cursor")} for m in reply.get("matches") or []]
        return out

    @staticmethod
    def api_connections(port: int) -> int:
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
