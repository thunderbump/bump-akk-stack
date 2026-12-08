"""Offline controls for the shared application-layer transcript (central-92xq).

A compressed, CRC-carrying session (native) and a plain one (Rust) that carry
the same application packets must produce the same app rows.
"""

import json
import struct
import tempfile
import sys
import unittest
import zlib
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import transcript  # noqa: E402

ZONE, LOGIN, CLIENT = 7001, 5999, 40000
PORTS = {ZONE: "zone", LOGIN: "login"}


def response(crc: int, passes=(0, 0)) -> bytes:
    return b"\x00\x02" + struct.pack(">II", 1, 2) + bytes([crc, *passes]) + struct.pack(">I", 512)


def app(opcode: int, body: bytes) -> bytes:
    return struct.pack("<H", opcode) + body


def reliable(seq: int, data: bytes) -> bytes:
    return b"\x00\x09" + struct.pack(">H", seq) + data


def native(packet: bytes) -> bytes:
    """Compression pass then a 2-byte CRC, as native daybreak sends them."""
    offset = 2 if packet[:1] == b"\x00" else 1
    body = packet[offset:]
    body = b"\x5a" + zlib.compress(body) if len(body) > 30 else b"\xa5" + body
    return packet[:offset] + body + b"\xbe\xef"


def session(encode, packets):
    rows = [(0.0, CLIENT, ZONE, b"\x00\x01" + bytes(12))]
    rows.append((0.01, ZONE, CLIENT, response(2, (1, 0)) if encode else response(0)))
    for i, (src, dst, packet) in enumerate(packets):
        rows.append((0.1 + i / 100, src, dst, native(packet) if encode else packet))
    return rows


SPAWN = app(0x5089, bytes(range(200)) * 2)
UPDATE = app(0x7dfc, bytes(24))
PACKETS = [
    (ZONE, CLIENT, reliable(0, SPAWN)),
    (ZONE, CLIENT, reliable(0, SPAWN)),  # retransmission: kept once
    (ZONE, CLIENT, reliable(1, b"\x00\x19" + bytes([len(UPDATE)]) + UPDATE + bytes([3]) + app(0x37b1, b"\x02")[:3])),
    (CLIENT, ZONE, app(0x109d, b"\x01\x00\x00\x00")),
    (CLIENT, ZONE, b"\x00\x15\x00\x01"),
]


def app_rows(rows):
    return [{k: r[k] for k in ("stream", "dir", "reliable", "seq", "opcode", "len", "body")}
            for r in rows if r["layer"] == "app"]


class TranscriptTest(unittest.TestCase):
    def test_native_and_plain_sessions_give_the_same_app_rows(self):
        plain = transcript.decode(session(False, PACKETS), PORTS)
        encoded = transcript.decode(session(True, PACKETS), PORTS)
        self.assertEqual(app_rows(plain), app_rows(encoded))
        self.assertEqual([r["opcode"] for r in app_rows(plain)], ["0x5089", "0x7dfc", "0x37b1", "0x109d"])
        self.assertEqual(app_rows(plain)[0]["len"], 400)
        self.assertIn("ack", [r.get("kind") for r in plain])
        self.assertFalse([r for r in encoded if r["layer"] == "undecoded"])

    def test_fragments_are_assembled_in_sequence_order(self):
        whole = app(0x1234, bytes(range(250)))
        first = struct.pack(">I", len(whole)) + whole[:100]
        packets = [(ZONE, CLIENT, b"\x00\x0d" + struct.pack(">H", 6) + whole[100:]),
                   (ZONE, CLIENT, b"\x00\x0d" + struct.pack(">H", 5) + first)]
        rows = app_rows(transcript.decode(session(True, packets), PORTS))
        self.assertEqual(rows, [{"stream": "zone", "dir": "s2c", "reliable": True, "seq": 5,
                                 "opcode": "0x1234", "len": 250, "body": bytes(range(250)).hex()}])

    def test_copies_count_reliable_retries_and_maximum_over_fragment_pieces(self):
        whole = app(0x1234, b"body")
        first = b"\x00\x0d\x00\x01" + struct.pack(">I", len(whole)) + whole[:2]
        last = b"\x00\x0d\x00\x02" + whole[2:]
        packets = [reliable(0, UPDATE)] * 2 + [last] * 3 + [first] * 2 + [reliable(3, UPDATE)]
        datagrams = session(False, [(ZONE, CLIENT, p) for p in packets])
        rows = transcript.decode(datagrams, PORTS, copies=True)
        self.assertEqual([(r["seq"], r.get("copies")) for r in rows if r["layer"] == "app"],
                         [(0, 2), (1, 3), (3, None)])
        # Without the raw switch the rows are as they were before it: the same rows, no copies key.
        plain = transcript.decode(datagrams, PORTS)
        self.assertEqual(plain, [{k: v for k, v in r.items() if k != "copies"} for r in rows])
        self.assertFalse(any("copies" in r for r in plain))

    def test_the_raw_dump_keeps_every_datagram_in_capture_order_unredacted(self):
        login = reliable(0, app(0x0002, b"secret-bytes"))
        lines = transcript.raw_lines([(0.1234567, CLIENT, LOGIN, login), (0.2, LOGIN, CLIENT, b"\x00\x15")])
        self.assertEqual([json.loads(line) for line in lines.splitlines()],
                         [{"t": 0.123457, "src": CLIENT, "dst": LOGIN, "payload": login.hex()},
                          {"t": 0.2, "src": LOGIN, "dst": CLIENT, "payload": "0015"}])

    def test_login_bodies_are_redacted(self):
        rows = [(0.0, CLIENT, LOGIN, b"\x00\x01" + bytes(12)), (0.01, LOGIN, CLIENT, response(0)),
                (0.1, CLIENT, LOGIN, reliable(0, app(0x0002, b"secret-bytes")))]
        row = [r for r in transcript.decode(rows, PORTS) if r["layer"] == "app"][0]
        self.assertEqual((row["body"], row["redacted"], row["len"], row["opcode"]), (None, True, 12, "0x0002"))

    def test_each_world_sessions_first_client_packet_is_redacted(self):
        world = 9000
        rows = []
        for i, client in enumerate((40001, 40002)):  # first entry and relog
            rows += [(i, client, world, b"\x00\x01" + bytes(12)), (i + .01, world, client, response(0)),
                     (i + .1, client, world, reliable(0, app(0x7a09, b"session-key"))),
                     (i + .2, client, world, reliable(1, app(0x7a0a, b"plain")))]
        app_rows = [r for r in transcript.decode(rows, {world: "world"}) if r["layer"] == "app"]
        self.assertEqual([r.get("redacted", False) for r in app_rows], [True, False, True, False])

    def request(self, code: int) -> bytes:
        return b"\x00\x01" + struct.pack(">II", 3, code) + bytes(4)

    def test_a_retried_request_keeps_the_session_and_a_new_code_starts_one(self):
        rows = [(0.0, CLIENT, ZONE, self.request(7)), (0.01, ZONE, CLIENT, response(0)),
                (0.1, ZONE, CLIENT, reliable(0, app(0x1111, b"a"))),
                (0.2, CLIENT, ZONE, self.request(7)),  # retry: same code
                (0.3, ZONE, CLIENT, reliable(1, app(0x2222, b"b"))),
                (1.0, CLIENT, ZONE, self.request(8)), (1.01, ZONE, CLIENT, response(0)),  # reused port, new session
                (1.1, ZONE, CLIENT, reliable(0, app(0x3333, b"c")))]
        self.assertEqual([r["opcode"] for r in app_rows(transcript.decode(rows, PORTS))],
                         ["0x1111", "0x2222", "0x3333"])

    def test_an_unencoded_packet_that_looks_compressed_is_parsed_as_is(self):
        # The client's OP_SessionDisconnect at logout is unencoded; a connect code starting 0x5a looked compressed.
        code = bytes([0x5a, 1, 2, 3])
        rows = [(0.0, CLIENT, ZONE, b"\x00\x01" + struct.pack(">I", 3) + code + bytes(4)),
                (0.01, ZONE, CLIENT, response(2, (1, 0)))]
        disconnect = (1.0, CLIENT, ZONE, b"\x00\x05" + code + b"\xbe\xef")
        decoded = transcript.decode(rows + [disconnect], PORTS)
        self.assertFalse([r for r in decoded if r["layer"] == "undecoded"])
        self.assertEqual([r["framing"] for r in decoded if r.get("kind") == "session_disconnect"], [[]])
        self.assertIn("session_disconnect", [r.get("kind") for r in decoded])
        # A disconnect with another code, or any other packet whose 0x5a body will not inflate, stays undecoded.
        for bad in ((1.0, CLIENT, ZONE, b"\x00\x05" + bytes([0x5a, 9, 9, 9]) + b"\xbe\xef"),
                    (1.0, ZONE, CLIENT, b"\x00\x09\x5a\x00\x01\x02\x03\xbe\xef")):
            self.assertTrue([r for r in transcript.decode(rows + [bad], PORTS) if r["layer"] == "undecoded"], bad)

    def test_a_bare_application_combined_packet_is_decoded(self):
        bundle = b"\x00\x19" + bytes([3]) + app(0x4444, b"x") + bytes([3]) + app(0x5555, b"y")
        rows = session(True, [(ZONE, CLIENT, bundle)])
        self.assertEqual([r["opcode"] for r in app_rows(transcript.decode(rows, PORTS))], ["0x4444", "0x5555"])


if __name__ == "__main__":
    unittest.main()


import compare  # noqa: E402


def row(op, body, t, reliable=True, stream="zone", direction="s2c"):
    return {"layer": "app", "t": t, "stream": stream, "dir": direction, "reliable": reliable, "seq": None,
            "opcode": op, "len": len(body) // 2, "body": body}


def self_spawn(heading=0, name=b"Clientab", *, x=0, stream="zone"):
    body = bytearray(422 + len(name))
    body[:len(name)] = name
    body[len(name) + 24] = 1  # one body type in the RoF2 spawn
    struct.pack_into("<I", body, 347 + len(name), (heading << 19) | (x * 8 & 0x7ffff))
    return row(compare.ZONE_ENTRY, body.hex(), 0.1, stream=stream)


class CompareTest(unittest.TestCase):
    """central-yzof.2: native versus Rust under the central-yzof rules."""

    native = [row("0x0001", "aabbcc", 0.1), row("0x0002", "0011", 0.2), row("0x0003", "ff", 0.3)]
    native_b = [row("0x0001", "aaffcc", 0.1), row("0x0002", "0011", 0.2), row("0x0003", "ff", 0.3)]
    rust = [row("0x0001", "aa00cc", 0.1), row("0x0002", "0099", 0.2), row("0x0004", "ee", 0.3)]
    def rows(self):
        base = {"phases": ["entry"], "group": "zone/s2c/reliable", "reason": "test", "native_ref": None,
                "way_back": "send it", "bead": None}
        return [{**base, "opcode": "0x0002", "kind": "bytes", "bytes": [[1, 1]], "rule": "deliberate"},
                {**base, "opcode": "0x0003", "kind": "missing", "rule": "deliberate"},
                {**base, "opcode": "0x0004", "kind": "extra", "rule": "ignored"}]

    def run_compare(self, rows, rust=None, mode="default"):
        return compare.compare(compare.phases(self.native), compare.phases(rust or self.rust),
                               [compare.phases(self.native_b)], compare.check_rows(rows), mode=mode)

    def test_listed_differences_pass_and_noise_bytes_are_not_compared(self):
        report = self.run_compare(self.rows())
        self.assertTrue(report["passed"], report)
        # Byte 1 of 0x0001 differs between the two native runs: noise, never a difference.
        self.assertFalse([d for d in report["differences"] if d["opcode"] == "0x0001"])

    def test_modes_scope_missing_and_bytes_and_keep_file_row_numbers(self):
        byte, missing, extra = self.rows()
        rows = [dict(byte, modes=["death", "merchant"]), dict(missing, modes=["merchant"]), extra,
                dict(extra, opcode="unused")]
        for mode, expected in [("merchant", [0, 1, 2]), ("death", [0, None, 2]), ("default", [None, None, 2])]:
            with self.subTest(mode=mode):
                report = self.run_compare(rows, mode=mode)
                self.assertEqual(report["unused_rows"], [3])
                self.assertEqual(report["passed"], mode == "merchant")
                by_opcode = {d["opcode"]: (d["row"], d["verdict"]) for d in report["differences"]}
                for rule, index in zip((byte, missing, extra), expected):
                    verdict = rule["rule"] if index is not None else "UNLISTED"
                    self.assertEqual(by_opcode[rule["opcode"]], (index, verdict))

    def test_modes_must_list_known_stock_modes(self):
        for modes in (None, "merchant", [], ["merchant", "relog"], [42], [["default"]]):
            with self.subTest(modes=modes), self.assertRaisesRegex(ValueError, "row 0: modes"):
                compare.check_rows([dict(self.rows()[0], modes=modes)])

    def test_deleting_a_row_fails(self):
        for i in range(3):
            rows = self.rows()
            del rows[i]
            self.assertFalse(self.run_compare(rows)["passed"], i)

    def test_an_injected_difference_fails(self):
        rust = list(self.rust) + [row("0x0005", "01", 0.4)]
        report = self.run_compare(self.rows(), rust)
        self.assertEqual([d["opcode"] for d in report["differences"] if d["verdict"] == "UNLISTED"], ["0x0005"])
        rust = [row("0x0001", "aa00cd", 0.1)] + self.rust[1:]  # a byte outside the noise floor
        self.assertFalse(self.run_compare(self.rows(), rust)["passed"])

    def test_bytes_match_row_by_row(self):
        # The Rust owner's request: one packet with a deliberate part and an ignored part (char-select).
        native = [row("0x00d2", "0000000000", 0.1)]
        rust = [row("0x00d2", "0100000102", 0.1)]
        base = {"phases": ["entry"], "group": "zone/s2c/reliable", "opcode": "0x00d2", "kind": "bytes",
                "reason": "test", "way_back": "port it"}
        rows = [{**base, "bytes": [[0, 0]], "rule": "deliberate"}, {**base, "bytes": [[3, 4]], "rule": "ignored"}]
        report = compare.compare(compare.phases(native), compare.phases(rust), [compare.phases(native)], rows)
        self.assertTrue(report["passed"], report)
        self.assertEqual(sorted(d["verdict"] for d in report["differences"]), ["deliberate", "ignored"])
        self.assertFalse(compare.compare(compare.phases(native), compare.phases(rust), [compare.phases(native)], rows[:1])["passed"])  # 3-4 unlisted
        overlap = rows + [{**base, "bytes": [[4, 4]], "rule": "ignored"}]
        report = compare.compare(compare.phases(native), compare.phases(rust), [compare.phases(native)], overlap)
        self.assertIn("AMBIGUOUS", [d["verdict"] for d in report["differences"]])
        self.assertFalse(report["passed"])

    def test_bytes_rows_cannot_be_ranges(self):  # central-smhg
        row_ = {"phases": ["entry"], "group": "zone/s2c/reliable", "opcode": "0x00d2", "kind": "bytes",
                "bytes": [[0, 0]], "rule": "range", "range": [0, 0], "reason": "test"}
        with self.assertRaises(ValueError):
            compare.check_rows([row_])

    def test_spawn_names_one_native_run_lacks_are_noise(self):  # central-ztu9
        def spawn(name):
            return row("0x5089", (name + b"\x00" + struct.pack("<I", 1) + bytes(270)).hex(), 0.1)
        native = [spawn(b"Clientab"), spawn(b"a_moth000")]
        native_b = [spawn(b"Clientab")]  # a chance spawn native sent only once
        rust = [spawn(b"Clientab")]
        self.assertEqual(compare.differences(compare.phases(native), compare.phases(rust), [compare.phases(native_b)]), [])
        self.assertIn(("missing", "a_moth"),  # both native runs send it: a real difference
                      [(d["kind"], d.get("spawn")) for d in compare.differences(compare.phases(native), compare.phases(rust), [compare.phases(native)])])

    def test_rust_only_name_when_the_baseline_lacks_a_spawn_opcode(self):
        usual = row("0x0001", "00", 0)
        def spawn(name):
            return row("0x6097", (name + bytes(276)).hex(), 1)
        native = compare.phases([usual])
        chance = compare.phases([usual, spawn(b"a_moth000")])
        self.assertEqual(compare.differences(native, chance, [chance]), [])
        rust = compare.phases([usual, spawn(b"a_bat000")])
        self.assertEqual([(d["kind"], d.get("spawn")) for d in compare.differences(native, rust, [chance])],
                         [("extra", "a_bat")])

    def test_range_rule_checks_the_rust_value(self):
        rust = self.rust + [row("0x0002", "0099", 0.25)]  # Rust sends 0x0002 twice, native once
        rows = self.rows() + [{"phases": ["entry"], "group": "zone/s2c/reliable", "opcode": "0x0002",
                               "kind": "count", "rule": "range", "range": [1, 2], "reason": "test"}]
        self.assertTrue(self.run_compare(rows, rust)["passed"])
        rows[-1]["range"] = [1, 1]
        self.assertFalse(self.run_compare(rows, rust)["passed"])

    def test_bad_rows_and_failed_outcome(self):
        bad = self.rows()
        del bad[0]["way_back"]
        with self.assertRaises(ValueError):
            compare.check_rows(bad)
    def test_repeated_packets_keep_their_order(self):
        native = [row("0x0001", "00", 0.1), row("0x0002", "00", 0.2), row("0x0001", "00", 0.3), row("0x0002", "00", 0.4)]
        rust = [row("0x0001", "00", 0.1), row("0x0002", "00", 0.2), row("0x0002", "00", 0.3), row("0x0001", "00", 0.4)]
        kinds = [d["kind"] for d in compare.differences(compare.phases(native), compare.phases(rust), [compare.phases(native)])]
        self.assertEqual(kinds, ["order"])

    def test_create_order_can_vary_between_native_references(self):
        wear = row("0x7994", "", 0.1, stream="world", direction="c2s")
        approve = row("0x56a2", "", 0.2, stream="world", direction="c2s")
        first = compare.phases([wear, approve, wear])
        second = compare.phases([wear, wear, approve])
        self.assertEqual(compare.differences(first, second, [second]), [])

    def test_spawns_pair_by_name_and_ignore_ids(self):
        def spawn(name, entity, filler):
            body = name + b"\x00" + struct.pack("<I", entity) + bytes([filler]) * 270
            return row("0x5089", body.hex(), 0.1)
        native = [spawn(b"rat001", 3, 1), spawn(b"rat000", 2, 0)]
        rust = [spawn(b"rat000", 9, 0), spawn(b"rat001", 8, 1)]  # other order, other IDs
        self.assertEqual(compare.differences(compare.phases(native), compare.phases(rust), [compare.phases(native)]), [])
        rust[0] = spawn(b"rat000", 9, 5)
        self.assertEqual([d["kind"] for d in compare.differences(compare.phases(native), compare.phases(rust), [compare.phases(native)])], ["bytes"])
        # A renamed spawn is a difference of its own, not a silent skip (review of PR 62).
        client = [row("0x5089", (b"\x00" * 4 + b"Clientab").hex(), 0.1, direction="c2s")]
        changed = [row("0x5089", (b"\x00" * 4 + b"Clientac").hex(), 0.1, direction="c2s")]
        self.assertEqual([d["kind"] for d in compare.differences(compare.phases(client), compare.phases(changed), [compare.phases(client)])], ["bytes"])  # not masked
        renamed = [spawn(b"rat000", 9, 0), spawn(b"rot001", 8, 1)]
        found = {(d["kind"], d.get("spawn")) for d in compare.differences(compare.phases(native), compare.phases(renamed), [compare.phases(native)])}
        self.assertEqual(found, {("missing", "rat"), ("extra", "rot")})  # names without the 3-digit suffix

    def test_spawn_rows_select_by_spawn(self):
        # The Rust owner's request after PR 27 review: a byte listed for the rats must not cover the player.
        def spawn(name, filler):
            body = name + b"\x00" + struct.pack("<I", 1) + bytes([filler]) * 270
            return row("0x5089", body.hex(), 0.1)
        native = [spawn(b"Clientab", 0), spawn(b"a_large_rat000", 0)]
        rust = [spawn(b"Clientab", 0), spawn(b"a_large_rat000", 7)]
        diffs = compare.differences(compare.phases(native), compare.phases(rust), [compare.phases(native)])
        self.assertEqual([(d["kind"], d.get("spawn")) for d in diffs], [("bytes", "a_large_rat")])
        rat_row = {"phases": ["entry"], "group": "zone/s2c/reliable", "opcode": "0x5089", "kind": "bytes",
                   "spawn": "a_large_rat", "bytes": [[0, 400]], "rule": "ignored", "reason": "test"}
        self.assertIsNotNone(compare.covering(diffs[0], [rat_row]))
        rust[0] = spawn(b"Clientab", 9)  # the player's packet changes at the same offsets
        player = [d for d in compare.differences(compare.phases(native), compare.phases(rust), [compare.phases(native)]) if d.get("spawn") == "Clientab"]
        self.assertIsNone(compare.covering(player[0], [rat_row]))
        generic = {k: v for k, v in rat_row.items() if k != "spawn"}  # no selector: every packet of the opcode
        self.assertIsNotNone(compare.covering(player[0], [generic]))

    def test_native_count_range(self):
        native = [row("0x0001", "00", 0.1)]
        native_b = [row("0x0001", "00", 0.1), row("0x0001", "00", 0.2)]
        self.assertEqual(compare.differences(compare.phases(native), compare.phases(native_b), [compare.phases(native_b)]), [])  # within native's 1-2
        three = native_b + [row("0x0001", "00", 0.3)]
        self.assertEqual([d["kind"] for d in compare.differences(compare.phases(native), compare.phases(three), [compare.phases(native_b)])], ["count"])

    def test_three_native_runs_widen_count_and_byte_floor(self):
        native = compare.phases([row("0x0001", "010203", 1)])
        b = compare.phases([row("0x0001", "040203", 1)] * 2)
        c = compare.phases([row("0x0001", "010503", 1)] * 3)
        rust = compare.phases([row("0x0001", "090903", 1)] * 3)
        self.assertEqual(compare.differences(native, rust, [b, c]), [])
        self.assertTrue(compare.differences(native, rust, [b]))

    def test_second_copy_and_chance_spawn_use_the_references_that_sent_them(self):
        def packets(second=None):
            rows = [row("0x0001", "0000", 1)]
            if second:
                rows += [row("0x0001", second, 2),
                         row("0x6097", (b"rat000" + bytes(5)).hex() + second, 3)]
            return compare.phases(rows)
        diffs = compare.differences(packets(), packets("ffff"), [packets("0000"), packets("ff00")])
        self.assertEqual([(d["opcode"], d.get("spawn"), d["bytes"]) for d in diffs],
                         [("0x0001", None, [[1, 1]]), ("0x6097", "rat", [[12, 12]])])

    def test_stock_phases(self):
        def request(stream, t):
            return dict(layer="session", kind="session_request", stream=stream, t=t)
        ready = row(compare.READY, "", 2, direction="c2s")
        camp = row(compare.CAMP, "", 4, direction="c2s")
        world = row("0x1234", "", 6, stream="world")
        second = row("0x5678", "", 8, stream="login")
        rows = [ready, camp, request("world", 5), world, request("login", 7), second, request("zone", 8.5), ready, camp]
        self.assertEqual(compare.phases(rows, True, 6.5), {
            "entry": [ready], "gameplay": [camp, world, camp], "relog": [second, ready]})
        self.assertEqual(compare.phases(rows, True)["relog"], [world, second, ready])
        self.assertEqual(compare.phases(rows)["relog"], [])

    def test_hills_hunt_splits_at_the_hills_camp(self):
        world = row("0x1234", "", 6, stream="world")
        login = row("0x5678", "", 8, stream="login")
        ready = row(compare.READY, "", 2, direction="c2s", stream="qeytoqrg")
        camp = row(compare.CAMP, "", 4, direction="c2s", stream="qeytoqrg")
        def connect(stream, t):
            return dict(layer="session", kind="session_request", stream=stream, t=t)
        rows = [ready, camp, connect("world", 5), world, connect("login", 7), login,
                connect("qeytoqrg", 9), ready, camp]
        self.assertEqual(compare.phases(rows, True)["relog"], [world, login, ready])
        self.assertEqual(compare.phases(rows, True, 6.5)["relog"], [login, ready])
        self.assertEqual(compare.stock_mode(dict(zoning=True, restart=True)), "zoning-restart")
        self.assertEqual(compare.stock_mode(dict(zoning=True, relog=True)), "zoning-relog")

    def test_one_round_clips_run_and_reference_before_the_next_world_login(self):
        def request(t, stream, port):
            return dict(layer="session", t=t, stream=stream, kind="session_request", dir="c2s", client=port)
        def app(t, op, stream, port, body=""):
            return dict(row(op, body, t, stream=stream, direction="c2s"), crc="ok", client=port)
        name = (bytes(4) + b"Clientab" + bytes(1)).hex()
        rows = [dict(app(0, "seed", "zone", 999), crc=None),
                request(1, "world", 10), app(2, "world1", "world", 10),
                request(3, "zone", 11), app(4, compare.ZONE_ENTRY, "zone", 11, name),
                app(5, compare.READY, "zone", 11), app(6, compare.CAMP, "zone", 11),
                request(7, "world", 12), app(8, "world2", "world", 12),
                request(9, "zone", 13), app(10, compare.ZONE_ENTRY, "zone", 13, name),
                app(11, compare.READY, "zone", 13), app(12, compare.CAMP, "zone", 13)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "transcript.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))
            one = compare.stock_phases(path, False, False, reference=True)
            self.assertEqual([r["opcode"] for r in one["entry"]], ["world1", compare.ZONE_ENTRY, compare.READY])
            self.assertEqual([r["opcode"] for r in one["gameplay"]], [compare.CAMP])
            self.assertEqual(one["relog"], [])
            two = compare.stock_phases(path, True, False)
            self.assertEqual([r["opcode"] for r in two["relog"]], ["world2", compare.ZONE_ENTRY, compare.READY])
            with self.assertRaisesRegex(ValueError, "different rounds"):
                compare.stock_phases(path, False, False)
            with self.assertRaisesRegex(ValueError, "restart mark"):
                compare.stock_phases(path, True, True)

            quit_rows = rows[:9] + [request(9, "login", 14), app(10, "quit", "login", 14)]
            path.write_text("".join(json.dumps(r) + "\n" for r in quit_rows))
            self.assertEqual(compare.stock_phases(path, False, False), one)

    def test_compare_step_modes_and_reference_manifests(self):
        entry, ready, camp = compare.ZONE_ENTRY, compare.READY, compare.CAMP
        cases = {
            "create": (
                [("world", ["create", "new_list"]), ("zone", [entry, ready, camp]),
                 ("world", ["after_camp"]), ("login", ["quit"])],
                {"entry": ["create", "new_list", entry, ready], "gameplay": [camp, "after_camp", "quit"], "relog": []}),
            "death": (
                [("zone", [entry, ready]), ("world", ["to_hills"]), ("qeytoqrg", [entry, ready, "death", "to_bind"]),
                 ("world", ["bind_world"]), ("zone", [entry, "bind_profile", ready]),
                 ("world", ["return_to_hills"]), ("qeytoqrg", [entry, "corpse", ready, camp])],
                {"entry": [entry, ready, "to_hills", entry, ready, "bind_world", entry, "bind_profile", ready,
                           "return_to_hills", entry, "corpse", ready], "gameplay": ["death", "to_bind", camp], "relog": []}),
            "merchant": (
                [("zone", [entry, ready, "sell", "buy", camp]), ("world", ["select"]),
                 ("zone", [entry, "inventory", ready, camp])],
                {"entry": [entry, ready], "gameplay": ["sell", "buy", camp, camp], "relog": ["select", entry, "inventory", ready]})
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "output/evidence/transcript.jsonl"
            path.parent.mkdir(parents=True)
            rules = root / "differences.json"
            rules.write_text("[]")
            for mode, (sessions, expected) in cases.items():
                with self.subTest(mode=mode):
                    character = b"Arelan" if mode == "create" else b"Clientab"
                    rows = []
                    for port, (stream, ops) in enumerate(sessions):
                        rows.append(dict(layer="session", t=len(rows), stream=stream, kind="session_request",
                                         dir="c2s", client=port))
                        for op in ops:
                            body = (bytes(4) + character + bytes(1)).hex() if op == entry else ""
                            rows.append(dict(row(op, body, len(rows), stream=stream, direction="c2s"),
                                             crc="ok", client=port))
                    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
                    got = compare.stock_phases(path, mode == "merchant", False, mode=mode)
                    self.assertEqual({phase: [r["opcode"] for r in rs] for phase, rs in got.items()}, expected)
                    (root / "stock-result.json").write_text(json.dumps({
                        "hold_run": tmp, "server": "rust", "status": "PASS", "clients": 1, "relog": False, mode: True}))
                    refs = root / f"references-{mode}"
                    manifest = {"stock_mode": mode, "server_kind": "native", "status": "PASS"}
                    for ref in (refs / "a", refs / "b"):
                        ref.mkdir(parents=True)
                        (ref / "transcript.jsonl").symlink_to(path)
                        (ref / "manifest.json").write_text(json.dumps(manifest))
                    args = SimpleNamespace(rust=root, differences=rules, references=refs, output=None, emit=None, opcodes=None)
                    with redirect_stdout(StringIO()) as output:
                        self.assertEqual(compare.command_compare(args), 0, output.getvalue())
                        for other in (None, "default", mode + "-relog"):
                            (refs / "b/manifest.json").write_text(json.dumps(dict(manifest, stock_mode=other)))
                            self.assertEqual(compare.command_compare(args), 2, other)
                            self.assertIn(f"need a passing native reference for {mode}", output.getvalue().splitlines()[-1])

    def test_death_shifted_bind_return_fails(self):
        hills = self_spawn(stream="qeytoqrg", x=-956)
        entries = [self_spawn(x=-625), hills, self_spawn(x=-625), self_spawn(stream="qeytoqrg", x=-625)]
        shifted = entries.copy()
        shifted[2] = self_spawn(x=-525)
        native = compare.phases(entries, death=True)
        report = compare.compare(native, compare.phases(shifted, death=True), [native], [])
        self.assertFalse(report["passed"])
        self.assertEqual(report["differences"], [])
        self.assertEqual(len(report["outcome_problems"]), 1)
        self.assertIn("zone visit 2", report["outcome_problems"][0])

    def test_heading_is_circular(self):
        # Sol, PR 62 round 3: 4095 and 0 are one tick apart, and a one-tick native spread is not 4095.
        native, rust = [self_spawn(4095)], [self_spawn(0)]
        self.assertEqual(compare.gameplay(compare.phases(native), compare.phases(rust), [compare.phases(native)]), [])
        native_b, far = [self_spawn(0)], [self_spawn(1536)]
        self.assertTrue(compare.gameplay(compare.phases(native), compare.phases(far), [compare.phases(native_b)]))
        self.assertEqual(compare.gameplay({"entry": native, "relog": native},
                                          {"entry": native, "relog": far}, []), [])
        created = compare.phases([self_spawn(0, b"Arelan")])
        nearby = compare.phases([self_spawn(1, b"Arelan")])
        far = compare.phases([self_spawn(100, b"Arelan")])
        self.assertTrue(compare.compare(created, nearby, [created], [], "Arelan")["passed"])
        self.assertTrue(compare.compare(created, far, [created], [], "Arelan")["outcome_problems"])

def native_crc(data: bytes, key: int) -> int:
    """common/net/crc32.cpp Crc32(data, size, key), ported loop for loop (table built from the reflected polynomial)."""
    table = []
    for n in range(256):
        c = n
        for _ in range(8):
            c = (c >> 1) ^ 0xEDB88320 if c & 1 else c >> 1
        table.append(c)
    crc = 0xffffffff
    for byte in [(key >> (i * 8)) & 0xff for i in range(4)] + list(data):
        crc = (crc >> 8) ^ table[(crc ^ byte) & 0xff]
    return ~crc & 0xffffffff


class FramingAndCrcTest(unittest.TestCase):
    KEY = 0x12345678

    def signed(self, packet: bytes) -> bytes:
        return packet + struct.pack(">H", native_crc(packet, self.KEY) & 0xffff)

    def rows(self, packets):
        head = [(0.0, CLIENT, ZONE, b"\x00\x01" + bytes(12)),
                (0.01, ZONE, CLIENT, b"\x00\x02" + struct.pack(">II", 1, self.KEY) + bytes([2, 1, 0])
                 + struct.pack(">I", 512))]
        return transcript.decode(head + [(0.1 + i / 100, s, d, p) for i, (s, d, p) in enumerate(packets)], PORTS)

    def test_crc_is_checked_with_the_encode_key(self):
        good = self.signed(b"\x00\x09\xa5\x00\x00" + app(0x1111, b"a"))
        bad = good[:-1] + bytes([good[-1] ^ 1])
        rows = [r for r in self.rows([(ZONE, CLIENT, good), (CLIENT, ZONE, bad)]) if r["layer"] == "app"]
        self.assertEqual([(r["opcode"], r["crc"]) for r in rows], [("0x1111", "ok"), ("0x1111", "bad")])

    def test_framing_names_each_layer(self):
        inner = reliable(0, b"\x00\x19" + bytes([3]) + app(0x2222, b"b") + bytes([3]) + app(0x3333, b"c"))
        combined = b"\x00\x03" + bytes([len(inner)]) + inner + bytes([4]) + b"\x00\x15\x00\x00"
        body = zlib.compress(combined[2:])
        packets = [(ZONE, CLIENT, self.signed(b"\x00\x03\x5a" + body)),
                   (CLIENT, ZONE, self.signed(b"\x44\xa5\x44d"))]  # raw app data: the flag follows byte 0
        rows = self.rows(packets)
        app_framing = [(r["opcode"], r["framing"], r["crc"]) for r in rows if r["layer"] == "app"]
        self.assertEqual(app_framing, [
            ("0x2222", ["zlib", "combined", "reliable", "app_combined"], "ok"),
            ("0x3333", ["zlib", "combined", "reliable", "app_combined"], "ok"),
            ("0x4444", ["uncompressed"], "ok")])
        ack = [r for r in rows if r.get("kind") == "ack"][0]
        self.assertEqual((ack["framing"], ack["crc"]), (["zlib", "combined"], "ok"))

    def test_a_fragment_with_a_bad_piece_is_bad(self):
        whole = app(0x5555, bytes(range(60)))
        first = self.signed(b"\x00\x0d\xa5\x00\x00" + struct.pack(">I", len(whole)) + whole[:30])
        second = self.signed(b"\x00\x0d\xa5\x00\x01" + whole[30:])
        rows = [r for r in self.rows([(ZONE, CLIENT, first), (ZONE, CLIENT, second[:-1] + b"\x00")])
                if r["layer"] == "app"]
        self.assertEqual([(r["opcode"], r["len"], r["crc"], r["fragments"], r["framing"]) for r in rows],
                         [("0x5555", 60, "bad", 2, ["uncompressed", "fragment"])])

    def test_undecoded_rows_keep_their_bytes_and_framing(self):
        broken = self.signed(b"\x00\x09\x5a" + b"not zlib")
        rows = [r for r in self.rows([(ZONE, CLIENT, broken)]) if r["layer"] == "undecoded"]
        self.assertEqual([(r["payload"], r["framing"], r["crc"], r["client"]) for r in rows],
                         [(broken.hex(), ["zlib"], "ok", CLIENT)])
        login = [(0.0, CLIENT, LOGIN, b"\x00\x01" + bytes(12)), (0.01, LOGIN, CLIENT, response(0, (4, 0))),
                 (0.1, CLIENT, LOGIN, reliable(0, b"secret"))]
        row = [r for r in transcript.decode(login, PORTS) if r["layer"] == "undecoded"][0]
        self.assertEqual((row["payload"], row["redacted"]), (None, True))

    def test_an_incomplete_fragment_is_one_undecoded_row(self):
        piece = self.signed(b"\x00\x0d\xa5\x00\x07" + struct.pack(">I", 100) + b"partial")
        rows = [r for r in self.rows([(ZONE, CLIENT, piece)]) if r["layer"] in ("app", "undecoded")]
        self.assertEqual([(r["layer"], r["reason"], r["payload"], r["framing"], r["crc"]) for r in rows],
                         [("undecoded", "incomplete fragment", b"partial".hex(), ["uncompressed", "fragment"], "ok")])

    def test_a_server_out_of_session_reply_has_no_crc(self):
        reply = b"\x00\x1d\x00\x00\x00\x01"
        row = [r for r in self.rows([(ZONE, CLIENT, reply)]) if r["layer"] == "session"][-1]
        self.assertEqual((row["kind"], row["len"], row["crc"]), ("out_of_session", 6, None))

    def test_a_missing_piece_never_splices_two_fragments(self):
        def piece(seq, data):
            return (ZONE, CLIENT, self.signed(b"\x00\x0d\xa5" + struct.pack(">H", seq) + data))
        a, b = app(0x1111, bytes(20)), app(0x2222, bytes(20))
        packets = [piece(7, struct.pack(">I", len(a)) + a[:10]),  # seq 8 (a's rest) never captured
                   piece(9, struct.pack(">I", len(b)) + b[:10]), piece(10, b[10:])]
        rows = [r for r in self.rows(packets) if r["layer"] in ("app", "undecoded")]
        self.assertEqual([(r["layer"], r.get("reason")) for r in rows],
                         [("undecoded", "incomplete fragment"), ("undecoded", "fragment after a gap"),
                          ("undecoded", "fragment after a gap")])

    def test_a_tail_after_a_gap_is_never_read_as_a_first_piece(self):
        def piece(seq, data):
            return (ZONE, CLIENT, self.signed(b"\x00\x0d\xa5" + struct.pack(">H", seq) + data))
        a, b = app(0x1111, bytes(30)), app(0x2222, bytes(20))
        packets = [piece(7, struct.pack(">I", len(a)) + a[:10]),  # seq 8, a's middle, never captured
                   piece(9, b"\x00\x00\x00\x14" + a[24:]),  # a's tail, which reads like a length of 20
                   piece(10, struct.pack(">I", len(b)) + b[:10]), piece(11, b[10:]),
                   (ZONE, CLIENT, self.signed(b"\x00\x09\xa5\x00\x0c" + app(0x3333, b"c")))]
        rows = [r for r in self.rows(packets) if r["layer"] in ("app", "undecoded")]
        self.assertEqual([(r["layer"], r.get("opcode"), r.get("reason")) for r in rows],
                         [("undecoded", None, "incomplete fragment")] + [("undecoded", None, "fragment after a gap")] * 3
                         + [("app", "0x3333", None)])
