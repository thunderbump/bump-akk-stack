"""Stock-client NPC loot evidence, from RoF2 packets and the hold's PEQ rosters."""
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import re
import struct

# bf50825 common/inventory_profile.cpp:1156 (only Wrist1 supplies the displayed wrist).
SLOTS = (2, 17, 7, 9, 12, 18, 19, 13, 14)
TEXTURES = ("helmtexture", "texture", "armtexture", "bracertexture", "handtexture",
            "legtexture", "feettexture", "d_melee_texture1", "d_melee_texture2")
# bf50825 common/light_source.cpp:59 and common/eq_packet_structs.h:262
LIGHT_LEVEL = (0, 1, 2, 3, 6, 7, 8, 9, 10, 3, 7, 9, 4, 5, 4, 5)
WEAPON_BITS = (64, 128)
# RoF2 equipment slots 0-22 (common/emu_constants.h) that no texture slot shows.
HIDDEN_SLOTS = sum(1 << i for i in range(23) if i not in SLOTS)
# bf50825 common/ruletypes.h:678 and zone/corpse.cpp:172: 0 ms + 1000 ms, plus slack for a slow zone tick (twelve native
# empty deletes in the references at 1.002-1.034 s); a corpse with loot stays 450 s.
EMPTY_CORPSE_S = 1.5
# A kept corpse is carried into later zone-ins this long after its death (well inside a rat's 450 s decay).
CORPSE_CARRY_S = 400
ENTRY_S = 2.0  # the zone-in spawns arrive by the client's OP_ClientReady plus this
CORPSE = re.compile(r"(.+)`s_corpse(\d+)$")
CHECKS = ("loot_allowed", "loot_consistent", "loot_guaranteed", "wear_changes", "corpse", "corpse_spawns")


def spawn_offsets(body):
    """Locate the variable parts of ENCODE(OP_ZoneSpawns), bf50825 common/patches/rof2.cpp:4663-4910."""
    end = body.index(0)
    flags = body[end + 15]
    properties = end + 24
    if flags & 4 or flags & 0xe1 == 0xe1:
        for _ in range(3):
            properties = body.index(0, properties) + 1
        properties += 53
    appearance = properties + 1 + 4 * body[properties]
    race, = struct.unpack_from("<I", body, appearance + 36)
    equipment = body.index(0, appearance + 58) + 36
    full = body[end + 10] == 0 or race <= 12 or race in (128, 130, 330, 522)
    return end, appearance, race, equipment, full


def spawn_loot_fields(body):
    """Decode an NPC's loot values and the byte offsets used for the exact comparison."""
    end, appearance, race, equipment, full = spawn_offsets(body)
    offsets = {"hp": appearance, "light": appearance + 56, "state": equipment - 24}
    for slot in (range(9) if full else (7, 8)):
        if full:
            offsets[f"tint{slot}"] = equipment + 4 * slot
            offsets[f"material{slot}"] = equipment + 36 + 20 * slot
            offsets[f"elite{slot}"] = offsets[f"material{slot}"] + 8
        else:
            offsets[f"material{slot}"] = equipment + 20 * (slot - 6)
    values = {k: body[i] if k in ("hp", "light") else struct.unpack_from("<I", body, i)[0] for k, i in offsets.items()}
    return dict(name=body[:end].decode("latin1"), id=struct.unpack_from("<I", body, end + 1)[0],
                level=body[end + 5], race=race, full=full, values=values, offsets=offsets)


def wear_change(body):
    """Read the 27-byte RoF2 appearance packet (bf50825 common/patches/rof2_structs.h:1393)."""
    entity, material, _, elite, hero, _, color, slot = struct.unpack("<H6IB", body)
    return dict(id=entity, material=material, elite=elite, hero=hero, color=color, slot=slot)


def active(row, prefix=""):
    """Apply expansion 9 and the fixture's empty flag lists (bf50825 common/content/world_content_service.cpp:158)."""
    maximum = row[prefix + "max_expansion"]
    return (row[prefix + "min_expansion"] <= 9 and (maximum < 0 or maximum >= 9)
            and not row.get(prefix + "content_flags") and not row.get(prefix + "content_flags_disabled"))


def global_table(row, npc, zone):
    """Apply bf50825 zone/loot.cpp:615 and zone/global_loot_manager.cpp:116 before using a global table."""
    if not row["enabled"] or not active(row):
        return False
    for field, value in (("zone", zone), ("race", npc["race"]), ("class", npc["class"]), ("bodytype", npc["bodytype"])):
        if row[field] != "" and str(value) not in str(row[field]).split("|"):
            return False
    if npc["level"] < row["min_level"] or (row["max_level"] and npc["level"] > row["max_level"]):
        return False
    for field in ("rare", "raid", "hot_zone"):
        if row[field]:
            raise ValueError(f"global_loot {row['id']}: roster cannot evaluate {field}")
    return True


def tint(rgb):
    """Set alpha on nonblack colours (bf50825 zone/zonedb.cpp:1824-1866)."""
    r, g, b = rgb
    return (0xff000000 | r << 16 | g << 8 | b) if r or g or b else 0


@dataclass(frozen=True)
class Appearance:
    material: int
    color: int
    elite: int
    damage: int
    light: int
    wear_material: int
    item: int = 0  # 0 for the NPC's own appearance
    hp: int = 0
    fits_primary: bool = False


def base_slots(npc, tint_set):
    """Build the nine empty slots (bf50825 zone/npc.cpp:1631, zone/mob.cpp:1371, zone/zonedb.cpp:1824)."""
    slots = []
    for i, suffix in enumerate("1h 2c 3a 4b 5g 6l 7f 8x 9x".split()):
        color = tint([tint_set[k + suffix] for k in ("red", "grn", "blu")] if tint_set else
                     [npc["armortint_" + k] for k in ("red", "green", "blue")])
        material = npc[TEXTURES[i]]
        if 1 <= i <= 6 and npc["texture"] != 255 and not material:
            material = npc["texture"]
        slots.append(Appearance(material, color, 0, 0, 0, material))
    return slots


def item_slots(npc, base, item):
    """Possible displayed slots (bf50825 zone/loot.cpp:377-505, mob_appearance.cpp:174,255, mob.cpp:4988)."""
    if item["equip_item"] <= 0 or item["nopet"]:
        return
    for i, inv in enumerate(SLOTS):
        if not item["slots"] & (1 << inv):
            continue
        # Any item placed in the secondary slot shows (equipment[] holds it, npc.cpp:1610); the 1H/shield/light
        # condition at loot.cpp:478-486 only gates its wear change and PlayerState bit.
        model = str(item["idfile"])[2:]
        wear = (int(model) if model.isdecimal() else 0) if i >= 7 else item["material"]
        mat = base[i].material if i < 7 and npc["texture"] != 255 else wear
        yield i, Appearance(mat, base[i].color or item["color"], item["elitematerial"],
                            item["damage"], item["light"], wear, item["item_id"], item["hp"],
                            bool(item["slots"] & 1 << SLOTS[7]))


class Roll:
    """Possible appearances and corpse outcomes for one NPC type in one zone."""

    def __init__(self, npc, roster, zone):
        """Read active loot and guaranteed drops (bf50825 zone/loot.cpp:79-280)."""
        self.npc = npc
        tint_set = next((r for r in roster["tints"] if r["id"] == npc["armortint_id"]), None)
        self.base = base_slots(npc, tint_set)
        self.slots = [set() for _ in self.base]
        self.lights = {npc["light"]}
        ids = {npc["loottable_id"]}
        if not npc["skip_global_loot"]:
            ids.update(g["loottable_id"] for g in roster["global"] if global_table(g, npc, zone))
        tables = {r["id"]: r for r in roster["tables"] if r["id"] in ids and active(r)}
        own = tables.get(npc["loottable_id"])
        self.empty = True
        if own:
            low, high = sorted((own["mincash"], own["maxcash"]))
            self.empty = low == 0 and (high == 0 or own["avgcoin"] != high)
        self.cash = sorted((own["mincash"], own["maxcash"])) if own else (0, 0)
        self.nonempty = bool(own and max(own["mincash"], own["maxcash"]) > 0)
        self.guaranteed = False
        # An equipped item's HP raises max HP after the spawn's HP is set (NPC:UseItemBonusesForNonPets, NPC::CalcBonuses):
        # the spawn's HP percent drops below 100 until regeneration catches up (a Hills skeleton at 68%, native
        # 20261204T235930Z).
        self.hidden_hp = False  # an HP item that can be worn where no packet shows it
        # Where each item can come from: (table, lootdrop), the lootdrop's picks (None: each entry rolls on its own)
        # and the most copies of the item it can give (loot.cpp:117-131, 150-166, 206-246).
        self.sources = defaultdict(list)
        self.charges = defaultdict(set)
        self.lore = set()
        self.worn_slots = {}
        groups = defaultdict(list)
        for r in roster["drops"]:
            if (r["loottable_id"] not in tables or not active(r, "drop_") or not active(r)
                    or not r["item_name"] or r["probability"] <= 0 or r["chance"] <= 0 or not r["multiplier"]
                    or (not r["mindrop"] and not r["droplimit"] and not r["item_multiplier"])
                    or not r["npc_min_level"] <= npc["level"] <= (r["npc_max_level"] or 255)):
                continue
            self.nonempty = True
            # Armour slots are undisplayed too on a race whose spawn carries only the weapons.
            full = npc["race"] <= 12 or npc["race"] in (128, 130, 330, 522)
            undisplayed = HIDDEN_SLOTS | (0 if full else sum(1 << SLOTS[i] for i in range(7)))
            if r["equip_item"] > 0 and not r["nopet"] and r["hp"] > 0 and r["slots"] & undisplayed:
                self.hidden_hp = True
            limit = max(r["droplimit"], r["mindrop"])
            self.sources[r["item_id"]].append(((r["loottable_id"], r["lootdrop_id"]), r["multiplier"] * limit or None,
                                               r["multiplier"] * (limit * max(1, r["item_multiplier"]) if limit
                                                                  else r["item_multiplier"])))
            self.charges[r["item_id"]].add(r["item_charges"])
            # Earlier reference rosters omit loregroup. Rat Foot is their only lore drop for these kills.
            if r.get("loregroup", -1 if r["item_id"] == 13065 else 0):
                self.lore.add(r["item_id"])
            self.worn_slots[r["item_id"]] = r["slots"]
            choices = list(item_slots(npc, self.base, r))
            for i, value in choices:
                self.slots[i].add(value)
            # bf50825 zone/npc.cpp:818: equipped except ammo, or carried common light types 9..13.
            light = r["light"]
            if 9 <= light <= 13 or (r["equip_item"] > 0 and not r["nopet"] and r["slots"] & ((1 << 21) - 1)):
                if LIGHT_LEVEL[light] > LIGHT_LEVEL[npc["light"]]:
                    self.lights.add(light)
            # An item that can also fit an undisplayed slot (ear, neck, ...) may land there (loot.cpp:390-436).
            visible = bool(choices) and not r["slots"] & HIDDEN_SLOTS and all(
                (i >= 7 and (v.damage or v.material != self.base[i].material))
                or (full and (v.color != self.base[i].color or v.elite or v.material != self.base[i].material))
                or LIGHT_LEVEL[v.light] > LIGHT_LEVEL[npc["light"]] for i, v in choices)
            groups[r["loottable_id"], r["lootdrop_id"], r["probability"], r["droplimit"], r["mindrop"]].append(
                (r["chance"], visible))
        for (_, _, probability, limit, minimum), entries in groups.items():
            if probability < 100:
                continue
            certain = any(c >= 100 for c, _ in entries)
            if minimum or certain:
                self.empty = False
            # A limited lootdrop always picks when it has a mindrop or an entry of chance >= 100 (loot.cpp:189-215).
            mandatory_choice = (minimum or (limit and certain)) and all(visible for _, visible in entries)
            mandatory_entry = not limit and not minimum and any(c >= 100 and visible for c, visible in entries)
            if mandatory_choice or mandatory_entry:
                self.guaranteed = True


def violation(spawn, field, value, allowed):
    """Identify a failed rule in the stock report."""
    return dict(id=spawn["id"], name=spawn["name"], field=field, value=value, allowed=allowed)


def slot_fields(spawn, slot, item, fixed_armor=False):
    """Project one possible equipped item onto fields present in the packet."""
    fields = {} if fixed_armor and slot < 7 else {f"material{slot}": item.material}
    if spawn["full"]:
        fields.update({f"tint{slot}": item.color, f"elite{slot}": item.elite})
    return fields


@dataclass
class Slot:
    index: int
    base: set
    items: set
    matches: set


def observed_slots(spawn, rolls):
    """Find candidate items and bases that explain the packet's fields in each texture slot."""
    slots = []
    fixed_armor = all(r.npc["texture"] != 255 for r in rolls)
    for i in (range(9) if spawn["full"] else (7, 8)):
        base = {r.base[i] for r in rolls}
        items = set.union(*(r.slots[i] for r in rolls))
        matches = set()
        for item in base | items:
            fields = slot_fields(spawn, i, item, fixed_armor)
            if all(spawn["values"][k] == v for k, v in fields.items()):
                matches.add(item)
        slots.append(Slot(i, base, items, matches))
    return slots


def loot_allowed(spawn, rolls, slots):
    """Test each field against the base and the items native can roll for this slot."""
    state_errors = []
    allowed = defaultdict(set)
    allowed["light"] = set.union(*(r.lights for r in rolls))
    fixed_armor = all(r.npc["texture"] != 255 for r in rolls)
    for slot in slots:
        i = slot.index
        possible = slot.base | slot.items
        for item in possible:
            for key, value in slot_fields(spawn, i, item, fixed_armor).items():
                allowed[key].add(value)
        if i >= 7:
            bit = WEAPON_BITS[i - 7]
            if spawn["values"]["state"] & bit and not any(v.damage > 0 for v in possible):
                state_errors.append(violation(spawn, f"state bit {bit}", True, [False]))
    hp = spawn["values"]["hp"]
    shown_hp = any(x.hp > 0 for slot in slots if slot.base.isdisjoint(slot.matches) for x in slot.matches)
    if hp != 100 and not (hp < 100 and (shown_hp or any(r.hidden_hp for r in rolls))):
        state_errors.append(violation(spawn, "hp", hp, "100, or under 100 with an HP item shown or hidden"))
    return state_errors + [violation(spawn, k, spawn["values"][k], sorted(options)) for k, options in allowed.items()
                           if spawn["values"][k] not in options]


def loot_consistent(spawn, slots, rolls):
    """Check weapon bits, the minimum light implied by the observed equipment, and the weapons' slot order."""
    errors = weapon_order(spawn, slots, rolls)
    values = spawn["values"]
    level = LIGHT_LEVEL[values["light"]] if values["light"] < len(LIGHT_LEVEL) else 0
    for slot in slots:
        if slot.index >= 7:
            bit = WEAPON_BITS[slot.index - 7]
            states = {x.damage > 0 for x in slot.matches}
            if slot.index == 8:
                states.add(False)  # the secondary bit also needs the dual-wield roll (loot.cpp:476-490)
            if bool(values["state"] & bit) not in states:
                errors.append(violation(spawn, f"state bit {bit}", bool(values["state"] & bit), sorted(states)))
        minimum = min((LIGHT_LEVEL[x.light] for x in slot.matches), default=0)
        if level < minimum:
            errors.append(violation(spawn, f"slot {slot.index} light level", level, f">= {minimum}"))
    return errors


def weapon_order(spawn, slots, rolls):
    """An item takes the first empty slot it fits, primary before secondary (loot.cpp:390-436): a secondary weapon
    that also fits the primary needs the primary taken, by another item or a second copy."""
    by_index = {slot.index: slot for slot in slots}
    primary, secondary = by_index.get(7), by_index.get(8)
    shown = lambda slot: slot.base.isdisjoint(slot.matches)
    if not (primary and secondary and shown(secondary)):
        return []
    if not shown(primary):
        if any(not x.fits_primary for x in secondary.matches):
            return []
        return [violation(spawn, "secondary", "shown with an empty primary", "primary first")]
    if any(two_items(r, a.item, b.item) for r in rolls for a in primary.matches for b in secondary.matches):
        return []
    return [violation(spawn, "secondary", "one item in both hands", "a second item or copy")]


def two_items(roll, a, b):
    """Whether one roll can give items a and b (or two copies of one): from two lootdrops, from two picks of a limited
    lootdrop, or from two independent entries of an unlimited one."""
    for key_a, picks_a, copies_a in roll.sources.get(a, []):
        for key_b, _, _ in roll.sources.get(b, []):
            if key_a != key_b:
                return True
            if a == b and copies_a >= 2:
                return True
            if a != b and (picks_a is None or picks_a >= 2):
                return True
    return False


def loot_guaranteed(spawn, rolls, visible):
    """A mandatory visible roll must change at least one field from its base."""
    if not visible and all(r.guaranteed for r in rolls):
        return [violation(spawn, "appearance", "base", "visible loot")]
    return []


def wear_changes(spawn, slots, wears):
    """Validate received wear packets and the full layout's required deliveries (bf50825 zone/mob_appearance.cpp:342)."""
    errors = []
    seen = set()
    values = spawn["values"]
    for slot in slots:
        i = slot.index
        options = {(x.wear_material, x.color) for x in slot.items
                   if (i < 7 or x.material == values[f"material{i}"])
                   and (not spawn["full"] or x.color == values[f"tint{i}"])}
        for w in wears:
            if w["slot"] != i:
                continue
            seen.add(i)
            pair = (w["material"], w["color"])
            if pair not in options:
                errors.append(violation(spawn, f"slot {i}", pair, sorted(options)))
        if spawn["full"] and i not in seen and (
                values[f"tint{i}"] not in {x.color for x in slot.base} or
                i >= 7 and values[f"material{i}"] not in {x.material for x in slot.base}):
            errors.append(violation(spawn, f"slot {i}", "missing", sorted(options)))
    for w in wears:
        if w["slot"] not in seen:
            errors.append(violation(spawn, "slot", w["slot"], [s.index for s in slots]))
    return errors


def corpse(spawn, rolls, visible, delay):
    """Check whether the observed delete time agrees with the possible loot and cash rolls."""
    if delay is None:
        return [] if any(r.nonempty for r in rolls) else [violation(spawn, "fate", "kept", "deleted")]
    if delay > EMPTY_CORPSE_S:
        return [violation(spawn, "delete_s", delay, EMPTY_CORPSE_S)]
    if visible or not any(r.empty for r in rolls):
        return [violation(spawn, "fate", "deleted", "kept")]
    return []


def corpse_spawns(spawn, suffix, rolls):
    """Check the corpse name's entity ID and whether a zone NPC by that name could leave loot."""
    if int(suffix) == spawn["id"] and any(r.nonempty for r in rolls):
        return []
    return [violation(spawn, "corpse spawn", spawn["name"], "rostered non-empty corpse with matching ID")]


def masked_body(body, spawn, variable_armor):
    """Keep fixed armour materials, non-weapon state bits and every other non-loot byte exact."""
    masked = bytearray(body)
    for field, offset in spawn["offsets"].items():
        if field == "state":
            masked[offset] &= ~192
        elif field in ("hp", "light"):
            masked[offset] = 0
        elif variable_armor or field not in {f"material{i}" for i in range(7)}:
            masked[offset:offset + 4] = bytes(4)
    return bytes(masked)


def wire_item(body):
    """Decode SerializeItem for the non-evolving, unaugmented items in the stock fixture."""
    pos = 77
    for _ in range(2):  # main and offhand ornaments
        pos = body.index(0, pos) + 1
    pos += 26  # ItemSerializationHeaderFinish
    for _ in range(4):  # name, lore, IDFile, empty string
        pos = body.index(0, pos) + 1
    item, = struct.unpack_from("<I", body, pos)
    count, = struct.unpack_from("<I", body, 17)
    charges, = struct.unpack_from("<I", body, 56)
    kind, slot, sub = struct.unpack_from("<BHH", body, 25)
    masked = bytes(17) + body[17:44] + bytes(4) + body[48:]
    return dict(id=item, nodrop=body[pos + 9], count=count, charges=charges, type=kind, slot=slot, sub=sub,
                digest=hashlib.sha256(masked).hexdigest())


def inventory(body):
    """CharInventory contains concatenated SerializeItem records. The seed and rat drops have no subitems."""
    total, = struct.unpack_from("<I", body)
    starts = [m.start() for m in re.finditer(rb"[0-9]{16}\x00", body[4:])]
    if len(starts) != total or (starts and starts[0] != 0):
        raise ValueError("inventory item count")
    return [wire_item(body[4 + a:4 + b]) for a, b in zip(starts, starts[1:] + [len(body) - 4])]


def possible_items(roll, items):
    """Each rat lootdrop has one pick. Repeated copies may share that pick, distinct IDs cannot."""
    counts = Counter()
    for item in items:
        # Stackables without MaxCharges serialize zero charges and use stacksize for quantity.
        if (item["count"] not in roll.charges[item["id"]] or
                (item["charges"] and item["charges"] not in roll.charges[item["id"]])):
            return False
        counts[item["id"]] += item["count"]
    used = Counter()

    def place(rest):
        if not rest:
            return True
        item, count = rest[0]
        for group, picks, copies in roll.sources.get(item, ()):
            if count <= copies and (picks is None or used[group] < picks):
                used[group] += 1
                if place(rest[1:]):
                    return True
                used[group] -= 1
        return False

    return all(i["count"] > 0 for i in items) and place(list(counts.items()))


LOOT_TAGS = {("c2s", "OP_LootRequest"): "open", ("s2c", "OP_LootRequest"): "opened",
            ("s2c", "OP_MoneyOnCorpse"): "money", ("c2s", "OP_LootItem"): "take",
            ("s2c", "OP_LootItem"): "echo", ("c2s", "OP_EndLootRequest"): "done",
            ("s2c", "OP_LootComplete"): "complete"}


def loot_tag(row, op):
    if row.get("opcode") == "0x0000":
        op = "0x0000"
    if row["dir"] == "s2c" and op == "OP_SimpleMessage" and row.get("body") == struct.pack("<III", 371, 0, 0).hex():
        return "lore_error"
    tag = LOOT_TAGS.get((row["dir"], op))
    if not tag and (row["dir"] != "s2c" or op not in ("OP_ItemPacket", "OP_FormattedMessage", "0x0000")):
        return None
    if op == "OP_ItemPacket":
        body = bytes.fromhex(row.get("body") or "")
        tag = {0x66: "offer", 0x67: "land"}.get(int.from_bytes(body[:4], "little"))
    elif op in ("OP_FormattedMessage", "0x0000") and (row.get("body") or "")[8:16] == "d3010000":
        # Native sends SendItemLink through OP_ItemLinkText, unmapped in the RoF2 patch.
        tag = "message" if op == "OP_FormattedMessage" else "link"
    return tag


def check_exchange(events, corpse, rolls, names, player, seed, errors):
    entity = corpse["id"]
    target = struct.pack("<I", entity)
    offered, landed = [], []
    by_tag = defaultdict(list)
    for t, tag, body in events:
        by_tag[tag].append((t, body))
        if tag in ("offer", "land"):
            try:
                item = wire_item(body[4:])
            except (ValueError, IndexError, struct.error):
                errors["loot_items"].append(dict(id=entity, invalid=tag, bytes=len(body)))
                continue
            item["name"] = names.get(item["id"])
            (offered if tag == "offer" else landed).append(item)
    corpse.update(offered=offered, landed=landed)
    order = [tag for _, tag, _ in events]
    corpse["sequence"] = order
    opening = ["open", "money", *(["offer"] * len(offered)), "opened", "money"]
    money = [b for _, b in by_tag["money"]]
    coin = None
    if len(money) == 2 and all(len(b) == 20 for b in money):
        coin = sum(n * m for n, m in zip(struct.unpack_from("<4I", money[0], 4), (1000, 100, 10, 1)))
    if (order[:len(opening)] != opening or [b for _, b in by_tag["opened"]] != [target]
            or coin is None or money[0][0] != 1 or money[1][0] != 6 or any(money[1][4:])
            or not any(r.cash[0] <= coin <= r.cash[1] for r in rolls)):
        errors["loot_opened"].append(dict(id=entity, sequence=order, copper=coin))
    if (not (coin or offered) or not any(possible_items(r, offered) for r in rolls)
            or any((i["type"], i["slot"], i["sub"]) != (11, slot, 65535) for slot, i in enumerate(offered, 23))):
        errors["loot_items"].append(dict(id=entity, items=offered))
    held = {i["id"] for i in seed if i["type"] == 0}
    lore = set().union(*(r.lore for r in rolls))
    expected_slots = []
    duplicates = []
    refused = bool(by_tag["lore_error"])
    no_drop_slots = [i["slot"] for i in offered if i["nodrop"] == 0]
    requestable = [i for i in offered if i["nodrop"] != 0]
    for n, item in enumerate(requestable):
        if item["id"] in lore and item["id"] in held:
            if refused:
                # Native's refusal closes the window (corpse.cpp, LootCorpseItem): this offer and every later one
                # stay on the corpse.
                duplicates.extend(i["slot"] for i in requestable[n:])
                break
            duplicates.append(item["slot"])
        else:
            expected_slots.append(item["slot"])
            held.add(item["id"])
    taking = ["take", "echo", "land", "message", "link"] * len(expected_slots)
    first = len(expected_slots)  # the refused request's index among the takes
    later = len(duplicates) - 1  # later auto-loot requests after the refusal closes the window
    if refused:
        # A server-side refusal itself closes the loot window (corpse.cpp, LootCorpseItem). Loot All's requests for
        # the later slots still go out; native answers each with only the echo and LootComplete (native reference
        # 20261205T072723Z, --relog round 2: Rat Foot refused in slot 23, slot 24 then echoed and left on the corpse).
        taking += ["take", "lore_error", "echo", "complete"] + ["take", "echo", "complete"] * later
    if not refused or by_tag["done"]:
        taking += ["done", "complete"]
    for i, (_, tag, body) in enumerate(events):
        if tag == "corpse_wear" and (order[i-1:i+2] != ["land", "corpse_wear", "message"]
                                     or len(body) != 27 or (body[-1] != 255 and body[-1] > 8)
                                     or (body[-1] == 255 and any(body[2:26]))):
            errors["loot_taken"].append(dict(id=entity, corpse_wear=body.hex()))
    if [tag for tag in order[len(opening):] if tag != "corpse_wear"] != taking:
        errors["loot_taken"].append(dict(id=entity, sequence=order))
    slots = {i["slot"]: i for i in seed if i["type"] == 0 and i["sub"] == 65535}
    remaining = {i["slot"]: i for i in offered}
    for expected_slot, (_, take), (_, echo), land in zip(expected_slots, by_tag["take"], by_tag["echo"], landed):
        if len(take) != 20 or len(echo) != 20:
            errors["loot_taken"].append(dict(id=entity, take=take.hex(), echo=echo.hex()))
            continue
        who, actor, slot, auto = struct.unpack_from("<IIH2xi", take)
        offer = remaining.pop(slot, None)
        prior = slots.get(land["slot"])
        worn = land["slot"] < 23
        if (who != entity or actor != player or slot != expected_slot or auto != 1 or take != echo
                or land["type"] != 0 or land["slot"] > 32 or land["sub"] != 65535 or not offer
                or (worn and (prior or not any(r.worn_slots.get(land["id"], 0) & (1 << land["slot"]) for r in rolls)))
                or offer["id"] != land["id"] or offer["charges"] != land["charges"] or (prior and prior["id"] != land["id"])
                or land["count"] != offer["count"] + (prior["count"] if prior else 0)):
            errors["loot_taken"].append(dict(id=entity, take=take.hex(), landing=land))
        slots[land["slot"]] = land
    for item, (_, message), (_, link) in zip(landed, by_tag["message"], by_tag["link"]):
        ident = item["id"]
        if not (message[12:].startswith(f"\x120{ident:05X}".encode()) and
                link[12:].startswith(f"\x120{ident:06d}".encode())):
            errors["loot_taken"].append(dict(id=entity, wrong_item_link=ident))
    if refused and len(by_tag["take"]) > first and len(by_tag["echo"]) > first and by_tag["complete"]:
        # The refused request names the first held lore offer; each later one names the next later offer.
        for k, ((at, request), (_, echo)) in enumerate(zip(by_tag["take"][first:], by_tag["echo"][first:])):
            complete, reply = by_tag["complete"][k] if k < len(by_tag["complete"]) else (None, b"")
            slot = duplicates[k] if k < len(duplicates) else None
            if (slot is None or len(request) != 20 or struct.unpack_from("<IIH2xi", request) != (entity, player, slot, 1)
                    or request != echo or reply or complete is None or not 0 <= complete - at <= 0.5):
                errors["loot_taken"].append(dict(id=entity, refusal=request.hex()))
    corpse["untaken_slots"] = sorted(remaining)
    if sorted(remaining) != sorted(duplicates + no_drop_slots):
        errors["loot_taken"].append(dict(id=entity, missing_slots=sorted(remaining)))
    if refused and corpse["delete_s"] is not None:
        errors["loot_taken"].append(dict(id=entity, deleted_after_refusal=corpse["delete_s"]))
    if by_tag["done"] and by_tag["complete"]:
        end, request = by_tag["done"][0]
        complete, reply = by_tag["complete"][-1]
        deleted = corpse["delete_s"]
        emptied = not remaining and len(landed) == len(offered)
        delete_ok = deleted is None
        if emptied and deleted is not None:
            delete_at = corpse["death_t"] + deleted
            delete_ok = complete - 1e-6 <= delete_at <= end + 0.5
        elif emptied:
            delete_ok = False
        if request != target or reply or not 0 <= complete - end <= 0.5 or not delete_ok:
            errors["loot_taken"].append(dict(id=entity, end=end, complete=complete, deleted_after_death=deleted))


def session(zone, nm, roster, zone_id, entries, player=None, loot_kills=None):
    """Compare this client's zone packets to possible rolls, including respawns and corpse lifetimes."""
    errors = {key: [] for key in CHECKS}
    wears, deletes, deaths = defaultdict(list), defaultdict(list), defaultdict(list)
    spawns = []
    arrivals = defaultdict(list)
    for row in zone:
        if row["dir"] != "s2c":
            continue
        op = nm(row)
        if op not in ("OP_ZoneEntry", "OP_NewSpawn", "OP_WearChange", "OP_Death", "OP_DeleteSpawn"):
            continue
        body = bytes.fromhex(row.get("body") or "")
        if op == "OP_WearChange":
            try:
                w = wear_change(body)
                wears[w["id"]].append(dict(w, t=row["t"]))
            except struct.error:
                wears[int.from_bytes(body[:2], "little")].append(dict(t=row["t"], bytes=len(body)))
        elif op in ("OP_Death", "OP_DeleteSpawn"):
            by_id = deaths if op == "OP_Death" else deletes
            by_id[int.from_bytes(body[:4], "little")].append(row["t"])
        else:
            try:
                spawn = spawn_loot_fields(body)
                if body[len(spawn["name"]) + 10] != 0:
                    spawns.append((row["t"], spawn))
                    arrivals[spawn["id"]].append(row["t"])
            except (ValueError, IndexError, struct.error):
                name = body.partition(b"\0")[0]
                errors["loot_allowed"].append(violation(dict(id=None, name=name.decode("latin1")), "spawn",
                                                        len(body), "complete spawn"))
    zone_types = {(e["name"], e["level"]) for s in entries for e in s["entries"]}
    npcs = defaultdict(list)
    for n in roster["npcs"]:
        if (n["name"], n["level"]) in zone_types:
            npcs[n["name"], n["level"]].append(n)
    models = {}
    corpses, appearances, corpse_entries = [], [], []
    # Native sends a lingering corpse with the zone-in spawns (bulk or delayed, flushed at the client's ready).
    ready = next((r["t"] for r in zone if r["dir"] == "c2s" and nm(r) == "OP_ClientReady"), None)
    events = [(r["t"], tag, bytes.fromhex(r.get("body") or "")) for r in zone if (tag := loot_tag(r, nm(r)))]
    opens = [event for event in events if event[1] == "open"]
    expected = []
    entry = next((r for r in zone if r["dir"] == "s2c" and nm(r) == "OP_CharInventory"), None)
    try:
        seed = inventory(bytes.fromhex(entry.get("body") or "")) if entry else None
    except (IndexError, ValueError, struct.error):
        seed = None
    if loot_kills is not None:
        errors.update(loot_opened=[], loot_items=[], loot_taken=[])
    for t, s in spawns:
        match = CORPSE.fullmatch(s["name"])
        base = match[1] if match else re.sub(r"\d{3}$", "", s["name"])
        key = base, None if match else s["level"]
        if key not in models:
            types = [n for (name, _), rows in npcs.items() if name == base for n in rows] if match else npcs[key]
            models[key] = [Roll(n, roster, zone_id) for n in types]
        rolls = models[key]
        if match:
            corpse_entries.append(dict(id=s["id"], name=match[1], t=t, at_entry=ready is None or t <= ready + ENTRY_S))
            errors["corpse_spawns"].extend(corpse_spawns(s, match[2], rolls))
            continue
        entity = s["id"]
        # Initial wear packets can precede the entry body. A later allocation starts a new lifetime.
        times = arrivals[entity]
        idx = bisect_right(times, t)
        start = t if idx > 1 else -float("inf")
        end = times[idx] if idx < len(times) else float("inf")
        # RemoveItem may send a corpse wear change; only the live NPC's wear describes its spawn.
        death = min((d for d in deaths[entity] if t <= d < end), default=end)
        packets = [w for w in wears[entity] if start <= w["t"] < death]
        appearances.append({k: v for k, v in s.items() if k != "offsets"} | dict(t=t, wear=packets))
        for w in packets:
            if "bytes" in w:
                errors["wear_changes"].append(violation(s, "bytes", w["bytes"], 27))
        if not rolls:
            errors["loot_allowed"].append(violation(s, "npc", s["level"], "zone roster name and level"))
            continue
        slots = observed_slots(s, rolls)
        visible = (s["values"]["light"] not in {r.npc["light"] for r in rolls} or bool(s["values"]["state"] & 192)
                   or any(slot.base.isdisjoint(slot.matches) for slot in slots))
        errors["loot_allowed"].extend(loot_allowed(s, rolls, slots))
        errors["loot_consistent"].extend(loot_consistent(s, slots, rolls))
        errors["loot_guaranteed"].extend(loot_guaranteed(s, rolls, visible))
        errors["wear_changes"].extend(wear_changes(s, slots, [w for w in packets if "bytes" not in w]))
        for d in deaths[entity]:
            if not t <= d < end:
                continue
            delay = next((dt - d for dt in deletes[entity] if d <= dt < end), None)
            fate = "deleted" if delay is not None and delay <= EMPTY_CORPSE_S else "kept"
            corpses.append(dict(id=entity, name=s["name"], fate=fate, death_t=d, delete_s=delay))
            matched = [ev for ev in opens if d <= ev[0] < end and ev[2] == struct.pack("<I", entity)]
            wants = loot_kills is not None and d in loot_kills and fate == "kept"
            if wants:
                expected.append((d, entity))
            if matched and wants:
                start = matched[0][0]
                stop = min([end] + [at for at, _, _ in opens if at > start])
                exchange = []
                for row in zone:
                    if not start <= row["t"] < stop:
                        continue
                    op = nm(row)
                    tag = loot_tag(row, op)
                    if (op == "OP_WearChange" and row["dir"] == "s2c" and
                            (row.get("body") or "")[:4] == struct.pack("<H", entity & 65535).hex()):
                        tag = "corpse_wear"
                    if tag:
                        exchange.append((row["t"], tag, bytes.fromhex(row.get("body") or "")))
                names = {r["item_id"]: r["item_name"] for r in roster["drops"]}
                check_exchange(exchange, corpses[-1], rolls, names, player, seed or [], errors)
                if delay is not None:
                    corpses[-1]["fate"] = "looted"
                delay = None
            errors["corpse"].extend(corpse(s, rolls, visible, delay))
    if loot_kills is not None:
        if events and (not opens or events[0][1] != "open"):
            errors["loot_opened"].append(dict(unrequested=events[0][1]))
        actual = [(at, int.from_bytes(body, "little")) for at, _, body in opens]
        ordered = sorted(expected)
        if (len(actual) != len(ordered) or any(got != want or at < d for (at, got), (d, want) in zip(actual, ordered))
                or any(len(body) != 4 for _, _, body in opens)):
            errors["loot_opened"].append(dict(requests=actual, kills=ordered))
    return dict(violations=errors, corpses=corpses, appearances=appearances, corpse_spawns=corpse_entries,
                inventory=seed, ready=ready or (zone[0]["t"] if zone else None), zone=zone_id, start=zone[0]["t"] if zone else None)


def corpse_carried(evidence, restart_at=None):
    """Across every client session of a run: a corpse in a zone-in spawn list is one a client saw kept in that zone,
    and a kept corpse is in every later zone-in to that zone before it decays (zone/corpse.cpp:158-174)."""
    # A corpse is its entity and the dead NPC's name (zone/corpse.cpp:155): a_large_rat003 leaves a_large_rat`s_corpse.
    kept = [(e["zone"], (c["id"], re.sub(r"\d{3}$", "", c["name"])), c["death_t"], c.get("delete_s"))
            for e in evidence for c in e["corpses"] if c["fate"] in ("kept", "looted")]
    errors = []
    for e in evidence:
        late = [c for c in e["corpse_spawns"] if not c["at_entry"]]
        errors += [dict(id=c["id"], zone=e["zone"], difference="sent after zone-in") for c in late]
        listed = {(c["id"], c["name"]) for c in e["corpse_spawns"] if c["at_entry"]}
        # Native discards NPC corpses when the zone process stops.
        lifetimes = [k for k in kept if restart_at is None or not k[2] < restart_at <= e["start"]]
        earlier = {corpse for zone, corpse, death, delay in lifetimes if zone == e["zone"] and death < e["start"]
                   and (delay is None or e["start"] <= death + delay)}
        for entity, name in sorted(listed - earlier):
            errors.append(dict(id=entity, name=name, zone=e["zone"], difference="listed, never seen kept"))
        for zone, corpse, death, delay in lifetimes:
            if (zone == e["zone"] and death + EMPTY_CORPSE_S < e["start"] < death + CORPSE_CARRY_S and corpse not in listed
                    and (delay is None or death + delay > e.get("ready", e["start"]) + ENTRY_S)):
                errors.append(dict(id=corpse[0], name=corpse[1], zone=zone, difference="kept, missing from a later zone-in"))
    return errors
