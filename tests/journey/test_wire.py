"""Offline controls for the journey's wire checks."""

import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import checks  # noqa: E402
import observer  # noqa: E402
from servertrace import Trace  # noqa: E402

ZONE = 7000
PEER = 40000
CHARACTER = "Clientab"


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


def proof(rows):
    return [{"reply": r} for r in rows]


class DuplicatedHit(unittest.TestCase):
    def rows(self, *wire_seqs):
        return [observed(seq, 0x6F15, damage_body(2, 1, 2)) for seq in wire_seqs] + [
            observed(40, 0x37B1, struct.pack("<HB", 2, 81))]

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

    def test_decodes_different_auto_attack_bodies_with_the_same_sequence(self):
        good = observer.decode_datagram(b"\0\x09" + (9).to_bytes(2, "big") + (0x109D).to_bytes(2, "little")
                                        + bytes([1, 0, 0, 0]), PEER, ZONE, ZONE, CHARACTER)
        bad = observer.decode_datagram(b"\0\x09" + (9).to_bytes(2, "big") + (0x109D).to_bytes(2, "little")
                                       + bytes([7, 0, 0, 0]), PEER, ZONE, ZONE, CHARACTER)
        self.assertEqual(good["sequence"], bad["sequence"])
        self.assertNotEqual(good["payload_hex"], bad["payload_hex"])
        self.assertEqual(good["on"], 1)
        self.assertIsNone(bad["on"])

    def test_correlate_ignores_client_attack_rows(self):
        reply = observed(12, 0x37B1, struct.pack("<HB", 2, 81))
        attack = {"direction": "client_to_server", "sequence": 13, "opcode": "0x109d", "on": 1,
                  "monotonic": 20.0, "src_port": PEER, "dst_port": ZONE}
        with self.assertRaises(observer.ObserverError):  # an attack packet is not an ACK
            observer.correlate({"error": None, "rows": [reply, attack]})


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

    def test_rejects_late_duplicate_damage_and_allows_repeated_health(self):
        rows = [observed(11, 0x6F15, damage_body(2, 1, 2)),
                observed(12, 0x37B1, struct.pack("<HB", 2, 81))]
        late = observed(30, 0x6F15, damage_body(2, 1, 2))
        health = observed(31, 0x37B1, struct.pack("<HB", 2, 81))
        checks.combat_replies_match(rows, HIT, [], player=1)
        checks.combat_replies_match(rows + [health], HIT, [], player=1)
        with self.assertRaises(checks.CheckFailed):
            checks.combat_replies_match(rows + [late], HIT, [], player=1)


class NativeCombat(unittest.TestCase):
    """central-yzof.13/.14: native's melee on the wire, which the Rust server adopts.

    Rat 2, player 1: a target reply at 100 %, a miss (damage 0), a landed hit at type 0 with its health reply
    sent twice, the rat's own swing at the player, and a second nonlethal hit.
    """

    trace = Trace(
        "gameplay attempt=1 outcome=melee_miss source_entity=1 target_entity=2 incarnation=1\n"
        "gameplay attempt=1 outcome=melee_hit source_entity=1 target_entity=2 incarnation=1 spawn_id=10863 "
        "npc_type=2011 damage=8 hp_before=11 hp_after=3\n"
        "gameplay attempt=1 outcome=npc_hit source_entity=2 target_entity=1 damage=2 hp_before=31 hp_after=29\n"
        "gameplay attempt=1 outcome=melee_hit source_entity=1 target_entity=2 incarnation=1 spawn_id=10863 "
        "npc_type=2011 damage=2 hp_before=3 hp_after=1\n")

    def rows(self, *, kind=0, extra=()):
        out = [observed(10, 0x37B1, struct.pack("<HB", 2, 100)),
               observed(11, 0x6F15, damage_body(2, 1, 0, kind)),
               observed(12, 0x37B1, struct.pack("<HB", 2, 27)),
               observed(13, 0x6F15, damage_body(2, 1, 8, kind)),
               observed(14, 0x37B1, struct.pack("<HB", 2, 27)),
               observed(15, 0x6F15, damage_body(1, 2, 2, 4)),
               observed(16, 0x6F15, damage_body(2, 1, 2, kind)),
               observed(17, 0x37B1, struct.pack("<HB", 2, 9))]
        return out + list(extra)

    def check(self, rows):
        hits, misses = self.trace.gameplay("melee_hit"), self.trace.gameplay("melee_miss")
        return checks.melee_wire(hits, proof(rows), player=1, rat=2, max_hp=11, misses=misses)

    def test_native_passes(self):
        damage, health = self.check(self.rows())
        self.assertEqual([d["damage"] for d in damage], [8, 2])
        self.assertEqual([h["percent"] for h in health], [100, 27, 27, 9])
        checks.combat_replies_match(self.rows(), self.trace.gameplay("melee_hit"), self.trace.gameplay("melee_miss"),
                                    player=1)

    def test_an_unknown_damage_type_fails(self):
        with self.assertRaises(checks.CheckFailed):
            self.check(self.rows(kind=7))

    def test_a_health_percent_off_the_chain_fails(self):
        with self.assertRaises(checks.CheckFailed):
            self.check(self.rows(extra=[observed(18, 0x37B1, struct.pack("<HB", 2, 50))]))

    def test_an_unlogged_miss_fails(self):
        hits = self.trace.gameplay("melee_hit")
        with self.assertRaises(checks.CheckFailed):
            checks.melee_wire(hits, proof(self.rows()), player=1, rat=2, max_hp=11, misses=[])
        with self.assertRaises(checks.CheckFailed):
            checks.combat_replies_match(self.rows(), hits, [], player=1)


class WrongServerReplyFailsBothModes(unittest.TestCase):
    def test_correct_replies_pass_both(self):
        rows = [observed(11, 0x6F15, damage_body(2, 1, 2)),
                observed(12, 0x37B1, struct.pack("<HB", 2, 81))]
        checks.melee_wire(HIT, proof(rows), player=1, rat=2, max_hp=11)

    def test_wrong_damage(self):
        rows = [observed(11, 0x6F15, damage_body(2, 1, 3)),
                observed(12, 0x37B1, struct.pack("<HB", 2, 81))]
        with self.assertRaises(checks.CheckFailed):
            checks.melee_wire(HIT, proof(rows), player=1, rat=2, max_hp=11)

    def test_wrong_health(self):
        rows = [observed(11, 0x6F15, damage_body(2, 1, 2)),
                observed(12, 0x37B1, struct.pack("<HB", 2, 90))]
        with self.assertRaises(checks.CheckFailed):
            checks.melee_wire(HIT, proof(rows), player=1, rat=2, max_hp=11)

    def test_wrong_attribution(self):
        rows = [observed(11, 0x6F15, damage_body(3, 1, 2)),
                observed(12, 0x37B1, struct.pack("<HB", 2, 81))]
        with self.assertRaises(checks.CheckFailed):
            checks.melee_wire(HIT, proof(rows), player=1, rat=2, max_hp=11)

    def test_wrong_position_reply(self):
        rows = [observed(8, 0x7DFC, position_body(1, -931.25, 1194, 3.125)),
                observed(9, 0x7DFC, position_body(1, -930.0, 1194, 3.125))]
        self.assertEqual(len(checks.no_self_updates(rows, 1)), 2)  # any self update fails stop

    def test_missing_ack_fails_both(self):
        reply = observed(12, 0x37B1, struct.pack("<HB", 2, 81))
        with self.assertRaises(observer.ObserverError):
            observer.correlate({"error": None, "rows": [reply]})


if __name__ == "__main__":
    unittest.main()
