"""waits.py: the parker's HTTP framing, predicate limits and verdict. Real sockets, no client."""

import json
import socket
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import fixture as F  # noqa: E402
import waits as WT  # noqa: E402


def nodes(node, depth=1):
    """(node count, depth) of a predicate, as the route counts them."""
    kids = node.get("all") or node.get("any") or []
    counted = [nodes(k, depth + 1) for k in kids]
    return 1 + sum(n for n, _ in counted), max([depth] + [d for _, d in counted])


class Framing(unittest.TestCase):
    def test_request_has_exact_length_and_token(self):
        raw = WT.wait_request(1234, "tok", {"timeout_ms": 5, "until": {"state": {"pointer": "/phase", "eq": "x"}}})
        head, _, body = raw.partition(b"\r\n\r\n")
        self.assertIn(b"POST /v2/player/wait HTTP/1.1", head)
        self.assertIn(b"Authorization: Bearer tok", head)
        self.assertIn(f"Content-Length: {len(body)}".encode(), head)
        self.assertEqual(json.loads(body)["timeout_ms"], 5)

    def test_parse_plain_and_chunked(self):
        body = json.dumps({"result": "timeout"}).encode()
        self.assertEqual(WT.parse_reply(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body),
                         (200, {"result": "timeout"}))
        chunked = (b"HTTP/1.1 429 Too Many Requests\r\nTransfer-Encoding: chunked\r\n\r\n"
                   + b"%x\r\n" % 5 + body[:5] + b"\r\n" + b"%x\r\n" % (len(body) - 5) + body[5:] + b"\r\n0\r\n\r\n")
        self.assertEqual(WT.parse_reply(chunked), (429, {"result": "timeout"}))
        self.assertEqual(WT.parse_reply(b"garbage"), (None, None))

    def test_parked_predicate_within_route_limits(self):
        for i in range(F.WAIT_LIMIT):
            p = WT.parked_predicate(i)
            count, depth = nodes(p)
            self.assertLessEqual(count, 32)
            self.assertLessEqual(depth, 3)
            self.assertLessEqual(len(json.dumps({"timeout_ms": F.PARKED_WAIT_TIMEOUT_MS, "until": p})), 8192)
            self.assertTrue(all(1 <= len(n.get("all") or n.get("any")) <= 8 for n in (p, p["any"][4])))


class FakeRoute:
    """A local HTTP server: holds `slots` waits until the connection closes, answers 429 past them."""

    def __init__(self, slots):
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.slots, self.held, self.lock = slots, 0, threading.Lock()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.one, args=(conn,), daemon=True).start()

    def one(self, conn):
        data = b""
        while b"\r\n\r\n" not in data:
            data += conn.recv(4096)
        head, _, body = data.partition(b"\r\n\r\n")
        length = int([l for l in head.split(b"\r\n") if l.lower().startswith(b"content-length")][0].split(b":")[1])
        while len(body) < length:
            body += conn.recv(4096)
        timeout = json.loads(body)["timeout_ms"]
        with self.lock:
            full = self.held >= self.slots
            if not full:
                self.held += 1
        if full:
            reply = json.dumps({"error": "wait_limit_reached"}).encode()
            conn.sendall(b"HTTP/1.1 429 X\r\nContent-Length: %d\r\n\r\n" % len(reply) + reply)
            conn.close()
            return
        conn.settimeout(timeout / 1000)
        try:
            conn.recv(1)  # until the deadline or the client closes
        except socket.timeout:
            reply = json.dumps({"result": "timeout"}).encode()
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(reply) + reply)
        except OSError:
            pass
        finally:
            with self.lock:
                self.held -= 1
            conn.close()


class LeakyRoute(FakeRoute):
    """Never frees the slot of the first wait that times out: the leak --parked-waits must catch."""

    def __init__(self, slots):
        super().__init__(slots)
        self.leaked = False

    def one(self, conn):
        before = self.held
        super().one(conn)
        with self.lock:
            if not self.leaked and self.held < before:
                self.held += 1
                self.leaked = True


class Parker(unittest.TestCase):
    def full_parker(self, route):
        parker = WT.WaitParker(route.port, "tok", F.WAIT_LIMIT)
        parker.start()
        deadline = time.monotonic() + 5
        while route.held < F.WAIT_LIMIT and time.monotonic() < deadline:
            time.sleep(0.01)
        return parker

    def test_parks_probes_and_stops(self):
        route = FakeRoute(slots=F.WAIT_LIMIT)
        parker = self.full_parker(route)
        found = parker.probe("m1", True)
        self.assertEqual((found["status"], found["error"]), (429, "wait_limit_reached"))
        summary = parker.stop()
        self.assertEqual(WT.WaitParker.problems(summary), [])
        self.assertGreaterEqual(summary["registrations"], F.WAIT_LIMIT)
        time.sleep(0.2)
        self.assertEqual(route.held, 0)  # closing frees every slot

    def test_only_a_full_set(self):
        with self.assertRaises(WT.CheckFailed):
            WT.WaitParker(1, "tok", 8)

    def test_a_free_slot_with_the_client_up_is_a_problem(self):
        route = FakeRoute(slots=F.WAIT_LIMIT + 1)  # one slot the parker cannot fill
        parker = self.full_parker(route)
        found = parker.probe("m1", True)
        self.assertEqual(found["status"], 200)
        summary = parker.stop()
        self.assertTrue(any("not every wait was parked" in p for p in WT.WaitParker.problems(summary)))

    def test_short_timeouts_reregister(self):
        old = F.PARKED_WAIT_TIMEOUT_MS
        F.PARKED_WAIT_TIMEOUT_MS = 50
        try:
            route = FakeRoute(slots=F.WAIT_LIMIT)
            parker = WT.WaitParker(route.port, "tok", F.WAIT_LIMIT)
            parker.start()
            time.sleep(0.4)
            found = parker.probe("m1", True)
            summary = parker.stop()
        finally:
            F.PARKED_WAIT_TIMEOUT_MS = old
        self.assertGreater(summary["registrations"], F.WAIT_LIMIT)
        self.assertGreater(summary["results"].get("timeout", 0), 0)
        self.assertEqual(summary["unexpected"], [])
        self.assertEqual(found["status"], 429)  # retried past a re-registration

    def test_a_leaked_slot_is_not_contention(self):
        old = F.PARKED_WAIT_TIMEOUT_MS
        F.PARKED_WAIT_TIMEOUT_MS = 100
        try:
            route = LeakyRoute(slots=F.WAIT_LIMIT)
            parker = WT.WaitParker(route.port, "tok", F.WAIT_LIMIT)
            parker.start()
            time.sleep(0.6)  # one wait timed out and its slot leaked; that parker now gets 429 forever
            found = parker.probe("m1", True)
            summary = parker.stop()
        finally:
            F.PARKED_WAIT_TIMEOUT_MS = old
        self.assertTrue(route.leaked)
        self.assertLess(found["parkers_parked"], F.WAIT_LIMIT)
        self.assertTrue(any("not every wait was parked" in p for p in WT.WaitParker.problems(summary)))

    def test_problems(self):
        up = {"after": "a", "client_up": True, "status": 429, "error": "wait_limit_reached", "ms": 1, "parkers_parked": F.WAIT_LIMIT}
        base = {"count": F.WAIT_LIMIT, "unexpected": [], "worker_errors": [], "probes": [up], "threads_stopped": True}
        self.assertEqual(WT.WaitParker.problems(base), [])
        down = {"after": "camp", "client_up": False, "status": None, "error": "ConnectionRefusedError", "ms": 1}
        self.assertEqual(WT.WaitParker.problems({**base, "probes": [up, down]}), [])
        for bad in ({**up, "status": 200, "error": None}, {**up, "status": None}, {**up, "error": "other"}):
            self.assertTrue(WT.WaitParker.problems({**base, "probes": [up, bad]}), bad)
        self.assertTrue(WT.WaitParker.problems({**base, "probes": [down]}))
        self.assertTrue(WT.WaitParker.problems({**base, "unexpected": [{"status": 200, "result": "satisfied"}]}))
        self.assertTrue(WT.WaitParker.problems({**base, "worker_errors": ["worker 0: ValueError"]}))
        self.assertTrue(WT.WaitParker.problems({**base, "threads_stopped": False}))

    def test_refused_with_the_process_up_is_recorded_not_failed(self):
        up = {"after": "a", "client_up": True, "status": 429, "error": "wait_limit_reached", "ms": 1, "parkers_parked": F.WAIT_LIMIT}
        base = {"count": F.WAIT_LIMIT, "unexpected": [], "worker_errors": [], "threads_stopped": True}
        closed = {**up, "after": "camp", "status": None, "error": "ConnectionRefusedError"}
        wedged = {**up, "after": "camp", "status": None, "error": "timeout"}
        self.assertEqual(WT.WaitParker.problems({**base, "probes": [up, closed]}), [])
        self.assertTrue(WT.WaitParker.problems({**base, "probes": [up, wedged]}))

    def test_a_refused_ready_probe_fails_even_after_a_full_one(self):
        up = {"after": "client1 ready", "client_up": True, "required": True, "status": 429,
              "error": "wait_limit_reached", "ms": 1, "parkers_parked": F.WAIT_LIMIT}
        refused = {**up, "after": "client2 ready", "status": None, "error": "ConnectionRefusedError"}
        base = {"count": F.WAIT_LIMIT, "unexpected": [], "worker_errors": [], "threads_stopped": True}
        problems = WT.WaitParker.problems({**base, "probes": [up, refused]})
        self.assertTrue(any("client2 ready" in p for p in problems), problems)

    def test_probe_reply_is_bounded(self):
        srv = socket.create_server(("127.0.0.1", 0))
        port = srv.getsockname()[1]

        def flood():
            conn, _ = srv.accept()
            try:
                while True:
                    conn.sendall(b"x" * 65536)
            except OSError:
                pass
        threading.Thread(target=flood, daemon=True).start()
        found = WT.probe_full(port, "tok", timeout=2.0)
        srv.close()
        self.assertEqual((found["status"], found["error"]), (None, "probe_reply_unbounded"))

    def test_a_parker_meeting_a_probe_retries(self):
        """A 429 to a parker is contention with the probe, not a reply: it is retried, not recorded."""
        route = FakeRoute(slots=F.WAIT_LIMIT)
        parker = WT.WaitParker(route.port, "tok", F.WAIT_LIMIT)
        blockers = [socket.create_connection(("127.0.0.1", route.port)) for _ in range(2)]
        for b in blockers:  # two slots held elsewhere: two parkers get 429 until they are released
            b.sendall(WT.wait_request(route.port, "tok", {"timeout_ms": 300, "until": {}}))
        time.sleep(0.1)
        parker.start()
        deadline = time.monotonic() + 5
        while route.held < F.WAIT_LIMIT + 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.5)  # the blockers' 300 ms waits end; the parkers take the slots back
        found = parker.probe("m1", True)
        summary = parker.stop()
        for b in blockers:
            b.close()
        self.assertGreater(summary["contended"], 0)
        self.assertEqual(summary["unexpected"], [])
        self.assertEqual(found["status"], 429)
        self.assertEqual(WT.WaitParker.problems(summary), [])

    def test_no_client_counts_as_down_not_partial(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        self.assertIsNone(WT.probe_full(port, "tok", timeout=0.5)["status"])


class Timing(unittest.TestCase):
    """caused(), hold_flags() and failing_flags() on hand-made records (guest seconds, client ms)."""

    def rec(self, start=10.0, end=10.5, route_at=10.497, unc=1.2):
        return {"step": "s", "start": start, "end": end, "route_at": route_at, "route_uncertainty_ms": unc, "flags": []}

    def test_return_after_cause(self):
        r = self.rec()
        WT.CtlWaitMilestones.caused(None, r, 10.4, "x")
        self.assertEqual((r["after_cause_ms"], r["route_after_cause_ms"], r["flags"]), (100.0, 97.0, []))
        self.assertTrue(r["packet_after_cli_start"])

    def test_route_decision_before_cause_flags_even_if_cli_exit_after(self):
        r = self.rec(end=10.5, route_at=10.39)
        WT.CtlWaitMilestones.caused(None, r, 10.4, "x")  # CLI exit 100 ms after, route 10 ms before
        self.assertEqual(r["flags"], ["before_cause"])

    def test_within_uncertainty_is_not_early(self):
        r = self.rec(route_at=10.3995, unc=1.2)
        WT.CtlWaitMilestones.caused(None, r, 10.4, "x")
        self.assertEqual(r["flags"], [])

    def test_consequence_is_a_finding(self):
        r = self.rec(end=10.398, route_at=10.395)
        WT.CtlWaitMilestones.caused(None, r, 10.4, "x", consequence=True)
        self.assertEqual(r["flags"], ["before_wire_consequence"])
        self.assertEqual(WT.CtlWaitMilestones.failing_flags([r]), [])
        r2 = {**self.rec(), "step": "t", "flags": ["before_cause"]}
        r3 = {**self.rec(), "step": "u", "flags": ["before_wire_consequence", "after_deadline"]}
        self.assertEqual([s for s, _ in WT.CtlWaitMilestones.failing_flags([r, r2, r3])], ["t", "u"])

    def confirmed(self, after, route_after, hold, updated, decided):
        return {"after_cause_ms": after, "route_after_cause_ms": route_after, "route_uncertainty_ms": 1.2,
                "named_swing": {"client_hold_ms": hold}, "receipt_updated_at_ms": updated, "out": {"at_ms": decided}}

    def test_hold_flags(self):
        hold = F.RIPOSTE_HOLD_MS
        self.assertEqual(WT.CtlWaitMilestones.hold_flags(self.confirmed(268, 266, hold + 14, 5000, 5001)), [])
        # CLI exit masks a premature route decision: route 100 ms after the swing, CLI 260 ms after.
        self.assertIn("before_hold", WT.CtlWaitMilestones.hold_flags(self.confirmed(260, 100, hold + 14, 5000, 5001)))
        self.assertIn("client_hold_short", WT.CtlWaitMilestones.hold_flags(self.confirmed(268, 266, hold - 1, 5000, 5001)))
        self.assertIn("client_hold_short", WT.CtlWaitMilestones.hold_flags(self.confirmed(268, 266, None, 5000, 5001)))
        self.assertIn("decided_before_confirmed",
                      WT.CtlWaitMilestones.hold_flags(self.confirmed(268, 266, hold + 14, 5000, 4999)))


if __name__ == "__main__":
    unittest.main()
