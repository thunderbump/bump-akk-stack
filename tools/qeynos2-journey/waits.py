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

import urllib.request

import checks
import fixture as F
import wire as W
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
    deadline = time.monotonic() + timeout
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(wait_request(port, token, {"timeout_ms": 1, "until": {"state": {"pointer": "/phase",
                                                                                          "eq": NEVER}}}))
            raw = b""
            while True:
                if time.monotonic() > deadline or len(raw) > F.PARKED_REPLY_LIMIT:
                    return {"status": None, "error": "probe_reply_unbounded"}
                data = sock.recv(65536)
                if not data:
                    break
                raw += data
    except OSError as error:  # refused: the API port is closed; a timeout: it is open and not answering
        return {"status": None, "error": type(error).__name__}
    status, body = parse_reply(raw)
    body = body if isinstance(body, dict) else {}
    return {"status": status, "error": (body or {}).get("error"), "result": (body or {}).get("result")}


class WaitParker:
    """F.WAIT_LIMIT threads, each holding one wait on the client at API_PORT until halted."""

    def __init__(self, port: int, token: str, count: int):
        require(count == F.WAIT_LIMIT, f"parked waits are {F.WAIT_LIMIT}: only a full set is verifiable (429)")
        self.port, self.token, self.count = port, token, count
        self.halt = threading.Event()
        self.lock = threading.Lock()
        self.registrations = 0
        self.results = Counter()
        self.statuses = Counter()
        self.connect_failures = 0
        self.unexpected = []  # bounded descriptions of any reply but a 200 timeout
        self.worker_errors = []
        self.contended = 0  # a parker's re-registration refused 429 while a probe held the 17th slot
        self.parked = set()  # parkers with a request sent and no reply yet
        self.threads = [threading.Thread(target=self.hold, args=(i,), daemon=True) for i in range(count)]
        self.probes = []

    def start(self):
        for t in self.threads:
            t.start()

    def hold(self, i: int):
        try:
            self.hold_loop(i)
        except BaseException as error:  # recorded: a dead worker is a verdict failure, never silent
            with self.lock:
                self.worker_errors.append(f"worker {i}: {type(error).__name__}")

    def hold_loop(self, i: int):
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
            raw, overflow = b"", False
            try:
                sock.sendall(request)
                with self.lock:
                    self.registrations += 1
                    self.parked.add(i)
                sock.settimeout(F.PARKED_RETRY)
                while not self.halt.is_set():
                    try:
                        data = sock.recv(65536)
                    except socket.timeout:
                        continue
                    if not data:
                        break
                    raw += data
                    if len(raw) > F.PARKED_REPLY_LIMIT:
                        overflow = True
                        break
            except OSError:
                pass
            finally:
                with self.lock:
                    self.parked.discard(i)
                sock.close()
            if self.halt.is_set():
                break
            status, body = parse_reply(raw) if raw and not overflow else (None, None)
            body = body if isinstance(body, dict) else None
            result = (body or {}).get("result")
            if status == 429 and (body or {}).get("error") == "wait_limit_reached":
                # A probe's 1 ms wait held the slot this parker was taking back; retry. A slot left free
                # with the client up shows in the next probe, which fails the run.
                with self.lock:
                    self.contended += 1
                self.halt.wait(F.PARKED_RETRY)
                continue
            with self.lock:
                self.statuses[str(status)] += 1
                self.results[str(result)] += 1
                if raw and not (status == 200 and result == "timeout") and len(self.unexpected) < 20:
                    self.unexpected.append({"status": status, "result": result if isinstance(result, str) else None,
                                            "error": str((body or {}).get("error"))[:80] if body else None,
                                            "overflow": overflow})
            if not raw:
                self.halt.wait(F.PARKED_RETRY)  # the client went away: wait for the next one

    def probe(self, where: str, client_up: bool, *, until_full: float = 0.0, required: bool = False) -> dict:
        """Are all waits parked? A 17th wait must get 429 wait_limit_reached while the client is up.

        Retried briefly (a timed-out wait re-registers at once), or until ``until_full`` seconds pass
        at a client's Ready while its waits reconnect. With the client down the probe only records.
        """
        at = time.monotonic()
        deadline = at + max(until_full, F.PARKED_PROBE_TRIES * 0.05)
        tries = 0
        while True:
            tries += 1
            with self.lock:
                mine = len(self.parked)
            found = probe_full(self.port, self.token)
            with self.lock:
                mine = min(mine, len(self.parked))  # parked both before and after the probe
            found["parkers_parked"] = mine
            if not client_up or (found["status"] == 429 and found["error"] == "wait_limit_reached"
                                 and mine == self.count) or time.monotonic() > deadline:
                break
            time.sleep(0.05)
        found.update({"after": where, "client_up": client_up, "required": required, "tries": tries,
                      "ms": round((time.monotonic() - at) * 1000, 1)})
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
                    "unexpected": self.unexpected, "worker_errors": self.worker_errors, "contended": self.contended,
                    "probes": self.probes,
                    "probe_ms_total": round(sum(p["ms"] for p in self.probes), 1),
                    "threads_stopped": not any(t.is_alive() for t in self.threads)}

    @staticmethod
    def problems(summary: dict) -> list[str]:
        out = []
        if summary["unexpected"]:
            out.append(f"parked waits got replies other than a timeout: {summary['unexpected'][:3]}")
        if summary.get("worker_errors"):
            out.append(f"parker workers died: {summary['worker_errors'][:3]}")
        # With the process up, a refused connection means its API is closed (logout): recorded, not a
        # failure. Anything else but the 429 (a free slot, a timeout, another error) is.
        # Full: the route refuses a 17th AND all 16 parkers hold their own waits, so the 429 cannot come
        # from a slot the route failed to free (a parker stuck on 429 retries is then not parked).
        full = lambda p: (p["status"] == 429 and p["error"] == "wait_limit_reached"
                          and p.get("parkers_parked") == summary.get("count", F.WAIT_LIMIT))
        partial = [p["after"] for p in summary["probes"] if p["client_up"] and not full(p)
                   and (p.get("required") or not (p["status"] is None and p["error"] == "ConnectionRefusedError"))]
        if partial:
            out.append(f"not every wait was parked (client up) after {partial}")
        if not any(p["client_up"] and full(p) for p in summary["probes"]):
            out.append("no probe ran while the client was up")
        if not summary["threads_stopped"]:
            out.append("parker threads did not stop")
        return out


class CtlApi:
    """The guest's read of the CLI client's API (packet trace), for wire.ApiSource. No fence: one session."""

    def __init__(self, port: int, token: str):
        self.port, self.token, self.fence = port, token, None

    def call(self, path: str, body=None, timeout=2.0):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/v2/player/{path}",
                                         headers={"Authorization": "Bearer " + self.token})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)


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
        # The route's decision time (reply at_ms, client clock) mapped to the guest clock: unlike `end`,
        # it excludes the CLI's start and exit, so a decision made before its cause can be seen.
        require(isinstance(out.get("at_ms"), int), f"wait {step}: the reply has no integer at_ms")
        offset = self.client_offset()
        record["route_at"] = (out["at_ms"] - offset["offset_ms"]) / 1000
        record["route_uncertainty_ms"] = round(offset["uncertainty_ms"] + 1, 3)  # + at_ms's 1 ms grain
        record["route_after_start_ms"] = round((record["route_at"] - start) * 1000, 1)
        record["cli_after_route_ms"] = round((end - record["route_at"]) * 1000, 1)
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

    def needed_row(self, step: str, select, after: float, what: str) -> dict:
        """first_row, required: a missing packet fails the step rather than giving a null timing."""
        row = self.first_row(select, after)
        require(row is not None, f"{step}: the observer saw no {what}")
        return row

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
        # The packet came after the CLI started. Necessary for the wait to have been parked when it came,
        # not sufficient: the route may have registered the wait later.
        record["packet_after_cli_start"] = cause >= record["start"]
        early = record["end"] < cause
        record["route_after_cause_ms"] = round((record["route_at"] - cause) * 1000, 1)
        early = early or record["route_after_cause_ms"] < -record["route_uncertainty_ms"]
        if early:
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
        row = self.needed_row(step, self.wire_update(seq), sent, f"client update {seq}")
        self.caused(rec, row["monotonic"], source, consequence=True)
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
        row = self.needed_row("goto timeout", self.wire_update(self.named_rest(completion)), sent, "timeout rest")
        self.caused(rec, row["monotonic"], "observer: the timeout's rest on the wire", consequence=True)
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
        rats = F.fixture_rats(state["nearby"]["entities"])
        require(len(rats) == 1, f"{len(rats)} live rats in the roster")
        rat = rats[0]["id"]
        waits = []
        receipt, sent = self.submit("target", {"entity_id": rat}, label="command target")
        rec = self.ctl_wait("target", {"all": [{"command": receipt["id"], "terminal": True},
                                               {"state": {"pointer": "/self/target_id", "eq": rat}}]})
        # The server sends no target reply (native, and bump-eqemu-rust PR 23): its trace shows the target.
        self.wait(lambda: [l for l in self.trace(self.server).gameplay("targeted") if int(l.fields["entity_id"]) == rat],
                  F.TARGET_TIMEOUT, "server targeted line", watch=[self.server])
        self.caused(rec, None, "local: the client's own target; the server's trace logs it")
        waits.append(rec)

        mark = len(self.trace(self.server).lines)
        attack, sent = self.submit("attack", {"lease_ms": F.KILL_LEASE_MS}, label="command attack")
        rec = self.ctl_wait("attack on", {"state": {"pointer": "/self/attack_on", "eq": True}})
        on = self.needed_row("attack on", lambda r: r.get("opcode") == "0x109d" and r.get("on") == 1, sent,
                             "OP_AutoAttack 1")
        self.caused(rec, on["monotonic"], "observer: OP_AutoAttack 1 from the client", consequence=True)
        waits.append(rec)
        rec = self.ctl_wait("attack confirmed", {"command": attack["id"], "status": ["confirmed"]})
        self.confirmation(rec, attack, receipt["id"], rat, sent, mark)
        waits.append(rec)

        cursor = self.ctl_data(self.ctl_run).get("event_cursor")  # before the renewal's PUT
        require(isinstance(cursor, str), "ctl state has no event_cursor")
        renewal, sent = self.submit("attack", {"lease_ms": F.WAIT_RENEWAL_LEASE_MS}, label="command renewal")
        rec = self.ctl_wait("renewal", {"command": renewal["id"], "status": ["applied_local"]})
        rec["after_submit_ms"] = round((rec["end"] - sent) * 1000, 1)
        self.caused(rec, None, "local: a renewal sends nothing")
        waits.append(rec)
        rec = self.ctl_wait("lease expiry", {"event": {"kind": "attack_lease_expired"}, "after": cursor})
        off = self.needed_row("lease expiry", lambda r: r.get("opcode") == "0x109d" and r.get("on") == 0, sent,
                              "OP_AutoAttack 0")
        self.caused(rec, off["monotonic"], "observer: OP_AutoAttack 0 from the client at expiry", consequence=True)
        rec["event"] = (rec["out"].get("matches") or [{}])[0].get("event")
        rec["after_renewal_ms"] = round((rec["end"] - sent) * 1000, 1)
        waits.append(rec)
        rec = self.ctl_wait("attack off state", {"state": {"pointer": "/self/attack_on", "eq": False}})
        self.caused(rec, off["monotonic"], "observer: OP_AutoAttack 0 from the client at expiry", consequence=True)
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
            require(rows, f"{step}: the client trace has no packet for the command")
            offset = self.client_offset()
            first = min(rows, key=lambda r: r["at_ms"])
            cause = (first["at_ms"] - offset["offset_ms"]) / 1000
            self.caused(rec, cause, consequence=True, source=f"client-reported: its own {first and first.get('opcode_name')} send record "
                                    f"(clock offset ±{offset['uncertainty_ms']} ms); the observer does not decode it")
            rec["status"] = (rec["out"].get("matches") or [{}])[0].get("status")
            waits.append(rec)
        ev["waits"] = [self.public(r) for r in waits]
        ev["trace_since_target"] = [l.raw for l in self.trace(self.server).gameplay(
            "targeted", "attack_armed", "melee_hit", "melee_miss", "melee_refused", "attack_off")]

    def confirmation(self, rec: dict, attack: dict, target_id: str, rat: int, sent: float, mark: int) -> None:
        """Time `confirmed` against the swing the receipt names, as the observer and the server saw it.

        The receipt's evidence names [on, swing] in the client trace (checks.attack_confirmed and
        confirming_rows, as kill-respawn's attack_receipt). The swing's reliable sequence must be one
        server OP_Damage the observer captured, its damage one server melee_hit, and the wait must
        return after that packet by at least the client's hold (less F.WAIT_HOLD_SLACK_MS).
        """
        port = self.api_port()
        receipt = self.receipt(attack["id"])
        packets = checks.attack_confirmed(receipt, rat=rat, target_command=target_id,
                                          min_ack_to_swing_ms=F.MIN_ACK_TO_SWING_MS)
        source = W.ApiSource(CtlApi(port, self.ctl_tokens[0]), F.CHARACTER)
        source.refresh()
        outbound = source.outbound("OP_AUTO_ATTACK")
        rows = outbound + [r for r in source.raw if r.get("opcode_name") != "OP_AUTO_ATTACK"]
        on, swing = checks.confirming_rows(packets, rows, on_command=attack["id"], player=self.player, rat=rat,
                                           melee_types=F.MELEE_DAMAGE_TYPES, no_spell=F.NO_SPELL)
        damage = self.needed_row("attack confirmed", lambda r: r.get("opcode") == "0x6f15"
                                 and r["direction"] == "server_to_client" and r.get("sequence") == swing["wire_seq"],
                                 sent, f"server OP_Damage with sequence {swing['wire_seq']}")
        require(damage.get("damage") == swing["fields"]["damage"] and damage.get("source") == self.player
                and damage.get("target") == rat, f"observer damage {damage.get('damage')} != the named swing's")
        # Pair by order: the server logs a melee_hit per hit and, from central-yzof.13 (native's combat), a
        # melee_miss per miss, so the named swing is the k-th of this attack's lines of its kind, k counting
        # the player's earlier swings of that kind on the rat (damage > 0, or 0 for a miss).
        landed = swing["fields"]["damage"] > 0
        outcome = "melee_hit" if landed else "melee_miss"
        earlier = checks.earlier_hits(self.wire_source.rows, player=self.player, rat=rat, start=sent,
                                      before=damage["monotonic"], landed=landed)
        hits = [l for l in self.trace(self.server).lines[mark:] if l.kind == "gameplay" and l.outcome == outcome
                and int(l.fields["source_entity"]) == self.player and int(l.fields["target_entity"]) == rat]
        require(len(hits) > len(earlier)
                and (not landed or int(hits[len(earlier)].fields["damage"]) == swing["fields"]["damage"]),
                f"server {outcome} {len(earlier) + 1} after the attack does not pair with the named swing: "
                f"{[l.raw for l in hits]}")
        rec["server_hit"] = hits[len(earlier)].raw
        rec["named_swing"] = {"trace_n": swing["n"], "wire_seq": swing["wire_seq"], "damage": swing["fields"]["damage"],
                              "earlier_damage_packets": len(earlier),
                              "client_hold_ms": receipt.get("updated_at_ms") - swing["at_ms"]
                              if isinstance(receipt.get("updated_at_ms"), int) and isinstance(swing.get("at_ms"), int)
                              else None}
        rec["hold_ms"] = F.RIPOSTE_HOLD_MS
        rec["receipt_updated_at_ms"] = receipt.get("updated_at_ms")
        self.caused(rec, damage["monotonic"], "observer: the server OP_Damage the receipt names (held "
                                              f"{F.RIPOSTE_HOLD_MS} ms before it confirms)")
        rec["flags"] += self.hold_flags(rec)

    @staticmethod
    def hold_flags(rec: dict) -> list[str]:
        """Flags for a `confirmed` wait. On the guest clock (observer packet), the route's decision, not
        only the CLI's exit, must come the hold after the swing, within the mapping's uncertainty and
        the observer's capture slack. On the client clock, exactly: the receipt confirmed at least the
        hold after the swing's arrival, and the route decided no earlier than that confirmation."""
        out = []
        threshold = F.RIPOSTE_HOLD_MS - F.WAIT_HOLD_SLACK_MS
        if rec["after_cause_ms"] < threshold or rec["route_after_cause_ms"] + rec["route_uncertainty_ms"] < threshold:
            out.append("before_hold")
        hold = rec["named_swing"].get("client_hold_ms")
        if not isinstance(hold, int) or hold < F.RIPOSTE_HOLD_MS:
            out.append("client_hold_short")
        updated, decided = rec.get("receipt_updated_at_ms"), (rec.get("out") or {}).get("at_ms")
        if not (isinstance(updated, int) and isinstance(decided, int) and decided >= updated):
            out.append("decided_before_confirmed")
        return out

    def direct_timeout(self, timeout_ms: int) -> dict:
        """One wait POSTed by the guest itself, timed from the end of its request to the end of the reply:
        the route registers the wait after reading the body, so a correct route needs >= timeout_ms."""
        port = self.api_port()
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall(wait_request(port, self.ctl_tokens[0], {"timeout_ms": timeout_ms, "until": {
                "state": {"pointer": "/self/sitting", "eq": True}}}))
            sent = time.monotonic()
            sock.settimeout(timeout_ms / 1000 + 5)
            raw = b""
            while len(raw) <= F.PARKED_REPLY_LIMIT:
                data = sock.recv(65536)
                if not data:
                    break
                raw += data
        done = time.monotonic()
        status, body = parse_reply(raw)
        body = body if isinstance(body, dict) else {}
        require(status == 200 and body.get("result") == "timeout", f"direct wait: {status} {body.get('result')}")
        return {"elapsed_ms": round((done - sent) * 1000, 1), "result": body.get("result")}

    def m_wait_timeout(self, ev):
        """A plain timeout on a state leaf: on time, with the level-triggered note."""
        rec = self.ctl_wait("timeout", {"state": {"pointer": "/self/sitting", "eq": True}},
                            timeout_ms=F.WAIT_PLAIN_TIMEOUT_MS, want="timeout")
        out = rec["out"]
        rec["notes"] = out.get("notes")
        rec["unknown_commands"] = out.get("unknown_commands")
        # The route's own decision time (client clock) against the CLI's start mapped to that clock. The
        # CLI's start is the earliest moment the wait could have begun, so this overstates the wait by
        # the CLI's spawn, connect and body read; the direct POST below bounds the deadline tightly.
        offset = self.client_offset()
        at = out.get("at_ms")
        require(isinstance(at, int), f"timeout reply has no at_ms: {sorted(out)}")
        rec["route_elapsed_ms"] = round(at - (rec["start"] * 1000 + offset["offset_ms"]), 1)
        rec["route_elapsed_uncertainty_ms"] = offset["uncertainty_ms"]
        rec["cli_after_route_ms"] = round(rec["end"] * 1000 + offset["offset_ms"] - at, 1)
        early = rec["route_elapsed_ms"] + offset["uncertainty_ms"] < F.WAIT_PLAIN_TIMEOUT_MS \
            or rec["wall_ms"] < F.WAIT_PLAIN_TIMEOUT_MS
        if early:
            rec["flags"].append("before_deadline")
        self.caused(rec, rec["start"] + F.WAIT_PLAIN_TIMEOUT_MS / 1000, "the wait's own deadline")
        direct = self.direct_timeout(F.WAIT_PLAIN_TIMEOUT_MS)
        rec["direct"] = direct
        if direct["elapsed_ms"] < F.WAIT_PLAIN_TIMEOUT_MS:
            early = True
        notes = " ".join(n if isinstance(n, str) else json.dumps(n) for n in (out.get("notes") or []))
        ev["wait"] = self.public(rec)
        require(not early, f"timeout decided {rec['route_elapsed_ms']} ms after the CLI started (wall "
                           f"{rec['wall_ms']} ms, direct {direct['elapsed_ms']} ms), before its "
                           f"{F.WAIT_PLAIN_TIMEOUT_MS} ms")
        require("level-triggered" in notes.lower(), f"timeout notes {out.get('notes')}")

    def park_ctl(self, count: int, timeout_ms: int, label: str) -> list:
        """Start ``count`` `ctl wait`s; on any failure the ones started are killed and kept for the scan."""
        procs = []
        try:
            for i in range(count):
                procs.append(subprocess.Popen([self.ctl_bin, "wait", "--dir", str(self.ctl_run),
                                               json.dumps(parked_predicate(i)), "--timeout-ms", str(timeout_ms)],
                                              stdout=subprocess.PIPE, stderr=subprocess.PIPE))
        except BaseException:
            self.reap_ctl(procs, label, kill=True)
            raise
        return procs

    def reap_ctl(self, procs: list, label: str, *, kill: bool) -> list[tuple[int | None, dict | None]]:
        out = []
        for i, p in enumerate(procs):
            if kill:
                try:
                    p.kill()
                except OSError:
                    pass
            try:
                o, e = p.communicate(timeout=F.WAIT_REAP_TIMEOUT)
            except subprocess.TimeoutExpired:
                p.kill()
                o, e = p.communicate(timeout=5)
            self.ctl_outputs.append({"call": f"{label} {i}", "rc": p.returncode, "stdout": o, "stderr": e})
            try:
                body = json.loads(o) if o.strip() else None
            except ValueError:
                body = None
            out.append((p.returncode, body if isinstance(body, dict) else None))
        return out

    def m_wait_limit(self, ev):
        """16 concurrent `ctl wait`s parked; the 17th exits 4 with `wait_limit_reached`; killing the 16
        frees all 16 slots (16 more waits then run together without a 429)."""
        port = self.api_port()
        before = self.api_connections(port)
        procs = self.park_ctl(F.WAIT_LIMIT, 60000, "wait parked")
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
            ev["seventeenth"] = {"exit": rc, "error": out.get("error"), "keys": sorted(out)}
            require(rc == 4 and out.get("error") == "wait_limit_reached", f"the 17th wait: {ev['seventeenth']}")
        finally:
            self.reap_ctl(procs, "wait parked (killed)", kill=True)
        # All 16 slots come free: 16 more waits are parked together (a 17th is refused again while they
        # are pending), then each times out, none refused.
        killed = time.monotonic()
        base = self.api_connections(port)
        again = self.park_ctl(F.WAIT_LIMIT, F.WAIT_REUSE_TIMEOUT_MS, "wait reuse")
        try:
            refilled = self.wait_quietly(lambda: True if self.api_connections(port) - base >= F.WAIT_LIMIT else None,
                                         F.WAIT_PARK_TIMEOUT)
            time.sleep(F.WAIT_PARK_SETTLE)
            rc, out = self.ctl("wait", "--dir", str(self.ctl_run), json.dumps({"state": {"pointer": "/phase",
                                                                                           "eq": "ready"}}),
                               "--timeout-ms", "1000", label="wait 17th again", check_json=False)
            ev["seventeenth_again"] = {"exit": rc, "error": (out or {}).get("error"),
                                       "pending": sum(p.poll() is None for p in again)}
        except BaseException:
            self.reap_ctl(again, "wait reuse (killed)", kill=True)
            raise
        results = self.reap_ctl(again, "wait reuse", kill=False)
        require(refilled and rc == 4 and (out or {}).get("error") == "wait_limit_reached"
                and ev["seventeenth_again"]["pending"] == F.WAIT_LIMIT,
                f"16 waits after the kill did not fill every slot: {ev['seventeenth_again']}")
        ev["reuse"] = Counter(f"{rc}:{(b or {}).get('result') or (b or {}).get('error')}" for rc, b in results)
        ev["reuse_ms"] = round((time.monotonic() - killed) * 1000, 1)
        require(ev["reuse"] == Counter({"0:timeout": F.WAIT_LIMIT}), f"after the kill, 16 waits gave {dict(ev['reuse'])}")
        ev["reuse"] = dict(ev["reuse"])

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
        failing = self.failing_flags(self.wait_log)
        timed = [r["after_cause_ms"] for r in self.wait_log if r.get("after_cause_ms") is not None
                 and r["result"] == "satisfied"]
        ev["satisfied_after_cause_ms"] = {"n": len(timed), "min": min(timed, default=None),
                                          "max": max(timed, default=None)}
        routed = [r["route_after_cause_ms"] for r in self.wait_log if r.get("route_after_cause_ms") is not None
                  and r["result"] == "satisfied"]
        ev["satisfied_route_after_cause_ms"] = {"n": len(routed), "min": min(routed, default=None),
                                                "max": max(routed, default=None)}
        ev["packet_after_cli_start"] = [r["step"] for r in self.wait_log if r.get("packet_after_cli_start")]
        rc, record = self.ctl("stop", "--dir", str(self.ctl_run), timeout=30)
        require(rc == 0 and record.get("status") == "signal_logout", f"ctl stop exited {rc}")
        ev["scan"] = self.leak_scan()
        require(not ev["scan"]["hits"], f"credential leak: {ev['scan']['hits']}")
        require(not failing, f"flagged waits: {failing}")

    # ---- helpers ---------------------------------------------------------------
    @staticmethod
    def failing_flags(wait_log: list[dict]) -> list[tuple[str, list[str]]]:
        """Every flag fails the run except `before_wire_consequence` (a client-sent packet: a finding)."""
        return [(r["step"], r["flags"]) for r in wait_log if set(r["flags"]) - {"before_wire_consequence"}]

    @staticmethod
    def public(rec: dict) -> dict:
        """A wait record for evidence: timings and outcome, not the whole state copy."""
        out = {k: v for k, v in rec.items() if k not in ("out", "start", "end", "route_at")}
        reply = rec.get("out") or {}
        out["reply_keys"] = sorted(reply)
        out["matches"] = [{k: m.get(k) for k in ("path", "status", "cursor")} for m in reply.get("matches") or []]
        return out
