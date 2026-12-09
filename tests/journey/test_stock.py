"""stock.py and stockcompare.py: the client copy's reset and the comparison rules, on synthetic rows."""
import argparse
import contextlib
import copy
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import host  # noqa: E402
import stock  # noqa: E402
import stockcompare as SC  # noqa: E402

NAMES = {"0x000d": "OP_ZoneEntry", "0x000c": "OP_ExpUpdate", "0x000b": "OP_ClientUpdate", "0x0001": "OP_TargetMouse", "0x0002": "OP_MobHealth", "0x0003": "OP_AutoAttack", "0x0004": "OP_Death",
         "0x0005": "OP_DeleteSpawn", "0x0006": "OP_Camp", "0x0007": "OP_Logout", "0x0008": "OP_CancelTrade",
         "0x0009": "OP_WorldClientReady", "0x000a": "OP_Damage", "0x000e": "OP_ZoneChange", "0x000f": "OP_SendCharInfo"}
NAMES.update({"0x0010": "OP_CombatAbility", "0x0011": "OP_Animation", "0x0012": "OP_TargetCommand",
              "0x0013": "OP_SimpleMessage", "0x0014": "OP_PlayerProfile", "0x0015": "OP_HPUpdate",
              "0x0016": "OP_EnduranceUpdate", "0x0017": "OP_MoneyOnCorpse", "0x0018": "OP_Consider", "0x0019": "OP_ClientReady",
              "0x001a": "OP_ChannelMessage"})
OPS = {v: k for k, v in NAMES.items()}


SPAWNS = {"qeynos2": [dict(id=10865, x=0, y=0, entries=[dict(name="a_large_rat", chance=100, level=1)])],
          "qeytoqrg": [dict(id=4451, x=0, y=0, entries=[dict(name="a_large_rat", chance=100, level=1)])]}


SPAWNS["qeytoqrg"][0]["entries"].append(dict(name="fixture_rat", chance=100, level=1))
NPC = dict.fromkeys(SC.loot.TEXTURES, 0) | dict(level=1, race=36, loottable_id=1, light=0,
    armortint_id=0, armortint_red=0, armortint_green=0, armortint_blue=0, skip_global_loot=1)
LOOT = dict(npcs=[dict(NPC, name=n) for n in ("fixture_rat", "a_large_rat")], drops=[], tints=[], tables=[
    dict(id=1, mincash=0, maxcash=1, avgcoin=0, min_expansion=-1, max_expansion=-1)], **{"global": []})
ROSTER = dict(SPAWNS, loot=LOOT)


def app(t, stream, direction, name, body="", client=1):
    return {"layer": "app", "t": t, "stream": stream, "dir": direction, "opcode": OPS[name], "body": body,
            "client": client, "crc": "ok"}


def update(entity: int, x: float = 0.0) -> str:
    """A 46-byte client OP_ClientUpdate at rest for ``entity`` at (x, 0, 0)."""
    return struct.pack("<HH14xf24x", 1, entity, x).hex()


def session_rows(*, native: bool, player=0x4D) -> list[dict]:
    """A zone session: target rat 2, attack, kill at 20 s, camp, logout, back to world; plus disconnects."""
    rows = [app(0.5, "zone", "s2c", "OP_ZoneEntry", spawn("a_large_rat001", 2)),
            app(0.6, "zone", "s2c", "OP_ClientUpdate", server_update(2, -1, 0)),
            app(0.7, "zone", "c2s", "OP_ClientUpdate", update(player)),
            app(1.0, "zone", "c2s", "OP_TargetMouse", "02000000"),
            app(2.0, "zone", "c2s", "OP_AutoAttack", "01000000"),
            app(10.0, "zone", "s2c", "OP_Damage", (struct.pack("<HH", player, 2) + bytes(26)).hex()),
            app(10.07, "zone", "s2c", "OP_ClientUpdate", server_update(2, -1, 0, heading=512)),
            app(12.0, "zone", "s2c", "OP_Damage",
                struct.pack("<HH13xf9x", player, 2, 128.0).hex()),
            app(22.0, "zone", "c2s", "OP_AutoAttack", "00000000"),
            app(30.0, "zone", "c2s", "OP_Camp", "00000000"),
            app(60.0, "zone", "c2s", "OP_Logout"),
            app(60.7, "world", "c2s", "OP_WorldClientReady", client=2),
            {"layer": "session", "t": 70.0, "stream": "login", "dir": "c2s", "kind": "session_disconnect", "client": 3}]
    if native:
        rows += [app(1.02, "zone", "s2c", "OP_MobHealth", "020064"),
                 app(21.9, "zone", "s2c", "OP_Death", "02000000"), app(21.9, "zone", "s2c", "OP_DeleteSpawn", "0200000001"),
                 app(60.02, "zone", "s2c", "OP_CancelTrade"),
                 {"layer": "session", "t": 70.01, "stream": "login", "dir": "s2c", "kind": "session_disconnect",
                  "client": 3}]
    else:
        rows += [app(21.9, "zone", "s2c", "OP_DeleteSpawn", "0200000001")]
    return sorted(rows, key=lambda r: r["t"])


class Compare(unittest.TestCase):
    def facts(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "transcript.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))
            return SC.facts(path, NAMES, 90, ROSTER)

    def test_a_native_run_matches_native(self):
        native = self.facts(session_rows(native=True))
        one = native["rounds"][0]
        self.assertEqual((one["target_answered"], one["death"], one["kill_s"], one["attack_off_s"]),
                         (True, True, 19.9, 0.1))
        self.assertEqual(one["facing"], dict(engagement=True, updates_before_engagement=0, turn_s=0.07,
                                             final_heading_offset=0, hit_heading_matches=True, hits_facing=True, positions=[[-1, 0]],
                                             motion=[[0, 0, 0, 0, 0]], updates=1))
        self.assertEqual(SC.compare(native, [native]), [])

    def test_kick_reply(self):
        rows = session_rows(native=True)
        request = app(10.5, "zone", "c2s", "OP_CombatAbility", struct.pack("<III", 2, 100, 30).hex())
        reply = app(10.52, "zone", "s2c", "OP_Damage", struct.pack("<HHBIi17x", 2, 0x4d, 30, 0xffff, 3).hex())
        rows += [request, reply, app(10.52, "zone", "s2c", "OP_Animation", "4d00010a"),
                 app(10.52, "zone", "s2c", "OP_MobHealth", "02005a")]
        native = self.facts(sorted(rows, key=lambda r: r["t"]))
        self.assertEqual(native["rounds"][0]["kicks"], [dict(request="target 640000001e000000", reply_s=0.02,
                         damage=3, outcome="hit", force=0.0, reply_tail="00" * 13, animation=["010a"], health_reply=True,
                         interval_s=None)])
        self.assertEqual(SC.compare(native, [native]), [])
        missing = self.facts(sorted((r for r in rows if r != reply), key=lambda r: r["t"]))
        self.assertIn("kick.answered_within_1s", {d["check"] for d in SC.compare(missing, [native])})
        big = dict(reply, body=struct.pack("<HHBIi17x", 2, 0x4d, 30, 0xffff, 9).hex())  # above native's 2.0 x base 3
        heavy = self.facts(sorted([big if r is reply else r for r in rows], key=lambda r: r["t"]))
        self.assertIn("kick.damage_within_1_6", {d["check"] for d in SC.compare(heavy, [native])})
        # A second Kick left unanswered is listed, not a crash.
        again = [app(11.5, "zone", "c2s", "OP_CombatAbility", request["body"])]
        once = self.facts(sorted(rows + again, key=lambda r: r["t"]))
        self.assertIn("kick.answered_within_1s", {d["check"] for d in SC.compare(once, [native])})
        # A killing Kick: native's final blow is OP_Death killed by the player, with no OP_Damage.
        death = next(r for r in rows if r.get("opcode") == OPS["OP_Death"])
        killing = [app(21.5, "zone", "c2s", "OP_CombatAbility", request["body"]),
                   dict(death, body=(struct.pack("<II", 2, 0x4d) + bytes(16) + struct.pack("<i", 4) + bytes(4)).hex())]
        killed = self.facts(sorted([r for r in rows if r is not death] + killing, key=lambda r: r["t"]))
        last = killed["rounds"][0]["kicks"][-1]
        self.assertEqual((last["outcome"], last["damage"], last["kill_skill"]), ("kill", 4, 0))
        self.assertIsInstance(SC.compare(native, [killed]), list)  # a killing Kick in a reference: compared, no crash
        # central-7q0u: the kill must name Kick (30) and carry 1-6 damage; another skill or 0 damage is listed.
        def kill(skill, damage):
            body = (struct.pack("<II", 2, 0x4d) + bytes(12) + struct.pack("<Ii", skill, damage) + bytes(4)).hex()
            return self.facts(sorted([r for r in rows if r is not death] + [killing[0], dict(death, body=body)],
                                     key=lambda r: r["t"]))
        listed = lambda f: {d["check"] for d in SC.compare(f, [native])}
        self.assertNotIn("kick.kill_skill_30", listed(kill(30, 4)))
        self.assertNotIn("kick.damage_within_1_6", listed(kill(30, 4)))
        self.assertIn("kick.kill_skill_30", listed(kill(4, 4)))  # hand to hand's damage type
        self.assertIn("kick.damage_within_1_6", listed(kill(30, 0)))

    def test_target_change_requires_swings_after_switch_and_retarget(self):
        rows = session_rows(native=True)
        for r in rows:
            if r.get("opcode") == OPS["OP_Death"]:
                r["body"] += "4d000000"
        rows += [app(10.5, "zone", "c2s", "OP_TargetCommand", "03000000"),
                 app(10.6, "zone", "s2c", "OP_TargetCommand", "03000000"),
                 app(10.7, "zone", "c2s", "OP_TargetMouse", "03000000"),
                 app(10.8, "zone", "s2c", "OP_MobHealth", "030064"),
                 app(16, "zone", "c2s", "OP_TargetMouse", "00000000"),
                 app(21, "zone", "c2s", "OP_TargetMouse", "02000000"),
                 app(21.1, "zone", "s2c", "OP_MobHealth", "020050")]
        swings = [app(t, "zone", "s2c", "OP_SimpleMessage", "7c0000002f01000000000000") for t in (12, 15)]
        native = self.facts(sorted(rows + swings, key=lambda r: r["t"]))
        change = native["rounds"][0]["target_change"]
        self.assertEqual((change["switch_swing_s"], change["switch_swings"], change["swings_while_cleared"]),
                         (1.5, 2, 0))
        self.assertEqual(SC.compare(native, [native]), [])
        stopped = self.facts(sorted((r for r in rows if r.get("opcode") != OPS["OP_Death"]), key=lambda r: r["t"]))
        checks = {d["check"] for d in SC.compare(stopped, [native]) if d["check"].startswith("target_change.")}
        self.assertEqual(checks, {"target_change.switch_swing_within_3.5s", "target_change.switch_swings_at_least_2",
                                  "target_change.retarget_swing_within_3.5s"})
        # A swing that still lands on the first rat while the other is targeted.
        wrong = app(13, "zone", "s2c", "OP_Damage", struct.pack("<HHB", 2, 0x4d, 0).hex() + "00" * 27)
        kept = self.facts(sorted(rows + swings + [wrong], key=lambda r: r["t"]))
        self.assertIn("target_change.other_swings_while_switched", {d["check"] for d in SC.compare(kept, [native])})

    def test_facing_requires_a_turn_and_matching_hit_headings(self):
        rows = session_rows(native=True)
        native = self.facts(rows)
        turn = next(r for r in rows if r["t"] == 10.07)
        missing = self.facts([r for r in rows if r != turn])
        checks = {d["check"] for d in SC.compare(missing, [native])}
        self.assertTrue({"facing.turn_within_1s", "facing.final_heading_within_2"} <= checks)
        early = self.facts(sorted(rows + [dict(turn, t=9)], key=lambda r: r["t"]))
        self.assertEqual(early["rounds"][0]["facing"]["updates_before_engagement"], 1)
        self.assertEqual({d["check"] for d in SC.compare(early, [native])},
                         {"facing.updates_before_engagement", "facing.hit_heading_matches"})
        # A later swing that faces away, announced in its update too, then turned back before the death.
        away = [app(14.0, "zone", "s2c", "OP_ClientUpdate", server_update(2, -1, 0, heading=1536)),
                app(15.0, "zone", "s2c", "OP_Damage", struct.pack("<HH13xf9x", 0x4D, 2, 384.0).hex()),
                app(16.0, "zone", "s2c", "OP_ClientUpdate", server_update(2, -1, 0, heading=512))]
        turned = self.facts(sorted(rows + away, key=lambda r: r["t"]))
        self.assertEqual({d["check"] for d in SC.compare(turned, [native])}, {"facing.hits_facing_within_2"})

    def test_a_server_without_the_death_set_is_listed_not_failed_by_hits(self):
        native = self.facts(session_rows(native=True))
        rust = self.facts(session_rows(native=False))
        self.assertTrue(rust["rounds"][0]["kill_within_cap"])  # the despawn ends the fight
        checks = {d["check"] for d in SC.compare(rust, [native])}
        self.assertEqual(checks, {"sequence", "target_answered", "death", "death_set", "logout_set",
                                  "login_disconnects_answered", "zone_server_types_missing"})

    def test_only_what_every_reference_agrees_on_is_exact(self):
        native = self.facts(session_rows(native=True))
        other = dict(native, rounds=[dict(native["rounds"][0], death_set=["OP_Death"])])
        self.assertNotIn("death_set", {d["check"] for d in SC.compare(native, [native, other])})

    def test_the_order_and_the_client_payloads_are_checked(self):
        native = self.facts(session_rows(native=True))
        self.assertEqual(native["rounds"][0]["sequence"][:3], ["c2s OP_TargetMouse (a_large_rat (spawn2 10865); )",
                                                                "s2c OP_MobHealth (target reply)", "c2s OP_AutoAttack 01000000"])
        swapped = session_rows(native=True)
        for r in swapped:  # attack before target
            if r.get("opcode") == OPS["OP_AutoAttack"] and r["body"] == "01000000":
                r["t"] = 0.5
        payload = session_rows(native=True)
        for r in payload:
            if r.get("opcode") == OPS["OP_Camp"]:
                r["body"] = "01000000"
        others = []
        for changed in ("05000000", "02000100"):  # another spawn, or the rat's ID with high bytes set
            rows = session_rows(native=True)
            for r in rows:
                if r.get("opcode") == OPS["OP_TargetMouse"] and r["body"] == "02000000":
                    r["body"] = changed
            others.append(rows)
        for rows in (swapped, payload, *others):
            self.assertIn("sequence", {d["check"] for d in SC.compare(self.facts(rows), [native])})

    def test_the_death_contents_are_checked_by_role(self):
        def with_death(killer, damage, player=0x4D):
            rows = session_rows(native=True, player=player)
            for r in rows:
                if r.get("opcode") == OPS["OP_Death"]:
                    r["body"] = (bytes.fromhex("02000000") + killer.to_bytes(4, "little") + bytes.fromhex(
                        "0200000000000000ffffffff00000000") + damage.to_bytes(4, "little") + bytes(4)).hex()
                if r.get("opcode") == OPS["OP_Damage"]:
                    r["body"] = "0000" + r["body"][4:]  # damage never names the killer
            return self.facts(sorted(rows, key=lambda r: r["t"]))
        native = with_death(0x4D, 2)
        self.assertEqual(SC.compare(with_death(0x4D, 5), [native]), [])  # the damage roll
        self.assertEqual(SC.compare(with_death(0x4C, 4, player=0x4C), [native]), [])  # another player spawn ID
        self.assertIn("sequence", {d["check"] for d in SC.compare(with_death(0, 2), [native])})

    def test_timer_types_are_not_differences(self):
        native = self.facts(session_rows(native=True))
        ticked = dict(native, server_types=dict(native["server_types"], zone=native["server_types"]["zone"]
                                                 + ["OP_Stamina"]))
        self.assertEqual(SC.compare(ticked, [native]), [])
        self.assertEqual(SC.compare(native, [ticked]), [])

    def test_a_late_logout_or_a_missed_cap_is_a_difference(self):
        native = self.facts(session_rows(native=True))
        slow = dict(native, rounds=[dict(native["rounds"][0], camp_to_logout_s=31.0, kill_within_cap=False)])
        checks = {d["check"] for d in SC.compare(slow, [native])}
        self.assertTrue({"camp_to_logout_29.5_30.5s", "kill_within_cap"} <= checks)


class Relog(unittest.TestCase):
    """central-expg: the log-back-in round is a second zone session, compared under the same rules."""

    def two_rounds(self, *, x2=0.0, exp2="6401000000000000"):
        first = session_rows(native=True) + [app(29.0, "zone", "c2s", "OP_ClientUpdate", update(0x4D))]
        second = []
        for r in session_rows(native=True, player=0x4F):
            if r["stream"] == "zone":
                second.append(dict(r, t=r["t"] + 100, client=9))
        second.append(app(100.4, "zone", "s2c", "OP_ZoneEntry", spawn("a_large_rat002", 0x4E), client=9))
        second.append(app(100.5, "zone", "c2s", "OP_ClientUpdate", update(0x4F, x2), client=9))
        second.append(app(160.7, "world", "c2s", "OP_WorldClientReady", client=8))  # character select again
        for r in first + second:
            if r.get("opcode") == OPS["OP_Death"]:
                r["body"] = "02000000"
        second.append(app(121.9, "zone", "s2c", "OP_ExpUpdate", exp2, client=9))
        rows = sorted(first + second, key=lambda r: r["t"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "transcript.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))
            return SC.facts(path, NAMES, 90, ROSTER)

    def test_two_rounds_match_and_the_relog_position_is_checked(self):
        native = self.two_rounds()
        self.assertEqual([set(r["entry_spawns"]) for r in native["rounds"]], [{2}, {2}])
        self.assertEqual((len(native["rounds"]), native["relog_xy_offsets"]), (2, [0.0]))
        self.assertEqual(SC.compare(native, [native], rounds=2), [])
        moved = self.two_rounds(x2=5.0)
        self.assertIn("relog_at_camp_position", {d["check"] for d in SC.compare(moved, [native], rounds=2)})

    def test_round_two_is_compared_under_its_own_names(self):
        native = self.two_rounds()
        checks = {d["check"] for d in SC.compare(self.two_rounds(exp2="3a00000000000000"), [native], rounds=2)}
        self.assertEqual(checks, {"round2.exp_update"})
        one = dict(native, rounds=native["rounds"][:1], relog_xy_offsets=[])
        self.assertIn("rounds", {d["check"] for d in SC.compare(one, [native], rounds=2)})

    def test_a_relog_needs_a_measured_position_and_references_with_two_rounds(self):
        native = self.two_rounds()
        unmeasured = dict(native, relog_xy_offsets=[])
        self.assertFalse(SC.relog_ok(unmeasured, 2))
        self.assertFalse(SC.relog_ok(dict(native, relog_xy_offsets=[1.003]), 2))  # not rounded down to 1.0
        self.assertIn("relog_at_camp_position", {d["check"] for d in SC.compare(unmeasured, [native], rounds=2)})
        one = dict(native, rounds=native["rounds"][:1], relog_xy_offsets=[])
        self.assertEqual({d["check"] for d in SC.compare(native, [one], rounds=2)}, {"references"})

    def test_restart_login_reply_belongs_to_the_requesting_session(self):
        def packet(t, kind, direction):
            return dict(t=t, kind=kind, dir=direction, stream="login", client=42, layer="session")
        rows = [packet(0, "session_disconnect", "c2s"), packet(0.01, "session_request", "c2s"),
                packet(0.02, "session_disconnect", "s2c")]
        self.assertFalse(SC.stream_facts(rows, [], None, ())["login_disconnects_answered"])

    def test_a_one_round_run_compares_with_the_references_first_round(self):
        native = self.two_rounds()
        one = dict(native, rounds=native["rounds"][:1], relog_xy_offsets=[])
        self.assertEqual(SC.compare(one, [native]), [])  # the default: one round
        self.assertEqual({d["check"] for d in SC.compare(native, [native])}, {"rounds"})  # two played, one asked



def zone_entry(name: str) -> str:
    """A client OP_ZoneEntry: four bytes, then the character's name."""
    return (bytes(4) + name.encode() + b"\0").hex()


def spawn(name: str, entity: int) -> str:
    player = name.startswith("Client")
    body = bytearray(name.encode() + bytes(422 if player else 266))
    n = len(name)
    struct.pack_into("<I", body, n + 1, entity)
    body[n + 5] = 1
    body[n + 10] = 0 if player else 1
    body[n + 24] = 1  # one body type
    body[n + 29] = 100  # HP percent
    struct.pack_into("<I", body, n + 65, 36)  # NPC race with weapon-only equipment
    return body.hex()


class SpawnList(unittest.TestCase):
    def test_shared_xy_and_respawn_identity_with_a_last_name(self):
        roster = {"qeynos2": [dict(id=i, x=-42, y=19, entries=[dict(name=name, chance=100, level=1)])
                              for i, name in [(10722, "guard"), (10796, "rat")]]}
        def entry(entity, suffix):
            name = "guard" + suffix
            n = len(name)
            body = bytearray.fromhex(spawn(name, entity))
            body[n + 87:n + 87] = b"Captain"
            offset = n + 183 + len("Captain")
            struct.pack_into("<5I", body, offset, 152 << 12, 0, (-336) & 0x7ffff, 0, 0)
            return app(0, "zone", "s2c", "OP_ZoneEntry", body.hex())
        rows = [entry(12, "023"), app(1, "zone", "s2c", "OP_Death"), entry(90, "001")]
        labels, initial = SC.session_spawns(rows, lambda r: NAMES[r["opcode"]], roster, "zone", 77)
        self.assertEqual(labels, dict.fromkeys((12, 90), "guard (spawn2 10722, 10796)"))
        self.assertEqual(set(initial), {12})
        self.assertEqual(initial[12]["allowed"], [("guard", 1), ("rat", 1)])

    def test_rolls_suffix_and_reference_byte_agreement(self):
        roster = {"qeynos2": [dict(id=7, x=0, y=0, entries=[dict(name="rat", chance=70, level=1),
                                                             dict(name="rat", chance=10, level=9),
                                                             dict(name="bat", chance=20, level=1)])]}
        def facts(name, last, entity=1, x=0, level=1):
            body = bytearray.fromhex(spawn(name, entity))
            struct.pack_into("<I", body, len(name) + 191, x * 8)
            body[len(name) + 5] = level
            body[-1] = last
            r = app(0, "zone", "s2c", "OP_ZoneEntry", body.hex())
            return {"entry_spawns": SC.session_spawns([r], lambda r: NAMES[r["opcode"]], roster, "zone", 77)[1]}
        def differences(mine, *refs):
            checks = []
            SC.spawn_checks(mine, refs, lambda name, *_: checks.append(name))
            return checks
        rat = facts("rat000", 1)
        self.assertEqual(differences(facts("rat016", 1), rat), [])
        self.assertEqual(differences(facts("rat016", 2), rat), ["spawn_bodies"])
        self.assertEqual(differences(facts("rat016", 2), rat, facts("rat009", 3)), [])
        self.assertEqual(differences(facts("bat009", 9), rat), [])
        self.assertEqual(differences(facts("rat016", 2, level=9), rat), [])
        self.assertEqual(differences(facts("rat016", 2, level=99), rat), ["spawn_names"])
        self.assertEqual(differences(facts("dog001", 0), rat), ["spawn_names"])
        unmapped = facts("rat010", 1, x=5)
        self.assertEqual(differences(unmapped, unmapped), ["spawn_names"])
        self.assertEqual(differences(facts("rat012", 1, entity=2), rat), ["spawn_ids"])


def zoning_rows() -> list[dict]:
    def change(t, stream, direction, zone_id, success, port):
        body = bytearray(100)
        struct.pack_into("<HH", body, 64, zone_id, 0)
        struct.pack_into("<fffIi", body, 76, 1399.5, -625.0, 3.125, 7, success)
        return app(t, stream, direction, "OP_ZoneChange", body.hex(), client=port)

    return [
        app(0.9, "zone", "s2c", "OP_PlayerProfile", bytes(14000).hex(), client=13),
        app(1.6, "zone", "s2c", "OP_HPUpdate", struct.pack("<hIi", 77, 0, 31).hex(), client=13),
        dict(app(0.1, "zone", "s2c", "OP_CancelTrade", client=10), crc=None),  # seed leftover
        app(1.0, "zone", "c2s", "OP_ClientUpdate", update(77, -625.0), client=13),
        app(1.5, "zone", "c2s", "OP_ClientUpdate", update(77, -626.0), client=13),
        change(2.0, "zone", "c2s", 4, 0, 13),
        change(2.02, "zone", "s2c", 4, 1, 13),
        app(3.0, "qeytoqrg", "s2c", "OP_ZoneEntry", spawn("fixture_rat", 42), client=14),
        app(3.1, "qeytoqrg", "s2c", "OP_PlayerProfile", bytes(14000).hex(), client=14),
        app(3.6, "qeytoqrg", "s2c", "OP_HPUpdate", struct.pack("<hIi", 77, 0, 31).hex(), client=14),
        app(3.5, "qeytoqrg", "c2s", "OP_ClientUpdate", update(77, -626.0), client=14),
        app(4.0, "qeytoqrg", "c2s", "OP_TargetMouse", "2a000000", client=14),
        app(4.02, "qeytoqrg", "s2c", "OP_MobHealth", "2a0064", client=14),
        change(5.0, "qeytoqrg", "c2s", 2, 0, 14),
        change(5.02, "qeytoqrg", "s2c", 2, 1, 14),
        {"layer": "session", "t": 6.0, "stream": "zone", "dir": "c2s", "kind": "session_request", "client": 13},
        app(6.4, "zone", "s2c", "OP_PlayerProfile", bytes(14000).hex(), client=13),
        app(6.5, "zone", "c2s", "OP_ClientUpdate", update(77, -625.5), client=13),
        app(7.0, "zone", "c2s", "OP_Camp", client=13),
        app(37.0, "zone", "c2s", "OP_Logout", client=13),
        app(37.02, "zone", "s2c", "OP_CancelTrade", client=13),
        app(37.7, "world", "c2s", "OP_WorldClientReady", client=12),
    ]


class Zoning(unittest.TestCase):
    def facts(self, rows, hunt_cap=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "transcript.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))
            return SC.zoning_facts(path, NAMES, ROSTER, hunt_cap)

    def test_the_path_crossings_target_and_camp_are_measured(self):
        facts = self.facts(zoning_rows())
        self.assertEqual(facts["path"], ["zone", "qeytoqrg", "zone"])
        first, hills, last = facts["sessions"]
        self.assertEqual((first["client"], hills["client"], last["client"]), (13, 14, 13))
        self.assertEqual(first["zone_change"], {"name": "", "zone_id": 4, "instance_id": 0, "x": -625.0, "y": 1399.5,
                                                "z": 3.125, "zone_reason": 7, "success": 0, "unknown": [0, 0, 0]})
        self.assertEqual((first["zone_change_reply"]["success"], first["zone_change_reply_s"]), (1, 0.02))
        self.assertEqual((first["first_position"][0], first["last_position"][0]), (-625.0, -626.0))
        self.assertEqual((hills["target"], hills["target_answered"]), ("fixture_rat", True))
        self.assertEqual((last["camped"], last["camp_to_logout_s"], last["logout_set"], last["return_s"]),
                         (True, 30.0, ["OP_CancelTrade"], 0.7))
        self.assertEqual(SC.compare_zoning(facts, [facts]), [])
        report = stock.report({"status": "PASS", "server": "native", "references": [], "facts": facts})
        self.assertIn("### Session 2 (qeytoqrg)", report)

    def test_coin_carried_uses_previous_profile_and_successful_loot_by_denomination(self):
        rows = zoning_rows()
        balances = [(1, 3, 10, 2), (1, 3, 10, 2), (4, 11, 14, 15)]
        for row, coins in zip((r for r in rows if r.get("opcode") == OPS["OP_PlayerProfile"]), balances):
            body = bytearray.fromhex(row["body"])
            struct.pack_into("<4I", body, 13269, *coins)
            row["body"] = body.hex()
        for t, direction, response, coins in [
            (4.1, "s2c", 1, (1, 8, 2, 9)), (4.2, "s2c", 1, (2, 0, 2, 4)),
            (4.3, "s2c", 6, (9, 9, 9, 9)), (4.4, "c2s", 1, (9, 9, 9, 9)),
        ]:
            rows.append(app(t, "qeytoqrg", direction, "OP_MoneyOnCorpse",
                            struct.pack("<B3x4I", response, *coins).hex(), client=14))
        facts = self.facts(sorted(rows, key=lambda r: r["t"]))
        reference = self.facts(zoning_rows())
        differences = lambda: [d for d in SC.compare_zoning(facts, [reference]) if "coin_carried" in d["check"]]
        self.assertEqual(differences(), [])
        facts["sessions"][2]["profile"]["coin"] = [5, 1, 14, 15]
        expected = [{"check": "session3.profile_coin_carried", "run": [5, 1, 14, 15], "native": [4, 11, 14, 15]}]
        self.assertEqual(differences(), expected)
        self.assertIn(expected[0], SC.compare_zoning(facts, []))

    def test_hunt_checks_consider_before_attack_and_camps_in_the_hills(self):
        rows = zoning_rows()
        for r in rows:
            if r["t"] >= 6 and r["stream"] == "zone":
                r["stream"] = "qeytoqrg"
        rows = [r for r in rows if r["stream"] != "qeytoqrg" or r.get("opcode") != OPS["OP_ZoneChange"]]
        corpse = spawn("fixture_rat`s_corpse42", 42)
        rows.extend([app(6.1, "qeytoqrg", "s2c", "OP_ZoneEntry", corpse, client=13),
                     app(6.3, "qeytoqrg", "c2s", "OP_ClientReady", client=13),
                     app(6.6, "qeytoqrg", "s2c", "OP_HPUpdate", struct.pack("<hIi", 77, 0, 58).hex(), client=13)])
        death = struct.pack("<III20x", 42, 77, 42).hex()
        final_pose = struct.pack("<H22x", 42).hex()
        body = struct.pack("<4IB3x", 77, 42, 1, 3, 0).hex()
        for t, direction, op, payload in [
            (4.1, "c2s", "OP_Consider", body), (4.2, "s2c", "OP_Consider", body),
            (4.3, "c2s", "OP_AutoAttack", "01"), (4.35, "s2c", "OP_ClientUpdate", final_pose),
            (4.4, "s2c", "OP_Death", death),
            (4.5, "c2s", "OP_Camp", ""), (5, "c2s", "OP_Logout", "")]:
            rows.append(app(t, "qeytoqrg", direction, op, payload, client=14))
        native = self.facts(sorted(rows, key=lambda r: r["t"]), 90)
        self.assertTrue(stock.hunt_complete(native))
        con = native["sessions"][1]["consider"]
        self.assertEqual([r["direction"] for r in con], ["c2s", "s2c"])
        self.assertEqual((con[1]["player"], con[1]["target"]), ("self", "fixture_rat"))
        self.assertTrue(stock.hunt_complete(native, reference=True))
        changed = self.facts(sorted((r for r in rows if r["t"] != 4.2), key=lambda r: r["t"]), 90)
        # A run without the reply still played the hunt, but it cannot be a native reference.
        self.assertTrue(stock.hunt_complete(changed))
        self.assertFalse(stock.hunt_complete(changed, reference=True))
        unconsidered = self.facts(sorted((r for r in rows if r["t"] not in (4.1, 4.2)), key=lambda r: r["t"]), 90)
        self.assertFalse(stock.hunt_complete(unconsidered))
        self.assertIn("consider", [d["check"] for d in SC.compare_zoning(changed, [native])])
        entry = changed["sessions"][2]["entry_corpses"]
        self.assertEqual((entry[0]["name"], entry[0]["before_ready"]), ("fixture_rat", True))
        self.assertTrue(entry[0]["at_death_pose"])
        changed["sessions"][2]["vitals"]["ready_hp"] = 1
        entry[0]["updates"].append("00")
        entry[0]["body"] += "ff"
        checks = [d["check"] for d in SC.compare_zoning(changed, [native])]
        self.assertIn("session3.ready_hp", checks)
        self.assertIn("entry_corpse.body", checks)
        self.assertIn("entry_corpse.updates", checks)
        entry.clear()
        self.assertIn("entry_corpse_count", [d["check"] for d in SC.compare_zoning(changed, [native])])
        changed["sessions"][1]["fight"]["camp_to_logout_s"] = None
        self.assertFalse(stock.hunt_complete(changed))

    def test_the_whole_reply_is_compared_name_and_unknown_words_included(self):
        native = self.facts(zoning_rows())
        for change in (lambda b: b[:64].replace(bytes(8), b"Wrongone", 1) + b[64:], lambda b: b[:96] + b"\x01\0\0\0"):
            rows = zoning_rows()
            for row in rows:
                if row["t"] == 2.02:
                    row["body"] = change(bytes.fromhex(row["body"])).hex()
            checks = {d["check"] for d in SC.compare_zoning(self.facts(rows), [native])}
            self.assertEqual(checks, {"session1.zone_change_reply"})

    def test_comparison_reports_bad_replies_and_timing_and_checks_all_streams(self):
        rows = zoning_rows()
        native = self.facts(rows)
        for row in rows:
            if row["t"] == 2.02:
                row["body"] = row["body"][:-2]  # a 99-byte body is not a ZoneChange_Struct
            elif row["t"] == 4.02:
                row["crc"] = None
            elif row["t"] >= 37.0:
                row["t"] += 3.0 if row["stream"] == "world" else 1.5
        changed = self.facts(rows)
        self.assertIsNone(changed["sessions"][0]["zone_change_reply"])
        checks = {d["check"] for d in SC.compare_zoning(changed, [native])}
        self.assertEqual(checks, {"session1.zone_change_reply",
                                  "session2.target_answered",
                                  "qeytoqrg_server_types_missing", "camp_to_logout_29.5_30.5s",
                                  "character_select_within_2s"})
        self.assertNotIn("session2.target_answered", {d["check"] for d in SC.compare_zoning(changed, [native, changed])})


def two_client_rows(*, second: bool = True, peer_id: int = 78) -> list[dict]:
    """Clientab logs in and enters the zone as 77; then Clientcd logs in and enters as 78 (``peer_id``: the ID
    Clientab is sent for it); each targets rat 1. A seed leftover (no CRC) comes first. ``second=False``: Clientcd's
    login fails, as on a server that admits one account."""
    rows = [dict(app(0.5, "login", "s2c", "OP_CancelTrade", client=5), crc=None),
            app(1.0, "login", "s2c", "OP_CancelTrade", client=11), app(2.0, "world", "s2c", "OP_CancelTrade", client=12),
            app(10.0, "zone", "c2s", "OP_ZoneEntry", zone_entry("Clientab"), client=13),
            app(10.1, "zone", "s2c", "OP_ZoneEntry", spawn("Clientab", 77), client=13),
            app(10.1, "zone", "s2c", "OP_ZoneEntry", spawn("a_large_rat000", 1), client=13),
            app(11.0, "zone", "c2s", "OP_ClientUpdate", update(77), client=13),
            app(50.0, "login", "s2c", "OP_CancelTrade", client=21)]
    if second:
        rows += [app(51.0, "world", "s2c", "OP_CancelTrade", client=22),
                 app(60.0, "zone", "c2s", "OP_ZoneEntry", zone_entry("Clientcd"), client=23),
                 app(60.1, "zone", "s2c", "OP_ZoneEntry", spawn("Clientcd", 78), client=23),
                 app(60.1, "zone", "s2c", "OP_ZoneEntry", spawn("Clientab", 77), client=23),
                 app(60.1, "zone", "s2c", "OP_ZoneEntry", spawn("a_large_rat000", 1), client=23),
                 app(60.2, "zone", "s2c", "OP_ZoneEntry", spawn("Clientcd", peer_id), client=13),
                 app(61.0, "zone", "c2s", "OP_ClientUpdate", update(78), client=23),
                 app(80.0, "zone", "c2s", "OP_TargetMouse", "01000000", client=23),
                 app(80.02, "zone", "s2c", "OP_MobHealth", "010064", client=23)]
    rows += [app(80.0, "zone", "c2s", "OP_TargetMouse", "01000000", client=13),
             app(80.02, "zone", "s2c", "OP_MobHealth", "010064", client=13)]
    # Each session's last client packet (an ack): the client's exit, where its comparison ends.
    ends = [(1.5, "login", 11), (2.5, "world", 12), (90.0, "zone", 13), (50.5, "login", 21)]
    ends += [(51.5, "world", 22), (90.0, "zone", 23)] if second else []
    rows += [{"layer": "session", "t": t, "stream": stream, "dir": "c2s", "kind": "ack", "client": client, "crc": "ok"}
             for t, stream, client in ends]
    return sorted(rows, key=lambda r: r["t"])


class TwoClients(unittest.TestCase):
    CHARACTERS = ["Clientab", "Clientcd"]

    def facts(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "transcript.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))
            return SC.two_facts(path, NAMES, self.CHARACTERS, ROSTER)

    def test_sessions_split_by_name_and_by_the_first_zone_entry(self):
        parts = SC.split(two_client_rows(), NAMES, self.CHARACTERS)
        ports = {c: sorted({(r["stream"], r["client"]) for r in rows}) for c, rows in parts.items()}
        self.assertEqual(ports, {"Clientab": [("login", 11), ("world", 12), ("zone", 13)],
                                 "Clientcd": [("login", 21), ("world", 22), ("zone", 23)]})  # the seed's in neither

    def test_a_native_run_matches_native_and_each_sees_the_other(self):
        native = self.facts(two_client_rows())
        for me, peer, ids in (("Clientab", 78, [78]), ("Clientcd", 77, [77])):
            mine = native["clients"][me]
            self.assertEqual((mine["peer_seen"], mine["peer_spawn_ids"], mine["target"], mine["target_answered"]),
                             (True, ids, "a_large_rat (spawn2 10865)", True))
        self.assertEqual(SC.compare_two(native, [native]), [])

    def test_say_compares_each_recipient_and_ignores_other_chat(self):
        rows = two_client_rows()
        text = b"Hello from Qeynos"
        header = struct.pack("<4xII5xI", 0, 8, 100)
        body = b"Clientab\0\0" + header + text + bytes(16)
        speaker = app(82, "zone", "s2c", "OP_ChannelMessage", body.hex(), client=13)
        listener = dict(speaker, client=23)
        rows += [dict(speaker, dir="c2s"), dict(listener, body=body.replace(text, b"Other chat").hex())]
        native = self.facts(rows + [speaker, listener])
        expected = [dict(speaker="Clientab", language=0, channel=8, skill_in_language=100, text=text.decode())]
        for c in self.CHARACTERS:
            self.assertEqual(native["clients"][c]["say"], expected)
        self.assertTrue(stock.both_received_say(native["clients"], self.CHARACTERS))
        self.assertEqual(SC.compare_two(native, [native]), [])
        echo_only = self.facts(rows + [speaker])
        self.assertFalse(stock.both_received_say(echo_only["clients"], self.CHARACTERS))
        self.assertEqual(SC.compare_two(echo_only, [native]),
                         [dict(check="Clientcd.say", run=[], native=expected)])
        changed = b"Clientcd\0Clientab\0" + struct.pack("<4xII5xI", 3, 2, 47) + text + bytes(16)
        wrong = self.facts(rows + [speaker, dict(listener, body=changed.hex())])
        self.assertEqual(SC.compare_two(wrong, [native]), [dict(check="Clientcd.say", native=expected,
            run=[dict(speaker="Clientcd", language=3, channel=2, skill_in_language=47, text=text.decode())])])

    def test_a_spawn_that_is_not_the_live_client_is_not_seen(self):
        native = self.facts(two_client_rows())
        stale = self.facts(two_client_rows(peer_id=90))
        self.assertFalse(stale["clients"]["Clientab"]["peer_seen"])
        self.assertEqual({d["check"] for d in SC.compare_two(stale, [native])}, {"Clientab.peer_seen"})

    def test_each_client_is_compared_up_to_its_exit(self):
        """Native's world-shutdown kick reaches clients that have exited: after their last packet, so not compared."""
        kicked = two_client_rows() + [app(200.0, "zone", "s2c", "OP_CancelTrade", client=13),
                                      app(200.0, "zone", "s2c", "OP_CancelTrade", client=23)]
        native = self.facts(sorted(kicked, key=lambda r: r["t"]))
        self.assertNotIn("OP_CancelTrade", native["clients"]["Clientab"]["server_types"]["zone"])
        self.assertEqual(SC.compare_two(self.facts(two_client_rows()), [native]), [])
        parts = SC.split(kicked, NAMES, self.CHARACTERS)
        self.assertEqual(max(r["t"] for r in parts["Clientab"]), 90.0)  # its last packet

    def test_a_second_account_refused_at_login_is_listed(self):
        native = self.facts(two_client_rows())
        rust = self.facts(two_client_rows(second=False))
        self.assertEqual({d["check"] for d in SC.compare_two(rust, [native])},
                         {"Clientab.peer_seen", "Clientcd.spawn_ids", "Clientcd.zone_sessions", "Clientcd.peer_seen", "Clientcd.target",
                          "Clientcd.target_answered", "Clientcd.world_server_types_missing",
                          "Clientcd.zone_server_types_missing"})
        self.assertEqual(SC.compare_two(rust, []), [])

    def test_zoning_world_and_quit_login_follow_the_character(self):
        rows = two_client_rows() + [
            app(90.5, "login", "c2s", "OP_CancelTrade", client=31),
            app(91, "world", "s2c", "OP_SendCharInfo", spawn("Clientab", 77), client=32),
            app(91.1, "world", "c2s", "OP_WorldClientReady", client=32),
            app(92, "qeytoqrg", "c2s", "OP_ZoneEntry", zone_entry("Clientab"), client=33),
            app(95, "world", "s2c", "OP_SendCharInfo", spawn("Clientab", 77), client=42),
            app(96, "world", "c2s", "OP_WorldClientReady", client=42),
            app(96.3, "login", "c2s", "OP_CancelTrade", client=41),
            app(97.1, "world", "s2c", "OP_SendCharInfo", spawn("Clientcd", 78), client=52),
            app(97.2, "world", "c2s", "OP_WorldClientReady", client=52),
            app(98, "login", "c2s", "OP_CancelTrade", client=51),
            app(98.1, "world", "s2c", "OP_SendCharInfo", spawn("Clientab", 77) + spawn("Clientcd", 78), client=62),
            app(98.2, "world", "c2s", "OP_WorldClientReady", client=62),
            app(101, "login", "c2s", "OP_CancelTrade", client=61),  # refused, no nearby named world
        ]
        parts = SC.split(rows, NAMES, self.CHARACTERS)
        self.assertEqual({r["client"] for r in parts["Clientab"]}, {11, 12, 13, 31, 32, 33, 41, 42})
        self.assertEqual({r["client"] for r in parts["Clientcd"]}, {21, 22, 23, 51, 52, 61, 62})

    def test_a_quit_login_kept_alive_by_the_server_stays_with_its_client(self):
        """Native keeps a login session alive with keepalives after its client moved on (reference 3c2ccc): the
        adjacency is measured on the client's own packets."""
        rows = two_client_rows() + [
            app(95, "world", "s2c", "OP_SendCharInfo", spawn("Clientcd", 78), client=52),
            app(96, "world", "c2s", "OP_WorldClientReady", client=52),
            app(96.5, "login", "c2s", "OP_CancelTrade", client=51),
            {"layer": "session", "t": 140.0, "stream": "login", "dir": "s2c", "kind": "keepalive", "client": 51,
             "crc": "ok"},
            app(140.2, "world", "s2c", "OP_SendCharInfo", spawn("Clientab", 77), client=42),
            app(140.3, "world", "c2s", "OP_WorldClientReady", client=42),
        ]
        parts = SC.split(sorted(rows, key=lambda r: r["t"]), NAMES, self.CHARACTERS)
        self.assertIn(51, {r["client"] for r in parts["Clientcd"]})
        self.assertNotIn(51, {r["client"] for r in parts["Clientab"]})


def server_update(entity: int, x: float, y: float, heading=0) -> str:
    """A 24-byte server OP_ClientUpdate (RoF2 PlayerPositionUpdateServer_Struct) for ``entity`` at (x, y)."""
    body = bytearray(24)
    struct.pack_into("<HHII", body, 0, entity, 0, (round(y * 8) & 0x7ffff) << 12, 0)
    struct.pack_into("<I", body, 12, (round(x * 8) & 0x7ffff) | (heading << 19))
    return body.hex()


class SharedFight(unittest.TestCase):
    def facts(self, killer=77, respawn_t=62, extra=(), omit=()):
        rows = two_client_rows()
        # The first kill is rat 1. Both clients then target respawn 79.
        for r in rows:
            if r.get("opcode") == OPS["OP_TargetMouse"]:
                r["body"] = "4f000000"
            if r.get("opcode") == OPS["OP_MobHealth"]:
                r["body"] = "4f0064"

        def add(t, direction, op, body, port, stream="zone"):
            row = app(t, stream, direction, "OP_ZoneEntry", body, client=port)
            rows.append(dict(row, opcode=OPS.get(op, op)))

        add(52, "s2c", "OP_Death", "01000000", 13)
        add(53, "s2c", "OP_DeleteSpawn", "0100000001", 13)  # the solo kill's empty corpse decays
        add(59.5, "c2s", "OP_EnterWorld", b"Clientcd\0".hex(), 22, "world")
        add(64, "c2s", "OP_ReqClientSpawn", "", 23)
        add(65, "c2s", "OP_ClientReady", "", 23)
        add(11, "c2s", "OP_ClientReady", "", 13)
        for port, char in ((13, "Clientab"), (23, "Clientcd")):
            peer_id = 78 if port == 13 else 77
            sit_body = struct.pack("<HHI", peer_id, 14, 110).hex()
            peer_camp = 84 if port == 13 else 89
            add(peer_camp - 0.1, "c2s", "OP_SpawnAppearance", sit_body, 23 if port == 13 else 13)
            for t in (peer_camp - 0.08, peer_camp - 0.07):
                add(t, "s2c", "OP_SpawnAppearance", sit_body, port)
            for t in range(69, 111, 10):
                add(t, "s2c", "OP_ClientUpdate", server_update(peer_id, 0, 0), port)
            camp = 89 if port == 13 else 84
            add(respawn_t, "s2c", "OP_NewSpawn", spawn("a_large_rat003", 79), port)
            add(81, "c2s", "OP_AutoAttack", "01", port)
            for src, dst in ((77, 79), (78, 79), (79, 77)):
                add(82, "s2c", "OP_Damage", struct.pack("<HH", dst, src).hex(), port)
            add(83, "s2c", "OP_Death", struct.pack("<III", 79, killer, 79).hex(), port)
            add(83.1, "c2s", "OP_AutoAttack", "00", port)
            add(camp, "c2s", "OP_Camp", "", port)
            add(camp + 30, "c2s", "OP_Logout", "", port)
            add(camp + 30.4, "s2c", "OP_SendCharInfo", char.encode().hex() + "00", port + 20, "world")
            add(camp + 30.5, "c2s", "OP_WorldClientReady", "", port + 20, "world")
        add(114.03, "s2c", "OP_DeleteSpawn", "4e00000001", 13)
        rows = [r for r in rows if (r["client"], r["dir"], NAMES.get(r.get("opcode"), r.get("opcode"))) not in omit]
        for row in extra:
            add(*row)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "transcript.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in sorted(rows, key=lambda r: r["t"])))
            return SC.shared_facts(path, NAMES, TwoClients.CHARACTERS, 90, ROSTER)

    def test_shared_damage_and_mid_entry(self):
        f = self.facts()
        self.assertTrue(f["shared_kill"])
        self.assertTrue(f["mid_entry"]["reached"])
        self.assertEqual(f["mid_entry"]["phase"], "before_req_client_spawn")
        # The entry only: the shared death, 18 s after ClientReady, is past the window.
        self.assertEqual(f["mid_entry"]["delivered"], [["OP_NewSpawn", "before_ready", -3]])
        self.assertFalse(self.facts(respawn_t=65)["mid_entry"]["reached"])
        a, b = (f["clients"][c]["shared"] for c in f["characters"])
        self.assertEqual((a["final_blow"], b["final_blow"]), ("self", "peer"))
        self.assertEqual(a["damage"], {"self->target": 1, "peer->target": 1, "target->self": 1})
        self.assertEqual(b["damage"]["target->peer"], 1)

    def test_camp_and_standing_resends(self):
        """Clientab sees Clientcd sit twice, leave, and send a position every ten seconds while standing."""
        ref = self.facts()
        a = ref["clients"]["Clientab"]
        self.assertEqual(a["peer_camp"]["sit_relays"], ["0e006e000000"] * 2)
        self.assertAlmostEqual(a["peer_camp"]["sit_relay_s"], 0.03)
        self.assertEqual(a["peer_camp"]["deletes"], ["000001"])
        self.assertAlmostEqual(a["peer_camp"]["delete_after_logout_s"], 0.03)
        self.assertEqual(a["standing_resend"][0]["resend_gaps_s"], [10] * 3)
        self.assertEqual(SC.compare_shared(ref, [ref]), [])
        for op, check in (("OP_ClientUpdate", "standing_resend.max_silence_s"),
                          ("OP_SpawnAppearance", "peer_camp.sit_relays"), ("OP_DeleteSpawn", "peer_camp.deletes")):
            run = self.facts(omit=[(13, "s2c", op)])
            self.assertIn("Clientab." + check, [d["check"] for d in SC.compare_shared(run, [ref])])
        no_window = self.facts(omit=[(13, "c2s", "OP_ClientReady")])
        self.assertIn("Clientab.standing_resend.windows", [d["check"] for d in SC.compare_shared(no_window, [ref])])
        moving = bytearray.fromhex(server_update(78, 2, 0))
        moving[20] = 1
        run = self.facts(extra=[(90, "s2c", "OP_ClientUpdate", moving.hex(), 13),
                                (85, "s2c", "OP_SpawnAppearance", "4e000e006e000000", 13),
                                (113, "s2c", "OP_DeleteSpawn", "4e00000001", 13)])
        checks = [d["check"] for d in SC.compare_shared(run, [ref])]
        for check in ("standing_resend.motion_zero", "standing_resend.position_within_1",
                      "standing_resend.resend_gaps_s", "peer_camp.sit_relay_s", "peer_camp.delete_after_logout_s"):
            self.assertIn("Clientab." + check, checks)
        # A re-send at the right x and y but 5 units too high (z, bits 10-28 of the word at 16) is out of place too.
        high = bytearray.fromhex(server_update(78, 0, 0))
        struct.pack_into("<I", high, 16, (5 * 8) << 10)
        checks = [d["check"] for d in SC.compare_shared(self.facts(extra=[(100, "s2c", "OP_ClientUpdate", high.hex(), 13)]), [ref])]
        self.assertIn("Clientab.standing_resend.position_within_1", checks)

    def test_compare_across_roles(self):
        ref, run = self.facts(), self.facts(killer=78)
        self.assertEqual(SC.compare_shared(run, [ref]), [])
        run["clients"]["Clientcd"]["shared"]["death_fields"] = "wrong killer"
        self.assertEqual([d["check"] for d in SC.compare_shared(run, [ref])], ["Clientcd.death_fields"])

    def test_the_death_set_starts_at_the_death_and_its_order_is_free(self):
        """Native sends the last swing round in the death's tick, before OP_Death, and one client's
        OP_XTargetResponse can come 32 ms late (native 20261204T084505Z, 092432Z)."""
        ref = self.facts(extra=[(83, "s2c", "OP_XTargetResponse", "", 13), (83, "s2c", "OP_MobRename", "", 13)])
        run = self.facts(extra=[(82.998, "s2c", "OP_Animation", "4d00", 13), (83, "s2c", "OP_MobRename", "", 13),
                                (83.03, "s2c", "OP_XTargetResponse", "", 13)])
        mine = run["clients"]["Clientab"]["shared"]
        self.assertEqual(mine["death_tick"], ["OP_Animation"])
        self.assertEqual(mine["death_set"], ["OP_Death", "OP_MobRename", "OP_XTargetResponse"])
        self.assertNotIn("Clientab.death_set_without_exp", [d["check"] for d in SC.compare_shared(run, [ref])])

    def test_target_clear_reply_follows_the_death_set(self):
        """Rust 20261208T211233Z answered Clientcd's target clear 92 ms after OP_Death."""
        def facts(clear, reply):
            return self.facts(omit=[(23, "c2s", "OP_AutoAttack"), (13, "s2c", "OP_SpawnAppearance")], extra=[
                (83.25, "c2s", "OP_TargetMouse", "00000000", 13),
                (83.3, "s2c", "OP_TargetHoTT", "00000000", 13),
                (81, "c2s", "OP_AutoAttack", "01", 23),
                (clear, "c2s", "OP_TargetMouse", "00000000", 23),
                (clear, "c2s", "OP_AutoAttack", "00", 23),
                (reply, "s2c", "OP_TargetHoTT", "00000000", 23)])

        ref = facts(83.25, 83.3)
        run = facts(83.084, 83.092)
        self.assertEqual([d["check"] for d in SC.compare_shared(run, [ref])], [])

    def test_swings_count_from_the_target(self):
        """The other's first swing can come before this client's own attack on (native 20261204T092432Z)."""
        f = self.facts(extra=[(80.5, "s2c", "OP_Animation", "4e00050a", 13)])
        self.assertEqual(f["clients"]["Clientab"]["shared"]["animation"], {"peer": 1})

    def test_the_other_player_where_it_is(self):
        """Clientcd last said (0, 0); Clientab is sent it there, or at a stale y 3.25 (Rust 7d72cf2)."""
        to_cd = (80, "s2c", "OP_ClientUpdate", server_update(77, 0, 0), 23)  # Clientab last said (0, 0) too
        here = self.facts(extra=[(80, "s2c", "OP_ClientUpdate", server_update(78, 0, 0), 13), to_cd])
        stale = self.facts(extra=[(80, "s2c", "OP_ClientUpdate", server_update(78, 0, 3.25), 13), to_cd])
        self.assertEqual(here["clients"]["Clientab"]["shared"]["peer_position_offset"], 0.0)
        self.assertEqual(stale["clients"]["Clientab"]["shared"]["peer_position_offset"], 3.25)
        self.assertIn("Clientab.peer_position_current", [d["check"] for d in SC.compare_shared(stale, [here])])

    def test_chance_driven_types_are_not_required(self):
        """Whether a client gets OP_Damage at all follows the rolls (native 20261204T084505Z's Clientcd got none)."""
        ref, run = self.facts(), self.facts()
        for c in ("Clientab", "Clientcd"):
            ref["clients"][c]["server_types"]["zone"] += ["OP_Damage", "OP_MobRename"]
        checks = [(d["check"], d["run"]) for d in SC.compare_shared(run, [ref])]
        self.assertIn(("Clientab.zone_server_types_missing", ["OP_MobRename"]), checks)

    def test_review_mutations_are_caught(self):
        """Review round 1 (PR #97): conflicting killers, what the death set clears, and what the swing was."""
        def facts(clear="05000000", action="05"):
            return self.facts(extra=[(83, "s2c", "OP_XTargetResponse", "05000000", 13),
                                     (83, "s2c", "OP_XTargetResponse", clear, 23),
                                     (82, "s2c", "OP_Animation", f"4d00{action}0a", 23),
                                     (82, "s2c", "OP_Animation", "4e00050a", 13)])
        ref = facts()
        checks = lambda run: [d["check"] for d in SC.compare_shared(run, [ref])]
        self.assertEqual(checks(facts()), [])
        both = facts()
        both["clients"]["Clientcd"]["shared"]["final_blow"] = "self"  # each client claims the kill
        self.assertIn("final_blows", checks(both))
        self.assertIn("Clientcd.death_set_payloads_without_exp", checks(facts(clear="05000000ff")))
        self.assertIn("Clientcd.peer_animation_actions", checks(facts(action="0f")))

    def test_a_reply_logged_before_its_target_at_the_same_time_counts(self):
        """Rows sharing a timestamp are not in causal order (Rust 20261204T102014Z)."""
        f = self.facts(extra=[(80.0, "s2c", "OP_MobHealth", "4f0064", 23)])
        rows_first = [r for r in f["clients"]["Clientcd"]["shared"]["sequence"] if "target reply" in r]
        self.assertTrue(f["clients"]["Clientcd"]["shared"]["target_answered"])
        self.assertEqual(len(rows_first), 1)

    def test_requires_two_clients_and_excludes_zoning_and_relog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "stock-client"
            root.mkdir()
            (root / "prepared.json").write_text("{}")
            for flags in ([], ["--clients", "2", "--zoning"], ["--clients", "2", "--relog"]):
                args = host.parser().parse_args(["--state-root", tmp, "stock-run", "--native", "/n", "--shared-fight", *flags])
                with self.assertRaisesRegex(host.UsageError, "--shared-fight"):
                    stock.stock_run(args)


class StartPose(unittest.TestCase):
    def test_the_start_z_may_be_one_eighth_lower_and_y_is_exact(self):
        """Native's first client update at the seed: z 3.125 in 58 sessions, 3.0 in 5."""
        native = [{"entry_spawns": {}, "first_position": [-925.0, 1194.0, 3.125]}]

        def checks(position):
            out = []
            SC.zoning_session_checks({"entry_spawns": {}, "first_position": position}, native, None, [],
                                     lambda name, value, expected: out.append(name) if value != expected else None, "s")
            return out

        self.assertEqual(checks([-925.0, 1194.0, 3.0]), [])
        self.assertEqual(checks([-925.0, 1194.0, 2.875]), ["s.first_position_yz"])
        self.assertEqual(checks([-925.0, 1194.125, 3.125]), ["s.first_position_yz"])
        self.assertEqual(checks([-925.0, 1194.0, 3.25]), ["s.first_position_yz"])  # never higher

    def test_an_arrival_stays_exact(self):
        """Native's Hills and Qeynos2 arrivals were all z 4.0."""
        out = []
        SC.zoning_session_checks({"entry_spawns": {}, "first_position": [-625.0, -220.0, 3.875]},
                                 [{"entry_spawns": {}, "first_position": [-625.0, -220.0, 4.0]}], {"last_position": [-625.0, 1400.0, 4.0]}, [],
                                 lambda name, value, expected: out.append(name) if value != expected else None, "s")
        self.assertEqual(out, ["s.first_position_yz"])


def two_zoning_rows() -> list[dict]:
    """Both players meet in Qeynos2, then Clientab plays the routine in the Hills."""
    rows = [r for r in two_client_rows() if r["t"] < 80]
    rows += [dict(r, t=r["t"] + 68) for r in zoning_rows() if r["t"] in (1.5, 2.0, 2.02)]
    rows += [
        app(70.1, "zone", "c2s", "OP_ClientUpdate", update(77, -626.0), client=13),
        app(70.9, "world", "s2c", "OP_SendCharInfo", spawn("Clientab", 77), client=32),
        app(71, "world", "c2s", "OP_WorldClientReady", client=32),
        app(72, "qeytoqrg", "c2s", "OP_ZoneEntry", zone_entry("Clientab"), client=33),
        app(72.2, "qeytoqrg", "c2s", "OP_ClientUpdate", update(99, -626.0), client=33),
    ]
    for stream, port, back, start, character in (
        ("qeytoqrg", 33, 42, 72, "Clientab"), ("zone", 23, 52, 66, "Clientcd"),  # Clientcd attacks at 68, kills at 87.9: Clientab crosses at 70
    ):
        rows += [dict(r, t=r["t"] + start, stream=stream, client=port)
                 for r in session_rows(native=True, player=99 if port == 33 else 78) if r["stream"] == "zone"]
        rows += [
            app(start + 60.03, stream, "c2s", "OP_ClientUpdate", update(99 if port == 33 else 78), client=port),
            app(start + 60.5, "world", "s2c", "OP_SendCharInfo", (character.encode() + b"\0").hex(), client=back),
            app(start + 60.7, "world", "c2s", "OP_WorldClientReady", client=back),
        ]
    # Move Clientab's camp to its return session, after Clientcd reaches character select.
    tail = [r for r in rows if r["client"] == 33 and r["t"] >= 102]
    rows = [r for r in rows if r not in tail]
    rows += [dict(r, client=43, stream="zone", t=r["t"] + 30) for r in tail]
    for r in rows:
        if r["client"] == 42:
            r["t"] += 30
    rows += [dict(r, client=33, t=r["t"] + 123) for r in zoning_rows() if r["t"] in (5, 5.02)]
    rows += [app(129, "zone", "c2s", "OP_ZoneEntry", zone_entry("Clientab"), client=43),
             app(130, "zone", "c2s", "OP_ClientUpdate", update(77), client=43)]
    initial = bytearray(14000)
    initial[22] = 1
    rows += [app(67, "zone", "s2c", "OP_PlayerProfile", initial.hex(), client=13),
             app(69, "zone", "s2c", "OP_HPUpdate", struct.pack("<hIi", 77, 0, 31).hex(), client=13),
             app(72.1, "qeytoqrg", "s2c", "OP_PlayerProfile", initial.hex(), client=33)]
    profile = bytearray(14000)
    profile[22] = 2
    struct.pack_into("<I", profile, 948, 48)
    struct.pack_into("<IIII8s", profile, 1000, 36, 0, 0, 64, b"Clientab")
    rows.append(app(129.1, "zone", "s2c", "OP_PlayerProfile", profile.hex(), client=43))
    # What the Hills last told Clientab (spawn 99) before the return: the profile carries it (48 HP, 36 endurance).
    rows += [app(120, "qeytoqrg", "s2c", "OP_HPUpdate", struct.pack("<hIi", 99, 48, 58).hex(), client=33),
             app(120, "qeytoqrg", "s2c", "OP_EnduranceUpdate", struct.pack("<IIH", 36, 43, 99).hex(), client=33)]
    return sorted(rows, key=lambda r: r["t"])


class TwoZoning(unittest.TestCase):
    def facts(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "transcript.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))
            return SC.two_zoning_facts(path, NAMES, TwoClients.CHARACTERS, 90, ROSTER)

    def test_a_native_run_matches_native_and_peers_use_qeynos2_ids(self):
        native = self.facts(two_zoning_rows())
        first, second = (native["clients"][c] for c in TwoClients.CHARACTERS)
        self.assertEqual((first["path"], second["path"]), (["zone", "qeytoqrg", "zone"], ["zone"]))
        self.assertEqual(first["sessions"][2]["profile"], dict(level=2, level1=0, points=0, skills=[0] * 100, exp=0, coin=[0] * 4,
                                                             level3=0, cur_hp=48, endurance=36))
        self.assertEqual(first["round"]["sequence"][-3:], ["c2s OP_Camp 00000000", "c2s OP_Logout ", "s2c logout set"])
        self.assertTrue(stock.two_zoning_complete(native["clients"], native["characters"]))
        self.assertEqual((first["player"], second["player"]), (77, 78))
        self.assertEqual((first["peer_spawn_ids"], second["peer_spawn_ids"]), ([78], [77]))
        self.assertEqual((first["round"]["zone_session"], second["round"]["zone_session"]), (33, 23))
        self.assertEqual((first["round"]["return_s"], second["round"]["return_s"]), (0.7, 0.7))
        self.assertEqual(SC.compare_two_zoning(native, [native]), [])
        self.assertEqual(SC.compare_two_zoning(native, []), [])

    def test_return_profile_fields_compare_independently(self):
        """HP and endurance must be what the Hills last sent; the level is compared on its own."""
        rows = two_zoning_rows()
        native = self.facts(rows)
        row = next(r for r in rows if r.get("opcode") == OPS["OP_PlayerProfile"] and r["client"] == 43)
        profile = bytearray.fromhex(row["body"])
        profile[948] -= 1
        row["body"] = profile.hex()
        hurt = self.facts(rows)
        self.assertEqual([d["check"] for d in SC.compare_two_zoning(hurt, [native])],
                         ["Clientab.session3.profile_hp_carried"])
        profile[948] += 1
        profile[22] = 1
        profile[1000] = 0
        row["body"] = profile.hex()
        self.assertEqual([d["check"] for d in SC.compare_two_zoning(self.facts(rows), [native])],
                         ["Clientab.session3.profile_level", "Clientab.session3.profile_endurance_carried"])

    def test_level_up_profile(self):
        rows = two_zoning_rows()
        row = next(r for r in rows if r.get("opcode") == OPS["OP_PlayerProfile"] and r["client"] == 43)
        body = bytearray(14000)
        body[22:24] = bytes((2, 2))
        struct.pack_into("<I", body, 940, 10)
        struct.pack_into("<I", body, 948, 48)
        struct.pack_into("<I", body, 4612, 100)
        struct.pack_into("<I", body, 4652, 1)
        struct.pack_into("<IIII8s", body, 5100, 36, 0, 0, 64, b"Clientab")
        struct.pack_into("<Q", body, 5112 + 202, 1688)
        struct.pack_into("<I", body, len(body) - 1046, 2)
        row["body"] = body.hex()
        # Re-enter at the return camp, with the same level-up profile and no second fight.
        for r in rows:
            if r["client"] == 43 and r.get("opcode") == OPS["OP_ClientUpdate"] and r["dir"] == "c2s":
                r["body"] = update(77)
        rows += [dict(r, client=53, t=r["t"] + 50) for r in rows if r["client"] == 43]
        rows += [app(140, "zone", "s2c", "OP_HPUpdate", struct.pack("<hIi", 77, 48, 58).hex(), client=43),
                 app(140, "zone", "s2c", "OP_EnduranceUpdate", struct.pack("<IIH", 36, 43, 77).hex(), client=43)]
        rows.sort(key=lambda r: r["t"])
        native = self.facts(rows)
        profile = native["clients"]["Clientab"]["sessions"][2]["profile"]
        self.assertEqual([profile[k] for k in ("level1", "points", "exp", "level3")], [2, 10, 1688, 2])
        self.assertEqual(profile["skills"], [0] * 9 + [1] + [0] * 90)
        self.assertEqual(SC.compare_two_zoning(native, [native]), [])

        struct.pack_into("<I", body, 940, 5)
        struct.pack_into("<I", body, 4652, 0)
        row["body"] = body.hex()
        run = self.facts(rows)
        self.assertEqual([d["check"] for d in SC.compare_two_zoning(run, [native])],
                         ["Clientab.session3.profile_points", "Clientab.session3.profile_skill_9"])

        relog = next(r for r in rows if r.get("opcode") == OPS["OP_PlayerProfile"] and r["client"] == 53)
        relog["body"] = body.hex()
        run = self.facts(rows)
        self.assertTrue(stock.two_zoning_complete(run["clients"], run["characters"], relog=True))
        session = run["clients"]["Clientab"]["sessions"][3]
        session["camped"] = False
        self.assertFalse(stock.two_zoning_complete(run["clients"], run["characters"], relog=True))
        session["first_position"][1] += 1.1
        self.assertEqual([d["check"] for d in SC.compare_two_zoning(run, [native])][-3:],
                         ["Clientab.session4.profile_points", "Clientab.session4.profile_skill_9",
                          "Clientab.session4.relog_xy_within_1"])
        session["first_position"][1] -= 1.1
        flat = copy.deepcopy(native)
        flat["clients"]["Clientab"]["sessions"][0]["profile"]["level"] = 2
        self.assertEqual(SC.compare_two_zoning(run, [native, flat]), [])

    def test_missing_crossing_wrong_reply_and_missing_kill_are_named(self):
        rows = two_zoning_rows()
        native = self.facts(rows)
        no_hills = [r for r in rows if r["stream"] != "qeytoqrg" and r["client"] != 43]
        self.assertEqual({d["check"] for d in SC.compare_two_zoning(self.facts(no_hills), [native])},
                         {"Clientab.path", "Clientab.round", "Clientab.qeytoqrg_server_types_missing", "Clientab.zone_server_types_missing"})
        wrong_reply = [dict(r, body=r["body"][:-2] + "01") if r["t"] == 70.02 else r for r in rows]
        self.assertEqual({d["check"] for d in SC.compare_two_zoning(self.facts(wrong_reply), [native])},
                         {"Clientab.session1.zone_change_reply"})
        no_kill = [r for r in rows if r["client"] != 23 or r.get("opcode") not in (OPS["OP_Death"], OPS["OP_DeleteSpawn"])]
        self.assertEqual({d["check"] for d in SC.compare_two_zoning(self.facts(no_kill), [native])},
                         {"Clientcd.sequence", "Clientcd.death", "Clientcd.death_set", "Clientcd.kill_within_cap",
                          "Clientcd.attack_off_within_1s", "Clientcd.zone_server_types_missing",
                          "stagger.zoned_during_peer_fight"})


class Copy(unittest.TestCase):
    def test_large_address_aware_sets_only_that_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "eqgame.exe"
            body = bytearray(512)
            body[0x3C:0x40] = (0x80).to_bytes(4, "little")
            body[0x80:0x84] = b"PE\0\0"
            body[0x80 + 22:0x80 + 24] = (0x0102).to_bytes(2, "little")
            exe.write_bytes(bytes(body))
            stock.set_large_address_aware(exe)
            after = exe.read_bytes()
            self.assertEqual(int.from_bytes(after[0x80 + 22:0x80 + 24], "little"), 0x0122)
            self.assertEqual([i for i, (a, b) in enumerate(zip(body, after)) if a != b], [0x80 + 22])
            exe.write_bytes(bytes(512))
            with self.assertRaises(host.UsageError):
                stock.set_large_address_aware(exe)
            source = Path(tmp) / "source.exe"  # a link back to a source file is never patched
            source.write_bytes(bytes(body))
            for make in (lambda dst: dst.symlink_to(source), lambda dst: os.link(source, dst)):
                link = Path(tmp) / "linked.exe"
                link.unlink(missing_ok=True)
                make(link)
                with self.assertRaises(host.UsageError):
                    stock.set_large_address_aware(link)
                self.assertEqual(source.read_bytes(), bytes(body))

    def test_the_second_instance_links_archives_and_copies_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "game", Path(tmp) / "game2"
            (src / "uifiles").mkdir(parents=True)
            for name in ("qeynos2.s3d", "Global.EQG", "eqclient.ini", "eqgame.exe", "uifiles/a.xml"):
                (src / name).write_text(name)
            (src / "linked").symlink_to("uifiles")
            self.assertEqual(stock.link_copy(src, dst), {"linked": 2, "copied": 3})
            same = lambda name: (src / name).stat().st_ino == (dst / name).stat().st_ino
            self.assertEqual([same(n) for n in ("qeynos2.s3d", "Global.EQG", "eqclient.ini", "eqgame.exe",
                                                "uifiles/a.xml")], [True, True, False, False, False])
            self.assertEqual(os.readlink(dst / "linked"), "uifiles")
            self.assertEqual(stock.instance(Path(tmp), 1), Path(tmp))
            self.assertEqual(stock.instance(Path(tmp), 2), Path(tmp) / "client2")

    def test_ini_values_replace_existing_keys_only(self):
        text = "[Defaults]\r\nLog=FALSE\r\nWidth=3440\r\n"
        self.assertEqual(stock.set_ini(text, {"Log": "TRUE", "Width": "1024"}), "[Defaults]\r\nLog=TRUE\r\nWidth=1024\r\n")
        with self.assertRaises(host.UsageError):
            stock.set_ini(text, {"Height": "768"})

    def test_reset_restores_settings_and_drops_new_files_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "game/Logs").mkdir(parents=True)
            (root / "pristine").mkdir()
            (root / "game/eqclient.ini").write_text("Log=TRUE")
            (root / "pristine/eqclient.ini").write_text("Log=TRUE")
            (root / "pristine/files.json").write_text(json.dumps(["eqclient.ini", "eqgame.exe"]))
            (root / "game/eqgame.exe").write_text("x")
            (root / "game/eqclient.ini").write_text("Log=TRUE\nWindowedHeight=746")
            (root / "game/Clientab_nativeq2.ini").write_text("new")
            (root / "game/Logs/dbg.txt").write_text("old")
            stock.reset_game(root)
            self.assertEqual(sorted(p.name for p in (root / "game").iterdir()), ["Logs", "eqclient.ini", "eqgame.exe"])
            self.assertEqual((root / "game/eqclient.ini").read_text(), "Log=TRUE")
            self.assertEqual(list((root / "game/Logs").iterdir()), [])
            (root / "pristine/eqclient.ini").write_bytes(b"[KeyMaps]\r\nOther=1\r\n")
            for _ in range(2):
                stock.reset_game(root, loot=True)
                self.assertEqual((root / "game/eqclient.ini").read_bytes(),
                                 b"[KeyMaps]\r\nKEYMAPPING_TARGETCORPSE_1=86\r\nOther=1\r\n")


    def test_prepare_refuses_a_state_inside_the_source_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(state_root=str(Path(tmp) / "state"), source=tmp)
            with self.assertRaises(host.UsageError):
                stock.command_stock_prepare(args)
            self.assertFalse((Path(tmp) / "state").exists())

    def test_prepare_refuses_a_game_directory_linked_into_the_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, state = Path(tmp) / "source", Path(tmp) / "state"
            source.mkdir()
            (source / "eqgame.exe").write_bytes(b"brian's")
            (state / "stock-client").mkdir(parents=True)
            (state / "stock-client" / "game").symlink_to(source)
            with self.assertRaises(host.UsageError):
                stock.command_stock_prepare(argparse.Namespace(state_root=str(state), source=str(source)))
            self.assertEqual((source / "eqgame.exe").read_bytes(), b"brian's")

    def test_stock_run_refuses_a_state_symlinked_into_the_source_before_locking(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, state = Path(tmp) / "source", Path(tmp) / "state"
            source.mkdir()
            state.mkdir()
            (state / "stock-client").symlink_to(source)
            saved, stock.SOURCE = stock.SOURCE, source
            try:
                with self.assertRaises(host.UsageError):
                    stock.command_stock_run(argparse.Namespace(state_root=str(state), native="/n", server=None))
            finally:
                stock.SOURCE = saved
            self.assertEqual(list(source.iterdir()), [])

    def test_prepare_refuses_a_state_symlinked_into_the_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, state = Path(tmp) / "source", Path(tmp) / "state"
            source.mkdir()
            state.mkdir()
            (state / "stock-client").symlink_to(source)
            with self.assertRaises(host.UsageError):
                stock.command_stock_prepare(argparse.Namespace(state_root=str(state), source=str(source)))
            self.assertEqual(list(source.iterdir()), [])

    def test_one_round_and_the_flag_by_default(self):
        run = host.parser().parse_args(["stock-run", "--server", "/s"])
        prep = host.parser().parse_args(["stock-prepare", "--opcodes", "/o"])
        self.assertEqual((run.relog, prep.no_large_address_aware), (False, False))
        two = host.parser().parse_args(["stock-run", "--server", "/s", "--relog"])
        plain = host.parser().parse_args(["stock-prepare", "--opcodes", "/o", "--no-large-address-aware"])
        self.assertEqual((two.relog, plain.no_large_address_aware), (True, True))

    def test_restart_excludes_other_stock_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "stock-client"
            root.mkdir()
            (root / "prepared.json").write_text("{}")
            for extra in (["--clients", "2"], ["--zoning", "--relog"], ["--kick"], ["--target-change"], ["--relog"],
                          ["--shared-fight"]):
                args = host.parser().parse_args(["--state-root", tmp, "stock-run", "--native", "/n",
                                                 "--restart", *extra])
                with self.subTest(extra=extra), self.assertRaisesRegex(host.UsageError, "--restart"):
                    stock.stock_run(args)

    def test_restart_handshake_passes_guest_result_back_to_client(self):
        for successful in (True, False):
            with self.subTest(successful=successful), tempfile.TemporaryDirectory() as tmp:
                client, output = Path(tmp) / "client", Path(tmp) / "output"
                client.mkdir()
                (output / "evidence").mkdir(parents=True)
                (client / "restart-request").touch()
                hold = mock.Mock()
                hold.poll.side_effect = [None, 1]
                session = mock.Mock()
                session.poll.return_value = None
                if successful:
                    (output / "evidence/restart.json").write_text("{}")
                stock.relay_restart(client, output, session, hold, float("inf"))
                self.assertTrue((output / "hold-restart").exists())
                self.assertEqual((client / "restart-done").exists(), successful)
                self.assertEqual((client / "restart-failed").exists(), not successful)

    def test_a_rust_run_needs_a_native_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "stock-client").mkdir()
            (Path(tmp) / "stock-client/prepared.json").write_text("{}")
            (Path(tmp) / "stock-client/patch_RoF2.conf").write_text("")
            args = argparse.Namespace(state_root=tmp, native=None, server="/s", server_revision="a" * 40, relog=False,
                                      fight_cap=90)
            with self.assertRaises(host.UsageError):
                stock.stock_run(args)

    def test_hills_hunts_and_two_client_relog_require_their_own_references(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "stock-client"
            (root / "client2/pristine").mkdir(parents=True)
            for name in ("prepared.json", "client2/pristine/files.json", "patch_RoF2.conf"):
                (root / name).write_text("")
            for clients, flag, error in (("1", "--relog", "references-zoning-relog"),
                                         ("1", "--restart", "references-zoning-restart"),
                                         ("2", "--relog", "references-two-zoning-relog")):
                args = host.parser().parse_args(["--state-root", tmp, "stock-run", "--server", "/s", "--zoning",
                                                 flag, "--clients", clients])
                with self.assertRaisesRegex(host.UsageError, error):
                    stock.stock_run(args)

    def test_a_rust_zoning_run_needs_a_reference_with_the_zoning_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "stock-client"
            (root / "references-zoning/incomplete").mkdir(parents=True)
            (root / "references-zoning/incomplete/transcript.jsonl").write_text("")
            (root / "references-zoning/incomplete/spawn-roster.json").write_text(json.dumps(SPAWNS))
            (root / "references-zoning/incomplete/loot-roster.json").write_text(json.dumps(LOOT))
            (root / "prepared.json").write_text("{}")
            (root / "patch_RoF2.conf").write_text("")
            args = host.parser().parse_args(["--state-root", tmp, "stock-run", "--server", "/s", "--zoning"])
            with self.assertRaisesRegex(host.UsageError, "references-zoning.*plays the zoning path"):
                stock.stock_run(args)

    def test_two_clients_need_the_second_instance_their_own_references_and_no_relog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "stock-client"
            root.mkdir()
            (root / "prepared.json").write_text("{}")
            (root / "patch_RoF2.conf").write_text("")
            args = argparse.Namespace(state_root=tmp, native=None, server="/s", server_revision="a" * 40, relog=False,
                                      fight_cap=90, clients=2)
            for prepare_second in (False, True):
                if prepare_second:
                    (root / "client2/pristine").mkdir(parents=True)
                    (root / "client2/pristine/files.json").write_text("[]")
                    (root / "references/one").mkdir(parents=True)  # a one-client reference does not serve
                    (root / "references/one/transcript.jsonl").write_text("")
                with self.assertRaises(host.UsageError) as raised:
                    stock.stock_run(args)
                self.assertIn("references-two" if prepare_second else "client2", str(raised.exception))
            with self.assertRaises(host.UsageError):
                stock.stock_run(argparse.Namespace(**{**vars(args), "relog": True}))

    def test_stock_run_needs_a_prepared_copy_and_one_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(state_root=tmp, native=None, server=None)
            with self.assertRaises(host.UsageError):
                stock.stock_run(args)
            (Path(tmp) / "stock-client").mkdir()
            (Path(tmp) / "stock-client/prepared.json").write_text("{}")
            with self.assertRaises(host.UsageError):
                stock.stock_run(args)

    def test_the_session_script_refuses_anything_but_loopback(self):
        script = (Path(stock.STOCK_DIR) / "session.sh").read_text()
        check = script.index('[ "$ifs" != "lo " ]')
        self.assertLess(check, script.index("Xvfb"))
        self.assertLess(check, script.index("wine eqgame.exe"))
        self.assertNotIn("LaunchPad", script.replace("Never starts LaunchPad.exe", ""))
        network_check = script[:script.index("\nPW=")].replace("E=/out", 'E="$1"')
        stub = '''
cat(){ :; }
tail(){
  case "$3" in
    /proc/net/dev) printf '%s\\n' "$INTERFACES" ;;
    /proc/net/route) printf '%s' "$IPV4_ROUTE" ;;
  esac
}
'''
        for interfaces, route, code in (("lo:\neth0:", "", 3), ("eth0:", "", 3), ("lo:", "default route", 3),
                                        ("lo:", "", 0)):
            with self.subTest(interfaces=interfaces, route=route), tempfile.TemporaryDirectory() as tmp:
                env = dict(os.environ, TWO_ZONES="1", INTERFACES=interfaces, IPV4_ROUTE=route)
                run = subprocess.run(["sh", "-c", stub + network_check + "\nexit 0", "sh", tmp], env=env)
                self.assertEqual(run.returncode, code)
                if code == 3:
                    self.assertIn("result=fail step=network", (Path(tmp) / "summary.txt").read_text())

    def test_the_fight_backs_up_past_a_rat_it_overshot(self):
        """session.sh's fight(), its tools stubbed: a forward tap that leaves the rat behind ("You cannot see your
        target") is followed by a back-up tap, whether the client repeats the line every second or logs it once during
        the 3.5 s wait after the tap; a fight that never overshoots taps only forward."""
        script = (Path(stock.STOCK_DIR) / "session.sh").read_text()
        start = script.index("fight(){")
        fight = script[start:script.index("\n}\n", start) + 3]
        back = ["keydown Up", "keyup Up", "keydown Down", "keyup Down"]
        for lines, keys in (("repeated", back), ("once during the wait", back), ("none", ["keydown Up", "keyup Up"])):
            with self.subTest(lines=lines), tempfile.TemporaryDirectory() as tmp:
                # The chat log grows as the stubbed client acts; the clock advances one second per date call. An
                # overshot rat is behind: the client logs "You cannot see your target." every second until it backs
                # up ("repeated"), or once, while the script waits after its tap ("once during the wait").
                after_up = {"repeated": f"touch {tmp}/behind", "once during the wait": f"touch {tmp}/pending",
                            "none": "echo 'You have slain a large rat!' >> $LOG"}[lines]
                shell = f"""
CAP=90; CHAR=Clientab; LOG={tmp}/chat; : > $LOG; echo 0 > {tmp}/clock
chat(){{ cat $LOG; }}; T(){{ :; }}; shot(){{ :; }}; xwd(){{ :; }}; convert(){{ echo 0; }}
sleep(){{ [ "$1" = 3.5 ] && [ -e {tmp}/pending ] && rm {tmp}/pending && echo "You cannot see your target." >> $LOG; :; }}
S(){{ echo "$1" >> {tmp}/summary.txt; }}
date(){{
  n=$(cat {tmp}/clock); echo $((n+1)) > {tmp}/clock
  [ $n = 2 ] && echo "Your target is too far away, get closer!" >> $LOG
  [ -e {tmp}/behind ] && echo "You cannot see your target." >> $LOG
  echo $n
}}
cmd(){{ :; }}
xdotool(){{
  echo "$1 $2" >> {tmp}/keys
  [ "$1 $2" = "keyup Up" ] && {after_up}
  [ "$1 $2" = "keyup Down" ] && rm -f {tmp}/behind && echo "You have slain a large rat!" >> $LOG
  return 0
}}
{fight}fight 1
"""
                self.assertEqual(subprocess.run(["sh", "-c", shell]).returncode, 0)
                self.assertEqual((Path(tmp) / "keys").read_text().split("\n")[:-1], keys)
                self.assertEqual(stock.summary(Path(tmp) / "summary.txt")["kill1"], "seen")

    def test_quit_retries_until_the_client_answers(self):
        script = (Path(stock.STOCK_DIR) / "session.sh").read_text()
        start = script.index("leave(){")
        leave = script[start:script.index("\n}\n", start) + 3]
        waitfor = next(line for line in script.splitlines() if line.startswith("waitfor(){"))
        for answer, clicks, status, result in ((1, 1, 0, "result=pass"), (2, 2, 0, "result=pass"),
                                               (4, 3, 1, "step=server_select")):
            with self.subTest(answer=answer), tempfile.TemporaryDirectory() as tmp:
                shell = f"""
sleep(){{ :; }}; T(){{ :; }}; chat(){{ :; }}; collect(){{ :; }}; wineserver(){{ :; }}
click(){{ echo "$*" >> clicks; }}
dbg(){{ [ "$(wc -l < clicks)" -ge {answer} ] && echo "Quitting normally"; }}
S(){{ echo "$1"; }}
fail(){{ echo "step=$1"; exit 1; }}
{waitfor}
{leave}leave
"""
                run = subprocess.run(["sh", "-c", shell], cwd=tmp, capture_output=True, text=True)
                self.assertEqual(run.returncode, status, run.stderr)
                self.assertEqual((Path(tmp) / "clicks").read_text().splitlines(), ["132 749"] * clicks)
                self.assertEqual(run.stdout.splitlines()[-1], result)

    def test_a_client_that_exited_is_reported_with_its_exit_status(self):
        """session.sh's fail(), run with its tools stubbed: a dead client is named, a live one fails at its step."""
        script = (Path(stock.STOCK_DIR) / "session.sh").read_text()
        start = script.index("fail(){")
        fail = script[start:script.index("\n}\n", start) + 3]
        for status, expected in (("139", "result=fail step=client_exited exit_status=139 at=server_select"),
                                 (None, "result=fail step=server_select")):
            with tempfile.TemporaryDirectory() as tmp:
                if status:
                    (Path(tmp) / "exit").write_text(status + "\n")
                shell = (f"X={tmp}/exit; T(){{ :; }}; shot(){{ :; }}; wineserver(){{ :; }}; collect(){{ :; }}\n"
                         f"S(){{ echo \"$1\" >> {tmp}/summary.txt; }}\n{fail}fail server_select\n")
                self.assertEqual(subprocess.run(["sh", "-c", shell]).returncode, 1)
                summary = stock.summary(Path(tmp) / "summary.txt")
                self.assertEqual(" ".join(f"{k}={v}" for k, v in summary.items()), expected)
                result = {"status": "FAIL", "server": "native", "references": [], "client": summary}
                self.assertIn(expected, stock.report(result))


class PlayerDeath(unittest.TestCase):
    def test_hills_death_and_player_corpse_on_reentry(self):
        wisp = bytearray.fromhex(spawn("a_willowisp001", 79))
        _, _, _, at, _ = SC.loot.spawn_offsets(wisp)
        struct.pack_into("<5I", wisp, at + 60, ((-225 * 8) & 0x7ffff) << 12, 0, (-957 * 8) & 0x7ffff, 0, 0)
        name = "Clientab's corpse180"
        corpse_body = bytearray.fromhex(spawn(name, 180))
        corpse_body[len(name) + 10] = 2
        hills = "qeytoqrg"
        rows = [
            app(0, "zone", "c2s", "OP_ZoneEntry", zone_entry("Clientab")),
            app(1, hills, "s2c", "OP_ZoneEntry", wisp.hex()),
            app(2, hills, "c2s", "OP_ClientUpdate", update(180)),
            app(3, hills, "c2s", "OP_TargetMouse", "4f000000"),
            app(4, hills, "c2s", "OP_AutoAttack", "01000000"),
            app(5, hills, "s2c", "OP_Damage", struct.pack("<HHBIi17x", 180, 79, 4, 65535, 22).hex()),
            app(6, hills, "s2c", "OP_Death", struct.pack("<8I", 180, 79, 180, 2, 0xffffffff, 4, 24, 0).hex()),
            app(7, "zone", "c2s", "OP_ZoneEntry", zone_entry("Clientab"), client=2),
            app(8, hills, "s2c", "OP_ZoneEntry", corpse_body.hex(), client=2),
            app(9, hills, "c2s", "OP_ClientReady", client=2),
        ]
        death, corpse = rows[6], rows[8]
        rows[5:5] = [
            app(4.1, hills, "s2c", "OP_HPUpdate", struct.pack("<Hii", 180, 31, 31).hex()),
            app(4.3, hills, "s2c", "OP_Damage", struct.pack("<HHBIi17x", 79, 180, 0, 65535, -5).hex()),
            app(4.9, hills, "s2c", "OP_HPUpdate", struct.pack("<Hii", 180, 9, 31).hex()),
        ]
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(tmp) / "transcript.jsonl"
        path.write_text("\n".join(map(json.dumps, rows)))
        facts = SC.death_facts(path, NAMES)
        self.assertTrue(facts["targeted_wisp"] and facts["wisp_hit"] and facts["wisp_invulnerable"])
        self.assertEqual(facts["hit_damage"], [22])
        self.assertTrue(facts["hits_match_hp"] and facts["death"]["lethal"])
        self.assertTrue(facts["death"]["player_corpse"] and facts["death"]["killer_wisp"])
        self.assertEqual(facts["corpse_count"], 1)
        self.assertTrue(all(facts["corpse"][k] for k in ("matches_id", "before_ready", "at_death_pose")))
        self.assertFalse(SC.death_complete(facts))  # missing the transfer to bind and camp

        pose = [-625, 1300, 3.125, 0]
        complete = dict(facts, initial_bind=[2, *pose], zone_to_bind="0200", bind_request={"zone_id": 2},
                        bind_reply={"zone_id": 2, "success": 1}, return_s=0.8, camp_to_logout_s=30,
                        respawn=dict(zone=2, bind=[2, *pose], pose=pose, hp=31, endurance=21, ready_hp=31,
                                     ready_endurance=21))
        self.assertTrue(SC.death_complete(complete))
        self.assertFalse(SC.death_complete(dict(complete, initial_bind=[2, 0, 0, 0, 0])))

        death["body"] = struct.pack("<8I", 79, 180, 79, 2, 0xffffffff, 4, 24, 0).hex()
        corpse["t"] = 10
        path.write_text("\n".join(map(json.dumps, rows)))
        other = SC.death_facts(path, NAMES)
        self.assertFalse(other["death"]["player"] or other["death"]["killer_wisp"])
        self.assertFalse(other["corpse"]["matches_id"] or other["corpse"]["before_ready"])

    def test_compare_agreed_corpse_bytes_and_bind_fields(self):
        first = {"corpse": {"body": "00aabb"}, "respawn": {"pose": [1, 2, 3, 0], "hp": 31}}
        second = {"corpse": {"body": "01aabb"}, "respawn": first["respawn"]}
        run = {"corpse": {"body": "02aabc"}, "respawn": dict(first["respawn"], hp=0)}
        self.assertEqual([d["check"] for d in SC.compare_death(run, [first, second])],
                         ["death.corpse.body[2]", "death.respawn.hp"])


class MerchantTrade(unittest.TestCase):
    def test_merchant_receives_the_request_on_a_partial_session(self):
        rows = [app(1, "zone", "s2c", "OP_ZoneEntry", spawn("Tubal_Weaver000", 46)),
                app(2, "zone", "c2s", "OP_ClientUpdate", update(180)),
                dict(app(3, "zone", "c2s", "OP_TargetMouse"), opcode="OP_ShopRequest",
                     body=struct.pack("<IIIfii", 46, 180, 1, 1, 1, -1).hex())]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "transcript.jsonl"
            path.write_text("\n".join(map(json.dumps, rows)))
            facts = SC.merchant_facts(path, NAMES)
        self.assertEqual(facts["exchange"], ["open_request"])
        self.assertTrue(facts["open_request"]["tubal"])
        self.assertEqual(facts["open_request"]["player"], "self")
        self.assertFalse(SC.merchant_complete(facts))

    def test_trade_and_carry_across_relog(self):
        sword = dict(type=0, slot=28, sub=65535, id=5013, count=1, charges=1)
        torch = dict(sword, id=13002)
        other = dict(sword, slot=27, id=32601)
        sale = dict(tubal=True, id=5013, slot=28, price=24, quantity=1)
        buy = dict(tubal=True, id=13002, slot=8, price=12, quantity=1)
        entry = dict(character="Clientab", camped=True, coins=[0, 0, 0, 0], inventory=[other, sword])
        relog = dict(entry, coins=[0, 0, 1, 2], inventory=[other, torch])
        trade = dict(path=["zone", "zone"], entries=[entry, relog], open_request=dict(tubal=True),
                     open_reply=dict(tubal=True, command=1), wares=[dict(torch, type=9, slot=8, price=12)],
                     sell_request=sale, sell_reply=sale, buy_request=buy, buy_reply=buy,
                     sale_coins=[0, 0, 2, 4], received=torch, close=dict(tubal=True),
                     exchange=["open_request", "open_reply", "sell_request", "sell_reply", "sale_coins",
                               "buy_request", "received", "buy_reply", "close", "close_confirm", "camp"])
        self.assertTrue(SC.merchant_complete(trade))
        for bad in (dict(relog, coins=entry["coins"]), dict(relog, inventory=[other, sword]),
                    dict(relog, inventory=[torch]), dict(relog, camped=False)):
            with self.subTest(relog=bad):
                changed = dict(trade, entries=[entry, bad])
                self.assertFalse(SC.merchant_complete(changed))
                self.assertTrue(SC.compare_merchant(changed, [trade]))
        self.assertFalse(SC.merchant_complete(dict(trade, buy_reply=dict(buy, tubal=False))))


class CharacterCreation(unittest.TestCase):
    def test_screen_request_without_a_reply(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "transcript.jsonl"
            row = {"layer": "app", "stream": "world", "dir": "c2s", "opcode": "OP_CharacterCreateRequest", "body": ""}
            path.write_text(json.dumps(row))
            facts = SC.create_facts(path, {})
        self.assertEqual(facts, {"screen_request": "", "exchange": ["c2s OP_CharacterCreateRequest"]})
        self.assertFalse(SC.create_complete(facts))
        ref = dict(facts, screen_reply={"bytes": 21933, "sha256": "abc"})
        self.assertEqual(SC.compare_create(facts, [ref]),
                         [dict(check="create.screen_reply", run=None, native=ref["screen_reply"])])

    def test_create_list_reads_each_variable_length_name_and_zone(self):
        body = struct.pack("<I", 2)
        for name in ("Arelan", "Clientab"):
            entry = bytearray(274)
            struct.pack_into("<BIB5xH", entry, 0, 7, 1, 1, 2)
            body += name.encode() + b"\0" + entry
        self.assertEqual(SC.creation_list(body),
                         [{"name": name, "class": 7, "race": 1, "level": 1, "zone": 2} for name in ("Arelan", "Clientab")])
        self.assertIsNone(SC.creation_list(body[:-1]))

    def test_camping_the_seeded_character_does_not_complete_creation(self):
        identity = {"race": 1, "class": 7, "deity": 396}
        facts = {"screen_request": "", "screen_reply": {"bytes": 21933}, "name_request": "Arelan", "approval": "01",
                 "character": dict(identity, start_zone=2, tutorial=0), "initial_list": [{"name": "Clientab"}],
                 "created_list": [{"name": "Arelan"}, {"name": "Clientab"}], "enter_world": "Arelan",
                 "zone_entry": "Arelan", "profile": dict(identity, zone=2, level=1),
                 "camp_to_logout_s": 30.08, "return_s": 0.75}
        self.assertTrue(SC.create_complete(facts))
        self.assertFalse(SC.create_complete(dict(facts, zone_entry="Clientab")))
        self.assertFalse(SC.create_complete(dict(facts, created_list=facts["initial_list"])))
        self.assertFalse(SC.create_complete(dict(facts, return_s=None)))

    def test_variable_profile_field_does_not_hide_a_wrong_bind(self):
        profile = {"bind": [2, 288, 344, 3.75, 128], "hp": 1000}
        refs = [{"profile": profile}, {"profile": dict(profile, hp=31)}]
        run = {"profile": dict(profile, bind=[0, 0, 0, 0, 0])}
        self.assertEqual(SC.compare_create(run, refs),
                         [dict(check="create.profile.bind", run=run["profile"]["bind"], native=profile["bind"])])


class ExclusiveStockModes(unittest.TestCase):
    def test_require_their_own_mode_and_a_complete_native_reference(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(tmp) / "stock-client"
        root.mkdir()
        (root / "prepared.json").write_text("{}")
        (root / "patch_RoF2.conf").write_text("")
        for mode in ("create", "death", "merchant"):
            directory = root / f"references-{mode}/incomplete"
            directory.mkdir(parents=True)
            (directory / "transcript.jsonl").write_text("")
            for extra in (["--clients", "2"], ["--shared-fight"], ["--zoning"], ["--relog"], ["--restart"],
                          ["--kick"], ["--target-change"], ["--l0"], ["--l1"],
                          *([f"--{m}"] for m in ("create", "death", "merchant") if m != mode), []):
                args = host.parser().parse_args(["--state-root", tmp, "stock-run", "--server", "/s", "--" + mode, *extra])
                with self.subTest(mode=mode, extra=extra), self.assertRaises(host.UsageError) as error:
                    stock.stock_run(args)
                self.assertIn("requires" if extra else f"references-{mode}", str(error.exception))


def l0_rows() -> list[dict]:
    """Two Qeynos2 sessions that each idle and camp."""
    rows = []
    for client, start in ((11, 0.0), (12, 100.0)):
        rows += [{"layer": "session", "t": start, "stream": "zone", "dir": "c2s", "kind": "session_request",
                  "client": client},
                 app(start + 1, "zone", "c2s", "OP_ClientUpdate", update(0x4D), client=client),
                 app(start + 2, "zone", "c2s", "OP_ClientUpdate", update(0x4D), client=client),
                 app(start + 60, "zone", "c2s", "OP_Camp", "00000000", client=client),
                 app(start + 90, "zone", "c2s", "OP_Logout", client=client),
                 app(start + 90.7, "world", "c2s", "OP_WorldClientReady", client=client + 10)]
    return rows


class L0(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp) / "stock-client"
        self.root.mkdir()
        for name, content in (("prepared.json", "{}"), ("patch_RoF2.conf", "")):
            (self.root / name).write_text(content)
        self.tmp = tmp

    def test_facts_name_each_camp(self):
        path = Path(self.tmp) / "transcript.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in l0_rows()))
        facts = SC.l0_facts(path, NAMES)
        self.assertEqual([(s["client"], s["camped"], s["client_updates"], s["camp_to_logout_s"], s["return_s"])
                          for s in facts["sessions"]], [(11, True, 2, 30.0, 0.7), (12, True, 2, 30.0, 0.7)])
        self.assertTrue(SC.l0_complete(facts))
        self.assertFalse(SC.l0_complete(dict(facts, sessions=facts["sessions"][:1])))
        self.assertFalse(SC.l0_complete(dict(facts, sessions=[facts["sessions"][0], dict(facts["sessions"][1], camped=False)])))

    def test_the_session_idles_without_input_between_entries_and_camps(self):
        """session.sh's L0 block, its tools stubbed: the only in-zone action is the camp, twice, then the quit; a dropped
        Enter World click is retried."""
        script = (Path(stock.STOCK_DIR) / "session.sh").read_text()
        start = script.index('if [ "${L0:-0}" = 1 ] || [ "${MERCHANT:-0}" = 1 ]; then')
        block = script[start:script.index("\nfi\n", start) + 4]
        stub = """
log(){ echo "$*" >> "$OUT"; }
T(){ log "T $1"; }; sleep(){ log "sleep $1"; }; camp(){ log "camp $1"; }; leave(){ log leave; }
click(){ log "click $1 $2"; }; cmd(){ log "cmd $1"; }; shot(){ :; }; xdotool(){ log "xdotool $*"; }
fail(){ log "fail $1"; exit 1; }; waitfor(){ [ "$($1 | grep -c "$2")" -ge "$3" ]; }
chat(){ printf 'You have entered\\nYou have entered\\n'; }
# The first entry's log, and the first Enter World click dropped: one more entry per later click. The first entry's
# other "Zone Connect" lines must not pass for the second connection.
dbg(){ for i in $(seq "$(grep -c "click 126 630" "$OUT")"); do printf 'Zone Connect -- 0 -- x\\nZone Connect -- 2 -- y\\n'; done; }
"""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "calls"
            run = subprocess.run(["sh", "-c", stub + block], env=dict(os.environ, L0="1", OUT=str(out)))
            self.assertEqual(run.returncode, 0)
            self.assertEqual(out.read_text().splitlines(), [
                "T idle_1", "sleep 50", "camp 1", "click 112 147", "sleep 1.5", "T enter_world_2_click_1",
                "click 126 630", "T enter_world_2_click_2", "click 126 630", "T zonein_2_logged", "sleep 10", "xdotool mousemove 700 250", "T idle_2", "sleep 50",
                "camp 2", "leave"])

    def test_l0_is_a_mode_of_its_own(self):
        for extra in (["--clients", "2"], ["--zoning"], ["--relog"], ["--restart"], ["--kick"], ["--target-change"]):
            args = host.parser().parse_args(["--state-root", self.tmp, "stock-run", "--native", "/n", "--l0", *extra])
            with self.subTest(extra=extra), self.assertRaisesRegex(host.UsageError, "--l0"):
                stock.stock_run(args)

    def test_a_native_l0_run_reads_no_references_and_passes_on_both_camps(self):
        (self.root / "references-l0/old").mkdir(parents=True)
        (self.root / "references-l0/old/transcript.jsonl").write_text("not read")
        hold_dir = self.root / "hold"
        (hold_dir / "output/evidence").mkdir(parents=True)
        transcript = hold_dir / "output/evidence/transcript.jsonl"
        transcript.write_text("")
        ready = {"hold": str(hold_dir / "inputs/hold.json"), "docker_host": "mock", "join_label": "mock",
                 "container": "mock"}
        both = {"sessions": [{"stream": "zone", "camped": True, "camp_to_logout_s": 30.0}] * 2}
        for i, (raw, facts, passed) in enumerate(((True, both, True), (False, both, True),
                                                  (True, {"sessions": both["sessions"][:1]}, False))):
            with self.subTest(raw=raw, passed=passed), contextlib.ExitStack() as stack:
                hold = mock.Mock(stdout=io.StringIO(json.dumps(ready) + "\n"), returncode=0)
                hold.communicate.return_value = ("", "")
                session = mock.Mock(returncode=0)
                session.communicate.return_value = ("", "")
                processes = iter([hold, session])

                def popen(*args, **kwargs):
                    if hasattr(kwargs["stderr"], "close"):
                        kwargs["stderr"].close()
                    return next(processes)

                launch = stack.enter_context(mock.patch.object(stock.subprocess, "Popen", side_effect=popen))
                stack.enter_context(mock.patch.object(stock.subprocess, "run"))
                reset = stack.enter_context(mock.patch.object(stock, "reset_game"))
                stack.enter_context(mock.patch.object(stock, "wait_for"))
                stack.enter_context(mock.patch.object(host, "stamp", return_value=str(i)))
                stack.enter_context(mock.patch.object(stock, "summary", return_value={"result": "pass"}))
                parse = stack.enter_context(mock.patch.object(SC, "l0_facts", return_value=facts))
                (hold_dir / "result.json").write_text(json.dumps({"status": "PASS"}))
                stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                args = host.parser().parse_args(["--state-root", self.tmp, "stock-run", "--native", "/n", "--l0"]
                                                + (["--raw-datagrams"] if raw else []))
                self.assertEqual(stock.stock_run(args), host.EXIT_PASS if passed else host.EXIT_FAIL)
                parse.assert_called_once_with(transcript, {})
                self.assertFalse(reset.call_args.kwargs["loot"])
                hold_argv, client_argv = [call.args[0] for call in launch.call_args_list]
                self.assertEqual("--raw-datagrams" in hold_argv, raw)
                self.assertNotIn("--zoning", hold_argv)
                self.assertIn("L0=1", client_argv)
                result = json.loads((self.root / "runs" / f"{i}-native-l0/stock-result.json").read_text())
                self.assertEqual((result["references"], result["l0"], result.get("raw_datagrams")),
                                 ([], True, True if raw else None))
                self.assertNotIn("differences", result)
                self.assertIn("- not compared", (self.root / "runs" / f"{i}-native-l0/report.md").read_text())


class L1(unittest.TestCase):
    """stock-run --l1 (central-00d6.4.1): the real client's walk, follow and say, with its inputs on the capture's
    clock."""

    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp) / "stock-client"
        self.root.mkdir()
        for name, content in (("prepared.json", "{}"), ("patch_RoF2.conf", "")):
            (self.root / name).write_text(content)

    def test_inputs_go_on_the_capture_clock(self):
        log = Path(self.tmp) / "inputs.txt"
        log.write_text("1000.25 key_down Up\n1004.5 key_up Up\n1006.125 key Escape\n"
                       "1007.0 command /say Hello from L1\n")
        self.assertEqual(stock.l1_inputs(log, {"transcript": {"started_unix": 900.0}}), [
            {"t": 100.25, "kind": "key_down", "key": "Up"}, {"t": 104.5, "kind": "key_up", "key": "Up"},
            {"t": 106.125, "kind": "key", "key": "Escape"}, {"t": 107.0, "kind": "command", "text": "/say Hello from L1"}])
        with self.assertRaises(KeyError):
            stock.l1_inputs(log, {"transcript": {}})

    def test_one_entry_camps(self):
        camped = {"stream": "zone", "camped": True, "camp_to_logout_s": 30.0}
        self.assertTrue(SC.l1_complete({"sessions": [camped]}))
        for sessions in ([], [camped, camped], [dict(camped, camped=False)], [dict(camped, camp_to_logout_s=None)]):
            with self.subTest(sessions=sessions):
                self.assertFalse(SC.l1_complete({"sessions": sessions}))

    def test_l1_is_a_mode_of_its_own(self):
        for extra in (["--clients", "2"], ["--zoning"], ["--relog"], ["--restart"], ["--kick"], ["--l0"]):
            args = host.parser().parse_args(["--state-root", self.tmp, "stock-run", "--native", "/n", "--l1", *extra])
            with self.subTest(extra=extra), self.assertRaisesRegex(host.UsageError, "--l1"):
                stock.stock_run(args)
        args = host.parser().parse_args(["--state-root", self.tmp, "stock-run", "--server", "/s", "--server-revision",
                                         "a" * 40, "--l1"])
        with self.assertRaisesRegex(host.UsageError, "native only"):
            stock.stock_run(args)

    def test_a_native_l1_run_writes_its_inputs_and_passes_on_one_camp(self):
        hold_dir = self.root / "hold"
        (hold_dir / "output/evidence").mkdir(parents=True)
        transcript = hold_dir / "output/evidence/transcript.jsonl"
        transcript.write_text("")
        ready = {"hold": str(hold_dir / "inputs/hold.json"), "docker_host": "mock", "join_label": "mock",
                 "container": "mock"}
        one = {"sessions": [{"stream": "zone", "camped": True, "camp_to_logout_s": 30.0}]}
        for i, (facts, log, started, passed) in enumerate((
                (one, "50.5 key_down Up\n", 50.0, True), (one, None, 50.0, False),
                (one, "50.5 key_down Up\n", None, False), ({"sessions": one["sessions"] * 2}, "50.5 key Up\n", 50.0, False))):
            with self.subTest(case=i), contextlib.ExitStack() as stack:
                hold = mock.Mock(stdout=io.StringIO(json.dumps(ready) + "\n"), returncode=0)
                hold.communicate.return_value = ("", "")
                session = mock.Mock(returncode=0)
                session.communicate.return_value = ("", "")
                processes = iter([hold, session])

                def popen(argv, **kwargs):
                    if hasattr(kwargs["stderr"], "close"):
                        kwargs["stderr"].close()
                    process = next(processes)
                    if process is session and log is not None:  # what session.sh writes into /out
                        out = Path(next(a for a in argv if a.endswith(",dst=/out")).split(",")[1][4:])
                        (out / "inputs.txt").write_text(log)
                    return process

                launch = stack.enter_context(mock.patch.object(stock.subprocess, "Popen", side_effect=popen))
                stack.enter_context(mock.patch.object(stock.subprocess, "run"))
                stack.enter_context(mock.patch.object(stock, "reset_game"))
                stack.enter_context(mock.patch.object(stock, "wait_for"))
                stack.enter_context(mock.patch.object(host, "stamp", return_value=str(i)))
                stack.enter_context(mock.patch.object(stock, "summary", return_value={"result": "pass"}))
                stack.enter_context(mock.patch.object(SC, "l0_facts", return_value=facts))
                (hold_dir / "result.json").write_text(json.dumps({"status": "PASS"}))
                (hold_dir / "output/guest-result.json").write_text(
                    json.dumps({"transcript": {} if started is None else {"started_unix": started}}))
                stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                args = host.parser().parse_args(["--state-root", self.tmp, "stock-run", "--native", "/n", "--l1",
                                                 "--raw-datagrams"])
                self.assertEqual(stock.stock_run(args), host.EXIT_PASS if passed else host.EXIT_FAIL)
                out = self.root / "runs" / f"{i}-native-l1"
                result = json.loads((out / "stock-result.json").read_text())
                self.assertEqual((result["l1"], result["references"]), (True, []))
                self.assertIn("L1=1", [call.args[0] for call in launch.call_args_list][1])
                if i == 0:
                    self.assertEqual((out / "inputs.jsonl").read_text(), '{"t": 0.5, "kind": "key_down", "key": "Up"}\n')
                if i in (1, 2):
                    self.assertIn("inputs_error", result)

    def run_block(self, answers_loc=True):
        """session.sh's L1 block with its tools stubbed: (exit code, inputs, calls, summary)."""
        script = (Path(stock.STOCK_DIR) / "session.sh").read_text()
        start = script.index("# L1=1 (stock-run --l1, central-00d6.4.1)")
        block = script[start:script.index("\nfi\n", script.index('if [ "${L1:-0}" = 1 ]; then', start)) + 4]
        stub = """
date(){ echo 7; }; sleep(){ echo "sleep $1" >> "$E/calls"; }; xdotool(){ echo "xdotool $*" >> "$E/calls"; }
T(){ :; }; shot(){ :; }; fail(){ echo "fail $1" >> "$E/calls"; exit 1; }; leave(){ echo left >> "$E/calls"; }
S(){ echo "$1" >> "$E/summary.txt"; }; waitfor(){ [ "$($1 | grep -cE "$2")" -ge "$3" ]; }
dbg(){ printf 'completed camping\\nStarting char select\\nStarting char select\\n'; }
# The client answers each /loc typed so far (none when ANSWERS=0).
chat(){ [ "$ANSWERS" = 1 ] && grep "command /loc" "$E/inputs.txt" 2>/dev/null | sed 's/.*/[x] Your Location is 1270.00, -620.50, 3.75/'; }
"""
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, L1="1", ANSWERS="1" if answers_loc else "0")
            run = subprocess.run(["sh", "-c", f"E={tmp}\n" + stub + block], env=env)
            read = lambda name: (Path(tmp) / name).read_text() if (Path(tmp) / name).is_file() else ""
            return run.returncode, read("inputs.txt").splitlines(), read("calls").splitlines(), read("summary.txt")

    def test_the_session_logs_each_input_just_before_sending_it(self):
        """The inputs in order, each hold, and the wall run timed from /loc."""
        code, inputs, calls, summary = self.run_block()
        self.assertEqual(code, 0)
        toggle = ["7 key_down Control_L", "7 key_down r", "7 key_up r", "7 key_up Control_L"]
        up = ["7 key_down Up", "7 key_up Up"]
        self.assertEqual(inputs, [
            "7 key Escape", "7 command /target a_large_rat003", *up,
            "7 key Escape", "7 command /say Hello from L1", "7 command /target a_large_rat003",
            "7 command /say Hello from L1", "7 key Escape",
            *toggle, "7 key_down Left", "7 key_up Left", *up, *toggle, *up, *up, *up, *up,
            "7 key_down Right", "7 key_up Right", "7 command /loc", *up, *toggle, *up, "7 command /camp"])
        holds = [calls[i + 1] for i, c in enumerate(calls) if c.startswith("xdotool keydown") and "Control_L" not in c
                 and c != "xdotool keydown r"]
        # approach 2.51 s; Left 0.73; walk 4; run 8; three taps; Right 1.36; the run to 25 short of the wall from
        # x -620.5: (-620.5 + 1100 - 25 - 0.9) / 29.9 = 15.17 s; then the 4 s walk into it.
        self.assertEqual(holds, ["sleep 2.51", "sleep 0.73", "sleep 4", "sleep 8", "sleep 0.3", "sleep 0.3",
                                 "sleep 0.3", "sleep 1.36", "sleep 15.17", "sleep 4"])
        self.assertIn("wall_from=1270,-620.5 wall_run=15.17", summary)
        self.assertEqual(calls[-1], "left")

    def test_a_client_that_does_not_answer_loc_fails_the_wall_step(self):
        code, inputs, calls, _ = self.run_block(answers_loc=False)
        self.assertEqual((code, calls[-1]), (1, "fail loc_wall"))
        self.assertEqual(inputs[-1], "7 command /loc")


class TwoZoningRun(unittest.TestCase):
    CHARACTERS = ["Clientab", "Clientcd"]

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp) / "stock-client"
        (self.root / "client2/pristine").mkdir(parents=True)
        for name, content in (("prepared.json", "{}"), ("patch_RoF2.conf", ""), ("client2/pristine/files.json", "[]")):
            (self.root / name).write_text(content)
        self.args = host.parser().parse_args(["--state-root", tmp, "stock-run", "--server", "/s",
                                             "--clients", "2", "--zoning", "--fight-cap", "75"])

    def facts(self):
        return {"characters": self.CHARACTERS, "clients": {
            "Clientab": {"path": ["zone", "qeytoqrg", "zone"], "peer_seen": True, "sessions": [
                {"zone_change_reply": {"zone_id": 4, "success": 1}}, {"zone_change_reply": {"zone_id": 2, "success": 1}},
                {"zone_change_reply": None}],
                "round": {"kill_within_cap": True, "camp_to_logout_s": 30}},
            "Clientcd": {"path": ["zone"], "peer_seen": True, "sessions": [{"zone_change_reply": None}],
                "round": {"kill_within_cap": True, "camp_to_logout_s": 30}},
        }, "stagger": {"zoned_during_peer_fight": True}}

    def transcript(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
        if "references-two-zoning" in path.parts:
            path.with_name("spawn-roster.json").write_text(json.dumps(SPAWNS))
            path.with_name("loot-roster.json").write_text(json.dumps(LOOT))
        return path

    def test_missing_or_conflicting_reference_roster_names_the_file(self):
        first = self.transcript(self.root / "references-two-zoning/a/transcript.jsonl")
        second = self.transcript(self.root / "references-two-zoning/b/transcript.jsonl")
        path = second.with_name("spawn-roster.json")
        legacy = json.loads(path.read_text())
        del legacy["qeytoqrg"][0]["entries"][0]["level"]
        path.write_text(json.dumps(legacy))
        with self.assertRaisesRegex(host.UsageError, "missing NPC level.*b/spawn-roster.json"):
            stock.stock_run(self.args)
        path.unlink()
        with self.assertRaisesRegex(host.UsageError, "b/spawn-roster.json"):
            stock.stock_run(self.args)
        path.write_text(json.dumps(dict(SPAWNS, qeynos2=[])))
        with self.assertRaisesRegex(host.UsageError, f"differs between {first.parent} and {second.parent}"):
            stock.stock_run(self.args)

    def test_missing_or_conflicting_loot_roster_names_the_file(self):
        self.transcript(self.root / "references-two-zoning/a/transcript.jsonl")
        path = self.transcript(self.root / "references-two-zoning/b/transcript.jsonl").with_name("loot-roster.json")
        path.unlink()
        with self.assertRaisesRegex(host.UsageError, "cannot read loot roster.*b/loot-roster.json"):
            stock.stock_run(self.args)
        path.write_text(json.dumps(dict(LOOT, npcs=[])))
        with self.assertRaisesRegex(host.UsageError, "loot-roster.json differs between"):
            stock.stock_run(self.args)

    def test_rust_refuses_a_reference_without_both_paths(self):
        incomplete = self.transcript(self.root / "references-two-zoning/incomplete/transcript.jsonl")
        facts = self.facts()
        facts["clients"]["Clientab"]["path"] = ["zone"]
        with mock.patch.object(SC, "two_zoning_facts", create=True, return_value=facts) as parse:
            with self.assertRaisesRegex(host.UsageError, "references-two-zoning.*plays the two-client zoning paths"):
                stock.stock_run(self.args)
        parse.assert_called_once_with(incomplete, {}, self.CHARACTERS, 75, ROSTER)
        self.assertFalse((self.root / "runs").exists())

    def test_result_checks_both_clients_and_compares_only_eligible_references(self):
        complete = self.transcript(self.root / "references-two-zoning/complete/transcript.jsonl")
        incomplete = self.transcript(self.root / "references-two-zoning/incomplete/transcript.jsonl")
        reference = self.facts()
        reference["clients"]["Clientab"]["round"] = None  # Only the paths qualify the reference.
        wrong_path = self.facts()
        wrong_path["clients"]["Clientcd"]["path"] = ["zone", "qeytoqrg"]
        hold_dir = self.root / "hold"
        transcript = self.transcript(hold_dir / "output/evidence/transcript.jsonl")
        ready = {"hold": str(hold_dir / "inputs/hold.json"), "hold2": str(hold_dir / "inputs/hold2.json"),
                 "docker_host": "mock", "join_label": "mock", "container": "mock"}
        differences = [{"check": "Clientab.round.example", "run": False, "native": True}]
        scenarios = (
            ("pass", None, None), ("client 1 summary", None, None), ("client 2 summary", None, None),
            ("hold", None, None), ("client 1 peer", "Clientab", {"peer_seen": False}),
            ("client 2 peer", "Clientcd", {"peer_seen": False}), ("path", "Clientab", {"path": ["zone"]}),
            ("reply missing", "Clientab", {"sessions": []}),
            ("wrong zone", "Clientab", {"sessions": [{"zone_change_reply": {"zone_id": 2, "success": 1}}]}),
            ("failed crossing", "Clientab", {"sessions": [{"zone_change_reply": {"zone_id": 4, "success": 0}}]}),
            ("failed return", "Clientab", {"sessions": [{"zone_change_reply": {"zone_id": 4, "success": 1}},
                                                        {"zone_change_reply": {"zone_id": 2, "success": 0}}]}),
            ("no round", "Clientab", {"round": None}),
            ("missed fight cap", "Clientcd", {"round": {"kill_within_cap": False, "camp_to_logout_s": 30}}),
            ("no camp-to-logout time", "Clientcd", {"round": {"kill_within_cap": True, "camp_to_logout_s": None}}),
            ("crossed outside the fight", "stagger", {"zoned_during_peer_fight": False}),
        )
        for i, (case, character, change) in enumerate(scenarios):
            with self.subTest(case=case), contextlib.ExitStack() as stack:
                run_facts = self.facts()
                if character == "stagger":
                    run_facts["stagger"].update(change)
                elif character:
                    run_facts["clients"][character].update(change)
                hold = mock.Mock(stdout=io.StringIO(json.dumps(ready) + "\n"), returncode=0)
                hold.communicate.return_value = ("", "")
                session = mock.Mock(returncode=0)
                session.communicate.return_value = ("", "")
                processes = iter([hold, session, session])

                def popen(*args, **kwargs):
                    if hasattr(kwargs["stderr"], "close"):
                        kwargs["stderr"].close()
                    return next(processes)

                launch = stack.enter_context(mock.patch.object(stock.subprocess, "Popen", side_effect=popen))
                stack.enter_context(mock.patch.object(stock.subprocess, "run"))
                stack.enter_context(mock.patch.object(stock, "reset_game"))
                stack.enter_context(mock.patch.object(stock, "wait_for"))
                stack.enter_context(mock.patch.object(host, "stamp", return_value=str(i)))
                stack.enter_context(mock.patch.object(stock, "summary", side_effect=[
                    {"result": "fail" if case == "client 1 summary" else "pass"},
                    {"result": "fail" if case == "client 2 summary" else "pass"},
                ]))
                (hold_dir / "result.json").write_text(json.dumps({"status": "FAIL" if case == "hold" else "PASS"}))
                parse = stack.enter_context(mock.patch.object(SC, "two_zoning_facts", create=True,
                                                              side_effect=[reference, wrong_path, run_facts]))
                compare = stack.enter_context(mock.patch.object(SC, "compare_two_zoning", create=True,
                                                                return_value=differences))
                stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                passed = case == "pass"
                self.assertEqual(stock.stock_run(self.args), host.EXIT_PASS if passed else host.EXIT_FAIL)
                self.assertEqual(parse.call_args_list, [mock.call(p, {}, self.CHARACTERS, 75, ROSTER)
                                                       for p in (complete, incomplete, transcript)])
                compare.assert_called_once_with(run_facts, [reference])
                out = self.root / "runs" / f"{i}-rust-two-zoning"
                result = json.loads((out / "stock-result.json").read_text())
                self.assertEqual(result["status"], "PASS" if passed else "FAIL")
                self.assertEqual(result["references"], [str(complete.parent)])
                self.assertEqual(result["differences"], differences)
                self.assertTrue(result["zoning"])
                if passed:
                    hold_argv, first, second = [call.args[0] for call in launch.call_args_list]
                    self.assertEqual(hold_argv[hold_argv.index("--maps") + 1], self.args.maps)
                    for flag in ("--sealed", "--second-account", "--zoning"):
                        self.assertIn(flag, hold_argv)
                    for argv, env in ((first, {"PEER=Clientcd", "AFTER_PEER=0", "DISPLAY_NUM=99", "ZONING=1"}),
                                      (second, {"PEER=Clientab", "AFTER_PEER=1", "DISPLAY_NUM=100"})):
                        self.assertTrue((env | {"TWO_ZONES=1", "container:mock"}).issubset(argv))
                    self.assertNotIn("ZONING=1", second)
                    for c in self.CHARACTERS:
                        self.assertTrue((out / f"transcript-{c}.jsonl").is_file())
                    report = (out / "report.md").read_text()
                    self.assertIn('path: `["zone", "qeytoqrg", "zone"]`', report)
                    self.assertIn("#### Session 3", report)
                    self.assertEqual(report.count("#### Round"), 2)


if __name__ == "__main__":
    unittest.main()
