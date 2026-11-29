"""Offline controls for the trace contract parser and the pure journey checks."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import checks  # noqa: E402
import fixture as F  # noqa: E402
from servertrace import Trace, parse_line  # noqa: E402

# Lines as printed by the server at 3939f187 (recovery-v2 run, credentials absent).
SERVER1 = """login=127.0.0.1:40001 world=127.0.0.1:40002 zone=127.0.0.1:40003 zone_id=2
persistence attempt=none stage=load outcome=seeded character=Clientab zone=2 x=-925 y=1194 z=3.125 heading=0
entry attempt=1 stage=login_accepted outcome=ok
entry attempt=1 stage=world_selected outcome=ok
entry attempt=1 stage=world_authenticated outcome=ok
entry attempt=1 stage=character_selected outcome=ok
entry attempt=1 stage=zone_endpoint outcome=ok
entry attempt=1 stage=zone_entered outcome=ok zone=2
entry attempt=1 stage=client_ready outcome=ok zone=2
gameplay attempt=1 outcome=moved sequence=8 x=-931.25 y=1194 z=3.125
gameplay attempt=1 outcome=moved sequence=9 x=-931.875 y=1194 z=3.125
gameplay attempt=1 outcome=stopped sequence=10 x=-931.875 y=1194 z=3.125
gameplay attempt=1 outcome=targeted entity_id=2 incarnation=1 spawn_id=10863 npc_type=2011
gameplay attempt=1 outcome=attack_armed source_entity=1 target_entity=2 incarnation=1
gameplay attempt=1 outcome=melee_hit source_entity=1 target_entity=2 incarnation=1 spawn_id=10863 npc_type=2011 damage=2 hp_before=11 hp_after=9
gameplay attempt=1 outcome=attack_off canceled=false
gameplay attempt=1 outcome=camp_started
gameplay attempt=1 outcome=camp_completed
persistence attempt=1 stage=save outcome=ok character=Clientab zone=2 x=-931.875 y=1194 z=3.125 heading=1536
entry transport_send_error kind=WouldBlock
"""


def samples(*rows):
    text = "".join(
        f"gameplay attempt=1 outcome={o} sequence={s} x={x} y={y} z={z}\n" for o, s, x, y, z in rows
    )
    return Trace(text).gameplay("moved", "stopped")


class TraceContract(unittest.TestCase):
    def test_recorded_lines_parse(self):
        trace = Trace(SERVER1)
        self.assertEqual(trace.malformed(), [])
        self.assertEqual(trace.endpoints().zone, 40003)
        self.assertEqual([l.stage for l in trace.entry()], list(F.ENTRY_STAGES))
        hit = trace.gameplay("melee_hit")[0]
        self.assertEqual(hit.fields["damage"], "2")
        save = trace.persistence("save", "ok")[0]
        self.assertEqual(save.xyz(), [-931.875, 1194.0, 3.125])
        self.assertEqual(trace.lines[-1].kind, "diagnostic")

    def test_partial_last_line_ignored(self):
        trace = Trace("login=127.0.0.1:1 world=127.0.0.1:2 zone=127.0.0.1:3 zone_id=2\nentry attempt=1 st")
        self.assertEqual(len(trace.lines), 1)

    def test_field_order_is_contract(self):
        line = parse_line("gameplay attempt=1 outcome=moved x=-931.25 sequence=8 y=1194 z=3.125")
        self.assertEqual(line.kind, "malformed")

    def test_missing_field_is_malformed(self):
        self.assertEqual(parse_line("gameplay attempt=1 outcome=attack_off").kind, "malformed")

    def test_non_numeric_is_malformed(self):
        self.assertEqual(parse_line("gameplay attempt=1 outcome=moved sequence=8 x=NaN y=1 z=1").kind, "malformed")

    def test_unknown_outcomes_fail_loudly(self):
        for raw in ("gameplay attempt=1 outcome=npc_revived entity_id=2",
                    "persistence attempt=1 stage=save outcome=maybe",
                    "zone outcome=npc_despawned entity_id=2 incarnation=1 spawn_id=10863 npc_type=2011",
                    "zone attempt=1 outcome=npc_respawned entity_id=2 incarnation=2 spawn_id=10863 npc_type=2011",
                    "entry attempt=1 stage=new_stage outcome=ok",
                    "entry attempt=1 stage=zone_entry outcome=paused",
                    "entry attempt=1 stage=zone_entry outcome=rejected Bad Reason",
                    "entry attempt=1 stage=gameplay outcome=rejected stale_target opcode=75d"):
            self.assertEqual(parse_line(raw).kind, "malformed", raw)

    def test_value_types_are_contract(self):
        for raw in ("gameplay attempt=none outcome=camp_started",
                    "gameplay attempt=1 outcome=attack_off canceled=maybe",
                    "zone outcome=npc_respawned entity_id=2 incarnation=2.5 spawn_id=10863 npc_type=2011",
                    "gameplay attempt=1 outcome=melee_hit source_entity=1 target_entity=2 incarnation=1 "
                    "spawn_id=10863 npc_type=2011 damage=-2 hp_before=11 hp_after=13",
                    "gameplay attempt=1 outcome=melee_refused source_entity=1 target_entity=2 incarnation=1 "
                    "reason=Stale",
                    "persistence attempt=1 stage=save outcome=failed kind=permission_denied",
                    "persistence attempt=1 stage=save outcome=ok character=Client2 zone=2 x=1 y=2 z=3 heading=0",
                    "entry transport_send_error kind=1"):
            self.assertEqual(parse_line(raw).kind, "malformed", raw)
        diag = parse_line("entry transport_send_error kind=ConnectionRefused")
        self.assertEqual((diag.kind, diag.fields["kind"]), ("diagnostic", "ConnectionRefused"))
        self.assertEqual(parse_line("gameplay attempt=1 outcome=attack_off canceled=true").kind, "gameplay")
        self.assertEqual(parse_line("persistence attempt=none stage=load outcome=failed kind=InvalidData").kind,
                         "persistence")

    def test_lifecycle_shapes(self):
        died = parse_line("gameplay attempt=1 outcome=npc_died entity_id=2 incarnation=1 spawn_id=10863 npc_type=2011")
        self.assertEqual((died.kind, died.fields["incarnation"]), ("gameplay", "1"))
        self.assertEqual(parse_line("gameplay attempt=1 outcome=npc_died incarnation=1 entity_id=2 "
                                    "spawn_id=10863 npc_type=2011").kind, "malformed")
        born = parse_line("zone outcome=npc_respawned entity_id=2 incarnation=2 spawn_id=10863 npc_type=2011")
        self.assertEqual((born.kind, born.outcome, born.attempt, born.fields["incarnation"]),
                         ("zone", "npc_respawned", None, "2"))
        self.assertEqual(len(Trace(born.raw + "\n").zone("npc_respawned")), 1)
        refused = parse_line("gameplay attempt=1 outcome=melee_refused source_entity=1 target_entity=2 "
                             "incarnation=1 reason=stale_target")
        self.assertEqual(refused.fields["reason"], "stale_target")

    def test_entry_reject_and_end_shapes(self):
        for raw in ("entry attempt=1 stage=gameplay outcome=rejected stale_target opcode=0x075d",
                    "entry attempt=none stage=zone_entry outcome=rejected no_zone_handoff",
                    "entry attempt=3 stage=world_login outcome=ended handoff_expired"):
            self.assertEqual(parse_line(raw).kind, "entry", raw)

    def test_entry_free_detail(self):
        line = parse_line("entry attempt=1 stage=world_login outcome=ended handoff_expired")
        self.assertEqual((line.kind, line.detail), ("entry", "handoff_expired"))
        self.assertEqual(parse_line("entry attempt=none stage=zone_entry outcome=ended handoff_expired").attempt, "none")

    def test_entry_ok_detail_is_contract(self):
        self.assertEqual(parse_line("entry attempt=1 stage=zone_entered outcome=ok zone=9").kind, "malformed")
        self.assertEqual(parse_line("entry attempt=1 stage=zone_entered outcome=ok").kind, "malformed")
        self.assertEqual(parse_line("entry attempt=1 stage=login_accepted outcome=ok x=1").kind, "malformed")
        self.assertEqual(parse_line("entry attempt=1 stage=login_accepted outcome=ok zone=2").kind, "malformed")
        self.assertEqual(parse_line("entry attempt=1 stage=complete outcome=ok zone=2").kind, "malformed")
        self.assertEqual(parse_line("entry attempt=1 stage=complete outcome=ok").kind, "entry")

    def test_prefix_shape_changes_are_malformed(self):
        self.assertEqual(parse_line("gameplay  attempt=1 outcome=camp_started").kind, "malformed")
        self.assertEqual(parse_line("gameplay outcome=camp_started").kind, "malformed")
        self.assertEqual(parse_line("entry transport_send_error kind=WouldBlock").kind, "diagnostic")
        self.assertEqual(parse_line("entryway").kind, "other")

    def test_gameplay_rejections_are_separate_from_entry(self):
        trace = Trace(SERVER1 + "entry attempt=1 stage=gameplay outcome=rejected movement_too_fast\n")
        self.assertEqual([l.stage for l in trace.entry()], list(F.ENTRY_STAGES))
        self.assertEqual([l.detail for l in trace.rejections()], ["movement_too_fast"])

    def test_endpoint_line_exact(self):
        self.assertEqual(parse_line("login=127.0.0.1:1 world=127.0.0.1:2 zone=127.0.0.1:3 zone_id=2 ").kind, "other")
        self.assertEqual(parse_line("login=0.0.0.0:1 world=127.0.0.1:2 zone=127.0.0.1:3 zone_id=2").kind, "other")


class Movement(unittest.TestCase):
    seed = F.SEED_XYZ

    def test_old_first_sample_assertion_red(self):
        # The inherited check compared stop with the FIRST sample and failed a good run.
        moves, stop = checks.ordered_movement(
            samples(("moved", 8, -931.25, 1194, 3.125), ("moved", 9, -931.875, 1194, 3.125),
                    ("stopped", 10, -931.875, 1194, 3.125)), "1", self.seed)
        self.assertNotEqual(stop.xyz(), moves[0].xyz())
        self.assertEqual(stop.xyz(), moves[-1].xyz())

    def test_single_sample(self):
        checks.ordered_movement(samples(("moved", 8, -931.25, 1194, 3.125),
                                        ("stopped", 9, -931.25, 1194, 3.125)), "1", self.seed)

    def test_wraparound(self):
        checks.ordered_movement(samples(("moved", 65535, -931.25, 1194, 3.125),
                                        ("stopped", 0, -931.25, 1194, 3.125)), "1", self.seed)

    def test_rest_sample_at_new_position_moved_then_stopped(self):
        # 4be36c2 (PR 14): one rest sample yields moved then stopped, same sequence and position.
        moves, stop = checks.ordered_movement(samples(("moved", 0, -931.875, 1194, 3.125),
                                                      ("stopped", 0, -931.875, 1194, 3.125)), "1", self.seed)
        self.assertEqual(stop.xyz(), [-931.875, 1194.0, 3.125])
        checks.ordered_movement(samples(("moved", 0, -931.25, 1194, 3.125), ("moved", 1, -931.875, 1194, 3.125),
                                        ("stopped", 1, -931.875, 1194, 3.125)), "1", self.seed)

    def test_same_sequence_stop_elsewhere_rejected(self):
        self.bad(("moved", 0, -931.875, 1194, 3.125), ("stopped", 0, -931.25, 1194, 3.125))
        self.bad(("moved", 1, -931.25, 1194, 3.125), ("stopped", 0, -931.25, 1194, 3.125))
        self.bad(("moved", 0, -931.25, 1194, 3.125), ("moved", 0, -931.875, 1194, 3.125),
                 ("stopped", 1, -931.875, 1194, 3.125))  # repeated sequence between moves

    def bad(self, *rows, attempt="1"):
        with self.assertRaises(checks.CheckFailed):
            checks.ordered_movement(samples(*rows), attempt, self.seed)

    def test_rejections(self):
        self.bad(("moved", 8, -931.25, 1194, 3.125), ("stopped", 9, -930, 1194, 3.125))  # stop differs
        self.bad(("moved", 8, -920, 1194, 3.125), ("stopped", 9, -920, 1194, 3.125))  # eastward
        self.bad(("moved", 8, -931, 1194, 3.125), ("moved", 9, -930, 1194, 3.125),
                 ("stopped", 10, -930, 1194, 3.125))  # reversal
        self.bad(("moved", 8, -931, 1195, 3.125), ("stopped", 9, -931, 1195, 3.125))  # wrong y
        self.bad(("moved", 9, -931, 1194, 3.125), ("stopped", 8, -931, 1194, 3.125))  # sequence back
        self.bad(("stopped", 8, -925, 1194, 3.125))  # no move
        self.bad(("moved", 8, -931, 1194, 3.125))  # no stop
        self.bad(("moved", 8, -931, 1194, 3.125), ("stopped", 9, -931, 1194, 3.125),
                 ("moved", 10, -932, 1194, 3.125))  # sample after stop
        self.bad(("moved", 8, -931, 1194, 3.125), ("stopped", 9, -931, 1194, 3.125), attempt="2")


def reply(seq, entity, xyz, port=50000):
    return {"direction": "server_to_client", "opcode": "0x7dfc", "sequence": seq, "entity": entity,
            "position": list(xyz), "dst_port": port}


class Wire(unittest.TestCase):
    lines = samples(("moved", 8, -931.25, 1194, 3.125), ("stopped", 9, -931.25, 1194, 3.125))

    def test_all_positions_green(self):
        checks.wire_positions([reply(8, 1, (-931.25, 1194, 3.125)), reply(9, 1, (-931.25, 1194, 3.125))],
                              self.lines, 1)

    def test_missing_and_wrong(self):
        with self.assertRaises(checks.CheckFailed):
            checks.wire_positions([reply(8, 1, (-931.25, 1194, 3.125))], self.lines, 1)
        with self.assertRaises(checks.CheckFailed):
            checks.wire_positions([reply(8, 1, (-931.25, 1194, 3.125)), reply(9, 1, (-931.0, 1194, 3.125))],
                                  self.lines, 1)
        with self.assertRaises(checks.CheckFailed):
            checks.wire_positions([reply(8, 1, (-931.25, 1194, 3.125)), reply(9, 2, (-931.25, 1194, 3.125))],
                                  self.lines, 1)

    def test_rest_pair_has_one_reply(self):
        pair = samples(("moved", 0, -931.875, 1194, 3.125), ("stopped", 0, -931.875, 1194, 3.125))
        checks.wire_positions([reply(8, 1, (-931.875, 1194, 3.125))], pair, 1)
        with self.assertRaises(checks.CheckFailed):
            checks.wire_positions([reply(8, 1, (-931.875, 1194, 3.125)), reply(9, 1, (-931.875, 1194, 3.125))],
                                  pair, 1)

    def test_retransmission_deduplicated(self):
        rows = [reply(8, 1, (0, 0, 0)), reply(8, 1, (0, 0, 0)), reply(8, 1, (0, 0, 0), port=50001)]
        self.assertEqual(len(checks.unique_replies(rows, "0x7dfc")), 2)


def hit_lines(*rows, incarnation=1, attempt=1):
    text = "".join(f"gameplay attempt={attempt} outcome=melee_hit source_entity=1 target_entity=2 "
                   f"incarnation={incarnation} spawn_id=10863 npc_type=2011 damage={d} hp_before={b} hp_after={a}\n"
                   for d, b, a in rows)
    text += "gameplay attempt=1 outcome=npc_died entity_id=2 incarnation=1 spawn_id=10863 npc_type=2011\n"
    trace = Trace(text)
    return trace.gameplay("melee_hit"), trace.gameplay("npc_died")[0]


class Kill(unittest.TestCase):
    def chain(self, hits, died):
        return checks.hit_chain(hits, died, attempt="1", player=1, rat=2, incarnation=1, spawn_id=10863,
                                npc_type=2011, max_hp=11, damage_range=(1, 3), hit_range=(4, 11))

    def test_seeded_fresh_server_sequence(self):
        # Rust thread: a fresh server rolls 2, 2, 2, 3, 2 and the rat dies on the fifth hit.
        self.assertEqual(self.chain(*hit_lines((2, 11, 9), (2, 9, 7), (2, 7, 5), (3, 5, 2), (2, 2, 0))),
                         [2, 2, 2, 3, 2])

    def test_hit_on_dead_rat_rejected(self):
        with self.assertRaises(checks.CheckFailed):
            self.chain(*hit_lines((3, 11, 8), (3, 8, 5), (3, 5, 2), (2, 2, 0), (1, 0, 0)))

    def test_overkill_clamps_to_zero(self):
        self.chain(*hit_lines((3, 11, 8), (3, 8, 5), (3, 5, 2), (3, 2, 0)))

    def test_rejections(self):
        for rows in (((2, 11, 9), (2, 9, 7), (2, 7, 5)),  # alive at the end / too few
                     ((2, 11, 9), (2, 8, 6), (3, 6, 3), (3, 3, 0)),  # chain gap
                     ((4, 11, 7), (3, 7, 4), (3, 4, 1), (1, 1, 0)),  # damage over 3
                     ((2, 10, 8), (3, 8, 5), (3, 5, 2), (2, 2, 0)),  # does not start at 11
                     ((2, 11, 9), (2, 9, 7), (2, 7, 5), (3, 5, 1), (1, 1, 0))):  # wrong hp_after
            with self.assertRaises(checks.CheckFailed, msg=rows):
                self.chain(*hit_lines(*rows))
        with self.assertRaises(checks.CheckFailed):
            self.chain(*hit_lines((3, 11, 8), (3, 8, 5), (3, 5, 2), (2, 2, 0), incarnation=2))
        hits, died = hit_lines((3, 11, 8), (3, 8, 5), (3, 5, 2), (2, 2, 0))
        late = Trace("\n".join([died.raw] + [h.raw for h in hits]) + "\n")
        with self.assertRaises(checks.CheckFailed):  # hits after the death line
            self.chain(late.gameplay("melee_hit"), late.gameplay("npc_died")[0])


class HeldAttack(unittest.TestCase):
    """The kill-respawn resume assertion: one OP_AutoAttack 1 (the re-arm), no 0."""

    def sources(self, observer_extra=(), trace_extra=()):
        return {"observer": [{"on": 1, "sequence": 9, "t": 5.0}, *observer_extra],
                "client_trace": [{"on": 1, "wire_seq": 9, "n": 25, "command_id": "journey-attack-k1"}, *trace_extra]}

    def check(self, sources):
        checks.auto_attack_window(sources, died_at=20.0, rearm_command="journey-attack-k1")

    def test_clean(self):
        self.check(self.sources())
        self.check({"client_trace": self.sources()["client_trace"]})  # client-api mode

    def test_failures(self):
        cases = [
            self.sources(observer_extra=[{"on": 1, "sequence": 14, "t": 31.0}]),  # new attack-on after the kill
            self.sources(trace_extra=[{"on": 1, "wire_seq": 14, "n": 60, "command_id": "journey-target-respawned"}]),
            self.sources(observer_extra=[{"on": 0, "sequence": 12, "t": 24.0}]),  # attack dropped while held
            self.sources(trace_extra=[{"on": None, "wire_seq": 12, "n": 40, "command_id": None}]),  # undecodable
            {"observer": [{"on": 1, "sequence": 9, "t": 25.0}]},  # only ON is after the death
            {"client_trace": [{"on": 1, "wire_seq": 9, "n": 25, "command_id": "journey-attack-hold-3"}]},
            {"observer": [{"on": 1, "sequence": 9, "t": 5.0}],
             "client_trace": [{"on": 1, "wire_seq": 10, "n": 25, "command_id": "journey-attack-k1"}]},  # disagree
            {"observer": [], "client_trace": self.sources()["client_trace"]},  # observer missed the re-arm
        ]
        for case in cases:
            with self.assertRaises(checks.CheckFailed, msg=case):
                self.check(case)

    def test_renewal_receipts(self):
        good = {"terminal": True, "status": "applied_local",
                "evidence": {"kind": "lease_extended", "extends": "journey-attack-k1", "lease_ms": 5000}}
        self.assertIsNone(checks.renewal_ok(good, "journey-attack-k1"))
        for bad in ({**good, "terminal": False}, {**good, "status": "refused", "reason": "not_ready"},
                    {**good, "evidence": {"kind": "attack_on"}},
                    {**good, "evidence": {"kind": "lease_extended", "extends": None}}):
            self.assertIsNotNone(checks.renewal_ok(bad, "journey-attack-k1"), bad)


class AttackConfirmation(unittest.TestCase):
    """Offline controls for the confirmed attack receipt (bump-eqoxide a297c1a)."""

    def receipt(self, **evidence):
        ev = {"kind": "attributed_swing", "target_entity": 2, "target_command": "journey-target-1", "combat_id": 7,
              "ack_to_swing_ms": 3504, "loss_since_on": {"inbound_gaps": 0, "resent": 0}, "packets": [23, 29]}
        ev.update(evidence)
        return {"id": "journey-attack-k1", "status": "confirmed", "terminal": True, "evidence": ev}

    def check(self, receipt):
        return checks.attack_confirmed(receipt, rat=2, target_command="journey-target-1", min_ack_to_swing_ms=400)

    def test_good_receipt(self):
        self.assertEqual(self.check(self.receipt()), [23, 29])
        self.assertEqual(self.check(self.receipt(loss_since_on={"inbound_gaps": 0, "resent": 3})), [23, 29])

    def test_bad_receipts(self):
        bad = [
            {**self.receipt(), "status": "unknown", "reason": "no_server_evidence_within_window"},
            {**self.receipt(), "status": "sent", "terminal": False},
            {**self.receipt(), "terminal": 1},
            self.receipt(kind="lease_extended"),
            self.receipt(target_entity=3),
            self.receipt(target_entity=True),
            self.receipt(target_command=None),
            self.receipt(target_command="journey-target-respawned"),
            self.receipt(combat_id=-1),
            self.receipt(ack_to_swing_ms=399),
            self.receipt(ack_to_swing_ms=400.5),
            self.receipt(ack_to_swing_ms=None),
            self.receipt(loss_since_on={"inbound_gaps": 1, "resent": 0}),
            self.receipt(loss_since_on={"inbound_gaps": False, "resent": 0}),
            self.receipt(loss_since_on={"inbound_gaps": 0}),
            self.receipt(loss_since_on={"inbound_gaps": 0, "resent": -1}),
            self.receipt(packets=[23]),
            self.receipt(packets=[29, 23]),
            self.receipt(packets=[23, True]),
        ]
        extra = self.receipt()
        extra["evidence"]["extra"] = 1
        bad.append(extra)
        for receipt in bad:
            with self.assertRaises(checks.CheckFailed, msg=receipt):
                self.check(receipt)

    def rows(self, **swing):
        on = {"n": 23, "dir": "out", "opcode_name": "OP_AUTO_ATTACK", "reliable": True,
              "command_id": "journey-attack-k1", "first_byte": 1, "wire_seq": 9, "at_ms": 4312}
        hit = {"n": 29, "dir": "in", "opcode_name": "OP_DAMAGE", "reliable": True, "wire_seq": 14,
               "arrived_at_ms": 7975, "fields": {"source": 1, "target": 2, "type": 4, "spell": 65535, "damage": 2}}
        fields = swing.pop("fields", {})
        hit = {**hit, **swing, "fields": {**hit["fields"], **fields}}
        return [on, hit]

    def find(self, rows, on_command="journey-attack-k1"):
        return checks.confirming_rows([23, 29], rows, on_command=on_command, player=1, rat=2,
                                      melee_types=F.MELEE_DAMAGE_TYPES, no_spell=F.NO_SPELL)

    def test_rows_named_by_evidence(self):
        on, swing = self.find(self.rows())
        self.assertEqual((on["wire_seq"], swing["wire_seq"]), (9, 14))
        self.find(self.rows(fields={"damage": 0}))  # a miss counts
        for t in F.MELEE_DAMAGE_TYPES:
            self.find(self.rows(fields={"type": t}))

    def test_rows_refused(self):
        bad = [self.rows(fields={"source": 2, "target": 1}), self.rows(fields={"target": 3}),
               self.rows(fields={"type": 8}), self.rows(fields={"spell": 12}), self.rows(fields={"damage": -4}),
               self.rows(dir="out"), self.rows(opcode_name="OP_MOB_HEALTH"), self.rows(reliable=False),
               self.rows(wire_seq=None)]
        for rows in bad:
            with self.assertRaises(checks.CheckFailed, msg=rows):
                self.find(rows)
        rows = self.rows()
        rows[0]["first_byte"] = 0
        with self.assertRaises(checks.CheckFailed):
            self.find(rows)
        with self.assertRaises(checks.CheckFailed):
            self.find(self.rows(), on_command="journey-attack-1")
        with self.assertRaises(checks.CheckFailed):
            self.find(self.rows()[:1])
        with self.assertRaises(checks.CheckFailed):
            self.find(self.rows() + [self.rows()[0]])  # a duplicate n

    def hit(self, damage, before, incarnation=1, target=2):
        return parse_line(f"gameplay attempt=1 outcome=melee_hit source_entity=1 target_entity={target} "
                          f"incarnation={incarnation} spawn_id=1 npc_type=1 damage={damage} hp_before={before} "
                          f"hp_after={before - damage}")

    def test_swing_matches_wire_and_server(self):
        damage_rows = [{"sequence": s, "source": 1, "target": 2, "type": 4, "spell": 65535, "damage": d}
                       for s, d in ((10, 2), (12, 2), (14, 2), (16, 3))]
        hits = [self.hit(2, 11), self.hit(2, 9), self.hit(2, 7), self.hit(3, 5)]
        swing = self.rows()[1]
        match = checks.swing_matches_wire(swing, damage_rows, hits, player=1, rat=2, incarnation=1)
        self.assertEqual(match["index"], 2)
        with self.assertRaises(checks.CheckFailed):  # no wire reply with that sequence
            checks.swing_matches_wire({**swing, "wire_seq": 15}, damage_rows, hits, player=1, rat=2, incarnation=1)
        with self.assertRaises(checks.CheckFailed):  # the wire body differs from the client's claim
            checks.swing_matches_wire({**swing, "fields": {**swing["fields"], "damage": 3}}, damage_rows, hits,
                                      player=1, rat=2, incarnation=1)
        with self.assertRaises(checks.CheckFailed):  # the paired server line is another incarnation
            checks.swing_matches_wire(swing, damage_rows, hits[:2] + [self.hit(2, 7, incarnation=2)] + hits[3:],
                                      player=1, rat=2, incarnation=1)
        with self.assertRaises(checks.CheckFailed):  # two wire replies under one sequence
            checks.swing_matches_wire(swing, damage_rows + [damage_rows[2]], hits + [hits[2]],
                                      player=1, rat=2, incarnation=1)


class AttackTiming(unittest.TestCase):
    def timing(self, **kw):
        args = {"ack_t": 10.0, "swing_t": 13.646, "earlier_ts": [10.145], "claimed_ms": 3646, "min_ms": 400,
                "slack": 0.010, "max_understate": 0.250}
        args.update(kw)
        return checks.attack_timing(**args)

    def test_good(self):
        out = self.timing()
        self.assertEqual(out["ack_to_swing_s"], 3.646)
        self.assertEqual(out["earlier_swings_after_ack_s"], [0.145])
        self.timing(earlier_ts=[], swing_t=10.4, claimed_ms=400)
        # The client stamps the ACK late, so it may understate (live: about 5 ms); one-sided bound.
        self.assertEqual(self.timing(claimed_ms=3600)["claim_understated_s"], 0.046)

    def test_refused(self):
        for kw in ({"swing_t": 10.389, "claimed_ms": 400},  # under 400 ms after the ACK
                   {"claimed_ms": 400},  # the claim disagrees with the observer by 3.2 s
                   {"claimed_ms": 3660},  # claims 14 ms more than observed
                   {"claimed_ms": 3390},  # understates by 256 ms
                   {"earlier_ts": [10.145, 10.5]}):  # an earlier swing had already qualified
            with self.assertRaises(checks.CheckFailed, msg=kw):
                self.timing(**kw)

    def test_client_clock_whole_ms(self):
        # Live 20261129T015442Z-b628bf: arrived 8029 ms, claim 3647 ms; ms / 1000 is not exact in floats.
        ack_ms = 8029 - 3647
        out = checks.attack_timing(ack_t=ack_ms / 1000, swing_t=8029 / 1000, earlier_ts=[4528 / 1000],
                                   claimed_ms=3647, min_ms=400, slack=F.CLIENT_TIME_SLACK,
                                   max_understate=F.CLIENT_TIME_SLACK)
        self.assertEqual(out["ack_to_swing_s"], 3.647)
        with self.assertRaises(checks.CheckFailed):
            checks.attack_timing(ack_t=ack_ms / 1000, swing_t=8029 / 1000, earlier_ts=[], claimed_ms=3646,
                                 min_ms=400, slack=F.CLIENT_TIME_SLACK, max_understate=F.CLIENT_TIME_SLACK)

    def test_client_api_false_claim_refused(self):
        # Client-api run 20261129T015720Z-ab030f: on sent 4382 ms; swings at 4537 (seq 13), 8036 (seq 15,
        # confirmed with 3644 ms) and 11539 (seq 17). A receipt naming seq 17 with ack_to_swing_ms 400
        # implies an ACK 6757 ms after the send, which hides the earlier qualifying swing; refused.
        with self.assertRaises(checks.CheckFailed):
            checks.implied_ack_ms(on_at=4382, swing_at=11539, claimed_ms=400, max_send_to_ack_ms=F.MAX_SEND_TO_ACK_MS)
        self.assertEqual(checks.implied_ack_ms(on_at=4382, swing_at=8036, claimed_ms=3644,
                                               max_send_to_ack_ms=F.MAX_SEND_TO_ACK_MS), 4392)
        with self.assertRaises(checks.CheckFailed):  # an ACK before the send
            checks.implied_ack_ms(on_at=4382, swing_at=8036, claimed_ms=3700, max_send_to_ack_ms=250)

    def test_observer_on_ack(self):
        on = {"direction": "client_to_server", "opcode": "0x109d", "on": 1, "sequence": 0xFFFF, "src_port": 7,
              "monotonic": 5.0}
        early = {"direction": "server_to_client", "ACK": 0xFFFF, "dst_port": 7, "monotonic": 4.9}
        other_port = {"direction": "server_to_client", "ACK": 0xFFFF, "dst_port": 8, "monotonic": 5.001}
        behind = {"direction": "server_to_client", "ACK": 0xFFFE, "dst_port": 7, "monotonic": 5.001}
        wrapped = {"direction": "server_to_client", "ACK": 1, "dst_port": 7, "monotonic": 5.002}
        resend = dict(on, monotonic=5.5)
        out = checks.observer_on_ack([early, on, other_port, behind, resend, wrapped], 0xFFFF)
        self.assertEqual((out["ack"], out["copies"], out["on"]), (wrapped, 2, on))
        self.assertIsNone(checks.observer_on_ack([early, wrapped], 0xFFFF))
        self.assertIsNone(checks.observer_on_ack([on, early, behind], 0xFFFF)["ack"])

    def test_replayed_later_swing_refused(self):
        # Observer run 20261129T013722Z-8eaf26 rebased: ACK, then swings 0.145, 3.646, 7.149 s later.
        # A receipt naming the third swing (sequence 16) with an honest claim must fail.
        with self.assertRaises(checks.CheckFailed):
            self.timing(swing_t=17.149, claimed_ms=7149, earlier_ts=[10.145, 13.646])

    def test_rearm_states(self):
        checks.rearm_states(["accepted", "sent", "confirmed"])
        checks.rearm_states(["sent", "confirmed"])
        for bad in (["accepted", "confirmed"], ["confirmed"], ["sent"], ["sent", "unknown"],
                    ["sent", "confirmed", "sent"], ["accepted", "sent", "accepted", "sent", "confirmed"]):
            with self.assertRaises(checks.CheckFailed, msg=bad):
                checks.rearm_states(bad)

    def test_conflicting_copy_refused(self):
        d = {"direction": "server_to_client", "opcode": "0x6f15", "sequence": 14, "dst_port": 5, "source": 1,
             "target": 2, "type": 4, "spell": 65535, "damage": 2, "payload_hex": "aa"}
        hit = parse_line("gameplay attempt=1 outcome=melee_hit source_entity=1 target_entity=2 incarnation=1 "
                         "spawn_id=1 npc_type=1 damage=2 hp_before=9 hp_after=7")
        swing = {"wire_seq": 14, "fields": {"source": 1, "target": 2, "type": 4, "spell": 65535, "damage": 2}}
        checks.swing_matches_wire(swing, [d], [hit], player=1, rat=2, incarnation=1, all_rows=[d, dict(d)])
        other = {**d, "damage": 3, "payload_hex": "bb"}
        with self.assertRaises(checks.CheckFailed):
            checks.swing_matches_wire(swing, [d], [hit], player=1, rat=2, incarnation=1, all_rows=[d, other])
        checks.swing_matches_wire(swing, [d], [hit], player=1, rat=2, incarnation=1,
                                  all_rows=[d, {**other, "dst_port": 6}])  # another peer's stream


class TransactionsUnblocked(unittest.TestCase):
    def test_clear(self):
        self.assertEqual(checks.transactions_unblocked(
            {"transactions_blocked_until_relog": False, "transactions_blocked_by": None})["by_present"], True)
        self.assertFalse(checks.transactions_unblocked({"transactions_blocked_until_relog": False})["by_present"])

    def test_blocked_or_malformed(self):
        for state in ({"transactions_blocked_until_relog": True, "transactions_blocked_by": None},
                      {"transactions_blocked_until_relog": False,
                       "transactions_blocked_by": {"command": "buy", "reason": "not_ready"}},
                      {"transactions_blocked_until_relog": 0, "transactions_blocked_by": None},
                      {"transactions_blocked_until_relog": None},
                      {"transactions_blocked_by": None}, {}):
            with self.assertRaises(checks.CheckFailed, msg=state):
                checks.transactions_unblocked(state)


class Motion(unittest.TestCase):
    """Offline controls for the motion variant's checks (bump-eqoxide fb883ca)."""

    def test_units(self):
        self.assertEqual([checks.wire_heading(h) for h in (0.0, 90.0, 180.0, 270.0, 359.9)], [0, 1536, 1024, 512, 0])
        self.assertEqual(checks.server_quantize(-931.999), -931.875)
        self.assertEqual(checks.server_quantize(-928.5169), -928.5)
        self.assertAlmostEqual(checks.facing_degrees([-927.8, 1194.0], [-935.0, 1194.0]), 90.0)
        self.assertAlmostEqual(checks.facing_degrees([0, 0], [0, 5]), 0.0)
        self.assertAlmostEqual(checks.facing_degrees([0, 0], [5, 0]), 270.0)
        self.assertEqual(checks.overshoot([-932.0, 1194.0], [-932.5, 1194.0], [-928.5, 1194.0]), -0.5)
        self.assertEqual(checks.overshoot([-933.0, 1194.0], [-932.5, 1194.0], [-928.5, 1194.0]), 0.5)

    def receipt(self, **completion):
        c = {"result": "arrived", "at_ms": 900, "final_position": [-932.0, 1194.0, 0.0], "distance_2d": 0.49, "dz": None,
             "elapsed_ms": 99, "corrections": 0, "fell": False, "server_position": None,
             "rest_update": {"n": 16, "seq": 2}}
        c.update(completion)
        return {"id": "g", "status": "applied_local", "terminal": True, "completion_pending": False,
                "evidence": {"kind": "controller_goal"}, "completion": c}

    def test_completion(self):
        c = checks.completed_receipt(self.receipt(), kind="controller_goal", results=("arrived",))
        checks.goto_completion(c)
        for bad in ({**self.receipt(), "completion_pending": True}, {**self.receipt(), "status": "refused"},
                    self.receipt(result="timeout"), {**self.receipt(), "evidence": {"kind": "controller_jump"}}):
            with self.assertRaises(checks.CheckFailed, msg=bad):
                checks.completed_receipt(bad, kind="controller_goal", results=("arrived",))
        for bad in (self.receipt(fell=0)["completion"], self.receipt(corrections=-1)["completion"],
                    {k: v for k, v in self.receipt()["completion"].items() if k != "rest_update"}):
            with self.assertRaises(checks.CheckFailed, msg=bad):
                checks.goto_completion(bad)

    def row(self, **fields):
        f = {"sequence": 2, "position": [-932.0062866210938, 1194.0, 3.125], "delta": [0.0, 0.0, 0.0], "heading": 1536,
             "animation": 0, "reason": "rest"}
        f.update(fields)
        return {"n": 16, "dir": "out", "opcode_name": "OP_CLIENT_UPDATE", "command_id": "g", "fields": f}

    def test_named_and_observed(self):
        row = checks.named_update({"n": 16, "seq": 2}, {16: self.row()}, owner="g", reasons=("rest",))
        for ref, rows in (({"n": 16, "seq": 3}, {16: self.row()}), ({"n": 17, "seq": 2}, {16: self.row()}),
                          ({"n": 16, "seq": 2}, {16: {**self.row(), "command_id": "other"}}),
                          ({"n": 16, "seq": 2}, {16: self.row(reason="keepalive")})):
            with self.assertRaises(checks.CheckFailed):
                checks.named_update(ref, rows, owner="g", reasons=("rest",))
        seen = {"update_sequence": 2, "position": [-932.0062866210938, 1194.0, 3.125], "delta": [0.0, 0.0, 0.0],
                "heading": 1536, "animation": 0}
        self.assertEqual(checks.observed_update([seen], row), seen)
        for bad in ([], [seen, seen], [{**seen, "position": [-932.0, 1194.0, 3.125]}], [{**seen, "animation": 14}]):
            with self.assertRaises(checks.CheckFailed, msg=bad):
                checks.observed_update(bad, row)
        later = [{**seen, "update_sequence": 3}]
        checks.rest_is_final(later)
        with self.assertRaises(checks.CheckFailed):  # a moving update captured after the rest
            checks.rest_is_final(later + [{**seen, "update_sequence": 4, "delta": [-1.0, 0.0, 0.0], "animation": 14}])
        stop = parse_line("gameplay attempt=1 outcome=stopped sequence=2 x=-932 y=1194 z=3.125")
        checks.server_stop_matches(stop, seen["position"])
        with self.assertRaises(checks.CheckFailed):
            checks.server_stop_matches(stop, [-932.2, 1194.0, 3.125])

    def test_airborne_arc(self):
        # Live 20261129T163405Z-1f21de: two arc updates, one rest on landing.
        up = lambda s, z, dz, a: {"update_sequence": s, "position": [-927.7964477539062, 1194.0, z],
                                  "delta": [0.0, 0.0, dz], "animation": a}
        arc = [up(7, 4.221301078796387, 1.0963, 2), up(8, 6.323692321777344, 2.1024, 5), up(9, 3.125, 0.0, 0)]
        out = checks.airborne_arc(arc, ground_z=3.125, start_xy=[-927.7964477539062, 1194.0], rest_sequence=9)
        self.assertEqual(out["airborne_updates"], 2)
        for bad in (arc[2:], arc[:2] + [up(9, 4.0, 0.0, 0)], arc + [up(10, 3.125, 0.0, 0)],
                    arc[:1] + [up(8, 6.0, 0.0, 0)] + arc[2:]):
            with self.assertRaises(checks.CheckFailed, msg=bad):
                checks.airborne_arc(bad, ground_z=3.125, start_xy=[-927.7964477539062, 1194.0], rest_sequence=9)
        with self.assertRaises(checks.CheckFailed):  # landed somewhere else
            checks.airborne_arc(arc, ground_z=3.125, start_xy=[-927.0, 1194.0], rest_sequence=9)
        with self.assertRaises(checks.CheckFailed):  # above ground with no vertical motion, animation set
            checks.airborne_arc([up(7, 4.2, 0.0, 2)] + arc[1:], ground_z=3.125,
                                start_xy=[-927.7964477539062, 1194.0], rest_sequence=9)

    def test_capture_and_sequences(self):
        checks.capture_complete([0, 1, 2], [0, 1, 2])
        checks.capture_complete([0, 1, 2], [0, 1, 2, 3])  # one not drained yet
        for observed, traced in (([0, 2], [0, 1, 2]), ([0, 1], [0, 1, 2, 3]), ([0, 1, 2], [0, 1, 3])):
            with self.assertRaises(checks.CheckFailed, msg=(observed, traced)):
                checks.capture_complete(observed, traced)
        checks.sequences_progress([{"update_sequence": s} for s in (65534, 65535, 0, 1)])
        with self.assertRaises(checks.CheckFailed):
            checks.sequences_progress([{"update_sequence": s} for s in (3, 5)])

    def test_arc_rejections_accounted(self):
        u = lambda s, x, z: {"update_sequence": s, "position": [x, 1194.0, z]}
        reject = parse_line("entry attempt=1 stage=gameplay outcome=rejected outside_hunting_approach")
        window = [u(10, -928.0, 3.125), u(11, -928.5, 6.3), u(12, -928.5, 4.2), u(13, -928.5, 3.125)]
        out = checks.arc_rejections_accounted(window, [reject, reject], attempt="1")
        self.assertEqual(out["rejected_sequences_by_rule"], [11, 12])
        for lines in ([reject], [reject] * 3,
                      [reject, parse_line("entry attempt=1 stage=gameplay outcome=rejected movement_too_fast")],
                      [reject, parse_line("entry attempt=2 stage=gameplay outcome=rejected outside_hunting_approach")]):
            with self.assertRaises(checks.CheckFailed, msg=[l.raw for l in lines]):
                checks.arc_rejections_accounted(window, lines, attempt="1")
        with self.assertRaises(checks.CheckFailed):  # an x step off the strip hidden by an altitude rejection
            checks.arc_rejections_accounted(window + [u(14, -934.5, 6.0)], [reject] * 3, attempt="1")


class ServerModel(unittest.TestCase):
    """The server position rule model against both revisions' rules (play.rs update)."""

    def u(self, s, x, z=3.125, dx=0.0, dz=0.0, anim=0, y=1194.0):
        return {"update_sequence": s, "position": [x, y, z], "delta": [dx, 0.0, dz], "animation": anim,
                "heading_delta": 0}

    def sim(self, updates, area):
        return checks.simulate_server(updates, area, F.SEED_XYZ, areas=F.SERVER_AREAS)

    def test_strip_rejects_arc_and_ignores_rest_in_place(self):
        out = self.sim([self.u(1, -928.0, dx=-3, anim=14), self.u(2, -928.5), self.u(3, -928.5, 6.3, dz=2, anim=5),
                        self.u(4, -928.5), self.u(5, -935.0, dx=-1, anim=14)], "strip")
        self.assertEqual(out, [[("moved", 1, -928.0, 1194.0, 3.125)],
                               [("moved", 2, -928.5, 1194.0, 3.125), ("stopped", 2, -928.5, 1194.0, 3.125)],
                               [("rejected", "outside_hunting_approach")], [],
                               [("rejected", "outside_hunting_approach")]])

    def test_box_jump_in_place_and_band_truncation(self):
        out = self.sim([self.u(1, -925.0, 4.2158, dz=1.09, anim=2), self.u(2, -925.0, 6.32, dz=2.1, anim=5),
                        self.u(3, -925.0)], "box")
        self.assertEqual(out, [[("moved", 1, -925.0, 1194.0, 4.125)], [("moved", 2, -925.0, 1194.0, 6.25)],
                               [("moved", 3, -925.0, 1194.0, 3.125), ("stopped", 3, -925.0, 1194.0, 3.125)]])
        # Inside the 1-unit band a sample is grounded and snaps to the floor: no change, no line.
        self.assertEqual(self.sim([self.u(1, -925.0, 4.1, dz=0.9, anim=2)], "box"), [[]])

    def test_box_area_and_airborne_never_stops(self):
        out = self.sim([self.u(1, -990.0, dx=-5, anim=14), self.u(2, -925.0, 12.2, dz=1, anim=5),
                        self.u(3, -930.0, dx=-5, anim=14), self.u(4, -930.0, 5.0)], "box")
        self.assertEqual(out[0], [("rejected", "outside_walkable_area")])
        self.assertEqual(out[1], [("rejected", "outside_walkable_area")])  # above floor + 8
        self.assertEqual(out[2], [("moved", 3, -930.0, 1194.0, 3.125)])
        self.assertEqual(out[3], [("moved", 4, -930.0, 1194.0, 5.0)])  # an airborne rest-shaped sample only moves

    def test_stop_rule_differs(self):
        moving = self.u(1, -928.0, dx=-3, anim=14)
        creep = dict(self.u(2, -928.0, dz=0.5, anim=4))  # zero planar delta, with vertical delta and animation
        self.assertEqual(self.sim([moving, creep], "strip")[1], [("stopped", 2, -928.0, 1194.0, 3.125)])
        self.assertEqual(self.sim([moving, creep], "box")[1], [])  # f44aee1: still needs vd 0 and animation 0
        turning = dict(self.u(2, -929.0), heading_delta=3)  # rest-shaped at a new position, turning
        for area in ("strip", "box"):
            self.assertEqual(self.sim([moving, turning], area)[1], [("moved", 2, -929.0, 1194.0, 3.125)])

    def test_matches_and_arc(self):
        lines = [("moved", 2, -925.0, 1194.0, 4.25), ("moved", 3, -925.0, 1194.0, 6.25),
                 ("moved", 4, -925.0, 1194.0, 4.5), ("moved", 5, -925.0, 1194.0, 3.125),
                 ("stopped", 5, -925.0, 1194.0, 3.125)]
        checks.server_matches_model([[l] for l in lines], lines)
        with self.assertRaises(checks.CheckFailed):
            checks.server_matches_model([[l] for l in lines[:-1]], lines)
        out = checks.arc_on_server(lines, floor_z=3.125, max_rise=8.0, landing_sequence=5)
        self.assertEqual(out["airborne_z"], [4.25, 6.25, 4.5])
        checks.arc_on_server([("moved", 3, -925.0, 1194.0, 6.625)] + lines[3:], floor_z=3.125, max_rise=8.0,
                             landing_sequence=5)  # one airborne sample: the floor ends show the rise and fall
        floor = ("moved", 3, -925.0, 1194.0, 3.125)
        for bad, seq in ((lines[:2] + [("stopped", 3, -925.0, 1194.0, 6.25)] + lines[2:], 5),
                         ([lines[1], lines[0]] + lines[2:], 5), (lines, 4), (lines[:4], 5),
                         ([("moved", 2, -925.0, 1194.0, 4.3)] + lines[1:], 5),
                         ([lines[0], floor, lines[2]] + lines[3:], 5),  # air, floor, air: not one run
                         ([lines[0], lines[1], lines[2], ("stopped", 5, -925.0, 1194.0, 3.125)], 5),  # no grounded moved
                         ([("stopped", 5, -925.0, 1194.0, 3.125)] + lines[:4], 5)):  # the stop first
            with self.assertRaises(checks.CheckFailed, msg=bad):
                checks.arc_on_server(bad, floor_z=3.125, max_rise=8.0, landing_sequence=seq)


class Corrections(unittest.TestCase):
    """98fc209: a rejection answered with the server's pose, at most once a second until a sample is accepted."""

    def u(self, s, x, t, dx=-3.0, anim=14):
        return {"update_sequence": s, "position": [x, 1194.0, 3.125], "delta": [dx, 0.0, 0.0], "animation": anim,
                "heading_delta": 0, "t": t}

    def test_model_and_schedule(self):
        ups = [self.u(1, -980.0, 0.0), self.u(2, -990.0, 0.3), self.u(3, -1000.0, 0.6), self.u(4, -1010.0, 1.4),
               self.u(5, -983.0, 1.6), self.u(6, -990.0, 1.7)]
        expected = checks.simulate_server(ups, "box-corrected", F.SEED_XYZ, areas=F.SERVER_AREAS)
        self.assertEqual(expected[1], [("rejected", "outside_walkable_area"),
                                       ("corrected?", "outside_walkable_area", -980.0, 1194.0, 3.125)])
        rej, cor = ("rejected", "outside_walkable_area"), ("corrected", "outside_walkable_area", -980.0, 1194.0, 3.125)
        cor5 = ("corrected", "outside_walkable_area", -983.0, 1194.0, 3.125)
        actual = [("moved", 1, -980.0, 1194.0, 3.125), rej, cor, rej, rej, cor, ("moved", 5, -983.0, 1194.0, 3.125),
                  rej, cor5]
        produced = checks.align_model(expected, actual)
        out = checks.correction_schedule(ups, produced, interval=1.0, slack=0.05)
        self.assertEqual(out, {"correction_gaps_s": [1.1], "rejections_held_by_rate_limit": 1})
        # The accepted sample 5 resets the limit, so sample 6 is corrected at once.
        with self.assertRaises(checks.CheckFailed):  # corrections 0.3 s apart with nothing accepted between
            checks.correction_schedule(ups, checks.align_model(expected, actual[:3] + [rej, cor] + actual[4:]),
                                       interval=1.0, slack=0.05)
        with self.assertRaises(checks.CheckFailed):  # a correction at the wrong pose
            checks.align_model(expected, actual[:2] + [("corrected", "outside_walkable_area", -990.0, 1194.0, 3.125)]
                               + actual[3:])
        with self.assertRaises(checks.CheckFailed):  # a rejection left uncorrected 1.1 s after the last correction
            checks.correction_schedule(ups, checks.align_model(expected, actual[:5] + actual[6:]), interval=1.0,
                                       slack=0.05)
        # On f44aee1 the same updates produce no corrections at all.
        plain = checks.simulate_server(ups, "box", F.SEED_XYZ, areas=F.SERVER_AREAS)
        self.assertFalse(any(l[0] == "corrected?" for ls in plain for l in ls))
        line = parse_line("gameplay attempt=1 outcome=position_corrected reason=outside_walkable_area x=-983.75 "
                          "y=1194 z=3.125")
        self.assertEqual(checks.server_lines([line]), [("corrected", "outside_walkable_area", -983.75, 1194.0, 3.125)])


class SelfReplies(unittest.TestCase):
    def test_echoes_and_corrections_in_order(self):
        mv = ("moved", 1, -980.0, 1194.0, 3.125)
        produced = [[mv], [("rejected", "outside_walkable_area"), ("corrected", "outside_walkable_area", -980.0, 1194.0, 3.125)],
                    [], [("moved", 3, -979.0, 1194.0, 3.125), ("stopped", 3, -979.0, 1194.0, 3.125)]]
        expected = checks.expected_self_replies(produced)
        self.assertEqual([(k, i) for k, i, _ in expected], [("echo", 0), ("correction", 1), ("echo", 3)])
        r = lambda s, x: {"sequence": s, "position": [x, 1194.0, 3.125]}
        matched = checks.match_self_replies(expected, [r(10, -980.0), r(11, -980.0), r(12, -979.0)])
        self.assertEqual(matched[1][2]["sequence"], 11)
        # Timed: each reply at or after the sample it answers. An echo before the rejection fails.
        ups = [{"t": 1.0}, {"t": 2.0}, {"t": 3.0}, {"t": 4.0}]
        rt = lambda s, x, at: {**r(s, x), "monotonic": at}
        checks.match_self_replies(expected, [rt(10, -980.0, 1.01), rt(11, -980.0, 2.01), rt(12, -979.0, 4.01)], ups)
        with self.assertRaises(checks.CheckFailed):  # reply 11 (same pose) sent before rejected sample 1
            checks.match_self_replies(expected, [rt(10, -980.0, 1.01), rt(11, -980.0, 1.7), rt(12, -979.0, 4.01)], ups)
        for bad in ([r(10, -980.0), r(12, -979.0)],  # the correction missing: an echo cannot stand in for it
                    [r(10, -980.0), r(11, -980.0), r(12, -979.0), r(13, -979.0)],  # an unsolicited self update
                    [r(10, -980.0), r(11, -975.0), r(12, -979.0)]):  # the correction at the wrong pose
            with self.assertRaises(checks.CheckFailed, msg=bad):
                checks.match_self_replies(expected, bad)

    def test_no_change_accept_resets_rate_limit(self):
        u = lambda s, x, t, dx=-3.0, anim=14: {"update_sequence": s, "position": [x, 1194.0, 3.125],
                                               "delta": [dx, 0.0, 0.0], "animation": anim, "heading_delta": 0, "t": t}
        ups = [u(1, -980.0, 0.0), u(2, -990.0, 0.3), u(3, -980.0, 0.5, dx=0.0, anim=0), u(4, -990.0, 0.6)]
        expected = checks.simulate_server(ups, "box-corrected", F.SEED_XYZ, areas=F.SERVER_AREAS)
        self.assertEqual(expected[2], [("stopped", 3, -980.0, 1194.0, 3.125)])
        cor = ("corrected", "outside_walkable_area", -980.0, 1194.0, 3.125)
        actual = [("moved", 1, -980.0, 1194.0, 3.125), ("rejected", "outside_walkable_area"), cor,
                  ("stopped", 3, -980.0, 1194.0, 3.125), ("rejected", "outside_walkable_area"), cor]
        out = checks.correction_schedule(ups, checks.align_model(expected, actual), interval=1.0, slack=0.02)
        self.assertEqual(out["correction_gaps_s"], [])  # sample 3 was accepted: the limit reset


class SecretForms(unittest.TestCase):
    def test_forms(self):
        forms = dict(checks.secret_forms('p"a/s s'))
        self.assertEqual(forms["raw"], 'p"a/s s')
        self.assertEqual(forms["json_escaped"], 'p\\"a/s s')
        self.assertEqual(forms["percent_encoded"], "p%22a%2Fs%20s")
        self.assertEqual(forms["form_encoded"], "p%22a%2Fs+s")
        self.assertEqual(forms["percent_every_byte"], "%70%22%61%2F%73%20%73")

    def test_secret_in_strings_keys_and_text(self):
        self.assertEqual(checks.secret_in(b'{"x": "pre%61%2Fb"}', "a/b"), ["raw"])  # decoded string
        self.assertEqual(checks.secret_in(b'{"a/b": 1}', "a/b"), ["raw"])  # an object key
        self.assertEqual(checks.secret_in(b'{"k": "\\u0061/b"}', "a/b"), ["raw"])  # JSON escapes decode
        self.assertEqual(checks.secret_in(b'{"allow_short_password": true}', "true"), [])  # a scalar is not a leak
        self.assertEqual(checks.secret_in(b'{"port": 41553}', "41553"), [])
        self.assertIn("percent_encoded_lower", checks.secret_in(b"stderr: a%2fb", "a/b"))  # text, encoded
        self.assertEqual(checks.secret_in(b'{"x": "clean"}', "a/b"), [])

    def test_json_scalars(self):
        self.assertEqual(checks.json_scalars({"a": True, "b": [1, "s", None], "c": {"d": 2.5}, "e": "x"}),
                         {("a",): ("bool", True), ("b", 0): ("number", 1), ("b", 2): ("null", None),
                          ("c", "d"): ("number", 2.5)})
        self.assertNotEqual(checks.json_scalars({"a": True}), checks.json_scalars({"a": 1}))  # type-aware
        self.assertNotEqual(set(checks.json_scalars({"a.b": 1})), set(checks.json_scalars({"a": {"b": 1}})))

    def test_reviewer_misses(self):
        pw = "w\"r/né"
        # Partly JSON-escaped in plain text (stderr): found after unescaping.
        self.assertTrue(checks.secret_in(b'error: w\\"r\\/n\\u00e9 rejected', pw))
        # The first of two duplicate keys still counts.
        self.assertTrue(checks.secret_in(b'{"k": "w\\"r/n\\u00e9", "k": "clean"}', pw))
        # serde_json leaves non-ASCII raw: the escaped form keeps the letter.
        self.assertEqual(dict(checks.secret_forms(pw))["json_escaped"], 'w\\"r/né')
        # JSON lines are checked by strings and keys.
        self.assertEqual(checks.secret_in(b'{"a": true}\n{"b": "x"}\n', "true"), [])


class RejectionTolerance(unittest.TestCase):
    """guest.Journey.trace: a rejection is tolerated only if first read while its reason was allowed."""

    class Server:
        name = "server1"

        def __init__(self):
            self.lines = []

        def text(self):
            return "".join(l + "\n" for l in self.lines)

    def journey(self):
        import guest
        stub = type("J", (), {})()
        stub.allowed_rejections, stub.tolerated_rejections, stub.result = set(), set(), {}
        stub.variant = "routine"
        return guest.Journey.trace.__get__(stub), stub

    def test_window(self):
        trace, stub = self.journey()
        server = self.Server()
        reject = "entry attempt=1 stage=gameplay outcome=rejected outside_hunting_approach"
        server.lines.append("gameplay attempt=1 outcome=moved sequence=0 x=-925 y=1194 z=3.125")
        trace(server)
        stub.allowed_rejections.add("outside_hunting_approach")
        server.lines.append(reject)
        trace(server)  # read while allowed: tolerated from now on
        stub.allowed_rejections.discard("outside_hunting_approach")
        trace(server)
        server.lines.append(reject)  # the same reason after the window: not tolerated
        with self.assertRaises(checks.CheckFailed):
            trace(server)
        server.lines.pop()
        stub.allowed_rejections.add("outside_hunting_approach")
        server.lines.append("entry attempt=1 stage=gameplay outcome=rejected movement_too_fast")
        with self.assertRaises(checks.CheckFailed):  # another reason is never tolerated
            trace(server)

    def test_position_corrected_only_in_motion(self):
        trace, stub = self.journey()
        server = self.Server()
        server.lines.append("gameplay attempt=1 outcome=position_corrected reason=outside_walkable_area "
                            "x=-983.75 y=1194 z=3.125")
        with self.assertRaises(checks.CheckFailed):  # routine: no correction may ever appear
            trace(server)
        stub.variant = "motion"
        trace(server)  # the motion variant leaves the area on purpose


class Pose(unittest.TestCase):
    def test_round_trip(self):
        pose = checks.parse_pose(b"qeynos2-pose-v1 Clientab 2 -931.25 1194 3.125 1536\n")
        self.assertEqual(pose["xyz"], [-931.25, 1194.0, 3.125])
        line = parse_line("persistence attempt=1 stage=save outcome=ok character=Clientab zone=2 "
                          "x=-931.25 y=1194 z=3.125 heading=1536")
        self.assertTrue(checks.pose_line_matches(line, pose))
        pose["heading"] = 0
        self.assertFalse(checks.pose_line_matches(line, pose))

    def test_shape(self):
        with self.assertRaises(checks.CheckFailed):
            checks.parse_pose(b"qeynos2-pose-v1 Clientab 2 -931.25 1194 3.125\n")
        with self.assertRaises(checks.CheckFailed):
            checks.parse_pose(b"qeynos2-pose-v1 Clientab 2 -931.25 1194 3.125 1536")

    def test_hp_percent(self):
        self.assertEqual(checks.hp_percent(9, 11), 81)


if __name__ == "__main__":
    unittest.main()
