"""Motion variant milestones: goto, face and jump (bump-eqoxide fb883ca, docs/headless-player.md
"Completions", "goto", "No rest update in mid-air", "face and jump").

Each command's client claim (receipt, completion, named packet) is checked against
three sources: the client's own packet trace, the observer's capture of the
client's OP_ClientUpdate datagrams (observer mode), and the Rust server's trace.
In client-api mode there is no observer: the client's trace stands in for it
and those comparisons are labelled ``independent: false``.

The Rust server accepts positions only on the fixture's flat strip, x in
[-934, -924] and |y - 1194| <= 0.5 with z within 1 of the floor (b395aee
src/rof2/play.rs ``hunting_xy``). Every goal here is on that strip; a jump's
arc above z 4.125 is rejected by the server as ``outside_hunting_approach``,
which the jump milestones allow and record.
"""

from __future__ import annotations

import time
import urllib.error

import checks
import fixture as F
from checks import CheckFailed, require


class MotionMilestones:
    """Mixed into guest.Journey; uses its api, wire_source, client_trace, trace and wait."""

    # ---- plumbing ------------------------------------------------------------
    def motion_updates(self) -> tuple[list[dict], bool]:
        """Client OP_ClientUpdate rows in one shape, and whether they are independent of the client."""
        if self.evidence_mode == "observer":
            rows = [dict(r, t=r["monotonic"]) for r in self.wire_source.rows
                    if r.get("opcode") == "0x7dfc" and r["direction"] == "client_to_server"]
            return rows, True
        self.client_trace.refresh()
        rows = []
        for r in self.client_trace.raw:
            if r.get("dir") == "out" and r.get("opcode_name") == "OP_CLIENT_UPDATE":
                f = r.get("fields") or {}
                rows.append({"update_sequence": f.get("sequence"), "position": f.get("position"),
                             "delta": f.get("delta"), "heading": f.get("heading"), "animation": f.get("animation"),
                             "t": r["at_ms"] / 1000.0, "client_clock": True})
        return rows, False

    def trace_rows(self) -> dict:
        self.client_trace.refresh()
        return dict(self.client_trace.by_n)

    def await_completion(self, name: str, timeout: float) -> dict:
        def done():
            receipt = self.api.receipt(name)
            return receipt if isinstance(receipt.get("completion"), dict) else None
        return self.wait(done, timeout, f"{name} completion", interval=0.02, watch=[self.server, self.client])

    def completed_event(self, name: str, cursor: str, completion: dict) -> dict:
        """The ``command_completed`` event for ``name`` carries the same completion."""
        deadline = time.monotonic() + F.EVENT_TIMEOUT
        after, seen = cursor, []
        while time.monotonic() < deadline:
            batch = self.api.call(f"events?after={after}&wait=1", timeout=3)
            require(not batch.get("gap"), f"event gap while waiting for {name}'s completion")
            for item in batch.get("events") or []:
                event = item.get("event") or {}
                seen.append(event.get("kind"))
                if event.get("kind") == "command_completed" and event.get("command_id") == name:
                    require(event.get("completion") == completion,
                            f"{name} command_completed {event.get('completion')} != receipt completion {completion}")
                    return {"cursor": item.get("cursor"), "at_ms": item.get("at_ms")}
            after = batch.get("cursor") or after
        raise CheckFailed(f"no command_completed event for {name} within {F.EVENT_TIMEOUT}s (saw {seen[-10:]})")

    def settled(self, name: str) -> dict:
        """The first receipt read after ``name`` leaves `accepted` (admission to the network owner's claim)."""
        def out_of_accepted():
            receipt = self.api.receipt(name)
            return receipt if receipt.get("status") != "accepted" else None
        return self.wait(out_of_accepted, F.RECEIPT_SETTLE, f"{name} receipt leaves accepted", interval=0.005)

    def wire_ground(self) -> list:
        """The last observed client update's position: the wire pose (z 3.125 here; the state reports feet)."""
        updates, _ = self.motion_updates()
        require(updates, "no client position update observed yet")
        return updates[-1]["position"]

    def put(self, name: str, operation: dict) -> tuple[dict, float]:
        at = time.monotonic()
        response = self.api.command(name, operation)
        return response, at

    def server_marks(self) -> int:
        return len(self.trace(self.server).lines)

    def server_motion_since(self, mark: int) -> list:
        return [l for l in self.trace(self.server).lines[mark:]
                if l.kind == "gameplay" and l.outcome in ("moved", "stopped")]

    def self_position(self) -> list:
        return self.api.state()["self"]["position"]

    def record_motion_end(self) -> None:
        """Camp compares the save with the final stop: hand it the server's record."""
        trace = self.trace(self.server)
        self.stop_samples = [l.raw for l in trace.gameplay("moved", "stopped")]
        stops = trace.gameplay("stopped")
        require(stops, "no server stopped line in the motion variant")
        self.stop_line = stops[-1]

    # ---- goto ----------------------------------------------------------------
    def goto(self, ev, name: str, goal, *, timeout_ms: int, results: tuple, stop_after: float | None = None,
             jump: bool = False, z: float | None = None):
        """Run one goto and check its completion, named rest, observer copy and server stop."""
        start = self.self_position()
        ev["start_position"] = start
        ev["goal"] = list(goal)
        mark = self.server_marks()
        operation = {"kind": "goto", "x": goal[0], "y": goal[1], "tolerance": F.GOTO_TOLERANCE,
                     "timeout_ms": timeout_ms}
        if z is not None:
            operation.update(z=z, z_tolerance=F.GOTO_Z_TOLERANCE)
        response, sent_at = self.put(name, operation)
        ev["operation"] = operation
        first = self.settled(name)
        ev["first_receipt"] = {k: first.get(k) for k in ("status", "terminal", "completion_pending", "evidence")}
        stop_name, stop_at = None, None
        if jump:
            self.put(name + "-jump", {"kind": "jump"})
        if stop_after is not None:
            time.sleep(max(0.0, sent_at + stop_after - time.monotonic()))
            stop_name = name + "-stop"
            _, stop_at = self.put(stop_name, {"kind": "stop"})
        receipt = self.await_completion(name, F.GOTO_COMPLETION_TIMEOUT)
        completion = checks.completed_receipt(receipt, kind="controller_goal", results=results)
        ev["completion"] = completion
        ev["event"] = self.completed_event(name, response["event_cursor"], completion)
        # The receipt went applied_local with the completion still owed (the goto runs >= 100 ms).
        require(first.get("status") == "applied_local" and first.get("completion_pending") is True
                and "completion" not in first, f"{name} first receipt {ev['first_receipt']}, expected "
                                               "applied_local with completion_pending true")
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
        updates, independent = self.motion_updates()
        observed = checks.observed_update(updates, rest)
        seq = observed["update_sequence"]
        ev["rest_observed"] = {"independent": independent, **{k: observed[k] for k in
                                                               ("update_sequence", "position", "heading", "t")}}
        checks.rest_is_final(updates, seq)
        moving = checks.last_moving_before(updates, seq)
        ev["last_moving_to_rest_s"] = None if moving is None else round(observed["t"] - moving["t"], 4)
        stops = [l for l in self.server_motion_since(mark) if l.outcome == "stopped"]
        ev["server_motion"] = [l.raw for l in self.server_motion_since(mark)]
        require(stops, f"server logged no stopped after {name}")
        stop = stops[-1]
        checks.server_stop_matches(stop, observed["position"])
        require(int(stop.fields["sequence"]) == seq,
                f"server stopped on sequence {stop.fields['sequence']}, the named rest is {seq}: {stop.raw}")
        ev["server_stop"] = stop.raw
        ev["overshoot"] = round(checks.overshoot(stop.xyz()[:2], goal, start[:2]), 4)
        ev["server_stop_to_goal_2d"] = round(((stop.xyz()[0] - goal[0]) ** 2 + (stop.xyz()[1] - goal[1]) ** 2) ** 0.5, 4)
        if stop_at is not None:
            ev["stop_to_rest_s"] = round(observed["t"] - stop_at, 4) if independent else None
            ev["stop_to_rest_client_ms"] = rest["at_ms"] - self.api.receipt(stop_name)["accepted_at_ms"]
        return completion, observed, stop

    def m_goto_stopped(self, ev):
        """`stop` during a goto: completion `stopped` by the stop, rest named, within the stop-flush bound."""
        completion, observed, stop = self.goto(ev, "journey-goto-stop", F.GOTO_STOP_GOAL, timeout_ms=F.GOTO_TIMEOUT_MS,
                                               results=("stopped",), stop_after=F.GOTO_STOP_AFTER)
        require(completion["distance_2d"] > F.GOTO_TOLERANCE, f"goto reached the goal before the stop: {completion}")
        bound = F.STOP_FLUSH_BOUND_MS
        require(ev["stop_to_rest_client_ms"] <= bound,
                f"rest {ev['stop_to_rest_client_ms']} ms after the stop was accepted (client clock), bound {bound}")
        if ev["stop_to_rest_s"] is not None:
            require(ev["stop_to_rest_s"] <= bound / 1000, f"observer: rest {ev['stop_to_rest_s']} s after the stop, "
                                                          f"bound {bound} ms")

    def m_goto_arrived(self, ev):
        completion, observed, stop = self.goto(ev, "journey-goto-arrive", F.GOTO_ARRIVE_GOAL,
                                               timeout_ms=F.GOTO_TIMEOUT_MS, results=("arrived",))
        tol = F.GOTO_TOLERANCE
        require(completion["distance_2d"] <= tol, f"distance_2d {completion['distance_2d']} > tolerance {tol}")
        goal = F.GOTO_ARRIVE_GOAL
        d = ((observed["position"][0] - goal[0]) ** 2 + (observed["position"][1] - goal[1]) ** 2) ** 0.5
        ev["rest_to_goal_2d"] = round(d, 4)
        require(d <= tol, f"observed rest {observed['position']} is {d:.3f} from the goal, tolerance {tol}")
        # The server stores the rest truncated to 1/8, so its stop may sit one step further away.
        require(ev["server_stop_to_goal_2d"] <= tol + F.SERVER_STEP,
                f"server stop {stop.raw} is {ev['server_stop_to_goal_2d']} from the goal")

    def m_goto_timeout(self, ev):
        completion, observed, stop = self.goto(ev, "journey-goto-timeout", F.GOTO_TIMEOUT_GOAL,
                                               timeout_ms=F.GOTO_SHORT_TIMEOUT_MS, results=("timeout",))
        require(completion["distance_2d"] > F.GOTO_TOLERANCE, f"timeout goto arrived: {completion}")
        require(completion["elapsed_ms"] >= F.GOTO_SHORT_TIMEOUT_MS, f"timeout after {completion['elapsed_ms']} ms")

    def m_goto_z_mismatch(self, ev):
        """A goal 10 units above the flat strip: 2-D arrival with |dz| over z_tolerance ends arrived_z_mismatch."""
        feet_z = self.self_position()[2]
        goal_z = feet_z + F.GOTO_Z_ABOVE
        completion, observed, stop = self.goto(ev, "journey-goto-z", F.GOTO_Z_GOAL, timeout_ms=F.GOTO_TIMEOUT_MS,
                                               results=("arrived_z_mismatch",), z=goal_z)
        ev["goal_z"] = goal_z
        require(completion["distance_2d"] <= F.GOTO_TOLERANCE, f"distance_2d {completion['distance_2d']}")
        require(isinstance(completion["dz"], (int, float)) and abs(completion["dz"] + F.GOTO_Z_ABOVE) <= F.GOTO_Z_TOLERANCE,
                f"dz {completion['dz']}, expected about -{F.GOTO_Z_ABOVE}")

    # ---- face ----------------------------------------------------------------
    def face(self, ev, name: str, operation: dict) -> dict:
        before = self.api.state()["self"]
        mark = self.server_marks()
        updates_before, _ = self.motion_updates()
        response, _ = self.put(name, operation)
        ev["operation"] = operation
        receipt = self.await_completion(name, F.FACE_COMPLETION_TIMEOUT)
        completion = checks.completed_receipt(receipt, kind="controller_heading", results=("heading_sent",))
        ev["completion"] = completion
        ev["evidence"] = receipt.get("evidence")
        ev["event"] = self.completed_event(name, response["event_cursor"], completion)
        rows = self.trace_rows()
        row = checks.named_update(completion.get("update"), rows, owner=name, reasons=("heading",))
        require(checks.is_rest(row["fields"]), f"{name} heading update is not zero delta, animation 0: {row['fields']}")
        time.sleep(F.MOTION_SETTLE)
        updates, independent = self.motion_updates()
        observed = checks.observed_update(updates, row)
        want = checks.wire_heading(completion["heading"])
        ev["heading"] = {"api_degrees_ccw": completion["heading"], "wire": observed["heading"], "wire_expected": want,
                         "wire_units": "2048 per circle, clockwise from north"}
        require(observed["heading"] == want, f"wire heading {observed['heading']} != {want} for {completion['heading']}°")
        prior = [u for u in updates_before if checks.forward(u["update_sequence"], observed["update_sequence"])]
        require(prior, "no client update before the heading update")
        require(observed["position"] == prior[-1]["position"],
                f"heading update moved the body: {prior[-1]['position']} -> {observed['position']}")
        ev["observed"] = {"independent": independent, **{k: observed[k] for k in ("update_sequence", "position")}}
        motion = self.server_motion_since(mark)
        ev["server_motion"] = [l.raw for l in motion]
        require(not motion, f"server logged motion for a heading-only update: {ev['server_motion']}")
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
    def allow_arc_rejections(self):
        self.allowed_rejections.add(F.ARC_REJECTION)

    def arc_rejections(self, mark: int) -> list[str]:
        return [l.raw for l in self.trace(self.server).lines[mark:]
                if l.kind == "entry" and l.stage == "gameplay"]

    def m_jump(self, ev):
        """A jump in place: moving updates through the arc, one rest on landing, nothing at rest in the air."""
        start = self.wire_ground()
        ev["start_wire_position"] = start
        mark = self.server_marks()
        updates_before, _ = self.motion_updates()
        last = updates_before[-1]["update_sequence"]
        self.allow_arc_rejections()
        try:
            response, jumped_at = self.put("journey-jump", {"kind": "jump"})
            receipt = self.settled("journey-jump")
            ev["receipt"] = {k: receipt.get(k) for k in ("status", "evidence", "completion_pending", "completion")}
            require(receipt.get("status") == "applied_local" and (receipt.get("evidence") or {}).get("kind")
                    == "controller_jump" and "completion_pending" not in receipt,
                    f"jump receipt {ev['receipt']} (applied_local, controller_jump, no completion owed)")

            def landed():
                updates, _ = self.motion_updates()
                new = [u for u in updates if checks.forward(last, u["update_sequence"])]
                rests = [u for u in new if checks.is_rest(u) and any(v["position"][2] > start[2] for v in new)]
                return (new, rests[0]) if rests else None
            new, rest = self.wait(landed, F.JUMP_LAND_TIMEOUT, "landing rest", interval=0.05,
                                  watch=[self.server, self.client])
            time.sleep(F.JUMP_AFTER_LAND)
            updates, independent = self.motion_updates()
            window = [u for u in updates if checks.forward(last, u["update_sequence"])
                      and u["t"] <= rest["t"] + F.JUMP_AFTER_LAND]
            ev["observed"] = {"independent": independent,
                              "updates": [{k: u[k] for k in ("update_sequence", "position", "delta", "animation", "t")}
                                          for u in window]}
            ev["arc"] = checks.airborne_arc(window, ground_z=start[2], start_xy=start[:2],
                                            rest_sequence=rest["update_sequence"])
            ev["airborne_s"] = round(rest["t"] - jumped_at, 3)
            rows = self.trace_rows()
            rest_rows = [r for r in rows.values() if r.get("opcode_name") == "OP_CLIENT_UPDATE" and r.get("dir") == "out"
                         and (r.get("fields") or {}).get("sequence") == rest["update_sequence"]]
            ev["rest_trace_reason"] = (rest_rows[0].get("fields") or {}).get("reason") if rest_rows else None
            motion = self.server_motion_since(mark)
            ev["server_motion"] = [l.raw for l in motion]
            ev["server_rejections"] = self.arc_rejections(mark)
            early = [l.raw for l in motion if l.outcome == "stopped"]
            require(not early, f"server logged stopped during a jump in place: {early}")
        finally:
            self.allowed_rejections.discard(F.ARC_REJECTION)

    def m_jump_stop(self, ev):
        """A goto, a jump and a stop at once: the rest waits for the landing and the completion names it."""
        start = self.wire_ground()
        goal = F.JUMP_STOP_WEST if start[0] > F.STRIP_MIDDLE_X else F.JUMP_STOP_EAST
        mark = self.server_marks()
        self.allow_arc_rejections()
        try:
            completion, observed, stop = self.goto(ev, "journey-goto-jump", goal, timeout_ms=F.GOTO_TIMEOUT_MS,
                                                   results=("stopped",), stop_after=0.0, jump=True)
            updates, independent = self.motion_updates()
            rest_t = observed["t"]
            airborne = [u for u in updates if u["position"][2] > start[2] and u["t"] <= rest_t]
            ev["airborne_updates"] = len(airborne)
            require(airborne, "no airborne update before the named rest: the jump was not seen")
            require(observed["position"][2] == start[2], f"named rest at z {observed['position'][2]}, ground {start[2]}")
            require(all(not checks.is_rest(u) for u in airborne), "a rest while airborne")
            ev["server_rejections"] = self.arc_rejections(mark)
            ev["fell"] = completion["fell"]
        finally:
            self.allowed_rejections.discard(F.ARC_REJECTION)
        self.record_motion_end()
