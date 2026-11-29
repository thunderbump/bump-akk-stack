"""Motion variant milestones: goto, face and jump (bump-eqoxide fb883ca, docs/headless-player.md
"Completions", "goto", "No rest update in mid-air", "face and jump").

Each command's client claim (receipt, completion, named packet) is checked against
three sources: the client's own packet trace, the observer's capture of the
client's OP_ClientUpdate datagrams (observer mode), and the Rust server's trace.
In client-api mode there is no observer: the client's trace stands in for it
and those comparisons are labelled ``independent: false``.

Every packet check uses the command's own window: the updates captured after
the last one before its PUT, in capture order. In observer mode each window's
observed sequences must equal the client trace's outbound sequences for it, so
a dropped or undecoded update cannot make a check pass vacuously.

The Rust server accepts positions only on the fixture's flat strip, x in
[-934, -924] and |y - 1194| <= 0.5 with z within 1 of the floor (b395aee
src/rof2/play.rs ``hunting_xy``). Every goal here is on that strip, so goto
distance is limited by the server's accepted area. A jump's arc above z
4.125 is rejected by the server as ``outside_hunting_approach``: the jump
milestones account for every such line with one observed update above that
height on the strip, and their arc assertions are client-wire-only on this
server.
"""

from __future__ import annotations

import time

import checks
import fixture as F
import observer as obs
from checks import CheckFailed, require


def stop_seq(line) -> int:
    return int(line.fields["sequence"])


class MotionMilestones:
    """Mixed into guest.Journey; uses its api, wire_source, client_trace, trace and wait."""

    # ---- plumbing ------------------------------------------------------------
    def motion_updates(self) -> tuple[list[dict], bool]:
        """Client OP_ClientUpdate rows in capture order, one shape, and whether they are independent."""
        if self.evidence_mode == "observer":
            rows = [dict(r, t=r["monotonic"]) for r in self.wire_source.rows
                    if r.get("opcode") == "0x7dfc" and r["direction"] == "client_to_server"]
            return rows, True
        return self.trace_updates(), False

    def trace_updates(self) -> list[dict]:
        self.client_trace.refresh()
        rows = []
        for r in self.client_trace.raw:
            if r.get("dir") == "out" and r.get("opcode_name") == "OP_CLIENT_UPDATE":
                f = r.get("fields") or {}
                raw = self.client_trace.payloads.get(r["n"])
                heading_delta = (obs.decode_client_update(bytes.fromhex(raw))["heading_delta"]
                                 if isinstance(raw, str) and len(raw) == 92 else None)
                rows.append({"heading_delta": heading_delta, "update_sequence": f.get("sequence"), "position": f.get("position"),
                             "delta": f.get("delta"), "heading": f.get("heading"), "animation": f.get("animation"),
                             "t": r["at_ms"] / 1000.0, "at_ms": r["at_ms"], "n": r["n"], "reason": f.get("reason"),
                             "command_id": r.get("command_id"), "client_clock": True})
        return rows

    def drained(self) -> list[dict]:
        """In observer mode, wait until the capture holds every update the client traced (none undrained)."""
        updates, independent = self.motion_updates()
        if not independent:
            return updates

        def complete():
            got, _ = self.motion_updates()
            traced = [u["update_sequence"] for u in self.trace_updates()]
            # A tuple, so an empty but complete capture (no update sent yet) still counts as drained.
            return (got,) if [u["update_sequence"] for u in got] == traced else None
        try:
            return self.wait(complete, F.CAPTURE_DRAIN, "observer capture drains to the client trace",
                             interval=0.02)[0]
        except CheckFailed:
            got, _ = self.motion_updates()
            checks.capture_complete([u["update_sequence"] for u in got],
                                    [u["update_sequence"] for u in self.trace_updates()], undrained=0)
            raise

    def window(self, mark: int) -> tuple[list[dict], bool]:
        """Updates since ``mark`` (a count of updates before the command), complete in observer mode."""
        updates = self.drained()
        independent = self.evidence_mode == "observer"
        window = updates[mark:]
        checks.sequences_progress(window)
        return window, independent

    def update_mark(self) -> int:
        return len(self.motion_updates()[0])

    def trace_rows(self) -> dict:
        self.client_trace.refresh()
        return dict(self.client_trace.by_n)

    def await_completion(self, name: str, timeout: float) -> dict:
        def done():
            receipt = self.api.receipt(name)
            return receipt if isinstance(receipt.get("completion"), dict) else None
        return self.wait(done, timeout, f"{name} completion", interval=0.02, watch=[self.server, self.client])

    def command_events(self, name: str, cursor: str, completion: dict) -> dict:
        """The receipt events for ``name`` from its PUT: the states it went through, then command_completed."""
        deadline = time.monotonic() + F.EVENT_TIMEOUT
        after, states = cursor, []
        while time.monotonic() < deadline:
            batch = self.api.call(f"events?after={after}&wait=1", timeout=3)
            require(not batch.get("gap"), f"event gap while waiting for {name}'s completion")
            for item in batch.get("events") or []:
                event = item.get("event") or {}
                if event.get("kind") == "command" and (event.get("command") or {}).get("id") == name:
                    c = event["command"]
                    states.append({k: c.get(k) for k in ("status", "terminal", "completion_pending")})
                if event.get("kind") == "command_completed" and event.get("command_id") == name:
                    require(event.get("completion") == completion,
                            f"{name} command_completed {event.get('completion')} != receipt completion {completion}")
                    return {"states": states, "completed_cursor": item.get("cursor"), "completed_at_ms": item.get("at_ms")}
            after = batch.get("cursor") or after
        raise CheckFailed(f"no command_completed event for {name} within {F.EVENT_TIMEOUT}s (states {states})")

    def put(self, name: str, operation: dict) -> tuple[dict, float]:
        """Send a command; first prove the previous motion's rest stayed final up to this boundary."""
        self.check_open_rest()
        at = time.monotonic()
        response = self.api.command(name, operation)
        return response, at

    def check_open_rest(self) -> None:
        open_rest = getattr(self, "open_rest", None)
        if open_rest is None:
            return
        index, owner = open_rest
        updates = self.drained()
        later = updates[index + 1:]
        moving = [u for u in later if not checks.is_rest(u)]
        require(not moving, f"moving updates after {owner}'s rest, before the next command: {moving[:3]}")
        self.open_rest = None

    def settled(self, name: str) -> tuple[dict, float]:
        """The first receipt read after ``name`` leaves `accepted`, and when it was read."""
        def out_of_accepted():
            receipt = self.api.receipt(name)
            return receipt if receipt.get("status") != "accepted" else None
        receipt = self.wait(out_of_accepted, F.RECEIPT_SETTLE, f"{name} receipt leaves accepted", interval=0.005)
        return receipt, time.monotonic()

    def server_marks(self) -> int:
        return len(self.trace(self.server).lines)

    def server_motion_since(self, mark: int) -> list:
        return [l for l in self.trace(self.server).lines[mark:]
                if l.kind == "gameplay" and l.outcome in ("moved", "stopped")]

    def self_position(self) -> list:
        return self.api.state()["self"]["position"]

    # ---- the server's position rule as a model --------------------------------
    @property
    def area(self) -> dict:
        return F.SERVER_AREAS[self.server_area]

    def model(self) -> tuple[list[dict], list[list[tuple]]]:
        """Every session update and the server lines its rule predicts for each, from the seed at rest."""
        updates = self.drained()
        return updates, checks.simulate_server(updates, self.server_area, F.SEED_XYZ, areas=F.SERVER_AREAS)

    def model_marks(self) -> tuple[int, int]:
        """(server trace line count, update count) from one snapshot where the server matches its rule.

        Both marks come from the same matched snapshot, so no update and its
        server line can fall on opposite sides of them. A mismatch left by the
        previous milestone fails here, and says so.
        """
        snap, settled = None, {"len": None, "at": 0.0}
        correctable = set(self.area.get("corrected", ()))

        def synced():
            nonlocal snap
            updates, expected = self.model()
            lines = self.trace(self.server).lines
            actual = checks.server_lines(lines)
            snap = (expected, actual, len(lines), len(updates))
            if not checks.model_agrees(expected, actual):
                return False
            # A correction is traced right after its rejection, possibly in a later read: a snapshot
            # ending on a correctable rejection is taken only once it has stayed unchanged a while.
            if actual and actual[-1][0] == "rejected" and actual[-1][1] in correctable:
                now = time.monotonic()
                if settled["len"] != len(lines):
                    settled.update(len=len(lines), at=now)
                    return False
                return now - settled["at"] >= F.CORRECTION_QUIET
            return True
        try:
            self.wait(synced, F.MODEL_SYNC, "server caught up with its rule", interval=0.02)
        except CheckFailed as error:
            if snap is not None:
                try:
                    checks.server_matches_model(snap[0], snap[1])
                except CheckFailed as mismatch:
                    raise CheckFailed(f"carried over from before this milestone: {mismatch}") from error
            raise
        return snap[2], snap[3]

    def model_window(self, ev, mark: int, umark: int, key: str = "server_model") -> list[tuple]:
        """The server's lines since ``mark`` are exactly what its rule predicts for the updates since ``umark``.

        With corrections, the whole session is aligned and the window is the
        lines its own updates produced, so a correction read after the mark
        stays with the rejection it answers. The matched snapshot is kept in
        ``self.last_model`` (updates, lines per update).
        """
        last = None

        def matches():
            nonlocal last
            updates, expected = self.model()
            lines = self.trace(self.server).lines
            if self.area.get("corrected"):
                try:
                    produced = checks.align_model(expected, checks.server_lines(lines))
                except CheckFailed:
                    last = (expected, checks.server_lines(lines))
                    return False
                self.last_model = (updates, produced)
                last = (expected[umark:], [l for ls in produced[umark:] for l in ls])
                return True
            actual = checks.server_lines(lines[mark:])
            last = (expected[umark:], actual)
            return checks.model_agrees(expected[umark:], actual)
        try:
            self.wait(matches, F.MODEL_SYNC, "server lines match its rule", interval=0.02)
        except CheckFailed:
            if last is not None:
                checks.server_matches_model(*last)
            raise
        ev[key] = {"rule": self.server_area, "lines": len(last[1]), "independent": self.evidence_mode == "observer"}
        return last[1]

    def record_motion_end(self, ev) -> None:
        """At camp: the whole session's server lines match the rule, and camp gets the final stop."""
        time.sleep(F.REST_FINAL_WATCH)
        self.check_open_rest()
        updates, expected = self.model()
        trace = self.trace(self.server)
        actual = checks.server_lines(trace.lines)
        ev["server_model_session"] = {"rule": self.server_area, "updates": len(updates), "lines": len(actual),
                                      "rejections": sum(1 for l in actual if l[0] == "rejected"),
                                      "independent": self.evidence_mode == "observer"}
        checks.server_matches_model(expected, actual)
        if self.area.get("corrected"):
            self.correction_check(ev)
            # Every reliable self update of the session is an echo or a correction the trace implies.
            produced = checks.align_model(expected, actual)
            matched = checks.match_self_replies(checks.expected_self_replies(produced), self.self_replies(), updates)
            ev["self_replies_session"] = {"replies": len(matched),
                                          "corrections": sum(1 for k, _, _ in matched if k == "correction"),
                                          "independent": self.evidence_mode == "observer"}
        self.stop_samples = [l.raw for l in trace.gameplay("moved", "stopped")]
        stops = trace.gameplay("stopped")
        require(stops, "no server stopped line in the motion variant")
        self.stop_line = stops[-1]

    # ---- goto ----------------------------------------------------------------
    def goto(self, ev, name: str, goal, *, timeout_ms: int, results: tuple, stop_after: float | None = None,
             jump: bool = False, z: float | None = None, jump_after: float | None = None):
        """Run one goto and check its completion, named rest, observer copy and server stop."""
        start = self.self_position()
        ev["start_position"] = start
        ev["goal"] = list(goal)
        mark, umark = self.model_marks()
        operation = {"kind": "goto", "x": goal[0], "y": goal[1], "tolerance": F.GOTO_TOLERANCE,
                     "timeout_ms": timeout_ms}
        if z is not None:
            operation.update(z=z, z_tolerance=F.GOTO_Z_TOLERANCE)
        response, sent_at = self.put(name, operation)
        ev["operation"] = operation
        first, claimed_at = self.settled(name)
        ev["first_receipt"] = {k: first.get(k) for k in ("status", "terminal", "completion_pending", "evidence")}
        stop_name, stop_at, jump_receipt = None, None, None
        if jump:
            if jump_after is not None:
                time.sleep(max(0.0, claimed_at + jump_after - time.monotonic()))
            self.api.command(name + "-jump", {"kind": "jump"})
            jump_receipt, _ = self.settled(name + "-jump")
            ev["jump_receipt"] = {k: jump_receipt.get(k) for k in ("status", "evidence", "accepted_at_ms")}
            require(jump_receipt.get("status") == "applied_local"
                    and (jump_receipt.get("evidence") or {}).get("kind") == "controller_jump",
                    f"{name}'s jump receipt {ev['jump_receipt']}")
        if stop_after == "airborne":
            # The stop goes as soon as the client reports the body off the ground (client-reported;
            # the wire's first airborne update can come up to 280 ms later, near the landing).
            def off_ground():
                state = self.api.call("state")
                return state if state.get("state", state)["self"].get("on_ground") is False else None
            state = self.wait(off_ground, F.JUMP_LAND_TIMEOUT, "the client reports the body off the ground",
                              interval=0.005)
            ev["stop_when_off_ground"] = {"clock_ms": state.get("clock_ms"), "independent": False,
                                          "position": state.get("state", state)["self"].get("position")}
        if stop_after is not None:
            if stop_after != "airborne":  # anchored to the observed claim, not the PUT
                time.sleep(max(0.0, claimed_at + stop_after - time.monotonic()))
            stop_name = name + "-stop"
            stop_at = time.monotonic()
            self.api.command(stop_name, {"kind": "stop"})
            ev["stop_after_claim_s"] = round(stop_at - claimed_at, 4)
            # Server stops timed by polling its log (an upper bound: it includes the read interval),
            # until the completion names its rest and the server's stop on that sequence was seen.
            first_seen: dict[str, float] = {}

            def named_stop_seen():
                now = time.monotonic()
                for l in self.server_motion_since(mark):
                    if l.outcome == "stopped":
                        first_seen.setdefault(l.raw, now)
                receipt = self.api.receipt(name)
                ref = (receipt.get("completion") or {}).get("rest_update") if isinstance(receipt.get("completion"), dict) else None
                if not isinstance(ref, dict):
                    return None
                hits = [raw for raw in first_seen if f" sequence={ref.get('seq')} " in raw]
                return hits[0] if hits else None
            named = self.wait(named_stop_seen, F.SERVER_STOP_WAIT, f"server stop on {name}'s named rest",
                              interval=F.SERVER_STOP_POLL, watch=[self.server, self.client])
            ev["server_stop_seen_s"] = round(first_seen[named] - stop_at, 4)
            ev["server_stop_first_seen"] = named
        receipt = self.await_completion(name, F.GOTO_COMPLETION_TIMEOUT)
        completion = checks.completed_receipt(receipt, kind="controller_goal", results=results)
        ev["completion"] = completion
        ev["events"] = self.command_events(name, response["event_cursor"], completion)
        # The receipt went applied_local with the completion still owed, from the journal's own events.
        require({"status": "applied_local", "terminal": True, "completion_pending": True} in ev["events"]["states"],
                f"{name} never reported applied_local with completion_pending true: {ev['events']['states']}")
        extra = ("by",) if completion["result"] == "stopped" else ()
        checks.goto_completion(completion, extra=extra)
        if stop_name:
            require(completion.get("by") == stop_name, f"{name} stopped by {completion.get('by')}, expected {stop_name}")
        require(completion["corrections"] == 0, f"{name} corrections {completion['corrections']}")
        if not jump:
            require(completion["fell"] is False, f"{name} fell {completion['fell']}")
        rows = self.trace_rows()
        rest = checks.named_update(completion["rest_update"], rows, owner=name, reasons=("rest", "rest_requested"))
        require(checks.is_rest(rest["fields"]), f"{name} named rest is not a rest: {rest['fields']}")
        ev["rest_trace_row"] = {k: rest.get(k) for k in ("n", "at_ms", "command_id", "fields")}
        time.sleep(F.MOTION_SETTLE)  # let the capture and the server catch up with the rest
        window, independent = self.window(umark)
        observed = checks.observed_update(window, rest)
        index = window.index(observed)
        seq = observed["update_sequence"]
        ev["rest_observed"] = {"independent": independent, **{k: observed.get(k) for k in
                                                               ("update_sequence", "position", "heading",
                                                                "heading_delta", "t")}}
        if "heading_delta" in observed:
            require(observed["heading_delta"] == 0, f"rest heading delta {observed['heading_delta']}")
        if not jump:
            require(abs(observed["position"][2] - F.GROUND_WIRE_Z) <= F.GROUND_Z_NOISE,
                    f"grounded rest at wire z {observed['position'][2]}, ground {F.GROUND_WIRE_Z}")
        checks.rest_is_final(window[index + 1:])
        moving = [u for u in window[:index] if not checks.is_rest(u)]
        ev["window"] = [{k: u.get(k) for k in ("update_sequence", "position", "delta", "animation", "t")} for u in window]
        ev["last_moving_to_rest_s"] = round(observed["t"] - moving[-1]["t"], 4) if moving else None
        ev["moving_updates"] = len(moving)
        self.model_window(ev, mark, umark)  # waits until the server's lines match; read them after
        motion = self.server_motion_since(mark)
        ev["server_motion"] = [l.raw for l in motion]
        ev["server_moved_lines_incl_rest"] = sum(1 for l in motion if l.outcome == "moved")
        stops = [l for l in motion if l.outcome == "stopped"]
        require(len(stops) == 1, f"server logged {len(stops)} stopped lines after {name}: {ev['server_motion']}")
        stop = stops[0]
        checks.server_stop_matches(stop, observed["position"])
        require(int(stop.fields["sequence"]) == seq,
                f"server stopped on sequence {stop.fields['sequence']}, the named rest is {seq}: {stop.raw}")
        ev["server_stop"] = stop.raw
        ev["overshoot"] = round(checks.overshoot(stop.xyz()[:2], goal, start[:2]), 4)
        ev["server_stop_to_goal_2d"] = round(((stop.xyz()[0] - goal[0]) ** 2 + (stop.xyz()[1] - goal[1]) ** 2) ** 0.5, 4)
        if stop_name:
            require(ev["server_stop_first_seen"] == stop.raw,
                    f"timed server stop {ev['server_stop_first_seen']} is not the named rest's {stop.raw}")
            ev["stop_to_rest_s"] = round(observed["t"] - stop_at, 4) if independent else None
            ev["stop_to_rest_client_ms"] = rest["at_ms"] - self.api.receipt(stop_name)["accepted_at_ms"]
            require(ev["stop_to_rest_client_ms"] >= 0 and (ev["stop_to_rest_s"] is None or ev["stop_to_rest_s"] >= 0),
                    f"rest before the stop: {ev['stop_to_rest_client_ms']} ms / {ev['stop_to_rest_s']} s")
        ev["rest_to_goal_2d"] = round(((observed["position"][0] - goal[0]) ** 2
                                       + (observed["position"][1] - goal[1]) ** 2) ** 0.5, 4)
        self.open_rest = (umark + index, name)
        return completion, observed, stop, {"window": window, "index": index, "independent": independent,
                                            "stop_name": stop_name, "jump_receipt": jump_receipt, "mark": mark}

    def m_goto_stopped(self, ev):
        """`stop` during a goto: completion `stopped` by the stop, rest named, server stop within 280 ms."""
        completion, observed, stop, _ = self.goto(ev, "journey-goto-stop", F.GOTO_STOP_GOAL,
                                                  timeout_ms=F.GOTO_TIMEOUT_MS, results=("stopped",),
                                                  stop_after=F.GOTO_STOP_AFTER)
        require(completion["distance_2d"] > F.GOTO_TOLERANCE and ev["rest_to_goal_2d"] > F.GOTO_TOLERANCE,
                f"harness window missed: the goto reached the goal before the stop ({completion}, rest "
                f"{ev['rest_to_goal_2d']} from the goal)")
        bound = F.STOP_FLUSH_BOUND_MS
        require(ev["server_stop_seen_s"] <= bound / 1000,
                f"server stop first seen {ev['server_stop_seen_s']} s after the stop, bound {bound} ms")
        require(ev["stop_to_rest_client_ms"] <= bound,
                f"rest {ev['stop_to_rest_client_ms']} ms after the stop was accepted (client clock), bound {bound}")
        if ev["stop_to_rest_s"] is not None:
            require(ev["stop_to_rest_s"] <= bound / 1000, f"observer: rest {ev['stop_to_rest_s']} s after the stop")

    def m_goto_arrived(self, ev):
        completion, observed, stop, _ = self.goto(ev, "journey-goto-arrive", F.GOTO_ARRIVE_GOAL,
                                                  timeout_ms=F.GOTO_TIMEOUT_MS, results=("arrived",))
        tol = F.GOTO_TOLERANCE
        require(completion["distance_2d"] <= tol, f"distance_2d {completion['distance_2d']} > tolerance {tol}")
        d = ev["rest_to_goal_2d"]
        require(d <= tol, f"observed rest {observed['position']} is {d:.3f} from the goal, tolerance {tol}")
        # The server stores the rest truncated to 1/8, so its stop may sit one step further away.
        require(ev["server_stop_to_goal_2d"] <= tol + F.SERVER_STEP,
                f"server stop {stop.raw} is {ev['server_stop_to_goal_2d']} from the goal")

    def m_goto_timeout(self, ev):
        completion, observed, stop, _ = self.goto(ev, "journey-goto-timeout", F.GOTO_TIMEOUT_GOAL,
                                                  timeout_ms=F.GOTO_SHORT_TIMEOUT_MS, results=("timeout",))
        require(completion["distance_2d"] > F.GOTO_TOLERANCE and ev["rest_to_goal_2d"] > F.GOTO_TOLERANCE,
                f"timeout goto arrived: {completion}, rest {ev['rest_to_goal_2d']} from the goal")
        require(completion["elapsed_ms"] >= F.GOTO_SHORT_TIMEOUT_MS, f"timeout after {completion['elapsed_ms']} ms")

    def m_goto_z_mismatch(self, ev):
        """A goal 10 units above the flat strip: 2-D arrival with |dz| over z_tolerance ends arrived_z_mismatch."""
        feet_z = self.self_position()[2]
        goal_z = feet_z + F.GOTO_Z_ABOVE
        completion, observed, stop, _ = self.goto(ev, "journey-goto-z", F.GOTO_Z_GOAL, timeout_ms=F.GOTO_TIMEOUT_MS,
                                                  results=("arrived_z_mismatch",), z=goal_z)
        ev["goal_z"] = goal_z
        require(completion["distance_2d"] <= F.GOTO_TOLERANCE and ev["rest_to_goal_2d"] <= F.GOTO_TOLERANCE,
                f"distance_2d {completion['distance_2d']}, rest {ev['rest_to_goal_2d']} from the goal")
        require(isinstance(completion["dz"], (int, float)) and abs(completion["dz"] + F.GOTO_Z_ABOVE) <= F.GOTO_Z_TOLERANCE,
                f"dz {completion['dz']}, expected about -{F.GOTO_Z_ABOVE}")

    # ---- face ----------------------------------------------------------------
    def face(self, ev, name: str, operation: dict) -> dict:
        before = self.api.state()["self"]
        mark, umark = self.model_marks()
        response, _ = self.put(name, operation)
        ev["operation"] = operation
        receipt = self.await_completion(name, F.FACE_COMPLETION_TIMEOUT)
        completion = checks.completed_receipt(receipt, kind="controller_heading", results=("heading_sent",))
        ev["completion"] = completion
        ev["evidence"] = receipt.get("evidence")
        ev["events"] = self.command_events(name, response["event_cursor"], completion)
        rows = self.trace_rows()
        row = checks.named_update(completion.get("update"), rows, owner=name, reasons=("heading",))
        require(checks.is_rest(row["fields"]), f"{name} heading update is not zero delta, animation 0: {row['fields']}")
        time.sleep(F.MOTION_SETTLE)
        window, independent = self.window(umark)
        observed = checks.observed_update(window, row)
        want = checks.wire_heading(completion["heading"])
        ev["heading"] = {"api_degrees_ccw": completion["heading"], "wire": observed["heading"], "wire_expected": want,
                         "wire_units": "2048 per circle, clockwise from north; the server keeps 11 bits"}
        require(observed["heading"] == want and observed["heading"] < 2048,
                f"wire heading {observed['heading']} != {want} for {completion['heading']}°")
        if "heading_delta" in observed:
            require(observed["heading_delta"] == 0, f"heading update carries heading delta {observed['heading_delta']}")
        all_updates, _ = self.motion_updates()
        prior = all_updates[:umark]
        require(prior, "no client update before the heading update")
        require(observed["position"] == prior[-1]["position"],
                f"heading update moved the body: {prior[-1]['position']} -> {observed['position']}")
        others = [u for u in window if u is not observed and not checks.is_rest(u)]
        require(not others, f"moving updates around the heading update: {others[:2]}")
        ev["observed"] = {"independent": independent, **{k: observed[k] for k in ("update_sequence", "position")}}
        motion = self.server_motion_since(mark)
        ev["server_motion"] = [l.raw for l in motion]
        require(not motion, f"server logged motion for a heading-only update: {ev['server_motion']}")
        ev["server_note"] = "the server logs nothing for a heading-only update (no position change)"
        ev["client_heading_before"] = before.get("heading")
        return completion

    def m_face_heading(self, ev):
        completion = self.face(ev, "journey-face-heading", {"kind": "face", "heading": F.FACE_HEADING})
        require(abs(completion["heading"] - F.FACE_HEADING) < 1e-3, f"face heading {completion['heading']}")

    def m_face_entity(self, ev):
        state = self.api.state()
        rats = [e for e in state["nearby"]["entities"] if e["name"].startswith(F.RAT_NAME_PREFIX) and e["npc"]]
        require(len(rats) == 1, f"{len(rats)} rats in the roster")
        rat, me = rats[0], state["self"]["position"]
        ev["rat"] = {k: rat.get(k) for k in ("id", "name", "position")}
        completion = self.face(ev, "journey-face-entity", {"kind": "face", "entity_id": rat["id"]})
        expected = checks.facing_degrees(me[:2], rat["position"][:2])
        ev["expected_heading"] = round(expected, 3)
        diff = abs((completion["heading"] - expected + 180) % 360 - 180)
        require(diff <= F.FACE_ENTITY_DEGREES, f"faced {completion['heading']}°, the rat is at {expected:.2f}°")

    # ---- jump ----------------------------------------------------------------
    def arc_window_start(self) -> tuple[int, int]:
        marks = self.model_marks()  # read before any allowance: an earlier rejection still fails here
        if self.server_area == "strip":  # b395aee rejects the arc; the box server accepts it
            self.allowed_rejections.add(self.area["rejection"])
        return marks

    def arc_window_end(self, ev, mark: int, window: list[dict]) -> None:
        """Strip: account for every rejection with an update above the ceiling. Box: the arc is accepted."""
        try:
            lines = [l for l in self.trace(self.server).lines[mark:] if l.kind == "entry" and l.stage == "gameplay"]
        finally:
            self.allowed_rejections.discard(self.area["rejection"])
        ev["server_rejections"] = [l.raw for l in lines]
        if self.server_area == "strip":
            ev["server_acceptance"] = checks.arc_rejections_accounted(window, lines, attempt=self.attempt)
            ev["arc_assertions"] = ("client-wire-only: the server rejected the arc, so only the client's packets "
                                    "(observer and trace) show it")
        else:
            require(not lines, f"the box server rejected samples during a jump: {ev['server_rejections']}")
            ev["arc_assertions"] = "server: moved lines through the arc, checked against the server's rule"

    def arc_milestone(self, ev, body):
        """Run ``body`` inside the arc window; the accounting runs after it and never hides its failure."""
        mark, umark = self.arc_window_start()
        try:
            body(mark, umark)
        except BaseException:
            try:
                self.arc_window_end(ev, mark, self.motion_updates()[0][umark:])
            except Exception as error:
                ev["arc_accounting_error"] = repr(error)
            raise
        self.arc_window_end(ev, mark, self.drained()[umark:])

    def m_jump(self, ev):
        self.arc_milestone(ev, lambda mark, umark: self.jump_in_place(ev, mark, umark))

    def jump_in_place(self, ev, mark: int, umark: int):
        """A jump in place: moving updates through the arc, one rest on landing, nothing at rest in the air."""
        start = self.motion_updates()[0][umark - 1]["position"]
        ev["start_wire_position"] = start
        response, jumped_at = self.put("journey-jump", {"kind": "jump"})
        receipt, _ = self.settled("journey-jump")
        ev["receipt"] = {k: receipt.get(k) for k in ("status", "evidence", "completion_pending", "completion",
                                                      "accepted_at_ms")}
        require(receipt.get("status") == "applied_local" and (receipt.get("evidence") or {}).get("kind")
                == "controller_jump" and "completion_pending" not in receipt,
                f"jump receipt {ev['receipt']} (applied_local, controller_jump, no completion owed)")

        def landed():
            updates, _ = self.motion_updates()
            new = updates[umark:]
            above = [i for i, u in enumerate(new) if u["position"][2] > start[2] + F.GROUND_Z_NOISE]
            rests = [u for u in new[above[0]:] if checks.is_rest(u)] if above else []
            return rests[0] if rests else None
        rest = self.wait(landed, F.JUMP_LAND_TIMEOUT, "landing rest", interval=0.05,
                         watch=[self.server, self.client])
        time.sleep(F.JUMP_AFTER_LAND)
        window, independent = self.window(umark)
        window = [u for u in window if u["t"] <= rest["t"] + F.JUMP_AFTER_LAND]
        ev["observed"] = {"independent": independent,
                          "updates": [{k: u.get(k) for k in ("update_sequence", "position", "delta", "animation", "t")}
                                      for u in window]}
        ev["arc"] = checks.airborne_arc(window, ground_z=start[2], start_xy=start[:2],
                                        rest_sequence=rest["update_sequence"], noise=F.GROUND_Z_NOISE)
        if independent:
            ev["airborne_s"] = round(rest["t"] - jumped_at, 3)
        else:  # both on the client's clock
            ev["airborne_s_client"] = round(rest["at_ms"] / 1000 - receipt["accepted_at_ms"] / 1000, 3)
        rows = self.trace_rows()
        rest_rows = [r for r in rows.values() if r.get("opcode_name") == "OP_CLIENT_UPDATE" and r.get("dir") == "out"
                     and (r.get("fields") or {}).get("sequence") == rest["update_sequence"]]
        require(len(rest_rows) == 1 and (rest_rows[0].get("fields") or {}).get("reason") == "rest",
                f"landing rest trace rows {rest_rows}")
        motion = self.server_motion_since(mark)
        ev["server_motion"] = [l.raw for l in motion]
        # A server stop before the landing rest is a finding; one on it must carry its sequence.
        early = [l.raw for l in motion if l.outcome == "stopped" and int(l.fields["sequence"]) != rest["update_sequence"]]
        require(not early, f"server logged stopped during the jump, not on the landing rest: {early}")
        ev["landing_rest_logged"] = any(l.outcome == "stopped" for l in motion)
        lines = self.model_window(ev, mark, umark)
        if self.server_area in F.BOX_AREAS:
            ev["server_arc"] = checks.arc_on_server(lines, floor_z=self.area["floor_z"], max_rise=self.area["max_rise"],
                                                    landing_sequence=rest["update_sequence"])
        landing = window[[u["update_sequence"] for u in window].index(rest["update_sequence"])]
        if "heading_delta" in landing:
            require(landing["heading_delta"] == 0, f"landing rest heading delta {landing['heading_delta']}")
        self.open_rest = (umark + [u["update_sequence"] for u in window].index(rest["update_sequence"]), "journey-jump")

    def m_jump_stop(self, ev):
        self.arc_milestone(ev, lambda mark, umark: self.jump_with_stop(ev, mark, umark))

    def jump_with_stop(self, ev, mark: int, umark: int):
        """A goto, a jump and a stop at once: the rest waits for the landing and the completion names it."""
        start = self.motion_updates()[0][umark - 1]["position"]
        if self.server_area in F.BOX_AREAS:  # room for a walk that outlasts the jump and the stop
            goal = (start[0] - F.JUMP_STOP_BOX_WEST, start[1])
        else:  # the strip: walk to one end first, so the goto toward the other end spans about 9 units
            setup = {}
            self.goto(setup, "journey-goto-jump-setup", F.JUMP_STOP_EAST, timeout_ms=F.GOTO_TIMEOUT_MS,
                      results=("arrived",))
            ev["setup"] = {k: setup.get(k) for k in ("completion", "server_stop")}
            goal = F.JUMP_STOP_WEST
        completion, observed, stop, run = self.goto(ev, "journey-goto-jump", goal, timeout_ms=F.GOTO_TIMEOUT_MS,
                                                    results=("stopped",), stop_after="airborne", jump=True)
        window, index = run["window"], run["index"]
        airborne = [u for u in window[:index] if u["position"][2] > start[2] + F.GROUND_Z_NOISE]
        ev["airborne_updates_before_rest"] = len(airborne)
        ev["airborne_independent"] = run["independent"]
        require(airborne, "no airborne update of this jump before the named rest")
        require(all(u["delta"][2] != 0 for u in airborne), f"an airborne update with no vertical motion: {airborne}")
        require(all(not checks.is_rest(u) for u in window[:index]),
                f"a rest-shaped update before the named landing rest: {[u for u in window[:index] if checks.is_rest(u)]}")
        require(abs(observed["position"][2] - start[2]) <= F.GROUND_Z_NOISE,
                f"named rest at z {observed['position'][2]}, ground {start[2]}")
        # The stop was accepted while the body was in the air (client clock).
        stop_accepted = self.api.receipt(run["stop_name"])["accepted_at_ms"]
        traced = {u["update_sequence"]: u for u in self.trace_updates()}
        first_air = traced.get(airborne[0]["update_sequence"])
        require(first_air is not None, "the first airborne update is not in the client trace")
        ev["stop_accepted_ms"], ev["first_airborne_sent_ms"] = stop_accepted, first_air["at_ms"]
        ev["rest_sent_ms"] = ev["rest_trace_row"]["at_ms"]
        jump_accepted = run["jump_receipt"]["accepted_at_ms"]
        ev["jump_accepted_ms"] = jump_accepted
        # Client clock: the client reported the body off the ground, then the stop was accepted
        # before the documented landing (a jump is in the air 0.52 s); the airborne update and the
        # rest were sent after the jump, the rest at the landing.
        stop_receipt = self.api.receipt(run["stop_name"])
        ev["stop_receipt"] = {k: stop_receipt.get(k) for k in ("status", "evidence", "accepted_at_ms", "updated_at_ms")}
        require(stop_receipt.get("status") == "applied_local", f"stop receipt {ev['stop_receipt']}")
        # The goto ended in the air: its final (feet) position is above the landing rest's feet.
        landing_feet = observed["position"][2] - F.FEET_TO_ORIGIN
        require(completion["final_position"][2] > landing_feet + F.GROUND_Z_NOISE,
                f"the stopped goto ended at feet z {completion['final_position'][2]}, not above the landing "
                f"{landing_feet}: the stop applied on the ground")
        off = ev["stop_when_off_ground"]["clock_ms"]
        require(jump_accepted <= off <= stop_accepted < ev["rest_sent_ms"] and first_air["at_ms"] < ev["rest_sent_ms"],
                f"jump {jump_accepted} / off ground {off} / stop {stop_accepted} / first airborne "
                f"{first_air['at_ms']} / rest {ev['rest_sent_ms']} (client ms)")
        require(stop_accepted - jump_accepted < F.JUMP_AIR_MS <= ev["rest_sent_ms"] - jump_accepted,
                f"stop {stop_accepted - jump_accepted} ms and rest {ev['rest_sent_ms'] - jump_accepted} ms after the "
                f"jump: the stop must come before the {F.JUMP_AIR_MS} ms landing and the rest at it")
        ev["fell"] = completion["fell"]
        if self.server_area in F.BOX_AREAS:
            lines = checks.server_lines(self.trace(self.server).lines[run["mark"]:])
            ev["server_arc"] = checks.arc_on_server(lines, floor_z=self.area["floor_z"],
                                                    max_rise=self.area["max_rise"], landing_sequence=stop_seq(stop))

    # ---- box profile (bump-eqemu-rust f44aee1) ----------------------------------
    def m_goto_long(self, ev):
        """A goto of 30-60 units on the open field: the strip goto checks, at distance."""
        start = self.self_position()
        goal = (start[0], start[1] + F.GOTO_LONG_NORTH)
        completion, observed, stop, _ = self.goto(ev, "journey-goto-long", goal, timeout_ms=F.GOTO_TIMEOUT_MS,
                                                  results=("arrived",))
        ev["distance_requested"] = round(F.GOTO_LONG_NORTH, 3)
        require(completion["distance_2d"] <= F.GOTO_TOLERANCE and ev["rest_to_goal_2d"] <= F.GOTO_TOLERANCE,
                f"long goto ended {completion['distance_2d']} / rest {ev['rest_to_goal_2d']} from the goal")
        require(ev["server_stop_to_goal_2d"] <= F.GOTO_TOLERANCE + F.SERVER_STEP, f"server stop {stop.raw}")
        ev["client_moving_updates_vs_server_moved_lines"] = {
            "client_moving": ev["moving_updates"], "server_moved_incl_rest": ev["server_moved_lines_incl_rest"]}

    def m_jump_running(self, ev):
        """A jump partway through a goto: the server logs the arc as moves and stops once, at the goto's rest."""
        start = self.self_position()
        goal = (start[0] - F.JUMP_RUN_WEST, start[1])
        completion, observed, stop, run = self.goto(ev, "journey-goto-run-jump", goal, timeout_ms=F.GOTO_TIMEOUT_MS,
                                                    results=("arrived",), jump=True, jump_after=F.JUMP_RUN_AFTER)
        window, index = run["window"], run["index"]
        ground = F.GROUND_WIRE_Z
        airborne = [u for u in window[:index] if u["position"][2] > ground + F.GROUND_Z_NOISE]
        require(airborne, "no airborne update during the running jump")
        require(all(u["delta"][2] != 0 for u in airborne), f"an airborne update with no vertical motion: {airborne}")
        require(all(u["delta"][0] != 0 or u["delta"][1] != 0 for u in airborne),
                f"an airborne update with no planar motion: the run stopped for the jump: {airborne}")
        to_goal = lambda u: ((u["position"][0] - goal[0]) ** 2 + (u["position"][1] - goal[1]) ** 2) ** 0.5
        advanced = [u for u in airborne if window.index(u) > 0 and to_goal(u) < to_goal(window[window.index(u) - 1]) - 1.0]
        require(advanced, f"no airborne update advanced toward the goal: {airborne}")
        require(completion["distance_2d"] <= F.GOTO_TOLERANCE and ev["rest_to_goal_2d"] <= F.GOTO_TOLERANCE,
                f"running jump ended {completion['distance_2d']} / rest {ev['rest_to_goal_2d']} from the goal")
        require(abs(observed["position"][2] - ground) <= F.GROUND_Z_NOISE, f"goto rest at wire z {observed['position'][2]}")
        lines = checks.server_lines(self.trace(self.server).lines[run["mark"]:])
        ev["server_arc"] = checks.arc_on_server(lines, floor_z=ground, max_rise=self.area["max_rise"],
                                                landing_sequence=stop_seq(stop))
        ev["airborne_updates"] = len(airborne)

    def m_approach_rat(self, ev):
        """Walk to the rat's north side, within melee reach, for the target and hit that follow."""
        completion, observed, stop, _ = self.goto(ev, "journey-goto-rat", F.APPROACH_RAT_GOAL,
                                                  timeout_ms=F.GOTO_TIMEOUT_MS, results=("arrived",))
        sx, sy, sz = stop.xyz()
        rx, ry, rz = F.RAT_XYZ
        ev["server_distance_to_rat"] = {"planar": round(((sx - rx) ** 2 + (sy - ry) ** 2) ** 0.5, 3),
                                        "3d": round(((sx - rx) ** 2 + (sy - ry) ** 2 + (sz - rz) ** 2) ** 0.5, 3),
                                        "reach": F.MELEE_REACH}
        require(sy > ry, f"not north of the rat: server stop {stop.raw}")
        require(ev["server_distance_to_rat"]["3d"] <= F.MELEE_REACH, f"server stop out of reach: {ev['server_distance_to_rat']}")
        self.stopped_state = self.api.state()

    def m_goto_outside(self, ev):
        if self.area.get("corrected"):
            return self.goto_outside_corrected(ev)
        return self.goto_outside_uncorrected(ev)

    # ---- leaving the box on a correcting server (98fc209) ---------------------
    def correction_check(self, ev) -> dict:
        """The whole session's corrections: on the model's poses, and on the server's 1 s rate limit."""
        updates, expected = self.model()
        actual = checks.server_lines(self.trace(self.server).lines)
        produced = checks.align_model(expected, actual)
        ev["correction_schedule"] = checks.correction_schedule(
            updates, produced, interval=self.area["correction_interval"], slack=F.CORRECTION_SLACK)
        ev["correction_schedule"]["independent"] = self.evidence_mode == "observer"
        return ev["correction_schedule"]

    def state_now(self) -> tuple[dict, dict]:
        data = self.api.call("state")
        return data, data.get("state", data)["self"]

    def outside_run(self, name: str, goal, timeout_ms: int, *, require_converged: bool) -> dict:
        """One goto past the west edge: completion, the server's corrections, and the settled pair."""
        out = {"goal": list(goal)}
        mark, umark = self.model_marks()
        data, me = self.state_now()
        adopted_before = me["corrections"]["count"]
        require(isinstance(data.get("clock_ms"), int), f"state has no clock_ms: {sorted(data)}")
        put_clock = data["clock_ms"]  # read before the PUT: a lower bound for this goto's adoptions
        out["umark"] = umark
        self.put(name, {"kind": "goto", "x": goal[0], "y": goal[1], "tolerance": F.GOTO_TOLERANCE,
                        "timeout_ms": timeout_ms})
        receipt = self.await_completion(name, timeout_ms / 1000 + F.GOTO_COMPLETION_TIMEOUT)
        out["completion"] = receipt.get("completion")

        def server_pose():
            lines = [l for l in checks.server_lines(self.trace(self.server).lines) if l[0] in ("moved", "stopped", "corrected")]
            require(lines, "the server has logged no position yet")
            return list(lines[-1][-3:])

        def matches(me, pose):
            sp = (me.get("server_position") or {}).get("position")
            feet = pose[2] - F.FEET_TO_ORIGIN
            return (not me["motion_active"] and sp is not None and me["position"][:2] == sp[:2] == pose[:2]
                    and abs(me["position"][2] - feet) <= F.GROUND_Z_NOISE and abs(sp[2] - feet) <= F.GROUND_Z_NOISE)

        # Settled state: the client at rest; its x/y exactly the server's (state and trace); z at the feet.
        def converged():
            data, me = self.state_now()
            pose = server_pose()
            return (data, me, pose, time.monotonic()) if matches(me, pose) else None
        try:
            data, me, pose, at = self.wait(converged, F.CONVERGE_TIMEOUT, f"{name}: the client converges on the server",
                                           interval=0.02)
            out["converged"] = True
        except CheckFailed:
            if require_converged:
                raise
            (data, me), pose, at = self.state_now(), None, None
            out["converged"] = False
        time.sleep(F.MOTION_SETTLE)
        self.model_window(out, mark, umark)
        updates, produced = self.last_model
        # One point in time for both counts, after the settle; and the pose re-checked after draining.
        data_after, me_after = self.state_now()
        out["client"] = {"position": me_after["position"], "server_position": me_after.get("server_position"),
                         "corrections": me_after["corrections"], "motion_active": me_after["motion_active"]}
        out["converged_after_settle"] = bool(out["converged"] and matches(me_after, server_pose()))
        if require_converged:
            require(out["converged_after_settle"], f"{name}: the pair no longer matches after the settle: {out['client']}")
        out["server_pose"] = pose
        window = produced[umark:]
        rejected = [(u, ls) for u, ls in zip(updates[umark:], window) if any(l[0] == "rejected" for l in ls)]
        out["server_rejections"] = len(rejected)
        out["server_corrections"] = sum(1 for ls in window for l in ls if l[0] == "corrected")
        out["server_correction_reasons"] = sorted({l[1] for ls in window for l in ls if l[0] == "corrected"})
        out["client_adopted"] = me_after["corrections"]["count"] - adopted_before
        # Inferred: the client's counter also counts any self update more than 12 units away, so this
        # assumes every adoption was one of the server's corrections (true when no echo is that far).
        out["client_ignored_inferred"] = out["server_corrections"] - out["client_adopted"]
        out["independent"] = self.evidence_mode == "observer"
        out["put_clock_ms"] = put_clock
        if rejected and at is not None:
            first_t = rejected[0][0]["t"]
            # Measured when the convergence poll succeeded (guest clock in observer mode, client clock otherwise).
            end = at if out["independent"] else data["clock_ms"] / 1000
            out["first_rejection_to_converged_s"] = round(end - first_t, 3)
        out["first_rejected_update"] = rejected[0][0]["update_sequence"] if rejected else None
        return out

    def self_replies(self) -> list[dict]:
        rows = [r for r in checks.unique_replies(self.wire_source.rows, "0x7dfc") if r.get("entity") == self.player]
        return rows

    def corrections_on_wire(self, ev, umark: int) -> list[dict]:
        """Every reliable self update this session is an expected echo or correction; this run's are ACKed.

        The wire is read after the trace snapshot: safe while the client rests (keepalives log no
        line and draw no echo).
        """
        updates, produced = self.last_model
        matched = checks.match_self_replies(checks.expected_self_replies(produced), self.self_replies(), updates)
        mine = [r for kind, index, r in matched if kind == "correction" and index >= umark]
        require(mine, "no correction among the reliable self updates of this goto")
        proof = self.wire(lambda rows: [r for r in checks.unique_replies(rows, "0x7dfc")
                                        if r["sequence"] in {m["sequence"] for m in mine}],
                          "the server's corrections ACKed")
        ev["self_replies"] = {"session": len(matched), "echoes": sum(1 for k, _, _ in matched if k == "echo"),
                              "corrections": sum(1 for k, _, _ in matched if k == "correction"),
                              "independent": self.evidence_mode == "observer"}
        return [{"sequence": p["reply"]["sequence"], "position": p["reply"]["position"], "ack": p["ack"]["ACK"],
                 "evidence": p.get("evidence")} for p in proof]

    def goto_outside_corrected(self, ev):
        """Past the west edge on a correcting server: the settled pair converges; far gotos are observed."""
        reason = self.area["rejection"]
        start = self.self_position()
        self.allowed_rejections.add(reason)
        try:
            near = self.outside_run("journey-goto-outside", (self.area["x"][0] - F.OUTSIDE_NEAR, start[1]),
                                    F.GOTO_TIMEOUT_MS, require_converged=True)
            umark = near["umark"]
            ev["near"] = near
            require(near["client_adopted"] >= 1, f"the client adopted no correction during the near goto: {near['client']}")
            last = near["client"]["corrections"]["last"] or {}
            pose = near["server_pose"]
            require(last.get("to") == [pose[0], pose[1], pose[2] - F.FEET_TO_ORIGIN] and last.get("at_ms", -1) >= near["put_clock_ms"],
                    f"corrections.last {last} is not this goto's adoption of {pose}")
            require(reason in near["server_correction_reasons"], f"server corrections {near['server_correction_reasons']}")
            ev["near"]["correction_wire"] = self.corrections_on_wire(ev["near"], umark)
            self.open_rest = None
            ev["near_return"] = self.return_inside("journey-goto-return-0", start[1])
            far = []
            for i in range(F.OUTSIDE_FAR_REPEATS):
                run = self.outside_run(f"journey-goto-far-{i + 1}", (self.area["x"][0] - F.OUTSIDE_FAR, start[1]),
                                       F.OUTSIDE_FAR_TIMEOUT_MS, require_converged=False)
                far.append(run)
                ev["far"] = far
                self.open_rest = None
                run["return"] = {}
                self.return_inside(f"journey-goto-return-{i + 1}", start[1], run["return"])
            ev["far"] = far
            ev["far_summary"] = {"runs": len(far), "converged": sum(1 for r in far if r["converged"]),
                                 "converged_after_settle": sum(1 for r in far if r["converged_after_settle"]),
                                 "results": [((r["completion"] or {}).get("result")) for r in far],
                                 "server_corrections": [r["server_corrections"] for r in far],
                                 "client_adopted": [r["client_adopted"] for r in far]}
            self.correction_check(ev)
        finally:
            self.allowed_rejections.discard(reason)

    def final_self_replies(self, ev) -> None:
        """After the camp, on the complete session-1 capture: every reliable self update is still explained."""
        updates = self.drained_final()
        expected = checks.simulate_server(updates, self.server_area, F.SEED_XYZ, areas=F.SERVER_AREAS)
        produced = checks.align_model(expected, checks.server_lines(self.trace(self.server).lines))
        matched = checks.match_self_replies(checks.expected_self_replies(produced), self.self_replies(), updates)
        ev["self_replies_final"] = {"replies": len(matched), "updates": len(updates), "independent": True}

    def drained_final(self) -> list[dict]:
        """Session 1's captured updates once the client has exited (no client trace to compare with)."""
        time.sleep(F.OBSERVER_SETTLE)
        updates, _ = self.motion_updates()
        return updates

    def return_inside(self, name: str, y: float, record: dict | None = None) -> dict:
        back = {} if record is None else record
        # At least RETURN_MIN_STEP east of where the client is, so the goto walks and owes a rest
        # (a goal already within tolerance completes at once with no rest).
        goal_x = max(F.RETURN_GOAL_X, self.self_position()[0] + F.RETURN_MIN_STEP)
        self.goto(back, name, (goal_x, y), timeout_ms=F.GOTO_TIMEOUT_MS, results=("arrived",))
        tol = F.GOTO_TOLERANCE
        require(back["completion"]["distance_2d"] <= tol and back["rest_to_goal_2d"] <= tol
                and back["server_stop_to_goal_2d"] <= tol + F.SERVER_STEP,
                f"{name} ended {back['completion']['distance_2d']} / rest {back['rest_to_goal_2d']} / server "
                f"{back['server_stop_to_goal_2d']} from its goal")
        return {k: back.get(k) for k in ("completion", "server_stop", "rest_to_goal_2d", "server_stop_to_goal_2d")}

    def goto_outside_uncorrected(self, ev):
        """A goto that leaves the server's area, then one back in. Records what the client and server each say."""
        reason = self.area["rejection"]
        start = self.self_position()
        mark, umark = self.model_marks()
        self.allowed_rejections.add(reason)
        try:
            name = "journey-goto-outside"
            goal = (F.OUTSIDE_GOAL_X, start[1])
            response, _ = self.put(name, {"kind": "goto", "x": goal[0], "y": goal[1], "tolerance": F.GOTO_TOLERANCE,
                                          "timeout_ms": F.GOTO_TIMEOUT_MS})
            receipt = self.await_completion(name, F.GOTO_COMPLETION_TIMEOUT)
            completion = receipt.get("completion")
            ev["outside"] = {"goal": list(goal), "start": start, "completion": completion}
            rows = self.trace_rows()
            rest = checks.named_update(completion.get("rest_update"), rows, owner=name, reasons=("rest", "rest_requested"))
            time.sleep(F.MOTION_SETTLE)
            lines = self.model_window(ev["outside"], mark, umark)
            rejected = [l for l in lines if l[0] == "rejected"]
            moved = [l for l in lines if l[0] == "moved"]
            ev["outside"].update({"server_rejections": len(rejected), "server_last_accepted": moved[-1] if moved else None,
                                  "server_stopped": [l for l in lines if l[0] == "stopped"],
                                  "client_rest": rest["fields"]["position"]})
            a = self.area
            window, _ = self.window(umark)
            crossed = [u for u in window if u["position"][0] < a["x"][0] and a["y"][0] <= u["position"][1] <= a["y"][1]
                       and abs(u["position"][2] - a["floor_z"]) <= a["snap"]]
            ev["outside"]["grounded_updates_past_edge"] = len(crossed)
            require(crossed, f"no grounded update west of x {a['x'][0]}: the goto never crossed the edge")
            require(rejected, f"the server accepted every sample of a goto to x {goal[0]}, outside its area")
            outside_stops = [l for l in ev["outside"]["server_stopped"]
                             if not (a["x"][0] <= l[2] <= a["x"][1] and a["y"][0] <= l[3] <= a["y"][1])]
            require(not outside_stops, f"server logged a stop outside its area: {outside_stops}")
            ev["finding"] = (f"client completion {completion.get('result')} at {completion.get('final_position')} with "
                             f"{completion.get('corrections')} corrections and server_position "
                             f"{completion.get('server_position')}; the server rejected {len(rejected)} samples as "
                             f"{reason} and holds the player at its last accepted sample "
                             f"{ev['outside']['server_last_accepted']}")
            self.open_rest = None  # the client rests outside; the return goto below moves it on
            back = {}
            self.goto(back, "journey-goto-return", (F.RETURN_GOAL_X, start[1]), timeout_ms=F.GOTO_TIMEOUT_MS,
                      results=("arrived",))
            ev["return"] = {k: back.get(k) for k in ("completion", "server_stop", "server_motion", "rest_to_goal_2d",
                                                     "server_stop_to_goal_2d", "server_model")}
            tol = F.GOTO_TOLERANCE
            require(back["completion"]["distance_2d"] <= tol and back["rest_to_goal_2d"] <= tol
                    and back["server_stop_to_goal_2d"] <= tol + F.SERVER_STEP,
                    f"return goto ended {back['completion']['distance_2d']} / rest {back['rest_to_goal_2d']} / server "
                    f"{back['server_stop_to_goal_2d']} from its goal")
        finally:
            self.allowed_rejections.discard(reason)

    def wire_ground(self) -> list:
        """The last observed client update's position: the wire pose (z 3.125 here; the state reports feet)."""
        updates, _ = self.motion_updates()
        require(updates, "no client position update observed yet")
        return updates[-1]["position"]
