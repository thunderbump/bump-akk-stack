"""Offline controls for both wire evidence sources (central-c7sl).

A deliberately wrong server reply must fail the journey's wire checks whether
the evidence comes from the external observer's decode or from the client's
packet API, and a duplicated hit must not be counted twice.
"""

import struct
import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import checks  # noqa: E402
import guest  # noqa: E402
import observer  # noqa: E402
import wire  # noqa: E402
from servertrace import Trace  # noqa: E402

ZONE = 7000
PEER = 40000
CHARACTER = "Clientab"


BODY = {"OP_CLIENT_UPDATE": 24, "OP_TARGET_COMMAND": 4, "OP_DAMAGE": 30, "OP_MOB_HEALTH": 3,
        "OP_ZONE_ENTRY": 430, "OP_DELETE_SPAWN": 5}


def api_row(n, name, fields, wire_seq, *, ack=None, direction="in", reliable=True, at_ms=1000, body=None,
            payload_hex=None):
    """A packet-trace row shaped as bump-eqoxide 9623e8a returns it (len includes the opcode)."""
    ack = wire_seq if ack is None else ack
    if body is None:
        body = len(fields["name"].encode()) + 266 if name == "OP_NEW_SPAWN" else BODY.get(name, 0)
    if payload_hex is None and name == "OP_DELETE_SPAWN":
        payload_hex = fields["entity"].to_bytes(2, "little").hex() + "000001"
    row = {"n": n, "dir": direction, "opcode_name": name, "reliable": reliable, "wire_seq": wire_seq,
           "len": body + 2, "at_ms": at_ms + n, "arrived_at_ms": at_ms + n, "fields": fields,
           "acked_at_ms": None if ack is False else at_ms + n,
           "ack_seq": None if ack is False else ack, "ack_exact": ack is not False and ack == wire_seq}
    if payload_hex is not None:
        row["payload_hex"] = payload_hex
    return row


def observed(seq, opcode, body):
    """A server reply as the observer decodes it from real datagram bytes."""
    datagram = b"\0\x09" + seq.to_bytes(2, "big") + opcode.to_bytes(2, "little") + body
    row = observer.decode_datagram(datagram, ZONE, PEER, ZONE, CHARACTER)
    assert row is not None
    row.update(monotonic=float(seq), src_port=ZONE, dst_port=PEER, packet_type=0)
    return row


def damage_body(target, source, damage, kind=4):
    return struct.pack("<HHBIi", target, source, kind, 0xFFFF, damage) + bytes(17)


def position_body(entity, x, y, z):
    def pack(v):
        return int(v * 8) & 0x7FFFF
    return struct.pack("<HH5I", entity, 0, pack(y) << 12, 0, pack(x), pack(z) << 10, 0)


HIT = Trace("gameplay attempt=1 outcome=melee_hit source_entity=1 target_entity=2 incarnation=1 "
            "spawn_id=10863 npc_type=2011 damage=2 hp_before=11 hp_after=9\n").gameplay("melee_hit")
SAMPLES = Trace("gameplay attempt=1 outcome=moved sequence=0 x=-931.25 y=1194 z=3.125\n"
                "gameplay attempt=1 outcome=stopped sequence=1 x=-931.25 y=1194 z=3.125\n").gameplay()


def proof(rows):
    return [{"reply": r} for r in rows]


class Convert(unittest.TestCase):
    def test_each_opcode(self):
        rows = [
            api_row(1, "OP_ZONE_ENTRY", {"entity": 1, "name": "Clientab", "position": [-925.0, 1194.0, 3.125],
                                         "heading": 0}, 0),
            api_row(2, "OP_ZONE_ENTRY", {"entity": 2, "name": "a_large_rat", "position": [-935.0, 1194.0, 9.125],
                                         "heading": 0}, 1),
            api_row(3, "OP_CLIENT_UPDATE", {"entity": 1, "position": [-931.25, 1194.0, 3.125], "heading": 1536}, 8),
            api_row(4, "OP_TARGET_COMMAND", {"target_id": 2}, 10),
            api_row(5, "OP_DAMAGE", {"target": 2, "source": 1, "type": 4, "spell": 65535, "damage": 2}, 11),
            api_row(6, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12),
            api_row(7, "OP_DELETE_SPAWN", {"entity": 2}, 20),
            api_row(8, "OP_NEW_SPAWN", {"entity": 2, "name": "a_large_rat", "npc": 1, "hp_percent": 100,
                                        "position": [-935.0, 1194.0, 9.125], "heading": 0}, 21),
            api_row(9, "OP_NEW_SPAWN", {"entity": 3, "name": "corpse", "npc": 3, "hp_percent": 0,
                                        "position": [0, 0, 0], "heading": 0}, 22),
            api_row(10, "OP_CLIENT_UPDATE", {"sequence": 0, "position": [0, 0, 0], "delta": [0, 0, 0],
                                             "animation": 0, "heading": 0}, None, direction="out", reliable=False),
            api_row(11, "OP_WEATHER", {}, 23),
        ]
        out = [wire.convert_api_row(r, CHARACTER) for r in rows]
        kept = [r for r in out if r]
        self.assertEqual([r["opcode"] for r in kept],
                         ["0x5089", "0x7dfc", "0x58e2", "0x6f15", "0x37b1", "0x7280", "0x6097"])
        self.assertEqual(kept[0]["position"], [-925.0, 1194.0, 3.125])
        self.assertEqual(kept[2]["entity"], 2)  # target echo target_id -> entity
        self.assertEqual((kept[3]["damage"], kept[4]["percent"]), (2, 81))
        self.assertTrue(kept[6]["npc"])
        self.assertTrue(all(r["evidence"] == "client_reported" and r["dst_port"] == wire.API_SESSION_PORT
                            for r in kept))

    def test_observer_selection_rules_apply(self):
        short = api_row(1, "OP_DAMAGE", {"target": 2, "source": 1, "type": 4, "spell": 65535, "damage": 2}, 11, body=13)
        self.assertIsNone(wire.convert_api_row(short, CHARACTER))  # observer requires all 30 bytes
        bad_tail = api_row(2, "OP_DELETE_SPAWN", {"entity": 2}, 20, payload_hex="0200000000")
        self.assertIsNone(wire.convert_api_row(bad_tail, CHARACTER))
        no_payload = api_row(3, "OP_DELETE_SPAWN", {"entity": 2}, 20)
        del no_payload["payload_hex"]
        self.assertIsNone(wire.convert_api_row(no_payload, CHARACTER))
        long_spawn = api_row(4, "OP_NEW_SPAWN", {"entity": 2, "name": "a_large_rat", "npc": 1, "hp_percent": 100,
                                                 "position": [0, 0, 0], "heading": 0}, 21, body=300)
        self.assertIsNone(wire.convert_api_row(long_spawn, CHARACTER))

    def test_self_spawn_is_the_characters_name_with_any_entity(self):
        other = api_row(1, "OP_ZONE_ENTRY", {"entity": 5, "name": "Someone", "position": [0, 0, 0], "heading": 0}, 0)
        self.assertIsNone(wire.convert_api_row(other, CHARACTER))
        own = api_row(1, "OP_ZONE_ENTRY", {"entity": 76, "name": CHARACTER, "position": [0, 0, 0], "heading": 0}, 0)
        self.assertEqual(wire.convert_api_row(own, CHARACTER)["entity"], 76)

    def test_missing_fields_raise(self):
        with self.assertRaises(observer.ObserverError):
            wire.convert_api_row(api_row(1, "OP_DAMAGE", {"target": 2}, 11), CHARACTER)

    def test_arrival_time_is_used(self):
        row = api_row(1, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12)
        row["arrived_at_ms"], row["at_ms"] = 500, 900  # delivered late behind a hole
        self.assertEqual(wire.convert_api_row(row, CHARACTER)["monotonic"], 0.5)


class Correlate(unittest.TestCase):
    def convert(self, *rows):
        return [wire.convert_api_row(r, CHARACTER) for r in rows]

    def test_exact_cumulative_and_wrap(self):
        rows = self.convert(api_row(1, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12),
                            api_row(2, "OP_MOB_HEALTH", {"entity": 2, "percent": 63}, 13, ack=15),
                            api_row(3, "OP_MOB_HEALTH", {"entity": 2, "percent": 45}, 65535, ack=2))
        result = wire.api_correlate(rows)
        self.assertEqual([p["coverage"] for p in result], ["exact", "cumulative_high_water", "cumulative_high_water"])
        self.assertTrue(all(p["evidence"] == "client_reported" for p in result))

    def test_failures(self):
        for row in (api_row(1, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12, ack=False),
                    api_row(1, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12, ack=11)):
            with self.assertRaises(observer.ObserverError):
                wire.api_correlate(self.convert(row))
        bad = self.convert(api_row(1, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12))[0]
        bad["ack_exact"] = False
        with self.assertRaises(observer.ObserverError):
            wire.api_correlate([bad])


class FakeApi:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def call(self, path, timeout=2.0):
        self.calls.append(path)
        return self.pages.pop(0) if self.pages else {"packets": [], "next": 0, "gap": False, "counters": {}}


class LiveTrace:
    """A fake client trace whose rows can gain an ACK later, paged like session.rs."""

    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.gap_after = None

    def call(self, path, timeout=2.0):
        self.calls.append(path)
        query = dict(part.split("=") for part in path.split("?", 1)[1].split("&"))
        after, limit = int(query["after"]), int(query["limit"])
        page = [dict(r) for r in self.rows if r["n"] > after][:limit]
        last = max((r["n"] for r in self.rows), default=0)
        nxt = page[-1]["n"] if len(page) == limit else max(after, last)
        return {"packets": page, "next": nxt, "counters": {},
                "gap": self.gap_after is not None and after < self.gap_after}


class Source(unittest.TestCase):
    def test_paging_and_gap(self):
        first = [api_row(n, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, n) for n in range(1, 2001)]
        api = FakeApi([{"packets": first, "next": 2000, "gap": False, "counters": {"resent": 0}},
                       {"packets": [api_row(2001, "OP_DELETE_SPAWN", {"entity": 2}, 2001)], "next": 2001,
                        "gap": False, "counters": {"resent": 1}}])
        source = wire.ApiSource(api, CHARACTER)
        rows = source.rows
        self.assertEqual(len(rows), 2001)
        self.assertEqual(api.calls[:2], ["packets?after=0&limit=2000&raw=1", "packets?after=2000&limit=2000&raw=1"])
        snap = source.snapshot(refresh=False)
        self.assertFalse(snap["known_traffic_control"])
        self.assertTrue(all("payload_hex" not in r for r in snap["rows"]))  # payloads never kept

    def test_gap_raises_during_the_refresh_that_finds_it(self):
        trace = LiveTrace([api_row(1, "OP_ZONE_ENTRY", {"entity": 1, "name": CHARACTER,
                                                        "position": [-931.875, 1194.0, 3.125], "heading": 1536}, 0)])
        trace.gap_after = 5
        source = wire.ApiSource(trace, CHARACTER)
        with self.assertRaises(observer.ObserverError):
            source.rows  # no proof may come from a gap page
        self.assertIsNotNone(source.error)

    def test_session_is_taken_at_first_read(self):
        trace = LiveTrace([api_row(1, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12)])
        trace.fence = {"session": "old"}
        source = wire.ApiSource(trace, CHARACTER)
        trace.fence = {"session": "new"}  # Ready arrives before the first read
        source.rows
        self.assertEqual(source.session, "new")

    def test_session_change_raises(self):
        trace = LiveTrace([api_row(1, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12)])
        trace.fence = {"session": "s1"}
        source = wire.ApiSource(trace, CHARACTER)
        source.rows
        trace.fence = {"session": "s2"}  # the client reconnected inside one process
        with self.assertRaises(observer.ObserverError):
            source.rows

    def test_deferred_ack_is_read_again(self):
        late = api_row(1, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12, ack=False)
        trace = LiveTrace([late, api_row(2, "OP_WEATHER", {}, 13)])
        source = wire.ApiSource(trace, CHARACTER)
        first = source.rows
        with self.assertRaises(observer.ObserverError):
            wire.api_correlate(first)
        trace.rows[0] = api_row(1, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12)  # ACK now sent
        proof = wire.api_correlate(source.rows)
        self.assertEqual(proof[0]["coverage"], "exact")


class DuplicatedHit(unittest.TestCase):
    """The client claims retransmits never add rows; the journey still dedups."""

    def rows(self, *wire_seqs):
        return [wire.convert_api_row(api_row(i, name, fields, seq), CHARACTER)
                for i, seq in enumerate(wire_seqs)
                for name, fields in (("OP_DAMAGE", {"target": 2, "source": 1, "type": 4, "spell": 65535, "damage": 2}),)
                ] + [wire.convert_api_row(api_row(99, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 40), CHARACTER)]

    def test_same_sequence_counts_once(self):
        checks.melee_wire(HIT, proof(self.rows(11, 11)), player=1, rat=2, max_hp=11)

    def test_double_count_under_two_sequences_fails(self):
        with self.assertRaises(checks.CheckFailed):
            checks.melee_wire(HIT, proof(self.rows(11, 12)), player=1, rat=2, max_hp=11)


class ClientAutoAttack(unittest.TestCase):
    def test_observer_selects_client_auto_attack(self):
        for on in (0, 1):
            datagram = b"\0\x09" + (7).to_bytes(2, "big") + (0x109D).to_bytes(2, "little") + bytes([on, 0, 0, 0])
            row = observer.decode_datagram(datagram, PEER, ZONE, ZONE, CHARACTER)
            self.assertEqual((row["direction"], row["opcode"], row["sequence"], row["on"]), ("client_to_server", "0x109d", 7, on))
        for body in (bytes([1, 0, 0]), bytes([2, 0, 0, 0]), bytes([1, 0, 0, 1])):  # kept, undecodable
            wrong = b"\0\x09" + (7).to_bytes(2, "big") + (0x109D).to_bytes(2, "little") + body
            self.assertIsNone(observer.decode_datagram(wrong, PEER, ZONE, ZONE, CHARACTER)["on"], body)
        other = b"\0\x09" + (7).to_bytes(2, "big") + (0x075D).to_bytes(2, "little") + bytes(4)
        self.assertIsNone(observer.decode_datagram(other, PEER, ZONE, ZONE, CHARACTER))

    def test_same_sequence_bad_copy_is_not_deduplicated_away(self):
        good = observer.decode_datagram(b"\0\x09" + (9).to_bytes(2, "big") + (0x109D).to_bytes(2, "little")
                                        + bytes([1, 0, 0, 0]), PEER, ZONE, ZONE, CHARACTER)
        bad = observer.decode_datagram(b"\0\x09" + (9).to_bytes(2, "big") + (0x109D).to_bytes(2, "little")
                                       + bytes([7, 0, 0, 0]), PEER, ZONE, ZONE, CHARACTER)
        seen, rows = set(), []
        for r, t in ((good, 5.0), (good, 5.1), (bad, 30.0)):  # retransmit, then a different body
            key = (r["sequence"], r["payload_hex"])
            if key not in seen:
                seen.add(key)
                rows.append({"on": r["on"], "sequence": r["sequence"], "t": t})
        self.assertEqual(len(rows), 2)
        with self.assertRaises(checks.CheckFailed):
            checks.auto_attack_window({"observer": rows}, died_at=20.0, rearm_command="journey-attack-k1")

    def test_api_outbound_rejects_other_bodies(self):
        rows = [api_row(1, "OP_AUTO_ATTACK", {}, 5, direction="out", payload_hex="01000001", ack=False)]
        out = wire.ApiSource(LiveTrace(rows), CHARACTER).outbound("OP_AUTO_ATTACK")
        self.assertIsNone(out[0]["first_byte"])

    def test_correlate_ignores_client_attack_rows(self):
        reply = observed(12, 0x37B1, struct.pack("<HB", 2, 81))
        attack = {"direction": "client_to_server", "sequence": 13, "opcode": "0x109d", "on": 1,
                  "monotonic": 20.0, "src_port": PEER, "dst_port": ZONE}
        with self.assertRaises(observer.ObserverError):  # an attack packet is not an ACK
            observer.correlate({"error": None, "rows": [reply, attack]})

    def test_api_outbound_first_byte(self):
        rows = [api_row(1, "OP_AUTO_ATTACK", {}, 5, direction="out", payload_hex="01000000", ack=False),
                api_row(2, "OP_AUTO_ATTACK", {}, 6, direction="out", payload_hex="00000000", ack=False),
                api_row(3, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12)]
        source = wire.ApiSource(LiveTrace(rows), CHARACTER)
        out = source.outbound("OP_AUTO_ATTACK")
        self.assertEqual([(r["n"], r["first_byte"], r["evidence"]) for r in out],
                         [(1, 1, "client_reported"), (2, 0, "client_reported")])
        self.assertTrue(all("payload_hex" not in r for r in source.raw))


class Ordering(unittest.TestCase):
    def test_melee_order_is_wrap_aware(self):
        hits = Trace("".join(
            f"gameplay attempt=1 outcome=melee_hit source_entity=1 target_entity=2 incarnation=1 spawn_id=10863 "
            f"npc_type=2011 damage={d} hp_before={b} hp_after={a}\n" for d, b, a in ((2, 11, 9), (3, 9, 6)))
        ).gameplay("melee_hit")
        rows = [observed(65534, 0x6F15, damage_body(2, 1, 2)), observed(65535, 0x37B1, struct.pack("<HB", 2, 81)),
                observed(0, 0x6F15, damage_body(2, 1, 3)), observed(1, 0x37B1, struct.pack("<HB", 2, 54))]
        for i, r in enumerate(rows):
            r["monotonic"] = float(i)
        checks.melee_wire(hits, proof(rows), player=1, rat=2, max_hp=11)


class LateDuplicate(unittest.TestCase):
    """A second OP_Damage under a new sequence after the hit was checked fails the final count; a repeated
    health reply does not (native repeats one when combat starts)."""

    def test_both_modes(self):
        rows = {"observer": [observed(11, 0x6F15, damage_body(2, 1, 2)), observed(12, 0x37B1, struct.pack("<HB", 2, 81))],
                "client-api": [wire.convert_api_row(api_row(1, "OP_DAMAGE", {"target": 2, "source": 1, "type": 4,
                                                                                 "spell": 65535, "damage": 2}, 11), CHARACTER),
                               wire.convert_api_row(api_row(2, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12),
                                                    CHARACTER)]}
        late = {"observer": observed(30, 0x6F15, damage_body(2, 1, 2)),
                "client-api": wire.convert_api_row(api_row(9, "OP_DAMAGE", {"target": 2, "source": 1, "type": 4,
                                                                            "spell": 65535, "damage": 2}, 30),
                                                   CHARACTER)}
        health = {"observer": observed(31, 0x37B1, struct.pack("<HB", 2, 81)),
                  "client-api": wire.convert_api_row(api_row(10, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 31),
                                                     CHARACTER)}
        for mode in rows:
            checks.combat_replies_match(rows[mode], HIT, [], player=1)
            checks.combat_replies_match(rows[mode] + [health[mode]], HIT, [], player=1)
            with self.assertRaises(checks.CheckFailed, msg=mode):
                checks.combat_replies_match(rows[mode] + [late[mode]], HIT, [], player=1)


class NativeCombat(unittest.TestCase):
    """central-yzof.13/.14: native's melee on the wire, which the Rust server adopts.

    Rat 2, player 1: a target reply at 100 %, a miss (damage 0), a landed hit at type 0 with its health reply
    sent twice, the rat's own swing at the player, and a killing blow with no OP_Damage or health reply, only
    the death set ending in OP_DeleteSpawn for id 0.
    """

    trace = Trace(
        "gameplay attempt=1 outcome=melee_miss source_entity=1 target_entity=2 incarnation=1\n"
        "gameplay attempt=1 outcome=melee_hit source_entity=1 target_entity=2 incarnation=1 spawn_id=10863 "
        "npc_type=2011 damage=8 hp_before=11 hp_after=3\n"
        "gameplay attempt=1 outcome=npc_hit source_entity=2 target_entity=1 damage=2 hp_before=31 hp_after=29\n"
        "gameplay attempt=1 outcome=melee_hit source_entity=1 target_entity=2 incarnation=1 spawn_id=10863 "
        "npc_type=2011 damage=3 hp_before=3 hp_after=0\n")

    def rows(self, *, kind=0, death=True, extra=()):
        out = [observed(10, 0x37B1, struct.pack("<HB", 2, 100)),
               observed(11, 0x6F15, damage_body(2, 1, 0, kind)),
               observed(12, 0x37B1, struct.pack("<HB", 2, 27)),
               observed(13, 0x6F15, damage_body(2, 1, 8, kind)),
               observed(14, 0x37B1, struct.pack("<HB", 2, 27)),
               observed(15, 0x6F15, damage_body(1, 2, 2, 4))]
        if death:
            out.append(observed(16, 0x7280, b"\x00\x00\x00\x00\x01"))
        return out + list(extra)

    def check(self, rows):
        hits, misses = self.trace.gameplay("melee_hit"), self.trace.gameplay("melee_miss")
        return checks.melee_wire(hits, proof(rows), player=1, rat=2, max_hp=11, misses=misses)

    def test_native_passes(self):
        damage, health = self.check(self.rows())
        self.assertEqual([d["damage"] for d in damage], [8])
        checks.combat_replies_match(self.rows(), self.trace.gameplay("melee_hit"), self.trace.gameplay("melee_miss"),
                                    player=1)

    def test_a_kill_without_its_packets_needs_the_death_set(self):
        with self.assertRaises(checks.CheckFailed):
            self.check(self.rows(death=False))

    def test_an_unknown_damage_type_fails(self):
        with self.assertRaises(checks.CheckFailed):
            self.check(self.rows(kind=7))

    def test_a_health_percent_off_the_chain_fails(self):
        with self.assertRaises(checks.CheckFailed):
            self.check(self.rows(extra=[observed(17, 0x37B1, struct.pack("<HB", 2, 50))]))

    def test_an_unlogged_miss_fails(self):
        hits = self.trace.gameplay("melee_hit")
        with self.assertRaises(checks.CheckFailed):
            checks.melee_wire(hits, proof(self.rows()), player=1, rat=2, max_hp=11, misses=[])
        with self.assertRaises(checks.CheckFailed):
            checks.combat_replies_match(self.rows(), hits, [], player=1)

    def test_native_damage_and_kill_counts_are_in_range(self):
        self.assertEqual((guest.F.DAMAGE_RANGE, guest.F.KILL_HITS), ((1, 8), (1, 11)))


class WrongServerReplyFailsBothModes(unittest.TestCase):
    """Each wrong reply is built once as observer-decoded bytes and once as an API row."""

    def both(self, observer_rows, api_rows):
        return {"observer": observer_rows,
                "client-api": [wire.convert_api_row(r, CHARACTER) for r in api_rows]}

    def test_correct_replies_pass_both(self):
        for mode, rows in self.both(
                [observed(11, 0x6F15, damage_body(2, 1, 2)), observed(12, 0x37B1, struct.pack("<HB", 2, 81))],
                [api_row(1, "OP_DAMAGE", {"target": 2, "source": 1, "type": 4, "spell": 65535, "damage": 2}, 11),
                 api_row(2, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12)]).items():
            checks.melee_wire(HIT, proof(rows), player=1, rat=2, max_hp=11)

    def test_wrong_damage(self):
        for mode, rows in self.both(
                [observed(11, 0x6F15, damage_body(2, 1, 3)), observed(12, 0x37B1, struct.pack("<HB", 2, 81))],
                [api_row(1, "OP_DAMAGE", {"target": 2, "source": 1, "type": 4, "spell": 65535, "damage": 3}, 11),
                 api_row(2, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12)]).items():
            with self.assertRaises(checks.CheckFailed, msg=mode):
                checks.melee_wire(HIT, proof(rows), player=1, rat=2, max_hp=11)

    def test_wrong_health(self):
        for mode, rows in self.both(
                [observed(11, 0x6F15, damage_body(2, 1, 2)), observed(12, 0x37B1, struct.pack("<HB", 2, 90))],
                [api_row(1, "OP_DAMAGE", {"target": 2, "source": 1, "type": 4, "spell": 65535, "damage": 2}, 11),
                 api_row(2, "OP_MOB_HEALTH", {"entity": 2, "percent": 90}, 12)]).items():
            with self.assertRaises(checks.CheckFailed, msg=mode):
                checks.melee_wire(HIT, proof(rows), player=1, rat=2, max_hp=11)

    def test_wrong_attribution(self):
        for mode, rows in self.both(
                [observed(11, 0x6F15, damage_body(3, 1, 2)), observed(12, 0x37B1, struct.pack("<HB", 2, 81))],
                [api_row(1, "OP_DAMAGE", {"target": 3, "source": 1, "type": 4, "spell": 65535, "damage": 2}, 11),
                 api_row(2, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12)]).items():
            with self.assertRaises(checks.CheckFailed, msg=mode):
                checks.melee_wire(HIT, proof(rows), player=1, rat=2, max_hp=11)

    def test_wrong_position_reply(self):
        for mode, rows in self.both(
                [observed(8, 0x7DFC, position_body(1, -931.25, 1194, 3.125)),
                 observed(9, 0x7DFC, position_body(1, -930.0, 1194, 3.125))],
                [api_row(1, "OP_CLIENT_UPDATE", {"entity": 1, "position": [-931.25, 1194.0, 3.125], "heading": 0}, 8),
                 api_row(2, "OP_CLIENT_UPDATE", {"entity": 1, "position": [-930.0, 1194.0, 3.125], "heading": 0}, 9)]
        ).items():
            self.assertEqual(len(checks.no_self_updates(rows, 1)), 2, msg=mode)  # any self update fails stop

    def test_missing_ack_fails_both(self):
        reply = observed(12, 0x37B1, struct.pack("<HB", 2, 81))
        with self.assertRaises(observer.ObserverError):  # observer: no client ACK datagram
            observer.correlate({"error": None, "rows": [reply]})
        with self.assertRaises(observer.ObserverError):  # client-api: client reports no ACK
            wire.api_correlate([wire.convert_api_row(
                api_row(1, "OP_MOB_HEALTH", {"entity": 2, "percent": 81}, 12, ack=False), CHARACTER)])


if __name__ == "__main__":
    unittest.main()


class KillFromObserver(unittest.TestCase):
    """central-yzof.5: the kill and death evidence come from observer rows, and fail without the death packets."""

    hits = Trace("".join(
        f"gameplay attempt=1 outcome=melee_hit source_entity=1 target_entity=2 incarnation=1 spawn_id=10863 "
        f"npc_type=2011 damage={d} hp_before={b} hp_after={a}\n" for d, b, a in ((3, 11, 8), (3, 8, 5), (3, 5, 2),
                                                                               (2, 2, 0)))).gameplay("melee_hit")

    def rows(self, with_death=True):
        out, seq = [], 10
        for line in self.hits:
            after = int(line.fields["hp_after"])
            if after == 0 and not with_death:
                break
            out += [observed(seq, 0x6F15, damage_body(2, 1, int(line.fields["damage"]))),
                    observed(seq + 1, 0x37B1, struct.pack("<HB", 2, checks.hp_percent(after, 11)))]
            seq += 2
        if with_death:
            out.append(observed(seq, 0x7280, b"\x02\x00\x00\x00\x01"))
        return out

    def journey(self, rows):
        source = mock.Mock(rows=rows, error=None, mode="observer")
        source.correlate = lambda selected: [{"reply": r} for r in selected]
        j = guest.Journey.__new__(guest.Journey)
        j.wire_source = source
        return j

    def test_kill_and_death_pass_with_the_death_packets(self):
        rows = self.rows()
        checks.melee_wire(self.hits, proof(rows), player=1, rat=2, max_hp=11)
        with mock.patch.object(guest.F, "WIRE_ACK_TIMEOUT", 0.2):
            delete = self.journey(rows).wire(lambda rs: checks.unique_replies(rs, "0x7280"), "delete spawn ACKed")
        self.assertEqual(delete[0]["reply"]["entity"], 2)

    def test_kill_and_death_fail_when_the_observer_saw_no_death_packets(self):
        rows = self.rows(with_death=False)
        with self.assertRaises(checks.CheckFailed):  # the killing damage and 0 % health are missing
            checks.melee_wire(self.hits, proof(rows), player=1, rat=2, max_hp=11)
        with mock.patch.object(guest.F, "WIRE_ACK_TIMEOUT", 0.2), self.assertRaises(checks.CheckFailed):
            self.journey(rows).wire(lambda rs: checks.unique_replies(rs, "0x7280"), "delete spawn ACKed")
