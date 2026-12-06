"""Stock loot acceptance and red controls, with synthetic RoF2 packets."""
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/qeynos2-journey"))
import loot
import stockcompare as sc


def spawn(full=False, material=0, state=0, light=0, color=0, name="guard000", entity=42):
    """Encode both layouts with a property and a last name to exercise variable offsets."""
    head = name.encode() + b"\0" + struct.pack("<IBfB", entity, 3, 6., 1) + bytes(13)
    appearance = bytearray(58)
    appearance[0] = 100  # HP percent
    struct.pack_into("<I", appearance, 36, 1 if full else 71)
    appearance[56] = light
    equip = bytearray(216 if full else 60)
    if full:
        struct.pack_into("<I", equip, 28, color)
    struct.pack_into("<I", equip, 176 if full else 20, material)
    return head + b"\1" + bytes(4) + appearance + b"Captain\0" + bytes(11) + struct.pack("<I", state) + bytes(20) + equip + bytes(20)


def roster(full=False):
    """Build a guaranteed primary weapon roll at the guard's level."""
    npc = dict.fromkeys(loot.TEXTURES, 0) | dict(name="guard", level=3, race=1 if full else 71,
        loottable_id=2, skip_global_loot=0, light=0, armortint_id=0, armortint_red=0, armortint_green=0,
        armortint_blue=0, bodytype=1, **{"class": 1})
    expansion = dict(min_expansion=-1, max_expansion=-1)
    table = dict(expansion, id=2, mincash=0, maxcash=0, avgcoin=0)
    drop = dict(expansion, drop_min_expansion=-1, drop_max_expansion=-1, item_name="Sword", item_charges=1, slots=1 << 13,
        idfile="IT123", damage=2, itemtype=0, color=20, material=0, elitematerial=0, light=12, nopet=0,
        equip_item=1, hp=0, item_id=7, loottable_id=2, lootdrop_id=3, multiplier=1, item_multiplier=1, mindrop=0, droplimit=0,
        chance=100, probability=100, npc_min_level=3, npc_max_level=3)
    return dict(npcs=[npc], tables=[table], drops=[drop], tints=[], **{"global": []})


def packet(op, body, t=0):
    """Present one captured server packet to the session comparison."""
    return dict(dir="s2c", opcode=op, body=body.hex(), t=t)


ZONE = [dict(entries=[dict(name="guard", level=3)], x=0, y=0, id=1)]


def check(rows, db):
    """Return this session's failed checks."""
    facts = loot.session(rows, lambda r: r["opcode"], db, 2, ZONE)
    return {k for k, v in facts["violations"].items() if v}


class Loot(unittest.TestCase):
    def test_layout_and_mask(self):
        for full in (False, True):
            raw = spawn(full, 123, 65, 12, 20)
            s = loot.spawn_loot_fields(raw)
            self.assertEqual((s["name"], s["id"], s["level"], s["race"], s["full"]),
                             ("guard000", 42, 3, 1 if full else 71, full))
            self.assertEqual([s["values"][k] for k in ("light", "state", "material7")], [12, 65, 123])
            self.assertEqual(s["offsets"]["material7"], raw.index(bytes([123])))
            masked = loot.spawn_loot_fields(loot.masked_body(raw, s, False))
            self.assertEqual(masked["values"]["state"], 1)
            self.assertEqual(masked["values"]["material7"], 0)

    def test_spawn_rules_include_respawns(self):
        db = roster()
        def failed(**changes):
            return check([packet("OP_NewSpawn", spawn(**(dict(material=123, state=64, light=12) | changes)))], db)
        self.assertEqual(failed(), set())
        self.assertIn("loot_allowed", failed(material=77))
        self.assertIn("loot_consistent", failed(material=0))
        self.assertIn("loot_consistent", failed(light=0))
        self.assertIn("loot_consistent", failed(state=0))
        self.assertEqual(check([packet("OP_ZoneEntry", spawn())], db), {"loot_guaranteed"})

    def test_wear_slots_and_tints(self):
        db = roster(True)
        row = packet("OP_ZoneEntry", spawn(True, 123, 64, 12, 20))
        def wear(material, color):
            return packet("OP_WearChange", struct.pack("<H6IB", 42, material, 0, 0, 0, 0, color, 7))
        self.assertEqual(check([row, wear(123, 20)], db), set())
        for rows in ([row], [row, wear(124, 20)], [row, wear(123, 0)]):
            self.assertIn("wear_changes", check(rows, db))

    def test_corpse_fate_and_corpse_spawn(self):
        db = roster()
        row = packet("OP_ZoneEntry", spawn(material=123, state=64, light=12))
        death = packet("OP_Death", struct.pack("<I", 42), 2)
        delete = packet("OP_DeleteSpawn", struct.pack("<I", 42), 3)
        self.assertEqual(check([row, death], db), set())
        self.assertIn("corpse", check([row, death, delete], db))
        corpse = packet("OP_ZoneEntry", spawn(name="guard`s_corpse142", entity=142))
        self.assertEqual(check([corpse], db), set())
        _, initial = sc.session_spawns([corpse], lambda r: r["opcode"], dict(qeynos2=ZONE, loot=db), "zone", 200)
        self.assertFalse(initial)
        db["drops"].clear()
        row = packet("OP_ZoneEntry", spawn())
        self.assertIn("corpse_spawns", check([corpse], db))
        self.assertIn("corpse", check([row, death], db))
        self.assertEqual(check([row, death, delete], db), set())
        self.assertIn("corpse", check([row, death, dict(delete, t=8)], db))

    def test_global_loot_requires_passing_rules_and_can_be_skipped(self):
        db = roster()
        npc = db["npcs"][0]
        npc["loottable_id"] = 0
        rule = dict(id=5, loottable_id=2, enabled=1, min_level=3, max_level=4, race="71|72", zone="2|4",
                    bodytype="", rare=0, raid=0, hot_zone=0, min_expansion=-1, max_expansion=9, **{"class": ""})
        db["global"].append(rule)
        self.assertTrue(loot.Roll(npc, db, 2).guaranteed)
        self.assertFalse(loot.Roll(npc, db, 3).nonempty)
        rule["rare"] = 1
        with self.assertRaisesRegex(ValueError, "global_loot 5.*rare"):
            loot.Roll(npc, db, 2)
        npc["skip_global_loot"] = 1
        self.assertFalse(loot.Roll(npc, db, 2).nonempty)

    def test_inactive_drops_and_carried_light(self):
        db = roster()
        row = packet("OP_NewSpawn", spawn(light=12))
        db["drops"][0]["equip_item"] = 0
        self.assertEqual(check([row], db), set())
        for field, value in (("npc_min_level", 4), ("chance", 0), ("drop_content_flags", "season"),
                             ("probability", 0), ("min_expansion", 10)):
            with self.subTest(field=field):
                changed = dict(db, drops=[db["drops"][0] | {field: value}])
                self.assertEqual(check([row], changed), {"loot_allowed"})

    def test_wear_uses_item_material_with_fixed_spawn_texture(self):
        db = roster(True)
        db["drops"][0].update(slots=1 << 17, material=4, damage=0)
        raw = bytearray(spawn(full=True, light=12))
        # The first tint is 36 bytes before the first texture, following the state and tint indices.
        equip = len(raw) - 20 - 216
        struct.pack_into("<I", raw, equip + 4, 20)
        rows = [packet("OP_ZoneEntry", raw),
                packet("OP_WearChange", struct.pack("<H6IB", 42, 4, 0, 0, 0, 0, 20, 1))]
        self.assertEqual(check(rows, db), set())
        rows[1] = packet("OP_WearChange", struct.pack("<H6IB", 42, 0, 0, 0, 0, 0, 20, 1))
        self.assertEqual(check(rows, db), {"wear_changes"})

    def test_absolute_report_without_references(self):
        session = dict(loot=loot.session([packet("OP_ZoneEntry", spawn())], lambda r: r["opcode"], roster(), 2, ZONE))
        self.assertEqual([d["check"] for d in sc.compare(dict(rounds=[{}, session]), [], rounds=2)],
                         ["round2.loot_guaranteed"])
        run = dict(clients={"Clientab": dict(sessions=[session])})
        self.assertEqual([d["check"] for d in sc.compare_two_zoning(run, [])], ["Clientab.session1.loot_guaranteed"])

    def test_exact_body_preserves_fixed_armor_and_hero_model(self):
        db = dict(qeynos2=ZONE, loot=roster(True))
        def facts(raw):
            row = packet("OP_ZoneEntry", raw)
            return dict(entry_spawns=sc.session_spawns([row], lambda r: r["opcode"], db, "zone", 100)[1])
        base = facts(spawn(full=True))
        raw = bytearray(spawn(True, 123, 64, 12, 20))
        diffs = []
        sc.spawn_checks(facts(raw), [base], lambda k, *_: diffs.append(k))
        self.assertFalse(diffs)
        equip = len(raw) - 20 - 216
        for offset in (equip + 36, equip + 36 + 12):
            changed = raw.copy()
            changed[offset] = 1
            sc.spawn_checks(facts(changed), [base], lambda k, *_: diffs.append(k))
        self.assertEqual(diffs, ["spawn_bodies", "spawn_bodies"])

    def test_hidden_slot_is_not_guaranteed_and_secondary_needs_no_bit(self):
        db = roster()
        db["drops"][0]["slots"] = 1 << 13 | 1 << 1  # primary or ear: native may put it in the ear
        self.assertEqual(check([packet("OP_ZoneEntry", spawn())], db), set())
        db = roster()
        db["drops"][0] |= dict(slots=1 << 14, itemtype=1, light=0)  # a damaging two-hander's model in secondary
        body = bytearray(spawn())
        s = loot.spawn_loot_fields(bytes(body))
        struct.pack_into("<I", body, s["offsets"]["material8"], 123)  # shown without the dual-wield bit
        self.assertEqual(check([packet("OP_ZoneEntry", bytes(body))], db), set())

    def test_hp_below_full_needs_an_equippable_hp_item(self):
        db = roster()
        body = bytearray(spawn(material=123, state=64, light=12))
        body[loot.spawn_loot_fields(bytes(body))["offsets"]["hp"]] = 68
        self.assertEqual(check([packet("OP_ZoneEntry", bytes(body))], db), {"loot_allowed"})
        db["drops"][0]["hp"] = 25  # the sword now raises max HP after the spawn's HP was set
        self.assertEqual(check([packet("OP_ZoneEntry", bytes(body))], db), set())
        unarmed = bytearray(spawn())
        unarmed[loot.spawn_loot_fields(bytes(unarmed))["offsets"]["hp"]] = 68
        db["drops"][0]["chance"] = 50  # not guaranteed, and not shown: nothing equipped raised the max HP
        self.assertEqual(check([packet("OP_ZoneEntry", bytes(unarmed))], db), {"loot_allowed"})

    def test_limited_drop_with_a_certain_entry_is_guaranteed(self):
        db = roster()
        db["drops"][0] |= dict(droplimit=1, chance=100)  # loot.cpp:189-215: the chance >= 100 entry bypasses the roll
        self.assertEqual(check([packet("OP_ZoneEntry", spawn())], db), {"loot_guaranteed"})

    def test_one_weapon_takes_the_primary_first_and_one_hand_only(self):
        db = roster()
        db["drops"][0] |= dict(slots=1 << 13 | 1 << 14, light=0)
        def body(primary, secondary):
            raw = bytearray(spawn(material=primary, state=64 if primary else 0))
            struct.pack_into("<I", raw, loot.spawn_loot_fields(bytes(raw))["offsets"]["material8"], secondary)
            return packet("OP_ZoneEntry", bytes(raw))
        self.assertEqual(check([body(123, 0)], db), set())
        self.assertIn("loot_consistent", check([body(0, 123)], db))  # secondary with the primary empty
        self.assertIn("loot_consistent", check([body(123, 123)], db))  # one sword in both hands
        db["drops"][0]["item_multiplier"] = 2  # two copies can roll
        self.assertEqual(check([body(123, 123)], db), set())
        db["drops"][0] |= dict(item_multiplier=1, droplimit=1, chance=50)
        db["drops"].append(dict(db["drops"][0], item_id=8))  # a second item with the same model, same one-pick lootdrop
        self.assertIn("loot_consistent", check([body(123, 123)], db))
        db["drops"][1]["lootdrop_id"] = 4  # from another lootdrop: both hands can hold one each
        self.assertEqual(check([body(123, 123)], db), set())

    def test_multiplier_adds_separate_corpse_entries(self):
        db = roster()
        db["drops"][0]["item_multiplier"] = 2
        roll = loot.Roll(db["npcs"][0], db, 2)
        item = dict(id=7, count=1, charges=0)
        self.assertTrue(loot.possible_items(roll, [item, item]))
        self.assertFalse(loot.possible_items(roll, [dict(item, count=2)]))

    def test_corpse_exchange_and_red_controls(self):
        def item(kind, slot, serial=13, ident=7, nodrop=1):
            head = bytearray(77)
            head[:17] = f"{serial:016}\0".encode()
            struct.pack_into("<I", head, 17, 1)
            struct.pack_into("<BHH", head, 25, kind, slot, 65535)
            struct.pack_into("<I", head, 44, serial)
            return bytes(head) + bytes(28) + b"Sword\0Lore\0IT123\0\0" + struct.pack("<IiBB", ident, 0, 0, nodrop)
        target = struct.pack("<I", 42)
        take = struct.pack("<IIH2xi4x", 42, 3, 23, 1)
        money = bytes([1, 222, 173, 0]) + bytes(16)
        events = [(2, "open", target), (2, "money", money), (2, "offer", b"f\0\0\0" + item(11, 23)),
                  (2, "opened", target), (2, "money", bytes([6]) + bytes(19)), (3, "take", take),
                  (3, "echo", take), (3, "land", b"g\0\0\0" + item(0, 28)), (3, "message", bytes(12) + b"\x12000007"),
                  (3, "link", bytes(12) + b"\x120000007"),
                  (4, "done", target), (4.02, "complete", b"")]
        db = roster()
        roll = loot.Roll(db["npcs"][0], db, 2)
        def failures(rows, seed=(), deleted=4.04):
            errors = {key: [] for key in ("loot_opened", "loot_items", "loot_taken")}
            corpse = dict(id=42, death_t=0, delete_s=deleted)
            loot.check_exchange(rows, corpse, [roll], {7: "Sword"}, 3, seed, errors)
            return {key for key, values in errors.items() if values}
        self.assertEqual(failures(events), set())
        self.assertIn("loot_opened", failures([e for e in events if e[1] != "opened"]))
        self.assertIn("loot_items", failures(events[:3] + [events[2]] + events[3:]))
        self.assertIn("loot_taken", failures([e for e in events if e[1] != "land"]))
        self.assertIn("loot_taken", failures(events[:-1] + [(8, "complete", b"")]))
        def landing(slot):
            return events[:7] + [(3, "land", b"g\0\0\0" + item(0, slot))] + events[8:]
        self.assertEqual(failures(landing(13)), set())
        self.assertIn("loot_taken", failures(landing(12)))
        self.assertIn("loot_taken", failures(landing(13), [loot.wire_item(item(0, 13))]))
        held = [loot.wire_item(item(0, 28))]
        skipped = events[:5] + events[-2:]
        no_drop = (2, "offer", b"f\0\0\0" + item(11, 23, nodrop=0))
        self.assertEqual(failures(skipped[:2] + [no_drop] + skipped[3:], deleted=None), set())
        self.assertIn("loot_taken", failures(skipped, held, None))
        db["drops"][0].update(loregroup=-1, item_multiplier=2)
        roll = loot.Roll(db["npcs"][0], db, 2)
        self.assertEqual(failures(skipped, held, None), set())
        self.assertIn("loot_taken", failures(skipped, [], None))
        self.assertIn("loot_taken", failures(skipped, held))
        refused = events[:6] + [(3, "lore_error", struct.pack("<III", 371, 0, 0)), events[6], (3, "complete", b"")]
        self.assertEqual(failures(refused, held, None), set())
        self.assertIn("loot_taken", failures(refused, [], None))
        # The refusal closes the window: a held lore item first on the corpse leaves every later offer there too.
        db["drops"].append(dict(db["drops"][0], item_id=8, lootdrop_id=4, loregroup=0, item_multiplier=1))
        roll = loot.Roll(db["npcs"][0], db, 2)
        other = (2, "offer", b"f\0\0\0" + item(11, 24, ident=8))
        mixed = events[:3] + [other] + events[3:6]
        refused_first = mixed + [(3, "lore_error", struct.pack("<III", 371, 0, 0)), events[6], (3, "complete", b"")]
        self.assertIn("loot_taken", failures(refused_first, held, None))  # Loot All still requests slot 24
        # Loot All still requests the later slot; native answers with the echo and LootComplete alone.
        take24 = struct.pack("<IIH2xi4x", 42, 3, 24, 1)
        after = refused_first + [(4, "take", take24), (4, "echo", take24), (4, "complete", b"")]
        self.assertEqual(failures(after, held, None), set())
        self.assertIn("loot_taken", failures(after, held))  # the corpse must stay
        landed24 = after[:-1] + [(4, "land", b"g\0\0\0" + item(0, 29, ident=8)), (4, "complete", b"")]
        self.assertIn("loot_taken", failures(landed24, held, None))  # a later offer handed out after the refusal
        second = (2, "offer", b"f\0\0\0" + item(11, 24))
        self.assertEqual(failures(events[:3] + [second] + events[3:], [], None), set())
        self.assertEqual(loot.wire_item(item(0, 28, 1)), loot.wire_item(item(0, 28, 2)))

    def test_carried_items_include_seed_stack(self):
        item = dict(id=7, slot=28, type=0, sub=65535, count=2)
        first = dict(zone=2, start=0, corpse_spawns=[], corpses=[
            dict(id=9, name="rat001", fate="looted", death_t=5, delete_s=5, offered=[item])], inventory=[item])
        later = dict(first, start=60, corpses=[], inventory=[item | {"count": 4}])
        run = {"rounds": [dict(loot=first), dict(loot=later)]}
        self.assertEqual(sc.loot_differences(run), [])
        later["inventory"] = [item, item]
        self.assertEqual(sc.loot_differences(run)[0]["run"]["duplicate_slots"], [28])
        later["inventory"] = [item]
        self.assertEqual(sc.loot_differences(run)[0]["check"], "session2.loot_carried")

    def test_shared_clients_agree_on_the_corpse(self):
        client = lambda fate: dict(shared=dict(target_id=9), loot=dict(
            violations={}, corpses=[dict(id=9, name="rat001", fate=fate, death_t=5)], corpse_spawns=[], zone=2, start=0))
        run = dict(clients=dict(Clientab=client("kept"), Clientcd=client("deleted")))
        self.assertEqual([d["check"] for d in sc.compare_shared(run, [])], ["corpse_agreed"])
        run["clients"]["Clientab"] = client("deleted")
        self.assertEqual(sc.compare_shared(run, []), [])

    def test_a_kept_corpse_is_carried_into_later_zone_ins(self):
        first = dict(zone=2, start=0, corpses=[dict(id=9, name="rat001", fate="kept", death_t=5)], corpse_spawns=[])
        later = lambda *ids, name="rat", at_entry=True: dict(zone=2, start=60, corpses=[], corpse_spawns=[
            dict(id=i, name=name, at_entry=at_entry) for i in ids])
        self.assertEqual(loot.corpse_carried([first, later(9)]), [])
        self.assertEqual([e["difference"] for e in loot.corpse_carried([first, later(9, name="gnoll")])],
                         ["listed, never seen kept", "kept, missing from a later zone-in"])
        self.assertEqual([e["difference"] for e in loot.corpse_carried([first, later(9, at_entry=False)])],
                         ["sent after zone-in", "kept, missing from a later zone-in"])
        self.assertEqual([e["difference"] for e in loot.corpse_carried([first, later()])],
                         ["kept, missing from a later zone-in"])
        self.assertEqual(loot.corpse_carried([first, later()], restart_at=30), [])
        self.assertEqual([e["difference"] for e in loot.corpse_carried([first, later(9)], restart_at=30)],
                         ["listed, never seen kept"])
        first["corpses"][0]["fate"] = "deleted"
        self.assertEqual([e["difference"] for e in loot.corpse_carried([first, later(9)])],
                         ["listed, never seen kept"])
        self.assertEqual(loot.corpse_carried([first, dict(later(), zone=4)]), [])

