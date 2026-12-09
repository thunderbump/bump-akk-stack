"""The scripted stock-client session against native (central-35hv), from sealed-hold transcripts.

``facts`` reads one transcript: the zone session that sent OP_Camp, its target, attack, kill, attack off,
camp and logout, the return to world, and movement samples. ``compare`` checks a run's facts against one or
more native reference runs under the rules agreed on 2026-12-02 (native runs 1-3):

- exact: the order of the required events from the target to the logout, with the client's payloads
  (``sequence``); the target is answered with OP_MobHealth; one OP_AutoAttack on; the death set and the logout set
  (opcodes, in order); attack off after the kill; the camp-to-logout interval; the return to character select;
  the client's login and world session_disconnects answered.
- a death within the fight cap, not a hit count (native's hits are random).
- movement is reported because it depends on the client's frame timing. Each zone session checks NPC loot,
  wear changes and corpse lifetimes against its rosters, including on the first native run.

It also lists the server packet types every reference sent and the run did not, and the reverse, per stream,
except timer-driven types (``TIMER_TYPES``). ``zoning_facts``/``compare_zoning`` do the same for the zoning run
(central-5xob), ``two_facts``/``compare_two`` for two clients (central-enys), and ``two_zoning_facts``/
``compare_two_zoning`` for two clients in two zones (central-iezo): each client's rows split out (``split``), its
path, zone transfers, entry profiles (including skill points, skills and experience after a level-up), and its routine.
Clientab camps in a later session after the fight (central-4ahh).
"""
import hashlib
import json
import math
import re
import statistics
import struct
from collections import Counter
from pathlib import Path

from itertools import zip_longest

import loot
import observer as O
from fixture import CHARACTER, CREATED_CHARACTER, HILLS_ZONE_ID, HILLS_ZONE_NAME, MERCHANT_ITEM, TWO_CLIENT_SAY, ZONE_ID, ZONE_NAME

CAMP_TO_LOGOUT = (29.5, 30.5)  # native 29.99-30.09 s (the client's 30 s countdown)
TARGET_REPLY_S = 1.0  # native answered in 16-38 ms
KICK_REPLY_S = 1.0
KICK_BURST_S = 0.005
TARGET_SWING_S = 3.5  # one 3 s swing round plus slack
MIN_SWITCH_SWINGS = 2
# A Kick hit at level 1: Kick's base damage 3 (Combat:KickBaseDamage) times native's mitigation roll, 0.1-2.0, rounded,
# at least 1 (bf50825 zone/attack.cpp:1037-1107, MeleeMitigation); native 1-6. A miss is 0.
KICK_HIT_DAMAGE = (1, 6)
KICK_SKILL = 30  # Kick, and its damage type in OP_Death (SkillDamageTypes[Kick])
FACING_TURN_S = 1.0
FACING_HEADING = 2.0  # 512 units per circle
ATTACK_OFF_S = 1.0  # native 47-191 ms after OP_Death
RETURN_S = 2.0  # OP_WorldClientReady after OP_Logout: native 0.69-0.81 s
LOGOUT_SET_S = 0.1  # native's set followed OP_Logout within 37 ms
DISCONNECT_REPLY_S = 0.1  # native answers a client's session_disconnect within 15 ms
LOGIN_WORLD_GAP_S = 2.0  # native switches between login and world in about 0.2-0.7 s
# Server packets sent on a timer, whose presence depends on how long the session lasted (native's stamina tick
# appeared in one of the handed-off native runs and none of the 2026-12-02 references): reported, not checked.
TIMER_TYPES = {"OP_Stamina"}
DEATH_SET_S = 0.1  # the death set's closing OP_DeleteSpawn (id 0) may follow OP_Death in its own packet
RELOG_XY = 1.0  # the log-back-in round starts within a unit of where the camp left the client
ZONE_CHANGE_REPLY_S = 1.0  # native answered OP_ZoneChange in 7-33 ms (central-5xob native runs 1-3)
ZONE_X_KEPT = 1.0  # a zone point that keeps x: native's arrival x is the crossing x on the 1/8 grid
# The client's first OP_ClientUpdate at its start pose: native z 3.125 at the seed in 58 sessions and one 1/8 step
# lower (3.0) in 5, Clientcd's in central-iezo acceptance run 3 among them. The client's own sample, not the server's.
FIRST_Z_STEP = 0.125
STOCK_STREAMS = ("login", "world", "zone")
ZONE_STREAMS = ("zone", HILLS_ZONE_NAME)
ZONING_STREAMS = ("login", "world", *ZONE_STREAMS)
HUNT_PATH = ["zone", HILLS_ZONE_NAME, HILLS_ZONE_NAME]
ZONING_PATH = ["zone", HILLS_ZONE_NAME, "zone"]


def opcode_names(path: Path) -> dict[str, str]:
    """``0xabcd -> OP_Name`` from an EQEmu opcode patch file; the first name for a value wins."""
    names = {}
    for line in Path(path).read_text().splitlines():
        match = re.match(r"\s*(OP_\w+)\s*=\s*0x([0-9a-fA-F]+)", line)
        if match and int(match.group(2), 16):
            names.setdefault(f"0x{int(match.group(2), 16):04x}", match.group(1))
    return names


def facts(transcript: Path, names: dict[str, str], fight_cap: float, roster: dict) -> dict:
    rows = [json.loads(line) for line in Path(transcript).read_text().splitlines()]
    nm = lambda r: names.get(r["opcode"], r["opcode"])
    app = [r for r in rows if r.get("layer") == "app"]
    out = stream_facts(rows, app, nm, STOCK_STREAMS)
    # One round per zone session that camped, in time order: the play, then the log-back-in round (central-expg).
    world = [r for r in app if r["stream"] == "world"]
    out["rounds"] = []
    sessions = zone_sessions(rows, ("zone",))
    first_players = first_player_ids(sessions, nm)
    for index, ((stream, port), zone) in enumerate(sessions, 1):
        if any(r["dir"] == "c2s" and nm(r) == "OP_Camp" for r in zone):
            labels, initial = session_spawns(zone, nm, roster, stream, first_players.get(stream))
            routine = round_facts(zone, world, port, nm, fight_cap, labels)
            out["rounds"].append(dict(routine, entry_spawns=initial, loot=session_loot(zone, nm, roster, stream)))
        else:
            out.setdefault("other_session_loot", {})[index] = session_loot(zone, nm, roster, stream)
    # Log back in where the camp left off: the client's first position in a round against its last in the one before.
    out["relog_xy_offsets"] = [math.dist(a["last_position"][:2], b["first_position"][:2])  # unrounded: the gate
                               for a, b in zip(out["rounds"], out["rounds"][1:])
                               if a.get("last_position") and b.get("first_position")]
    return out


def stream_facts(rows: list[dict], app: list[dict], nm, streams: tuple[str, ...]) -> dict:
    # Older native references include traffic from sessions that started before capture.
    out = {"server_types": {s: sorted({nm(r) for r in app if r["stream"] == s and r["dir"] == "s2c"
                                     and r.get("crc") is not None and not loot.loot_tag(r, nm(r))}) for s in streams}}
    restart = next((r["t"] for r in rows if r.get("milestone") == "restart"), None)
    if restart is not None:
        out["restart_at"] = restart
    # Match replies within the requesting session even if the new process reuses a port.
    requests = {}
    for stream in ("login", "world"):
        answered = True
        for r in rows:
            if r.get("stream") != stream or r.get("layer") != "session":
                continue
            port = r["client"]
            if r.get("kind") == "session_request":
                if requests.pop(port, []):
                    answered = False
            elif r.get("kind") == "session_disconnect":
                if r["dir"] == "c2s":
                    requests.setdefault(port, []).append(r["t"])
                else:
                    requests[port] = [t for t in requests.get(port, []) if r["t"] - t > DISCONNECT_REPLY_S]
        out[f"{stream}_disconnects_answered"] = answered and not any(requests.values())
        requests.clear()
    return out


MID_ENTRY_AFTER_READY_S = 1.0
DEATH_TIMERS = ("OP_ClientUpdate", "OP_AggroMeterTargetInfo", "OP_AggroMeterUpdate")


def death_burst(zone, nm, d):
    # The aggro meter is the client's timer: its update joined the set in 1 of 6 native deaths
    # (central-w70t relog reference 20261204T052024Z, round 2).
    burst = [r for r in zone if r["dir"] == "s2c" and abs(r["t"] - d) < 0.005
             and nm(r) not in DEATH_TIMERS]
    # The set ends with OP_DeleteSpawn for id 0, which native sometimes sends in a packet of its own
    # (32 ms later in a 2026-12-02 native relog run).
    if not any(nm(r) == "OP_DeleteSpawn" and bytes.fromhex(r.get("body") or "")[:4] == bytes(4) for r in burst):
        burst += [r for r in zone if r["dir"] == "s2c" and nm(r) == "OP_DeleteSpawn"
                  and d < r["t"] <= d + DEATH_SET_S and bytes.fromhex(r.get("body") or "")[:4] == bytes(4)][:1]
    return burst


def facing_facts(zone, nm, entity, start, end):
    """Follow the target's announced heading from zone entry through death."""
    engagement = heading = player = xy = None
    hits_match = True
    updates, hits = [], []  # hits: (t, the hit's heading offset from the bearing to the player)
    for row in zone:
        t, op = row["t"], nm(row)
        if (end is not None and t > end) or op not in ("OP_Damage", "OP_ClientUpdate"):
            continue
        body = bytes.fromhex(row.get("body") or "")
        if op == "OP_Damage":
            if row["dir"] != "s2c" or t < start or len(body) < 4:
                continue
            target, source = struct.unpack_from("<HH", body)
            if engagement is None and entity in (target, source):
                engagement = t
            if source == entity:
                hit = struct.unpack_from("<f", body, 17)[0] if len(body) >= 21 else math.nan
                if not math.isfinite(hit) or int(hit * 4) != heading:
                    hits_match = False
                hits.append((t, bearing_offset(hit, xy, player)))
        elif row["dir"] == "c2s":
            player = O.decode_client_update(body)["position"]
        elif len(body) == 24 and int.from_bytes(body[:2], "little") == entity:
            heading = (int.from_bytes(body[12:16], "little") >> 19) & 0xfff
            _, x, y, motion = server_update_xy(body)
            xy = (x, y)
            if t < start:
                continue
            offset = bearing_offset(heading / 4, xy, player)
            updates.append((t, offset, (x, y), motion))

    if engagement is None:
        return dict(engagement=False, updates_before_engagement=len(updates))
    combat = [u for u in updates if u[0] >= engagement]
    turn = next((round(t - engagement, 3) for t, offset, _, _ in combat
                 if offset is not None and abs(offset) <= FACING_HEADING), None)
    final = combat[-1][1] if combat else None
    # Once turned, every swing faces the player: native's swing in the turn's own tick still carries the old heading.
    after = [o for t, o in hits if turn is not None and t > engagement + turn]
    return dict(engagement=True, updates_before_engagement=len(updates) - len(combat), turn_s=turn,
                final_heading_offset=round(final, 2) if final is not None else None, hit_heading_matches=hits_match,
                hits_facing=all(o is not None and abs(o) <= FACING_HEADING for o in after),
                positions=[list(xy) for xy in sorted({xy for _, _, xy, _ in combat})],
                motion=[list(m) for m in sorted({m for _, _, _, m in combat})], updates=len(combat))


def bearing_offset(heading, xy, player):
    """A heading's signed offset, in (-256, 256] of 512 units, from native's bearing at the NPC's x, y (from
    server_update_xy) to the player's position; None while either is unknown."""
    if xy is None or player is None:
        return None
    bearing = math.atan2(player[0] - xy[0], player[1] - xy[1]) * 256 / math.pi
    return 256 - (bearing - heading + 256) % 512


def kick_facts(requests, s2c, entity, player, body):
    kicks = []
    previous = None
    for request in requests:
        t = request["t"]
        packet = body(request)
        reply = next((r for r in s2c("OP_Damage") if t <= r["t"] <= t + KICK_REPLY_S
                      and len(body(r)) >= 13 and struct.unpack_from("<HHB", body(r)) == (entity, player, 30)), None)
        # A killing Kick: native sends the final blow as OP_Death, killed by the player, with no OP_Damage.
        death = None if reply else next((r for r in s2c("OP_Death") if t <= r["t"] <= t + KICK_REPLY_S
                                         and len(body(r)) >= 28 and struct.unpack_from("<II", body(r)) == (entity, player)), None)
        kick = dict(request="target " + packet[4:].hex() if r_entity(request) == entity else packet.hex(),
                    interval_s=round(t - previous, 3) if previous is not None else None,
                    reply_s=None, damage=None, outcome=None, force=None, reply_tail=None, animation=[], health_reply=False)
        if reply:
            at = reply["t"]
            damage = struct.unpack_from("<i", body(reply), 9)[0]
            kick.update(reply_s=round(at - t, 3), damage=damage, outcome="hit" if damage > 0 else "miss",
                        # The force (body[13:17]) is a roll: native sets it only on a hit that wins Combat:MeleePushChance,
                        # otherwise its static packet keeps the last force (bf50825 zone/attack.cpp:4511-4553). Reported.
                        force=round(struct.unpack_from("<f", body(reply), 13)[0], 3), reply_tail=body(reply)[17:].hex(),
                        animation=sorted(body(r)[2:].hex() for r in s2c("OP_Animation")
                                         if abs(r["t"] - at) <= KICK_BURST_S
                                         and int.from_bytes(body(r)[:2], "little") == player),
                        health_reply=any(abs(r["t"] - at) <= KICK_BURST_S
                                         and int.from_bytes(body(r)[:2], "little") == entity
                                         for r in s2c("OP_MobHealth")))
        if death:
            at = death["t"]
            # Death_Struct (bf50825 common/eq_packet_structs.h:1366, sent unencoded to RoF2): attack_skill at 20 is
            # SkillDamageTypes[skill], 30 for Kick (common/eq_constants.h; zone/attack.cpp:2595); damage at 24.
            kick.update(reply_s=round(at - t, 3), damage=struct.unpack_from("<i", body(death), 24)[0], outcome="kill",
                        kill_skill=struct.unpack_from("<I", body(death), 20)[0],
                        animation=sorted(body(r)[2:].hex() for r in s2c("OP_Animation")
                                         if abs(r["t"] - at) <= KICK_BURST_S
                                         and int.from_bytes(body(r)[:2], "little") == player))
        kicks.append(kick)
        previous = t
    return kicks


def target_change_facts(switch, target, on, c2s, s2c, player, labels, body):
    other, entity = r_entity(switch), r_entity(target)
    start, back = switch["t"], target["t"]
    clear = next((r["t"] for r in c2s("OP_TargetMouse") if start < r["t"] < back and r_entity(r) == 0), None)
    command = next((r for r in c2s("OP_TargetCommand") if start <= r["t"] < back and r_entity(r) == other), None)
    echo = any(command["t"] <= r["t"] <= command["t"] + TARGET_REPLY_S and body(r) == body(command)
               for r in s2c("OP_TargetCommand")) if command else None
    health = any(start <= r["t"] <= start + TARGET_REPLY_S and int.from_bytes(body(r)[:2], "little") == other
                 for r in s2c("OP_MobHealth"))
    # "Your target is too far away, get closer!": SimpleMessage_Struct string TARGET_TOO_FAR (124), colour
    # Chat::TooFarAway (303) (bf50825 common/patches/rof2_structs.h:3677).
    too_far = [r["t"] for r in s2c("OP_SimpleMessage") if body(r)[:8] == struct.pack("<II", 124, 303)]
    hits = [(r["t"], int.from_bytes(body(r)[:2], "little")) for r in s2c("OP_Damage")
            if len(body(r)) >= 4 and int.from_bytes(body(r)[2:4], "little") == player]
    until = clear if clear is not None else back
    switched = [t for t in too_far + [t for t, victim in hits if victim == other] if start <= t < until]
    # A swing still landing on the first rat while the other is targeted is not native's (native: none).
    wrong = sum(start < t < until and victim != other for t, victim in hits)
    while_clear = sum(clear <= t < back for t in too_far + [t for t, _ in hits]) if clear is not None else None
    death = next((r for r in s2c("OP_Death") if r["t"] >= back and r_entity(r) == entity), None)
    end = death["t"] if death else math.inf
    resumed = [t for t, victim in hits if victim == entity and back <= t <= end]
    if death and int.from_bytes(body(death)[4:8], "little") == player:
        resumed.append(end)
    return dict(switch_to=labels.get(other, f"entity {other}"), switch_answered=health, switch_echo=echo,
                switch_swing_s=min(switched) - start if switched else None, switch_swings=len(switched),
                other_swings_while_switched=wrong,
                cleared=clear is not None, swings_while_cleared=while_clear,
                retarget_swing_s=min(resumed) - back if resumed else None,
                attack_on_after_switch=sum(start <= r["t"] <= end for r in on))


def round_facts(zone: list[dict], world: list[dict], port: int, nm, fight_cap: float, labels: dict, camp_zone=None) -> dict:
    """The fight and camp routine. Clientab can camp in a separate session after its Hills fight."""
    out = {"zone_session": port}
    c2s = lambda n: [r for r in zone if r["dir"] == "c2s" and nm(r) == n]
    s2c = lambda n: [r for r in zone if r["dir"] == "s2c" and nm(r) == n]
    body = lambda r: bytes.fromhex(r.get("body") or "")

    death = next((r["t"] for r in zone if r["dir"] == "s2c" and nm(r) == "OP_Death"), math.inf)
    targets = [r for r in zone if r["dir"] == "c2s" and nm(r) in ("OP_TargetMouse", "OP_TargetCommand")
               and r["t"] <= death and body(r)[:4] != bytes(4)]
    target = targets[-1] if targets else None
    entity = r_entity(target) if target else None
    out["target"] = labels.get(entity, f"entity {entity}") if target else None
    if target:
        replies = [r for r in s2c("OP_MobHealth") if target["t"] <= r["t"] <= target["t"] + TARGET_REPLY_S
                   and int.from_bytes(body(r)[:2], "little") == entity]
        out["target_answered"] = bool(replies)
    on = [r for r in c2s("OP_AutoAttack") if body(r)[:1] == b"\x01"]
    out["attack_on"] = len(on)
    abilities = c2s("OP_CombatAbility")
    if abilities:
        requests = [r for r in abilities if targets and r["t"] >= targets[0]["t"]]
        out["kicks"] = kick_facts(requests, s2c, entity, player_spawn_id(zone, nm), body)
    switch = next((r for r in targets if on and r["t"] >= on[0]["t"] and r_entity(r) != entity), None)
    if switch:
        out["target_change"] = target_change_facts(switch, target, on, c2s, s2c, player_spawn_id(zone, nm), labels, body)
    # The fight starts at the attack on; with none, at a Kick (two Kicks can rarely kill the rat in stock-run --kick).
    kicks_at = [r["t"] for r in abilities if r_entity(r) == entity]
    if (on or kicks_at) and entity is not None:
        start = on[-1]["t"] if on else kicks_at[0]
        deaths = [r for r in s2c("OP_Death") if int.from_bytes(body(r)[:2], "little") == entity and r["t"] >= start]
        gone = [r for r in s2c("OP_DeleteSpawn") if int.from_bytes(body(r)[:2], "little") == entity and r["t"] >= start]
        # Facing's fight starts at the earliest Kick, if before the attack on (stock-run --kick kicks first).
        out["facing"] = facing_facts(zone, nm, entity, min([start] + kicks_at), deaths[0]["t"] if deaths else None)
        out["death"] = bool(deaths)
        end = deaths[0]["t"] if deaths else (gone[0]["t"] if gone else None)
        out["kill_s"] = round(end - start, 2) if end is not None else None
        out["kill_within_cap"] = end is not None and end - start <= fight_cap
        if deaths:
            d = deaths[0]["t"]
            burst = death_burst(zone, nm, d)
            out["death_set"] = [nm(r) for r in burst]
            out["death_set_end_t"] = max(r["t"] for r in burst)
            exp = [r for r in s2c("OP_ExpUpdate") if abs(r["t"] - d) < 0.005]
            out["exp_update"] = exp[0]["body"] if exp else None  # the saved experience carries into round 2
            corpse = [r for r in s2c("OP_DeleteSpawn") if d + 0.01 < r["t"] < d + 5 and r_entity(r) == entity]
            out["corpse_removed_s"] = round(corpse[0]["t"] - d, 2) if corpse else None
        else:
            out["death_set"] = []
        if end is not None:
            dmg = [body(r) for r in s2c("OP_Damage") if start <= r["t"] <= end + 0.005]
            out["hits_on_target"] = sum(1 for b in dmg if int.from_bytes(b[0:2], "little") == entity)
            out["hits_by_target"] = sum(1 for b in dmg if int.from_bytes(b[2:4], "little") == entity)
            off = [r for r in c2s("OP_AutoAttack") if body(r)[:1] == b"\x00" and r["t"] >= end]
            out["attack_off_s"] = round(off[0]["t"] - end, 3) if off else None
    camp_zone = zone if camp_zone is None else camp_zone
    logout = [r for r in camp_zone if r["dir"] == "c2s" and nm(r) == "OP_Logout"]
    out.update(camp_facts(world, camp_zone, nm))
    events = zone
    if zone is not camp_zone:
        camp_ops = ("OP_Camp", "OP_Logout")
        events = [r for r in zone if nm(r) not in camp_ops] + [r for r in camp_zone if nm(r) in camp_ops]
    out["sequence"] = sequence(events, nm, target, out, logout[-1]["t"] if logout else None)
    updates = [O.decode_client_update(body(r)) | {"t": r["t"]} for r in c2s("OP_ClientUpdate")]
    if updates:
        out["first_position"], out["last_position"] = updates[0]["position"], updates[-1]["position"]
    out["movement"] = movement(updates)
    return out


def camp_facts(app: list[dict], zone: list[dict], nm) -> dict:
    camp = [r for r in zone if r["dir"] == "c2s" and nm(r) == "OP_Camp"]
    logout = [r for r in zone if r["dir"] == "c2s" and nm(r) == "OP_Logout"]
    if not camp or not logout:
        return {}
    lo = logout[-1]["t"]
    ready = [r for r in app if r["stream"] == "world" and r["dir"] == "c2s" and nm(r) == "OP_WorldClientReady"
             and r["t"] > lo]
    return {
        "camp_to_logout_s": round(lo - camp[-1]["t"], 2),
        "logout_set": [nm(r) for r in zone if r["dir"] == "s2c" and lo <= r["t"] <= lo + LOGOUT_SET_S
                       and nm(r) != "OP_ClientUpdate"],
        "return_s": round(ready[0]["t"] - lo, 3) if ready else None,
    }


def creation_list(body: bytes) -> list[dict] | None:
    """RoF2 CharacterSelectEntry_Struct has a NUL-terminated name and 274 fixed bytes."""
    if len(body) < 4:
        return None
    pos = 4
    entries = []
    for _ in range(int.from_bytes(body[:4], "little")):
        end = body.find(b"\0", pos)
        if end < 0 or end + 275 > len(body):
            return None
        character_class, race, level, zone = struct.unpack_from("<BIB5xH", body, end + 1)
        entries.append({"name": body[pos:end].decode("latin-1"), "class": character_class, "race": race,
                        "level": level, "zone": zone})
        pos = end + 275
    return entries if pos == len(body) else None


def create_facts(transcript: Path, names: dict) -> dict:
    """Follow the creation exchange through the first Qeynos2 entry. A partial exchange is evidence on Rust."""
    rows = [json.loads(line) for line in transcript.read_text().splitlines()]
    nm = lambda r: names.get(r["opcode"], r["opcode"])
    app = [r for r in rows if r.get("layer") == "app"]
    out = {"exchange": []}
    for r in app:
        op = nm(r)
        if r["stream"] == "zone":
            break  # a character list after camp cannot stand in for the reply to creation
        if r["stream"] != "world" or op not in ("OP_CharacterCreateRequest", "OP_ApproveName",
                                                "OP_CharacterCreate", "OP_SendCharInfo", "OP_EnterWorld"):
            continue
        body = bytes.fromhex(r.get("body") or "")
        incoming = r["dir"] == "c2s"
        if op == "OP_CharacterCreateRequest":
            if incoming:
                out["screen_request"] = body.hex()
            else:
                out["screen_reply"] = {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
        elif op == "OP_ApproveName":
            if incoming:
                out["name_request"] = body[:64].split(b"\0")[0].decode("latin-1")
                out["name_options"] = body[64:].hex()
            else:
                out["approval"] = body.hex()
        elif op == "OP_CharacterCreate" and incoming:
            if len(body) == 96:
                # RoF2 CharCreate_Struct. The client randomizes hair, face and beard.
                gender, race, cls, deity, zone = struct.unpack_from("<5I", body)
                out["character"] = {"gender": gender, "race": race, "class": cls, "deity": deity, "start_zone": zone,
                                    "stats": list(struct.unpack_from("<7I", body, 60)),
                                    "tutorial": struct.unpack_from("<I", body, 88)[0]}
        elif op == "OP_SendCharInfo" and not incoming:
            key = "created_list" if "character" in out else "initial_list"
            out[key] = creation_list(body)
        elif op == "OP_EnterWorld" and incoming:
            out["enter_world"] = body[:64].split(b"\0")[0].decode("latin-1")
            continue  # client EnterWorld can cross the server's SendCharInfo on the wire
        else:
            continue
        out["exchange"].append(f"{r['dir']} {op}")
    zone = [r for r in app if r["stream"] == "zone"]
    for r in zone:
        op = nm(r)
        if op == "OP_ZoneEntry" and r["dir"] == "c2s":
            out["zone_entry"] = bytes.fromhex(r["body"])[4:].split(b"\0")[0].decode("latin-1")
        elif op == "OP_PlayerProfile" and r["dir"] == "s2c":
            body = bytes.fromhex(r["body"])
            name_field = body.find(struct.pack("<I", 64) + CREATED_CHARACTER.encode() + b"\0")
            if name_field >= 980 and name_field + 184 <= len(body):
                # rof2.cpp ENCODE(OP_PlayerProfile): the current zone and pose follow the 32 languages.
                zone_id, instance, y, x, z, heading = struct.unpack_from("<HH4f", body, name_field + 164)
                out["profile"] = {
                    "name": CREATED_CHARACTER, "zone": zone_id, "instance": instance, "position": [x, y, z, heading],
                    "race": struct.unpack_from("<I", body, 17)[0], "class": body[21], "level": body[22],
                    "deity": struct.unpack_from("<I", body, 128)[0], "bind": list(struct.unpack_from("<I4f", body, 28)),
                    "hp": struct.unpack_from("<I", body, 948)[0], "stats": list(struct.unpack_from("<7I", body, 952)),
                }
    out.update(camp_facts(app, zone, nm))
    return out


def create_complete(facts: dict) -> bool:
    identity = {"race": 1, "class": 7, "deity": 396}
    profile = facts.get("profile") or {}
    character = facts.get("character") or {}
    return (facts.get("screen_request") == "" and bool((facts.get("screen_reply") or {}).get("bytes"))
            and facts.get("name_request") == CREATED_CHARACTER and facts.get("approval") == "01"
            and all(character.get(k) == profile.get(k) == v for k, v in identity.items())
            and character.get("start_zone") == ZONE_ID and character.get("tutorial") == 0
            and [e["name"] for e in facts.get("initial_list") or []] == [CHARACTER]
            and sorted(e["name"] for e in facts.get("created_list") or []) == sorted([CHARACTER, CREATED_CHARACTER])
            and facts.get("enter_world") == facts.get("zone_entry") == CREATED_CHARACTER
            and profile.get("zone") == ZONE_ID and profile.get("level") == 1
            and facts.get("camp_to_logout_s") is not None and facts.get("return_s") is not None)


def compare_create(run: dict, references: list[dict]) -> list[dict]:
    differences = []
    def check(key, value, expected):
        if value != expected:
            differences.append({"check": "create." + key, "run": value, "native": expected})

    for key in sorted({k for ref in references for k in ref}):
        value = run.get(key)
        peers = [ref.get(key) for ref in references]
        if key == "camp_to_logout_s":
            if value is None or not CAMP_TO_LOGOUT[0] <= value <= CAMP_TO_LOGOUT[1]:
                check(key, value, CAMP_TO_LOGOUT)
        elif key == "return_s":
            if value is None or not 0 <= value <= RETURN_S:
                check(key, value, f"within {RETURN_S} s")
        elif key in ("character", "profile") and value is not None:
            for field in peers[0]:
                check_agreed(check, f"{key}.{field}", value.get(field), [p.get(field) for p in peers])
        else:
            check_agreed(check, key, value, peers)
    return differences


def merchant_item(item):
    return {key: item[key] for key in ("id", "type", "slot", "sub", "count", "charges")}


def merchant_facts(transcript: Path, names: dict) -> dict:
    """Resolve both sides of the trade against the inventory and merchant slots advertised to this client."""
    rows = [json.loads(line) for line in transcript.read_text().splitlines()]
    nm = lambda r: names.get(r["opcode"], r["opcode"])
    sessions = zone_sessions(rows, ZONE_STREAMS)
    out = {"path": [key[0] for key, _ in sessions], "entries": [], "exchange": [], "wares": []}
    for i, (_, zone) in enumerate(sessions):
        inv = next((r for r in zone if r["dir"] == "s2c" and nm(r) == "OP_CharInventory"), None)
        try:
            carried = [merchant_item(x) for x in loot.inventory(bytes.fromhex(inv["body"]))] if inv else None
        except (IndexError, ValueError, struct.error):
            carried = None
        entry = next((bytes.fromhex(r["body"])[4:].split(b"\0")[0].decode("latin1") for r in zone
                      if r["dir"] == "c2s" and nm(r) == "OP_ZoneEntry"), None)
        camp = camp_facts([r for r in rows if r.get("layer") == "app"], zone, nm)
        out["entries"].append(dict(character=entry, coins=entry_profile(zone, nm)["coin"], inventory=carried,
                                   camped=camp.get("return_s") is not None))
        if i:
            continue
        merchant = next((spawn_entity(r) for r in zone if r["dir"] == "s2c" and nm(r) in ("OP_ZoneEntry", "OP_NewSpawn")
                         and re.fullmatch(rb"Tubal_Weaver\d{3}", bytes.fromhex(r["body"]).split(b"\0")[0])), None)
        player = player_spawn_id(zone, nm)
        for r in zone:
            op, direction = nm(r), r["dir"]
            if not (op.startswith("OP_Shop") or op in ("OP_ItemPacket", "OP_MoneyUpdate", "OP_Camp")):
                continue
            body = bytes.fromhex(r.get("body") or "")
            incoming = direction == "c2s"
            tag = None
            if op == "OP_ShopRequest" and len(body) == 24:
                npc, who, command, rate, tabs, unknown = struct.unpack("<IIIfii", body)
                tag = "open_request" if incoming else "open_reply"
                out[tag] = dict(tubal=npc == merchant, player="self" if who == player else who)
                # Only the two IDs are set in the RoF2 client's request. The server supplies the terms.
                if not incoming:
                    out[tag].update(command=command, rate=rate, tabs=tabs, unknown=unknown)
            elif op == "OP_ShopPlayerSell" and len(body) == 20:
                npc, slot, sub, aug, _, quantity, price = struct.unpack("<I4hII", body)
                item = next((x["id"] for x in carried or [] if x["type"] == 0 and x["slot"] == slot
                             and x["sub"] == (sub & 0xffff)), None)
                tag = "sell_request" if incoming else "sell_reply"
                out[tag] = dict(tubal=npc == merchant, id=item, slot=slot, sub=sub, aug=aug, quantity=quantity)
                if not incoming:  # the server calculates the price; the request has an unset value here
                    out[tag]["price"] = price
            elif op == "OP_ShopPlayerBuy" and len(body) == 32:
                npc, who, slot, _, quantity, _, price, _ = struct.unpack("<8I", body)
                item = next((x["id"] for x in out["wares"] if x.get("slot") == slot), None)
                tag = "buy_request" if incoming else "buy_reply"
                out[tag] = dict(tubal=npc == merchant, player="self" if who == player else who,
                                id=item, slot=slot, quantity=quantity, price=price)
            elif op == "OP_ItemPacket" and not incoming and "open_reply" in out:
                kind = int.from_bytes(body[:4], "little")
                if kind not in (100, 103):
                    continue
                try:
                    item = merchant_item(loot.wire_item(body[4:]))
                    if kind == 100:
                        item["price"], item["stock"] = struct.unpack_from("<Ii", body, 36)
                except (IndexError, ValueError, struct.error):
                    item = {"invalid_bytes": len(body)}
                if kind == 100 and "sell_request" not in out:
                    out["wares"].append(item)
                    continue
                tag = "stock_update" if kind == 100 else "received"
                out[tag] = item
            elif op == "OP_MoneyUpdate" and not incoming and "sell_request" in out and len(body) == 16:
                tag = "buy_coins" if "buy_request" in out else "sale_coins"
                out[tag] = list(struct.unpack("<4I", body))
            elif op == "OP_ShopEnd" and incoming and len(body) == 8:
                npc, who = struct.unpack("<II", body)
                tag = "close"
                out[tag] = dict(tubal=npc == merchant, player="self" if who == player else who)
            elif op == "OP_ShopEndConfirm" and not incoming and not body:
                tag = "close_confirm"
            elif op == "OP_Camp" and incoming:
                tag = "camp"
            if tag:
                out["exchange"].append(tag)
    return out


def merchant_complete(facts: dict) -> bool:
    if facts.get("path") != ["zone", "zone"]:
        return False
    first, relog = facts["entries"]
    if not all(e["camped"] and e["character"] == CHARACTER and e["inventory"] for e in (first, relog)):
        return False
    required = ["open_request", "open_reply", "sell_request", "sell_reply", "sale_coins",
                "buy_request", "received", "buy_reply", "close", "close_confirm", "camp"]
    if [tag for tag in facts["exchange"] if tag in required] != required:
        return False
    if not all(facts[tag]["tubal"] for tag in required if tag.endswith(("_request", "_reply"))):
        return False
    sell, buy = facts["sell_reply"], facts["buy_reply"]
    if not (facts["open_reply"]["command"] == 1 and sell["price"] >= buy["price"] > 0
            and all(facts[tag]["id"] == MERCHANT_ITEM and facts[tag]["slot"] == 28 and facts[tag]["quantity"] == 1
                    for tag in ("sell_request", "sell_reply"))
            and all(facts[tag]["id"] == 13002 and facts[tag]["quantity"] == 1 for tag in ("buy_request", "buy_reply"))):
        return False
    offer = next((x for x in facts["wares"] if x.get("slot") == buy["slot"]), {})
    if offer.get("id") != buy["id"] or offer.get("price") != buy["price"] or not facts["close"]["tubal"]:
        return False
    received = facts["received"]
    before = [x for x in first["inventory"] if x["slot"] != 28]
    sword = [x for x in first["inventory"] if x["slot"] == 28]

    def copper(coins):
        return sum(c * n for c, n in zip(coins, (1000, 100, 10, 1))) if coins else None

    return (len(sword) == 1 and sword[0]["id"] == MERCHANT_ITEM and sword[0]["count"] == 1
            and received.get("type") == 0 and received.get("id") == buy["id"] and received.get("count") == 1
            and sorted(before + [received], key=lambda x: (x["slot"], x["sub"])) == relog["inventory"]
            and first["coins"] == [0, 0, 0, 0] and copper(facts["sale_coins"]) == sell["price"]
            and copper(relog["coins"]) == sell["price"] - buy["price"])


def compare_merchant(run: dict, references: list[dict]) -> list[dict]:
    if not references:
        return []
    differences = []

    def check(key, value, expected):
        if value != expected:
            differences.append({"check": "merchant." + key, "run": value, "native": expected})

    for key in sorted({k for ref in references for k in ref} - {"entries"}):
        check_agreed(check, key, run.get(key), [ref.get(key) for ref in references])
    for i, label in enumerate(("start", "relog")):
        entry = run["entries"][i] if len(run["entries"]) > i else {}
        for field in ("character", "coins", "inventory", "camped"):
            check_agreed(check, f"{label}.{field}", entry.get(field), [ref["entries"][i][field] for ref in references])
    return differences


def death_facts(transcript: Path, names: dict) -> dict:
    rows = [json.loads(line) for line in transcript.read_text().splitlines()]
    nm = lambda r: names.get(r["opcode"], r["opcode"])
    sessions = zone_sessions(rows, ZONE_STREAMS)
    path = [key[0] for key, zone in sessions]
    out = {"path": path, "hit_damage": [], "corpse_count": 0}
    if path[:2] != ZONING_PATH[:2]:
        return out

    first = next((bytes.fromhex(r["body"]) for r in sessions[0][1]
                  if r["dir"] == "s2c" and nm(r) == "OP_PlayerProfile"), b"")
    if len(first) >= 48:
        out["initial_bind"] = list(struct.unpack_from("<I4f", first, 28))
    hills = sessions[1][1]
    player = player_spawn_id(hills, nm)
    wisp = corpse_id = death_pose = last_pose = None
    previous_hp = hp = None
    hits_match_hp = melee_hits = True
    player_swings = []
    for r in hills:
        op = nm(r)
        body = bytes.fromhex(r.get("body") or "")
        if op == "OP_ZoneEntry" and r["dir"] == "s2c" and body.startswith(b"a_willowisp"):
            name = body.split(b"\0", 1)[0].decode("latin1")
            pose, _ = spawn_pose_fields(body, name)
            if pose and pose[:2] == [-957, -225]:
                wisp = spawn_entity(r)
        elif op == "OP_ClientUpdate" and r["dir"] == "c2s" and len(body) == 46:
            update = O.decode_client_update(body)
            # Native packs each spawn coordinate as int(position * 8).
            last_pose = [int(v * 8) / 8 for v in update["position"]] + [update["heading"]]
        elif op == "OP_TargetMouse" and r["dir"] == "c2s" and wisp == int.from_bytes(body, "little"):
            out["targeted_wisp"] = True
        elif op == "OP_AutoAttack" and r["dir"] == "c2s" and body == b"\1\0\0\0":
            out["attack_on"] = True
        elif op == "OP_HPUpdate" and r["dir"] == "s2c" and len(body) == 10:
            who, current = struct.unpack_from("<Hi", body)
            if who == player:
                previous_hp, hp = hp, current
        elif op == "OP_Damage" and r["dir"] == "s2c" and len(body) == 30:
            target, source, skill, spell, damage = struct.unpack_from("<HHBIi", body)
            if (source, target) == (player, wisp):
                player_swings.append(damage)
            if (source, target) == (wisp, player) and damage > 0:
                out["hit_damage"].append(damage)
                # Native sends the HP reduction just before each nonfatal melee hit.
                hits_match_hp = hits_match_hp and previous_hp is not None and previous_hp - hp == damage
                previous_hp = None
                melee_hits = melee_hits and skill in (4, 10, 30) and spell == 65535
        elif op == "OP_Death" and r["dir"] == "s2c" and len(body) == 32:
            # RoF2 passes through the Death_Struct from common/eq_packet_structs.h.
            victim, killer, corpse_id, bind, spell, skill, damage, unknown = struct.unpack("<8I", body)
            out["death"] = dict(player=victim == player, killer_wisp=killer == wisp, player_corpse=corpse_id == player,
                                bind_zone=bind, spell=spell, skill=skill, damage=damage,
                                lethal=hp is not None and damage >= hp, unknown=unknown)
            death_pose = last_pose
        elif op == "OP_ZonePlayerToBind" and r["dir"] == "s2c" and corpse_id is not None:
            out["zone_to_bind"] = body.hex()
        elif op == "OP_ZoneChange" and "zone_to_bind" in out:
            change = zone_change(r)
            if change:
                out["bind_request" if r["dir"] == "c2s" else "bind_reply"] = change
    out["wisp_invulnerable"] = -5 in player_swings and max(player_swings) <= 0
    out["wisp_hit"] = bool(out["hit_damage"])
    if out["wisp_hit"]:
        out["hits_match_hp"] = hits_match_hp
        out["melee_hits"] = melee_hits

    if path[:3] != ZONING_PATH:
        return out
    back = sessions[2][1]
    profile = next((bytes.fromhex(r["body"]) for r in back if r["dir"] == "s2c" and nm(r) == "OP_PlayerProfile"), b"")
    at = profile.find(struct.pack("<I", 64) + CHARACTER.encode() + b"\0")
    if at >= 980 and at + 184 <= len(profile):
        zone, instance, y, x, z, heading = struct.unpack_from("<HH4f", profile, at + 164)
        p = entry_profile(back, nm)
        out["respawn"] = {"zone": zone, "instance": instance, "pose": [x, y, z, heading],
                          "bind": list(struct.unpack_from("<I4f", profile, 28)), "hp": p["cur_hp"],
                          "endurance": p["endurance"]}
        out["respawn"].update({k: v for k, v in vitals(back, nm, reentry=True).items() if k.startswith("ready_")})

    if path != ZONING_PATH + [HILLS_ZONE_NAME]:
        return out
    revisit = sessions[3][1]
    ready = next((r["t"] for r in revisit if r["dir"] == "c2s" and nm(r) == "OP_ClientReady"), None)
    for r in revisit:
        if r["dir"] != "s2c" or nm(r) not in ("OP_ZoneEntry", "OP_NewSpawn"):
            continue
        body = bytes.fromhex(r["body"])
        name = body.split(b"\0", 1)[0].decode("latin1")
        if not name.startswith(CHARACTER + "'s corpse"):
            continue
        entity = spawn_entity(r)
        pose, fields = spawn_pose_fields(body, name)
        out["corpse_count"] += 1
        out["corpse"] = {"name": name, "matches_id": entity == corpse_id and name == f"{CHARACTER}'s corpse{entity}",
                         "type": body[len(name) + 10] if len(body) > len(name) + 10 else None,
                         "opcode": nm(r), "before_ready": ready is not None and r["t"] <= ready,
                         "at_death_pose": pose is not None and pose == death_pose, "body": fields.hex()}
    out.update(camp_facts([r for r in rows if r.get("layer") == "app"], revisit, nm))
    return out


def death_complete(facts: dict) -> bool:
    death, spawn, corpse = (facts.get(k) or {} for k in ("death", "respawn", "corpse"))
    return (facts.get("path") == ZONING_PATH + [HILLS_ZONE_NAME]
            and all(facts.get(k) for k in ("targeted_wisp", "attack_on", "wisp_hit", "zone_to_bind"))
            and all(death.get(k) for k in ("player", "killer_wisp", "player_corpse")) and death.get("damage", 0) > 0
            and death.get("bind_zone") == spawn.get("zone") == ZONE_ID
            and (facts.get("bind_request") or {}).get("zone_id") == ZONE_ID
            and (facts.get("bind_reply") or {}).get("zone_id") == ZONE_ID
            and (facts.get("bind_reply") or {}).get("success") == 1
            and facts.get("initial_bind") == spawn.get("bind") == [ZONE_ID, *spawn.get("pose", [])]
            and all(spawn.get(k) is not None for k in ("hp", "endurance", "ready_hp", "ready_endurance"))
            and facts.get("corpse_count") == 1 and corpse.get("type") == 2 and corpse.get("opcode") == "OP_ZoneEntry"
            and all(corpse.get(k) for k in ("matches_id", "before_ready", "at_death_pose", "body"))
            and facts.get("camp_to_logout_s") is not None and facts.get("return_s") is not None)


def compare_death(run: dict, references: list[dict]) -> list[dict]:
    differences = []
    def check(key, value, expected):
        if value != expected:
            differences.append({"check": "death." + key, "run": value, "native": expected})

    for key in sorted({k for ref in references for k in ref}):
        value = run.get(key)
        peers = [ref.get(key) for ref in references]
        if key == "hit_damage":
            continue  # Rolls and the number of swings vary. wisp_hit checks for damage to this player.
        if key == "camp_to_logout_s":
            check(key, value is not None and CAMP_TO_LOGOUT[0] <= value <= CAMP_TO_LOGOUT[1], True)
        elif key == "return_s":
            check(key, value is not None and 0 <= value <= RETURN_S, True)
        elif isinstance(peers[0], dict):
            if value is None:
                check(key, None, "present")
                continue
            for field in peers[0]:
                actual = value.get(field)
                native = [p.get(field) for p in peers]
                label = f"{key}.{field}"
                if key == "corpse" and field == "body":
                    diff = agreed_byte_difference(bytes.fromhex(actual or ""), [bytes.fromhex(b) for b in native])
                    if diff:
                        check(label + f"[{diff['offset']}]", diff["byte"], diff["expected"])
                elif key == "death" and field == "damage":
                    check(label, actual is not None and actual > 0, True)
                elif key == "death" and field == "skill":
                    check(label, actual in (4, 10, 30), True)  # warrior wisp: melee, bash or kick
                else:
                    check_agreed(check, label, actual, native)
        else:
            check_agreed(check, key, value, peers)
    return differences


def l0_facts(transcript: Path, names: dict[str, str]) -> dict:
    """The l0 mode (central-00d6.2.1): each Qeynos2 session's camp and position updates."""
    rows = [json.loads(line) for line in Path(transcript).read_text().splitlines()]
    nm = lambda r: names.get(r["opcode"], r["opcode"])
    app = [r for r in rows if r.get("layer") == "app"]
    out = stream_facts(rows, app, nm, STOCK_STREAMS)
    out["sessions"] = [{"stream": stream, "client": port,
                        "camped": any(r["dir"] == "c2s" and nm(r) == "OP_Camp" for r in zone),
                        "client_updates": sum(r["dir"] == "c2s" and nm(r) == "OP_ClientUpdate" for r in zone),
                        **camp_facts(app, zone, nm)}
                       for (stream, port), zone in zone_sessions(rows, ("zone",))]
    return out


def l1_complete(facts: dict) -> bool:
    """The one Qeynos2 entry reached the zone and camped out of it."""
    sessions = facts.get("sessions") or []
    return len(sessions) == 1 and sessions[0]["camped"] and sessions[0].get("camp_to_logout_s") is not None


def l0_complete(facts: dict) -> bool:
    """Both entries reached the zone and camped out of it."""
    sessions = facts.get("sessions") or []
    return len(sessions) == 2 and all(s["camped"] and s.get("camp_to_logout_s") is not None for s in sessions)


def sequence(zone: list[dict], nm, target, out: dict, logout_t) -> list[str]:
    """The required events from the final target to the logout, in time order, with the client's payloads:
    the target (and native's health reply), every OP_AutoAttack, the death set, OP_Camp and OP_Logout (and
    native's logout set)."""
    if target is None:
        return []
    # The target by the name the server spawned it under: the current references were recorded while native's hold
    # logged headless seed clients in first, each taking an entity ID in that zone process, so later IDs there are
    # higher than on the Rust server and in native runs on the SQL seed (central-ewof): the one-client stock client
    # is 259, not 258. The offset ends when the references are next re-recorded. The whole 4-byte ID must name a
    # spawn; anything else stays a raw ID.
    entity = r_entity(target)
    who = out["target"]
    events = [(target["t"], f"c2s {nm(target)} ({who}; {bytes.fromhex(target['body'])[4:].hex()})")]
    replies = [r for r in zone if r["dir"] == "s2c" and nm(r) == "OP_MobHealth" and target["t"] <= r["t"]
               <= target["t"] + TARGET_REPLY_S and int.from_bytes(bytes.fromhex(r["body"])[:2], "little") == entity]
    if replies:
        events.append((replies[0]["t"], "s2c OP_MobHealth (target reply)"))
    end = logout_t if logout_t is not None else float("inf")
    for r in zone:
        if r["dir"] == "c2s" and target["t"] < r["t"] <= end and nm(r) in ("OP_AutoAttack", "OP_Camp", "OP_Logout"):
            events.append((r["t"], f"c2s {nm(r)} {r.get('body') or ''}"))
    deaths = [r for r in zone if r["dir"] == "s2c" and nm(r) == "OP_Death" and r["t"] > target["t"]
              and int.from_bytes(bytes.fromhex(r["body"])[:4], "little") == entity]
    if deaths:
        # Placed at the set's last packet (its id-0 OP_DeleteSpawn may come later, in a packet of its own), so the
        # client's attack off must still follow the whole set.
        events.append((out.get("death_set_end_t", deaths[0]["t"]),
                       "s2c death set " + (out.get("death_fields") or death_fields(zone, nm, deaths[0], entity))))
    if out.get("logout_set") and logout_t is not None:
        events.append((logout_t + LOGOUT_SET_S / 2, "s2c logout set"))
    return [name for _, name in sorted(events, key=lambda e: e[0])]


def first_player_ids(sessions, nm):
    """The lowest observed own player ID in each zone's allocation sequence."""
    first = {}
    for (stream, _), zone in sessions:
        player = player_spawn_id(zone, nm)
        if player is not None:
            first[stream] = min(first.get(stream, player), player)
    return first


def spawn_entity(row):
    body = bytes.fromhex(row.get("body") or "")
    end = body.find(b"\0")
    if end > 0 and len(body) >= end + 5:
        return int.from_bytes(body[end + 1:end + 5], "little")
    return None


def session_spawns(zone, nm, roster, stream, first_player):
    """Label every spawn (including respawns), and index initial NPC bodies by entity ID."""
    labels, initial = {}, {}
    entering = True
    rows = roster[ZONE_NAME if stream == "zone" else stream]
    for r in zone:
        if r["dir"] != "s2c":
            continue
        op = nm(r)
        # The delayed entry batch follows ClientReady. Death/delete ends the initial population.
        if op in ("OP_Death", "OP_DeleteSpawn"):
            entering = False
        if op not in ("OP_ZoneEntry", "OP_NewSpawn"):
            continue
        entity = spawn_entity(r)
        if entity is None:
            continue
        body = bytes.fromhex(r["body"])
        end = body.index(b"\0")
        name = body[:end].decode("latin-1")
        labels[entity] = name
        if loot.CORPSE.fullmatch(name) or end < 3 or not body[end - 3:end].isdigit():
            continue
        base = name[:-3]
        try:
            _, _, _, equipment, full = loot.spawn_offsets(body)
            position = equipment + (216 if full else 60)
            x, y, _ = O._position(struct.unpack_from("<5I", body, position))
            matches = [s for s in rows if math.hypot(s["x"] - x, s["y"] - y) <= 1]
        except (IndexError, ValueError, struct.error):
            matches = []  # truncated position cannot identify a roster row
        ids = ", ".join(str(s["id"]) for s in matches)
        labels[entity] = f"{base} (spawn2 {ids})" if matches else f"{base} (unmapped)"
        if entering and op == "OP_ZoneEntry" and first_player is not None and entity < first_player:
            allowed = sorted({(e["name"], e["level"]) for s in matches for e in s["entries"]})
            if "loot" in roster:
                try:
                    spawn = loot.spawn_loot_fields(body)
                    variable = any(n["texture"] == 255 for n in roster["loot"]["npcs"]
                                   if n["name"] == base and n["level"] == spawn["level"])
                    body = loot.masked_body(body, spawn, variable)
                except (IndexError, ValueError, struct.error):
                    pass  # session_loot reports malformed bodies
            initial.setdefault(entity, dict(base=base, allowed=allowed,
                                            body=(body[:end - 3] + b"000" + body[end:]).hex()))
    return labels, initial


def session_loot(zone, nm, roster, stream, allowed_deaths=None):
    """Read absolute loot evidence for the same session as the spawn roster."""
    zone_name = ZONE_NAME if stream == "zone" else stream
    player = player_spawn_id(zone, nm)
    deaths = [r for r in zone if r["dir"] == "s2c" and nm(r) == "OP_Death"][:allowed_deaths]
    kills = {r["t"] for r in deaths if int.from_bytes(bytes.fromhex(r["body"])[4:8], "little") == player}
    return loot.session(zone, nm, roster["loot"], ZONE_ID if stream == "zone" else HILLS_ZONE_ID,
                        roster[zone_name], player, kills)


def single_zone_loot(client, sessions, nm, roster, allowed_deaths=None):
    """Keep each client connection separate, including an unexpected second connection."""
    for index, ((stream, _), zone) in enumerate(sessions, 1):
        evidence = session_loot(zone, nm, roster, stream, allowed_deaths)
        if index == 1:
            client["loot"] = evidence
        else:
            client.setdefault("other_session_loot", {})[index] = evidence


def loot_differences(run, prefix="", references=()):
    """Report absolute violations with the same round, session and character names as reference checks."""
    differences = []
    for name, client in run.get("clients", {}).items():
        differences.extend(loot_differences(client, prefix + name + "."))
    for i, session in enumerate(run.get("sessions", []), 1):
        differences.extend(loot_differences(session, prefix + f"session{i}."))
    for i, round_ in enumerate(run.get("rounds", []), 1):
        differences.extend(loot_differences(round_, prefix + (f"round{i}." if i > 1 else "")))
    for index, evidence in run.get("other_session_loot", {}).items():
        differences.extend(loot_differences(dict(loot=evidence), prefix + f"session{index}."))
    for key, rows in run.get("loot", {}).get("violations", {}).items():
        if rows:
            differences.append(dict(check=prefix + key, run=dict(count=len(rows), examples=rows[:20]),
                                    native="no violations"))
    parts = run.get("rounds") or run.get("sessions") or []
    for i, (first, later) in enumerate(zip(parts, parts[1:]), 2):
        before, after = first.get("loot", {}), later.get("loot", {})
        taken = [item for c in before.get("corpses", []) for item in c.get("offered", [])
                 if item["slot"] not in c.get("untaken_slots", [])]
        if any(c.get("offered") for c in before.get("corpses", [])):
            def counts(items):
                result = {}
                for item in items:
                    result[item["id"]] = result.get(item["id"], 0) + item["count"]
                return result
            def possessions(session):
                return [i for i in session.get("inventory") or [] if i["type"] == 0 and i["slot"] <= 32
                        and i["sub"] == 65535]
            initial, saved = possessions(before), possessions(after)
            expected = counts(initial + taken)
            found = counts(saved)
            repeated = sorted({slot for inventory in (initial, saved)
                               for slot, n in Counter(i["slot"] for i in inventory).items() if n > 1})
            if repeated:
                found = dict(items=found, duplicate_slots=repeated)
            if found != expected or before.get("inventory") is None:
                differences.append(dict(check=f"{prefix}session{i}.loot_carried", run=found, native=expected))
    if references:
        bodies = {}
        def items(facts):
            for evidence in loot_evidence(facts):
                for corpse in evidence["corpses"]:
                    for field in ("offered", "landed"):
                        for item in corpse.get(field, []):
                            yield (field, item["id"], item["slot"], item["count"]), item["digest"]
                    if "sequence" in corpse:
                        offer = tuple((i["id"], i["count"]) for i in corpse["offered"])
                        ending = tuple(tag for tag in corpse["sequence"] if tag in ("lore_error", "done"))
                        yield ("sequence", offer, tuple(corpse.get("untaken_slots", [])), ending), tuple(corpse["sequence"])
        for ref in references:
            for key, digest in items(ref):
                bodies.setdefault(key, set()).add(digest)
        for key, digest in items(run):
            if len(bodies.get(key, ())) == 1 and digest not in bodies[key]:
                differences.append(dict(check="loot_taken" if key[0] == "sequence" else "loot_item_body",
                                        item=key, run=digest, native=sorted(bodies[key])))
    carried = loot.corpse_carried(list(loot_evidence(run)), run.get("restart_at")) if not prefix else []
    if carried:
        differences.append(dict(check="corpse_carried", run=dict(count=len(carried), examples=carried[:20]),
                                native="no violations"))
    return differences


def loot_evidence(run):
    """Every zone session's loot evidence in a run's facts, whatever the mode's layout."""
    for client in run.get("clients", {}).values():
        yield from loot_evidence(client)
    for part in (*run.get("sessions", []), *run.get("rounds", [])):
        yield from loot_evidence(part)
    yield from run.get("other_session_loot", {}).values()
    if "loot" in run:
        yield run["loot"]


def agreed_byte_difference(actual, peers):
    """First byte (including a missing byte) that differs from every agreeing reference."""
    for offset, (byte, *expected) in enumerate(zip_longest(actual, *peers)):
        if len(set(expected)) == 1 and byte != expected[0]:
            return dict(offset=offset, byte=byte, expected=expected[0])
    return None


def spawn_checks(mine, theirs, check, prefix=""):
    """Check membership, roster choices and the bytes agreed on for each matching choice."""
    entries = mine["entry_spawns"]
    refs = [s["entry_spawns"] for s in theirs]
    missing = set.intersection(*(set(r) for r in refs)) - entries.keys()
    extra = entries.keys() - set.union(*(set(r) for r in refs))
    ids = [{"id": i, "difference": "missing" if i in missing else "extra"} for i in sorted(missing | extra)]
    names, bodies = [], []
    for i, spawn in sorted(entries.items()):
        base = spawn["base"]
        # The same NPC: the name and the level byte after the u32 ID (a group's same-name entries differ only in
        # level, e.g. Hills group 4180's a_gnoll at 3 or 5).
        level_offset = len(base) + 3 + 5
        actual = bytes.fromhex(spawn["body"])
        level = actual[level_offset] if len(actual) > level_offset else None
        if (base, level) not in spawn["allowed"]:
            names.append(dict(id=i, name=base, level=level, allowed=spawn["allowed"]))
        peers = [b for b in (bytes.fromhex(r[i]["body"]) for r in refs if i in r and r[i]["base"] == base)
                 if len(b) > level_offset and b[level_offset] == level]
        if peers:
            difference = agreed_byte_difference(actual, peers)
            if difference:
                bodies.append(dict(id=i, name=base, **difference))
    for key, differences in (("spawn_ids", ids), ("spawn_names", names), ("spawn_bodies", bodies)):
        if differences:
            check(prefix + key, {"count": len(differences), "examples": differences[:20]}, "no differences")


def r_entity(row: dict) -> int | None:
    """The first u32 of a row's body: the spawn an OP_Death, OP_DeleteSpawn or target names."""
    body = bytes.fromhex(row.get("body") or "")
    return int.from_bytes(body[:4], "little") if len(body) >= 4 else None


def death_fields(zone: list[dict], nm, death: dict, entity: int) -> str:
    """OP_Death's content (bf50825 Death_Struct, 32 bytes): the dead spawn, the killer and the corpse ID as roles (the
    killer must be the one entity the client's own OP_ClientUpdates name), since spawn IDs differ between servers, then every other field exactly except the damage (offset 24), which is the roll."""
    body = bytes.fromhex(death["body"])
    killer = int.from_bytes(body[4:8], "little")
    # The player's own spawn ID, from the stock client's OP_ClientUpdates (not from the server's reply packets).
    player = {O.decode_client_update(bytes.fromhex(r["body"]))["entity"] for r in zone
              if r["dir"] == "c2s" and nm(r) == "OP_ClientUpdate"}
    who = "player" if len(player) == 1 and killer in player else f"entity {killer}"
    return format_death(body, entity, who)


def format_death(body, entity, who):
    corpse = "the target's" if int.from_bytes(body[8:12], "little") == entity else body[8:12].hex()
    return f"(target killed by {who}; corpse ID {corpse}; {(body[12:24] + body[28:]).hex()})"


def movement(updates: list[dict]) -> dict:
    """The client's own sampling: update-sequence rate while moving, and each stop's first packet."""
    size = lambda u: math.hypot(*u["delta"][:2])
    rates = [(b["update_sequence"] - a["update_sequence"]) / (b["t"] - a["t"])
             for a, b in zip(updates, updates[1:]) if a["animation"] and b["animation"] and b["t"] > a["t"]]
    stops = [round(size(a) / size(p), 3) for p, a in zip(updates, updates[1:])
             if p["animation"] and not a["animation"] and size(p)]
    return {"sequence_per_s_moving": round(statistics.median(rates), 1) if rates else None, "stop_ratios": stops}


def relog_ok(run: dict, rounds: int) -> bool:
    """Every log-back-in round starts within RELOG_XY of where the camp before it left the client, measured."""
    offsets = run.get("relog_xy_offsets", [])
    return len(offsets) == rounds - 1 and all(o <= RELOG_XY for o in offsets)


def agreed(values: list) -> tuple[bool, object]:
    """Whether every reference has the same value, and that value if so."""
    texts = {json.dumps(v) for v in values}
    return (True, values[0]) if len(texts) == 1 else (False, None)


def server_type_differences(run: dict, references: list[dict], streams: tuple[str, ...]) -> list[dict]:
    out = []
    for stream in streams:
        every = set.intersection(*[set(r["server_types"][stream]) for r in references]) - TIMER_TYPES
        anyone = set.union(*[set(r["server_types"][stream]) for r in references]) | TIMER_TYPES
        mine = set(run["server_types"][stream])
        if every - mine:
            out.append({"check": f"{stream}_server_types_missing", "run": sorted(every - mine), "native": "sent"})
        if mine - anyone:
            out.append({"check": f"{stream}_server_types_extra", "run": sorted(mine - anyone), "native": "not sent"})
    return out


def check_agreed(check, name: str, value, native_values: list) -> None:
    """Check a value when every native reference agrees."""
    ok, expected = agreed(native_values)
    if ok:
        check(name, value, expected)


def round_checks(mine: dict, theirs: list[dict], check, prefix: str = "") -> None:
    """Check a routine's exact events and timing bounds."""
    for key in ("sequence", "target_answered", "attack_on", "death", "death_set", "exp_update", "logout_set"):
        check_agreed(check, prefix + key, mine.get(key), [t.get(key) for t in theirs])
    check(prefix + "kill_within_cap", mine.get("kill_within_cap"), True)
    off = mine.get("attack_off_s")
    check(prefix + "attack_off_within_1s", off is not None and off <= ATTACK_OFF_S, True)
    camp = mine.get("camp_to_logout_s")
    check(prefix + "camp_to_logout_29.5_30.5s", camp is not None and CAMP_TO_LOGOUT[0] <= camp <= CAMP_TO_LOGOUT[1],
          True)
    back = mine.get("return_s")
    check(prefix + "character_select_within_2s", back is not None and back <= RETURN_S, True)


def combat_mode_checks(mine, theirs, check, prefix):
    if all("kicks" in ref for ref in theirs):
        name = prefix + "kick."
        kicks = mine.get("kicks", [])
        refs = [ref["kicks"] for ref in theirs]
        check_agreed(check, name + "count", len(kicks), [len(r) for r in refs])
        for field, key in (("request", "requests"), ("animation", "animation")):
            check_agreed(check, name + key, [k[field] for k in kicks], [[k[field] for k in r] for r in refs])
        check(name + "answered_within_1s", bool(kicks) and all(k["reply_s"] is not None for k in kicks), True)
        # A miss carries 0; a hit or a killing Kick 1-6.
        check(name + "damage_within_1_6", all(k["damage"] is None or (k["damage"] == 0 and k["outcome"] == "miss")
                                              or KICK_HIT_DAMAGE[0] <= k["damage"] <= KICK_HIT_DAMAGE[1] for k in kicks), True)
        # A killing Kick's OP_Death names Kick's damage type (central-7q0u).
        check(name + "kill_skill_30", all(k.get("kill_skill", KICK_SKILL) == KICK_SKILL for k in kicks), True)
        # Native sends the target's health after every Kick hit and after no miss, and every reference Kick reply
        # carries the same bytes after the force (heading, pitch and the rest).
        check(name + "health_after_hits", all(k["health_reply"] == (k["outcome"] == "hit") for k in kicks
                                              if k["outcome"] in ("hit", "miss")), True)
        check_agreed(check, name + "reply_tails", sorted({k["reply_tail"] for k in kicks if k["reply_tail"]}),
                     [sorted({k["reply_tail"] for k in r if k["reply_tail"]}) for r in refs])
    if all("target_change" in ref for ref in theirs):
        name = prefix + "target_change."
        change = mine.get("target_change", {})
        for key in ("switch_to", "switch_answered", "switch_echo", "other_swings_while_switched", "cleared",
                    "swings_while_cleared", "attack_on_after_switch"):
            check_agreed(check, name + key, change.get(key), [r["target_change"][key] for r in theirs])
        for event in ("switch_swing", "retarget_swing"):
            delay = change.get(event + "_s")
            check(name + event + "_within_3.5s", delay is not None and delay <= TARGET_SWING_S, True)
        check(name + "switch_swings_at_least_2", change.get("switch_swings", 0) >= MIN_SWITCH_SWINGS, True)


def compare(run: dict, references: list[dict], rounds: int = 1) -> list[dict]:
    """Differences between a run's facts and every reference's first ``rounds`` rounds (1, or 2 with stock-run
    --relog), as {check, run, native} rows. Round 2's checks are named ``round2.<check>``. References may play more
    rounds than the run; each must play at least ``rounds``."""
    out = loot_differences(run, references=references)

    def check(name, value, expected):
        if value != expected:
            out.append({"check": name, "run": value, "native": expected})

    if not references:
        return out
    references = [dict(r, rounds=r["rounds"][:rounds]) for r in references if len(r.get("rounds", [])) >= rounds]
    if not references:
        return [{"check": "references", "run": f"{rounds} rounds asked", "native": "no reference plays them"}]
    check("rounds", len(run.get("rounds", [])), rounds)
    if not run.get("rounds"):
        return out + [{"check": "zone_session_with_camp", "run": None, "native": "present"}]
    for key in ("login_disconnects_answered", "world_disconnects_answered"):
        check_agreed(check, key, run.get(key), [r.get(key) for r in references])
    for i, mine in enumerate(run["rounds"]):
        theirs = [r["rounds"][i] for r in references if len(r.get("rounds", [])) > i]
        if theirs:
            prefix = f"round{i + 1}." if i else ""
            spawn_checks(mine, theirs, check, prefix)
            round_checks(mine, theirs, check, prefix)
            combat_mode_checks(mine, theirs, check, prefix)
            facing = mine.get("facing", {})
            name = prefix + "facing."
            check(name + "engaged", facing.get("engagement"), True)
            turn, offset = facing.get("turn_s"), facing.get("final_heading_offset")
            check(name + "turn_within_1s", turn is not None and turn <= FACING_TURN_S, True)
            check(name + "final_heading_within_2", offset is not None and abs(offset) <= FACING_HEADING, True)
            check(name + "hit_heading_matches", facing.get("hit_heading_matches"), True)
            check(name + "hits_facing_within_2", facing.get("hits_facing"), True)
            for key in ("updates_before_engagement", "positions", "motion"):
                check_agreed(check, name + key, facing.get(key), [t.get("facing", {}).get(key) for t in theirs])
    if rounds > 1:
        check("relog_at_camp_position", relog_ok(run, rounds), True)
    return out + server_type_differences(run, references, STOCK_STREAMS)


def zone_change(row: dict) -> dict | None:
    """Decode the 100-byte RoF2 ZoneChange_Struct from bf50825 common/patches/rof2_structs.h."""
    body = bytes.fromhex(row.get("body") or "")
    if len(body) != 100:
        return None
    zone_id, instance_id, unknown068, unknown072, y, x, z, reason, success, unknown096 = struct.unpack_from(
        "<HHIIfffIiI", body, 64)
    return {"name": body[:64].split(b"\0")[0].decode("latin-1"), "zone_id": zone_id, "instance_id": instance_id,
            "x": x, "y": y, "z": z, "zone_reason": reason, "success": success,
            "unknown": [unknown068, unknown072, unknown096]}


def entry_profile(zone, nm):
    """Read the entry fields from bf50825 common/patches/rof2.cpp ENCODE(OP_PlayerProfile)."""
    body = next((bytes.fromhex(r["body"]) for r in zone if r["dir"] == "s2c" and nm(r) == "OP_PlayerProfile"), b"")
    name = next((bytes.fromhex(r["body"])[4:].split(b"\0")[0] for r in zone
                 if r["dir"] == "c2s" and nm(r) == "OP_ZoneEntry"), b"")
    name_length = body.find(struct.pack("<I", 64) + name + b"\0") if name else -1
    # The fixed prefix includes the two level bytes, points, HP and 100 skills. Endurance and
    # experience bracket the name length field. The final 1046 bytes start with level3.
    tail = len(body) - 1046
    # bf50825 common/patches/rof2.cpp:2759-2809: the buff count at 9905, then 42 * 80 bytes.
    return dict(coin=list(struct.unpack_from("<4I", body, 13269)) if len(body) >= 13285 else None,
                level=body[22] if len(body) > 22 else None,
                level1=body[23] if len(body) > 23 else None,
                points=struct.unpack_from("<I", body, 940)[0] if len(body) >= 944 else None,
                skills=list(struct.unpack_from("<100I", body, 4616)) if len(body) >= 5016 else None,
                exp=struct.unpack_from("<Q", body, name_length + 202)[0]
                if name_length >= 0 and name_length + 210 <= len(body) else None,
                level3=struct.unpack_from("<I", body, tail)[0] if tail >= 5016 else None,
                cur_hp=struct.unpack_from("<I", body, 948)[0] if len(body) >= 952 else None,
                endurance=struct.unpack_from("<I", body, name_length - 12)[0] if name_length >= 12 else None)


def vitals(zone, nm, reentry=False):
    """The player's HP and endurance as this session told the client: the max HP of the first own OP_HPUpdate after
    OP_ClientReady, and the last own OP_HPUpdate's and OP_EnduranceUpdate's current values (RoF2 SpawnHPUpdate_Struct,
    bf50825 common/patches/rof2_structs.h:1679: spawn id, cur_hp, max_hp; EnduranceUpdate: cur_end first)."""
    player = player_spawn_id(zone, nm)
    ready = next((r["t"] for r in zone if r["dir"] == "c2s" and nm(r) == "OP_ClientReady"), None)
    hp = [(r["t"], struct.unpack_from("<hIi", bytes.fromhex(r["body"]))) for r in zone if r["dir"] == "s2c"
          and nm(r) == "OP_HPUpdate" and len(r.get("body") or "") >= 20]
    hp = [(t, cur, top) for t, (who, cur, top) in hp if who == player]
    end = [struct.unpack_from("<I", bytes.fromhex(r["body"]))[0] for r in zone if r["dir"] == "s2c"
           and nm(r) == "OP_EnduranceUpdate" and len(r.get("body") or "") >= 8]
    out = dict(ready_max_hp=next((top for t, _, top in hp if ready is not None and t >= ready), None),
               last_hp=hp[-1][1] if hp else None, last_endurance=end[-1] if end else None)
    if reentry:
        out["ready_hp"] = next((cur for t, cur, _ in hp if ready is not None and t >= ready), None)
        own_end = [bytes.fromhex(r["body"]) for r in zone if ready is not None and r["t"] >= ready
                   and r["dir"] == "s2c" and nm(r) == "OP_EnduranceUpdate" and len(r.get("body") or "") == 20]
        pair = next((struct.unpack_from("<II", b) for b in own_end if int.from_bytes(b[8:], "little") == player),
                    (None, None))
        out["ready_endurance"], out["ready_max_endurance"] = pair
    return out


def looted_coin(zone, nm):
    # bf50825 common/patches/rof2_structs.h:2046: response, three padding bytes, then pp/gp/sp/cp.
    total = [0, 0, 0, 0]
    for r in zone:
        if r["dir"] == "s2c" and nm(r) == "OP_MoneyOnCorpse":
            body = bytes.fromhex(r["body"])
            if body[:1] == b"\x01":
                if len(body) < 20:
                    return None
                total = [a + b for a, b in zip(total, struct.unpack_from("<4I", body, 4))]
    return total


def zoning_session(zone: list[dict], stream: str, port: int, nm, labels: dict, initial: dict, reentry=False) -> dict:
    changes = [r for r in zone if nm(r) == "OP_ZoneChange"]
    request = next((r for r in reversed(changes) if r["dir"] == "c2s"), None)
    reply = next((r for r in changes if r["dir"] == "s2c" and request and r["t"] >= request["t"]), None)
    updates = [O.decode_client_update(bytes.fromhex(r["body"]))["position"]
               for r in zone if r["dir"] == "c2s" and nm(r) == "OP_ClientUpdate"]
    return {
        "profile": entry_profile(zone, nm), "looted_coin": looted_coin(zone, nm),
        "vitals": vitals(zone, nm, reentry), "entry_spawns": initial, "stream": stream, "client": port,
        "zone_change": zone_change(request) if request else None,
        "zone_change_reply": zone_change(reply) if reply else None,
        "zone_change_reply_s": round(reply["t"] - request["t"], 4) if reply else None,
        "first_position": updates[0] if updates else None,
        "last_position": updates[-1] if updates else None,
        **target_facts(zone, nm, labels),
        "camped": any(r["dir"] == "c2s" and nm(r) == "OP_Camp" for r in zone),
    }


def zone_sessions(rows: list[dict], streams: tuple[str, ...]) -> list[tuple[tuple[str, int], list[dict]]]:
    """Trace CRC-bearing zone sessions in order, keeping the app rows for each."""
    sessions = []
    active = {}
    for row in rows:
        stream = row.get("stream")
        if stream not in streams:
            continue
        key = (stream, row["client"])
        if row.get("kind") == "session_request":
            active.pop(key, None)  # the return to Qeynos2 can reuse a client port
        if row.get("crc") is None:
            continue
        if key not in active:
            active[key] = []
            sessions.append((key, active[key]))
        if row.get("layer") == "app":
            active[key].append(row)
    return sessions


def consider_facts(zone, nm, labels):
    """The RoF2 Consider_Struct exchange before auto attack, with both entity IDs resolved."""
    entities = dict(labels)
    entities[player_spawn_id(zone, nm)] = "self"
    exchange = []
    for r in zone:
        if nm(r) == "OP_AutoAttack" and r["dir"] == "c2s" and r["body"].startswith("01"):
            break
        if nm(r) != "OP_Consider":
            continue
        body = bytes.fromhex(r["body"])
        if len(body) == 20:
            player, target, faction, level, pvp = struct.unpack_from("<4IB", body)
            fields = dict(player=entities.get(player, player), target=entities.get(target, target),
                          faction=faction, level=level, pvp=pvp, padding=body[17:].hex())
        else:
            fields = dict(body=body.hex())
        exchange.append(dict(direction=r["dir"], **fields))
    return exchange


def spawn_pose_fields(body, name):
    """Separate the packed death pose from the spawn bytes shared across runs."""
    fields = bytearray(body[len(name) + 5:])
    pose = None
    try:
        _, _, _, equipment, full = loot.spawn_offsets(body)
        at = equipment + (216 if full else 60)
        words = struct.unpack_from("<5I", body, at)
        pose = O._position(words) + [(words[2] >> 19) & 4095]
        # The caller checks this run's death pose. Preserve every other bit.
        struct.pack_into("<5I", fields, at - len(name) - 5, words[0] & ~(0x7ffff << 12),
                         words[1], words[2] & 0x80000000, words[3] & ~(0x7ffff << 10), words[4])
    except (ValueError, IndexError, struct.error):
        pass
    return pose, fields


def hunt_corpses(zone, nm, fight_zone, evidence):
    """Native sends an OP_ZoneEntry at the dead rat's final pose and no ClientReady update for its corpse."""
    ready = next((r["t"] for r in zone if r["dir"] == "c2s" and nm(r) == "OP_ClientReady"), None)
    corpses = []
    for r in zone:
        if r["dir"] != "s2c" or nm(r) not in ("OP_ZoneEntry", "OP_NewSpawn"):
            continue
        body = bytes.fromhex(r["body"])
        name = body.split(b"\0", 1)[0].decode("latin1")
        match = loot.CORPSE.fullmatch(name)
        if not match:
            continue
        entity = spawn_entity(r)
        # Compare the spawn bytes after its name and ID. Corpse carry checks the ID and name suffix.
        pose, fields = spawn_pose_fields(body, name)
        death = next((c["death_t"] for c in evidence["corpses"] if c["id"] == entity), None)
        last_pose = None
        for row in fight_zone:
            if death is None or row["t"] > death or row["dir"] != "s2c" or nm(row) != "OP_ClientUpdate":
                continue
            update = bytes.fromhex(row["body"])
            if len(update) >= 24 and int.from_bytes(update[:2], "little") == entity:
                words = struct.unpack_from("<5I", update, 4)
                last_pose = O._position(words) + [(words[2] >> 19) & 4095]
        updates = [row["body"][4:] for row in zone if ready is not None and row["t"] <= ready + loot.ENTRY_S
                   and row["dir"] == "s2c" and nm(row) == "OP_ClientUpdate"
                   and int.from_bytes(bytes.fromhex(row["body"])[:2], "little") == entity]
        corpses.append(dict(name=match[1], opcode=nm(r), before_ready=ready is not None and r["t"] <= ready,
                            body=fields.hex(), at_death_pose=pose is not None and pose == last_pose, updates=updates))
    return corpses


def zoning_facts(transcript: Path, names: dict[str, str], roster: dict, hunt_cap=None) -> dict:
    """Trace the zone sessions and transfers, then the camp on the final session."""
    rows = [json.loads(line) for line in Path(transcript).read_text().splitlines()]
    nm = lambda r: names.get(r["opcode"], r["opcode"])
    app = [r for r in rows if r.get("layer") == "app"]
    out = stream_facts(rows, app, nm, ZONING_STREAMS)
    sessions = zone_sessions(rows, ZONE_STREAMS)
    first_players = first_player_ids(sessions, nm)
    out["sessions"] = []
    for i, ((stream, port), zone) in enumerate(sessions):
        labels, initial = session_spawns(zone, nm, roster, stream, first_players.get(stream))
        session = zoning_session(zone, stream, port, nm, labels, initial, reentry=hunt_cap is not None and i == 2)
        session["loot"] = session_loot(zone, nm, roster, stream, 0 if hunt_cap is not None else None)
        if hunt_cap is not None and i == 1:
            session["consider"] = consider_facts(zone, nm, labels)
            session["level_update"] = [r["body"] for r in zone if r["dir"] == "s2c" and nm(r) == "OP_LevelUpdate"]
            session["fight"] = round_facts(zone, app, port, nm, hunt_cap, labels)
        if hunt_cap is not None and i == 2:
            session["entry_corpses"] = hunt_corpses(zone, nm, sessions[1][1], out["sessions"][1]["loot"])
        out["sessions"].append(session)
    out["path"] = [s["stream"] for s in out["sessions"]]
    if sessions:
        out["sessions"][-1].update(camp_facts(app, sessions[-1][1], nm))
    return out


def zoning_session_checks(mine: dict, theirs: list[dict], previous: dict | None, initial_levels: list,
                          check, prefix: str, relog: bool = False) -> None:
    """Check a zone transfer and the position where the session started."""
    # The entry profile (central-lhyc): the level where native agrees; HP and endurance as the previous session
    # last told the client (native saves them at the zone change; the fight's damage is a roll), or, on the first
    # entry, where native agrees. The max HP at OP_ClientReady shows the level's HP too.
    profile = mine.get("profile", {})
    native_profiles = [s.get("profile", {}) for s in theirs]
    levels = [p.get("level") for p in native_profiles]
    check_agreed(check, f"{prefix}.profile_level", profile.get("level"), levels)
    if previous is not None and initial_levels and all(
        old is not None and new is not None and new > old for old, new in zip(initial_levels, levels)
    ):
        for field in ("level1", "points", "exp", "level3"):
            check_agreed(check, f"{prefix}.profile_{field}", profile.get(field), [p.get(field) for p in native_profiles])
        skills = profile.get("skills")
        if all(p.get("skills") is not None for p in native_profiles):
            for i, values in enumerate(zip(*(p["skills"] for p in native_profiles))):
                check_agreed(check, f"{prefix}.profile_skill_{i}", skills[i] if skills is not None else None, list(values))
    check_agreed(check, f"{prefix}.ready_max_hp", mine.get("vitals", {}).get("ready_max_hp"),
                 [s.get("vitals", {}).get("ready_max_hp") for s in theirs])
    for field, label, carried in (("cur_hp", "hp", "last_hp"), ("endurance", "endurance", "last_endurance")):
        if previous is None:
            check_agreed(check, f"{prefix}.profile_{label}", profile.get(field), [s.get("profile", {}).get(field) for s in theirs])
        else:
            check(f"{prefix}.profile_{label}_carried", profile.get(field), previous.get("vitals", {}).get(carried))
    spawn_checks(mine, theirs, check, prefix + ".")
    check_agreed(check, f"{prefix}.zone_change.zone_id", (mine.get("zone_change") or {}).get("zone_id"),
                 [(s.get("zone_change") or {}).get("zone_id") for s in theirs])
    check_agreed(check, f"{prefix}.zone_change_reply", mine.get("zone_change_reply"),
                 [s.get("zone_change_reply") for s in theirs])
    if mine.get("zone_change"):
        reply = mine.get("zone_change_reply_s")
        check(f"{prefix}.zone_change_reply_within_1s", reply is not None and reply <= ZONE_CHANGE_REPLY_S, True)
    first = mine.get("first_position") or []
    if relog:
        last = previous.get("last_position") or []
        check(f"{prefix}.relog_xy_within_1", bool(first and last) and math.dist(first[:2], last[:2]) <= RELOG_XY, True)
        return
    # y and z exactly where every reference agrees, except a start pose's z, which may be one 1/8 step lower
    # (FIRST_Z_STEP). Arrivals stay exact: native's were all z 4.0.
    ok, expected = agreed([(s.get("first_position") or [])[1:] for s in theirs])
    step = FIRST_Z_STEP if previous is None else 0.0
    if ok and not (len(first) == 3 and len(expected) == 2 and first[1] == expected[0]
                   and expected[1] - step <= first[2] <= expected[1]):
        check(f"{prefix}.first_position_yz", first[1:], expected)
    if previous is None:
        check_agreed(check, f"{prefix}.first_position_x", first[:1], [(s.get("first_position") or [])[:1] for s in theirs])
    else:
        last = previous.get("last_position") or []
        check(f"{prefix}.x_kept_within_1", bool(first and last) and abs(first[0] - last[0]) <= ZONE_X_KEPT, True)


def coin_differences(sessions, prefix=""):
    # bf50825 zone/corpse.cpp:1292-1298 and zone/client.cpp:2933-2959 credit each denomination separately.
    differences = []
    for i, (previous, current) in enumerate(zip(sessions, sessions[1:]), 2):
        before, looted = previous["profile"]["coin"], previous["looted_coin"]
        actual = current["profile"]["coin"]
        if before is None or looted is None:
            expected = "readable previous coin"
        else:
            expected = [a + b for a, b in zip(before, looted)]
        if actual != expected:
            differences.append(dict(check=f"{prefix}session{i}.profile_coin_carried", run=actual, native=expected))
    return differences


def compare_zoning(run: dict, references: list[dict]) -> list[dict]:
    """Compare the outbound, Hills and return sessions with native zoning references."""
    out = loot_differences(run, references=references)
    out.extend(coin_differences(run["sessions"]))
    if not references:
        return out

    def check(name, value, expected):
        if value != expected:
            out.append({"check": name, "run": value, "native": expected})

    for key in ("path", "login_disconnects_answered", "world_disconnects_answered"):
        check_agreed(check, key, run.get(key), [r.get(key) for r in references])
    for i, mine in enumerate(run["sessions"], 1):
        if any(len(r["sessions"]) < i for r in references):
            break
        theirs = [r["sessions"][i - 1] for r in references]
        prefix = f"session{i}"
        for key in ("target", "target_answered", "camped"):
            check_agreed(check, f"{prefix}.{key}", mine.get(key), [s.get(key) for s in theirs])
        previous = run["sessions"][i - 2] if i > 1 else None
        initial_levels = [r["sessions"][0].get("profile", {}).get("level") for r in references] if i > 1 else []
        zoning_session_checks(mine, theirs, previous, initial_levels, check, prefix, relog="entry_corpses" in mine)
        if "fight" in mine:
            exchange = mine["consider"]
            native = [s["consider"] for s in theirs]
            check_agreed(check, "consider", [r["direction"] for r in exchange],
                         [[r["direction"] for r in ref] for ref in native])
            for packet, *peers in zip(exchange, *native):
                for field in ("player", "target", "faction", "level", "pvp", "padding", "body"):
                    check_agreed(check, f"consider.{packet['direction']}.{field}", packet.get(field),
                                 [ref.get(field) for ref in peers])
            check_agreed(check, "level_update", mine["level_update"], [s["level_update"] for s in theirs])
            round_checks(mine["fight"], [s["fight"] for s in theirs], check, "fight.")
        if "entry_corpses" in mine:
            for field, profile_field in (("ready_hp", "cur_hp"), ("ready_endurance", "endurance")):
                # Camp HP varies with the fight. Native's first update repeats its saved value.
                if all(s["vitals"][field] is not None and s["vitals"][field] == s["profile"][profile_field] for s in theirs):
                    check(f"{prefix}.{field}", mine["vitals"][field], mine["profile"][profile_field])
            check_agreed(check, f"{prefix}.ready_max_endurance", mine["vitals"]["ready_max_endurance"],
                         [s["vitals"]["ready_max_endurance"] for s in theirs])
            corpses = mine["entry_corpses"]
            refs = [s["entry_corpses"] for s in theirs]
            check_agreed(check, "entry_corpse_count", len(corpses), [len(cs) for cs in refs])
            for corpse, *native in zip(corpses, *refs):
                for field in ("name", "opcode", "before_ready", "at_death_pose", "updates"):
                    check_agreed(check, "entry_corpse." + field, corpse[field], [c[field] for c in native])
                difference = agreed_byte_difference(bytes.fromhex(corpse["body"]), [bytes.fromhex(c["body"]) for c in native])
                if difference:
                    check("entry_corpse.body", difference, "no differences")
    last = (run["sessions"] or [{}])[-1]
    check_agreed(check, "logout_set", last.get("logout_set"),
                 [(r["sessions"] or [{}])[-1].get("logout_set") for r in references])
    camp = last.get("camp_to_logout_s")
    check("camp_to_logout_29.5_30.5s", camp is not None and CAMP_TO_LOGOUT[0] <= camp <= CAMP_TO_LOGOUT[1], True)
    back = last.get("return_s")
    check("character_select_within_2s", back is not None and back <= RETURN_S, True)
    return out + server_type_differences(run, references, ZONING_STREAMS)


# ---- two clients (central-enys), and in two zones (central-iezo) ------------------------------------------------

def adjacent_world_owner(login: list[dict], worlds: list[tuple[float, float, str]]) -> str | None:
    """Find the closest named world session just before or after a login session, by the client's own packets: the
    server keeps a session alive with keepalives after its client has moved on (central-iezo reference 3c2ccc)."""
    sent = [r["t"] for r in login if r["dir"] == "c2s"] or [login[0]["t"]]
    first, last = sent[0], sent[-1]
    gaps = []
    for start, end, name in worlds:
        gap = max(start - last, first - end)
        if 0 <= gap <= LOGIN_WORLD_GAP_S:
            gaps.append((gap, name))
    return min(gaps, key=lambda pair: pair[0])[1] if gaps else None


def split(rows: list[dict], names: dict[str, str], characters: list[str]) -> dict[str, list[dict]]:
    """Each client's rows, by session (stream, client port, restarted by a session request).

    - A zone session (Qeynos2 or the Hills) belongs to the character its OP_ZoneEntry names.
    - A world session belongs to the one character whose name (NUL-terminated) is in its bodies: native's
      OP_SendCharInfo, OP_EnterWorld and OP_ZoneChange carry it. Zoning opens a world session per crossing.
    - A login session belongs to the named world session it hands over to, or that hands over to it (the quit to
      server select), within LOGIN_WORLD_GAP_S.
    - Otherwise login and world sessions go by time: those that start before the first client's first zone
      session are its own, the rest the second's (the second launches only after the first is in the zone).
    Sessions without a checked CRC belong to neither client. Each session ends at its
    client's last packet (Brian, 2026-12-03), plus DISCONNECT_REPLY_S for the server's answer to a final
    session_disconnect: what the server sends later went to a client that had exited, such as native's
    world-shutdown kick (OP_GMKick, OP_SimpleMessage) at the hold's stop.
    """
    sessions = []
    active = {}
    row_sessions = []
    for r in rows:
        if r.get("layer") in ("app", "session") and "stream" in r:
            key = (r["stream"], r["client"])
            if key not in active or r.get("kind") == "session_request":
                active[key] = len(sessions)
                sessions.append([])
            session = active[key]
            sessions[session].append(r)
            row_sessions.append((r, session))
    checked = {i: rs for i, rs in enumerate(sessions) if any(r.get("crc") is not None for r in rs)}
    owner = {}
    for i, rs in checked.items():
        if rs[0]["stream"] not in ZONE_STREAMS:
            continue
        for r in rs:
            if r["layer"] == "app" and r["dir"] == "c2s" and names.get(r["opcode"], r["opcode"]) == "OP_ZoneEntry":
                name = bytes.fromhex(r.get("body") or "")[4:].split(b"\0")[0].decode("latin-1")
                if name in characters:
                    owner[i] = name
                break
    first_zone = min((sessions[i][0]["t"] for i, name in owner.items() if name == characters[0]),
                     default=float("inf"))
    encoded_names = {name: name.encode("latin-1") + b"\0" for name in characters}
    named_worlds = []
    for i, rs in checked.items():
        if rs[0]["stream"] == "world":
            bodies = [bytes.fromhex(r.get("body") or "") for r in rs if r["layer"] == "app"]
            matches = [name for name, encoded in encoded_names.items() if any(encoded in body for body in bodies)]
            if len(matches) == 1:
                owner[i] = matches[0]
                end = max((r["t"] for r in rs if r["dir"] == "c2s"), default=rs[-1]["t"])
                named_worlds.append((rs[0]["t"], end, matches[0]))
    for i, rs in checked.items():
        stream = rs[0]["stream"]
        if i in owner or stream in ZONE_STREAMS:
            continue
        name = adjacent_world_owner(rs, named_worlds) if stream == "login" else None
        owner[i] = name or (characters[0] if len(characters) == 1 or rs[0]["t"] < first_zone else characters[1])
    ends = {i: max((r["t"] for r in sessions[i] if r["dir"] == "c2s"), default=float("-inf")) + DISCONNECT_REPLY_S
            for i in owner}
    clients = {name: [] for name in characters}
    for r, i in row_sessions:
        if i in owner and r["t"] <= ends[i]:
            clients[owner[i]].append(r)
    return clients


def player_spawn_id(zone: list[dict], nm) -> int | None:
    """Read the player's spawn ID from its own position updates."""
    own = {O.decode_client_update(bytes.fromhex(r.get("body") or ""))["entity"]
           for r in zone if r["dir"] == "c2s" and nm(r) == "OP_ClientUpdate"}
    return own.pop() if len(own) == 1 else None


def received_say(zone: list[dict], nm) -> list[dict]:
    """The scripted line in server OP_ChannelMessages (RoF2 ENCODE in common/patches/rof2.cpp)."""
    received = []
    for r in zone:
        if r["dir"] != "s2c" or nm(r) != "OP_ChannelMessage":
            continue
        body = bytes.fromhex(r.get("body") or "")
        speaker, _, rest = body.partition(b"\0")
        _, _, fields = rest.partition(b"\0")  # target name, then the 21-byte header
        text, end, _ = fields[21:].partition(b"\0")
        if end and text == TWO_CLIENT_SAY.encode():
            language, channel, skill = struct.unpack_from("<4xII5xI", fields)
            received.append(dict(speaker=speaker.decode("latin1"), channel=channel, language=language,
                                 skill_in_language=skill, text=text.decode("latin1")))
    return received


def client_facts(rows: list[dict], names: dict[str, str], roster: dict) -> dict:
    """One client's zone session in a two-client run: its own spawn ID, every spawn it was sent, its target
    (by the name the server spawned it under) and native's health reply, and the server types per stream."""
    nm = lambda r: names.get(r["opcode"], r["opcode"])
    app = [r for r in rows if r.get("layer") == "app"]
    zone = [r for r in app if r["stream"] == "zone"]
    out = {"server_types": {s: sorted({nm(r) for r in app if r["stream"] == s and r["dir"] == "s2c"
                                    and r.get("crc") is not None})
                            for s in ("login", "world", "zone")},
           "zone_sessions": len({r["client"] for r in zone})}
    out["player"] = player_spawn_id(zone, nm)
    out["say"] = received_say(zone, nm)
    sessions = zone_sessions(rows, ("zone",))
    first_players = first_player_ids(sessions, nm)
    spawns, out["entry_spawns"] = session_spawns(zone, nm, roster, "zone", first_players.get("zone"))
    single_zone_loot(out, sessions, nm, roster)
    out["spawns"] = {str(k): v for k, v in sorted(spawns.items())}
    out.update(target_facts(zone, nm, spawns))
    return out


def target_facts(zone: list[dict], nm, spawns: dict[int, str]) -> dict:
    body = lambda r: bytes.fromhex(r.get("body") or "")
    death = next((r["t"] for r in zone if r["dir"] == "s2c" and nm(r) == "OP_Death"), math.inf)
    targets = [r for r in zone if r["dir"] == "c2s" and nm(r) in ("OP_TargetMouse", "OP_TargetCommand")
               and r["t"] <= death and body(r)[:4] != bytes(4)]
    target = targets[-1] if targets else None
    entity = r_entity(target) if target else None
    answered = bool(target) and any(
        nm(r) == "OP_MobHealth" and r["dir"] == "s2c" and target["t"] <= r["t"] <= target["t"] + TARGET_REPLY_S
        and int.from_bytes(body(r)[:2], "little") == entity for r in zone)
    return {"target": spawns.get(entity, f"entity {entity}") if target else None, "target_answered": answered}


def two_facts(transcript: Path, names: dict[str, str], characters: list[str], roster: dict) -> dict:
    """Both clients' facts, and whether each was sent the other's spawn under the ID the other's own
    OP_ClientUpdates carry (so the spawn is the live client, not a stale one)."""
    rows = [json.loads(line) for line in Path(transcript).read_text().splitlines()]
    clients = {c: client_facts(rs, names, roster) for c, rs in split(rows, names, characters).items()}
    mark_peer_visibility(clients, characters)
    return {"characters": list(characters), "clients": clients}


def mark_peer_visibility(clients: dict, characters: list[str]) -> None:
    """Record each peer's spawn IDs and whether they include its live ID."""
    for me, peer in (characters, characters[::-1]):
        ids = [int(k) for k, v in clients[me]["spawns"].items() if v == peer]
        clients[me]["peer_spawn_ids"] = ids
        clients[me]["peer_seen"] = clients[peer]["player"] is not None and clients[peer]["player"] in ids


def compare_two(run: dict, references: list[dict]) -> list[dict]:
    """Differences between a two-client run and two-client native references, per client (``CHARACTER.check``):
    one zone session; the other player's spawn seen as the live client; the target's name and native's health reply
    where every reference agrees; and the server packet types per stream as in ``compare``."""
    out = loot_differences(run, references=references)
    if not references:
        return out
    for c in run["characters"]:
        mine = run["clients"][c]
        theirs = [r["clients"][c] for r in references]

        def check(name, value, expected):
            if value != expected:
                out.append({"check": f"{c}.{name}", "run": value, "native": expected})

        spawn_checks(mine, theirs, check)
        check("zone_sessions", mine["zone_sessions"], 1)
        check("peer_seen", mine["peer_seen"], True)
        check("say", mine["say"], theirs[0]["say"])
        for key in ("target", "target_answered"):
            texts = {json.dumps(t.get(key)) for t in theirs}
            if len(texts) == 1:
                check(key, mine.get(key), theirs[0].get(key))
        for stream in ("login", "world", "zone"):
            every = set.intersection(*[set(t["server_types"][stream]) for t in theirs]) - TIMER_TYPES
            anyone = set.union(*[set(t["server_types"][stream]) for t in theirs]) | TIMER_TYPES
            have = set(mine["server_types"][stream])
            if every - have:
                check(f"{stream}_server_types_missing", sorted(every - have), "sent")
            if have - anyone:
                check(f"{stream}_server_types_extra", sorted(have - anyone), "not sent")
    return out


def two_zoning_facts(transcript: Path, names: dict[str, str], characters: list[str], fight_cap: float, roster: dict) -> dict:
    """Read both clients' zone paths, Qeynos2 spawn IDs and camped routines."""
    rows = [json.loads(line) for line in Path(transcript).read_text().splitlines()]
    nm = lambda r: names.get(r["opcode"], r["opcode"])
    clients, rows_by_character = {}, {}
    for character, own_rows in split(rows, names, characters).items():
        app = [r for r in own_rows if r.get("layer") == "app"]
        sessions = zone_sessions(own_rows, ZONE_STREAMS)
        first_players = first_player_ids(sessions, nm)
        mine = stream_facts(own_rows, app, nm, ZONING_STREAMS)
        mine.update(sessions=[], spawns={}, player=None, round=None)
        world = [r for r in app if r["stream"] == "world"]
        fight = None
        for (stream, port), zone in sessions:
            labels, initial = session_spawns(zone, nm, roster, stream, first_players.get(stream))
            session = zoning_session(zone, stream, port, nm, labels, initial)
            session["loot"] = session_loot(zone, nm, roster, stream)
            if stream == "zone" and not mine["sessions"]:
                mine["player"] = player_spawn_id(zone, nm)
                mine["spawns"] = {str(k): v for k, v in sorted(labels.items())}
            if stream == HILLS_ZONE_NAME or character == characters[1]:
                fight = (zone, port, labels)
            if session["camped"] and fight:
                fight_zone, fight_port, fight_labels = fight
                mine["round"] = round_facts(fight_zone, world, fight_port, nm, fight_cap, fight_labels, camp_zone=zone)
                fight = None
            mine["sessions"].append(session)
        mine["path"] = [session["stream"] for session in mine["sessions"]]
        clients[character] = mine
        rows_by_character[character] = sessions
    mark_peer_visibility(clients, characters)
    return {"characters": list(characters), "clients": clients, "stagger": stagger(rows_by_character, characters, nm)}


def stagger(sessions: dict, characters: list[str], nm) -> dict:
    """When the first client asked to cross (its first OP_ZoneChange) against the second client's fight, from its last
    OP_AutoAttack on to its target's OP_Death: Brian asked for one client zoning while the other fights."""
    crosser, fighter = (sessions[c] for c in characters)
    cross = next((r["t"] for _, zone in crosser[:1] for r in zone if r["dir"] == "c2s" and nm(r) == "OP_ZoneChange"),
                 None)
    attack, kill = None, None
    for _, zone in fighter[-1:]:
        on = [r for r in zone if r["dir"] == "c2s" and nm(r) == "OP_AutoAttack" and r["body"][:2] == "01"]
        if on:
            attack = on[-1]["t"]
            target = [r for r in zone if r["dir"] == "c2s" and nm(r) in ("OP_TargetMouse", "OP_TargetCommand")
                      and r["t"] <= attack and r_entity(r)]
            entity = r_entity(target[-1]) if target else None
            deaths = [r["t"] for r in zone if r["dir"] == "s2c" and nm(r) == "OP_Death" and r["t"] >= attack
                      and r_entity(r) == entity]
            kill = deaths[0] if deaths else None
    during = None not in (cross, attack, kill) and attack <= cross <= kill
    return {"crossing_t": cross, "peer_attack_on_t": attack, "peer_kill_t": kill, "zoned_during_peer_fight": during}


def compare_two_zoning(run: dict, references: list[dict]) -> list[dict]:
    """Compare each client's path, peer, transfers and routine with native."""
    out = loot_differences(run, references=references)
    for character, client in run["clients"].items():
        out.extend(coin_differences(client["sessions"], character + "."))
    if not references:
        return out
    during = (run.get("stagger") or {}).get("zoned_during_peer_fight")
    if during is not True:
        out.append({"check": "stagger.zoned_during_peer_fight", "run": during, "native": True})
    for character in run["characters"]:
        mine = run["clients"][character]
        theirs = [r["clients"][character] for r in references]

        def check(name, value, expected):
            if value != expected:
                out.append({"check": f"{character}.{name}", "run": value, "native": expected})

        for key in ("path", "login_disconnects_answered", "world_disconnects_answered"):
            check_agreed(check, key, mine.get(key), [t.get(key) for t in theirs])
        check("peer_seen", mine["peer_seen"], True)
        if mine["round"] is None:
            check("round", None, "present")
        else:
            round_checks(mine["round"], [t["round"] or {} for t in theirs], check)
        for i, session in enumerate(mine["sessions"]):
            if any(len(t["sessions"]) <= i for t in theirs):
                break
            previous = mine["sessions"][i - 1] if i else None
            initial_levels = [t["sessions"][0].get("profile", {}).get("level") for t in theirs] if i else []
            zoning_session_checks(session, [t["sessions"][i] for t in theirs], previous, initial_levels,
                                  check, f"session{i + 1}", relog=i == 3)
        for diff in server_type_differences(mine, theirs, ZONING_STREAMS):
            out.append({**diff, "check": f"{character}.{diff['check']}"})
    return out


def shared_round(zone, world, nm, labels, player, peer):
    """Start at this client's final target. Express combat IDs relative to the observing client."""
    targets = [r for r in zone if r["dir"] == "c2s" and nm(r) in ("OP_TargetMouse", "OP_TargetCommand") and r_entity(r)]
    target = targets[-1] if targets else None
    entity = r_entity(target) if target else None
    # By time, not row order: rows sharing a timestamp are not in causal order (Rust 20261204T102014Z logged the
    # server's OP_MobHealth reply, and its ack of the target, before the target at the same t).
    fight = [r for r in zone if r["t"] >= target["t"]] if target else []
    on = [r["t"] for r in fight if r["dir"] == "c2s" and nm(r) == "OP_AutoAttack" and r["body"].startswith("01")]
    death = next((r for r in fight if on and r["t"] >= on[-1] and r["dir"] == "s2c"
                  and nm(r) == "OP_Death" and r_entity(r) == entity), None)
    out = target_facts(fight, nm, labels)
    out.update(target_id=entity, attack_on=len(on), attack_on_t=on[-1] if on else None, kill_s=None,
               death=bool(death), death_t=None, final_blow=None, death_fields=None, death_set=[], exp_update=None,
               after_death=[], attack_off_s=None, target_clear_s=None, damage={}, animation={}, animation_actions={})
    out.update(camp_facts(world, zone, nm))
    if death:
        d = death["t"]
        body = bytes.fromhex(death["body"])
        killer = int.from_bytes(body[4:8], "little")
        roles = {player: "self", peer: "peer", entity: "target"}
        who = "self" if killer == player else "peer" if killer == peer else f"entity {killer}"
        # The death set is what follows OP_Death within DEATH_SET_S. With two attackers native sends the last swing
        # round in the same tick, before OP_Death (Animation, PlayerStateAdd, TargetHoTT, HPUpdate, Damage; native run
        # 3, 20261204T084505Z): reported as death_tick, not compared. Its order is not stable: native run 5
        # (20261204T092432Z) sent one client's OP_XTargetResponse 32 ms later, after the id-0 OP_DeleteSpawn, so the
        # set is compared as a multiset (compare_shared).
        tick = death_burst(zone, nm, d)
        at = fight.index(death)
        # The client drops its target itself: its OP_TargetMouse to 0 (native 0.18-0.43 s after OP_Death).
        clear = next((r for r in fight if r["dir"] == "c2s" and nm(r) == "OP_TargetMouse" and r["t"] >= d
                      and not r_entity(r)), None)

        # The set ends at that clear: what follows answers it (Rust 20261208T211233Z cleared 84 ms after OP_Death
        # and got OP_TargetHoTT, native's after_death, 8 ms later). Not at any client packet: native 20261205T124414Z
        # sent the late OP_XTargetResponse after the client's OP_ClientUpdate.
        def in_death_window(t):
            return t <= d + DEATH_SET_S and (clear is None or t < clear["t"])

        burst = [r for r in fight[at:] if r["dir"] == "s2c" and in_death_window(r["t"]) and nm(r) not in DEATH_TIMERS]
        out.update(death_t=d, kill_s=round(d - on[-1], 2), final_blow=who, death_fields=format_death(body, entity, who),
                   death_tick=[nm(r) for r in tick[:tick.index(death)]],
                   death_set=[nm(r) for r in burst], death_set_end_t=max(r["t"] for r in burst),
                   death_set_payloads=sorted([nm(r), r.get("body") or ""] for r in burst if nm(r) in ID_FREE_PAYLOADS),
                   exp_update=next((r["body"] for r in burst if nm(r) == "OP_ExpUpdate"), None))
        off = next((r for r in fight if r["dir"] == "c2s" and nm(r) == "OP_AutoAttack" and r["t"] >= d
                    and r["body"].startswith("00")), None)
        out["attack_off_s"] = round(off["t"] - d, 3) if off else None
        out["target_clear_s"] = round(clear["t"] - d, 3) if clear else None
        # OP_HPUpdate is the player's own regeneration tick after the rat hit it (native 20261204T093637Z): a timer.
        out["after_death"] = [nm(r) for r in fight[at:] if r["dir"] == "s2c"
                              and not in_death_window(r["t"]) and r["t"] <= d + 2
                              and nm(r) not in DEATH_TIMERS and nm(r) != "OP_HPUpdate"
                              and not (nm(r) == "OP_DeleteSpawn" and r_entity(r) == entity)]
        # Swings from the target on, not this client's own attack on: the other's first swing can come first (native
        # run 5: Clientcd attacked 95 ms before Clientab, whose first hit killed).
        for r in fight:
            if r["dir"] != "s2c" or r["t"] > d:
                continue
            payload = bytes.fromhex(r.get("body") or "")
            first = roles.get(int.from_bytes(payload[:2], "little"), "other")
            if nm(r) == "OP_Damage" and len(payload) >= 4:
                source = roles.get(int.from_bytes(payload[2:4], "little"), "other")
                counts, key = out["damage"], f"{source}->{first}"
            elif nm(r) == "OP_Animation" and len(payload) >= 3:
                # Animation_Struct (rof2_structs.h:1454): the source and its action, 05 a monk's swing, 08 the rat's
                actions = out["animation_actions"].setdefault(first, [])
                if f"{payload[2]:02x}" not in actions:
                    actions.append(f"{payload[2]:02x}")
                    actions.sort()
                counts, key = out["animation"], first
            else:
                continue
            counts[key] = counts.get(key, 0) + 1
    logout = [r["t"] for r in zone if r["dir"] == "c2s" and nm(r) == "OP_Logout"]
    out["sequence"] = sequence(fight, nm, target, out, logout[-1] if logout else None)
    return out


def mid_entry(first, second, world, clients, nm):
    solo = clients[0]["solo"]
    solo_t = solo["death_t"] if solo else None
    label = clients[0]["shared"]["target"]
    spawn_ops = ("OP_ZoneEntry", "OP_NewSpawn")
    respawn = next((r for r in first if solo_t is not None and r["t"] > solo_t and r["dir"] == "s2c"
                    and nm(r) in spawn_ops and label and clients[0]["spawns"].get(str(spawn_entity(r))) == label), None)

    def request(rows, opcode):
        return next((r["t"] for r in rows if r["dir"] == "c2s" and nm(r) == opcode), None)

    ze, req, ready = (request(second, op) for op in ("OP_ZoneEntry", "OP_ReqClientSpawn", "OP_ClientReady"))
    enter = request(world, "OP_EnterWorld")
    t = respawn["t"] if respawn else None
    reached = None not in (ze, t, ready) and ze < t < ready
    # The entry only: from OP_ZoneEntry to a second after OP_ClientReady, where native flushes what it held back
    # (native run 1, 20261204T083151Z: the respawn's OP_ZoneEntry 20 ms after ClientReady). Later fight packets vary.
    end = ready + MID_ENTRY_AFTER_READY_S if ready is not None else None
    delivered = []
    if respawn and None not in (ze, ready, end):
        entity = spawn_entity(respawn)
        for r in second:
            if r["dir"] != "s2c" or not ze <= r["t"] <= end:
                continue
            if (spawn_entity(r) if nm(r) in spawn_ops else r_entity(r)) == entity:
                delivered.append([nm(r), "before_ready" if r["t"] < ready else "after_ready", round(r["t"] - ready, 2)])
    return dict(respawn_t=t, zone_entry_t=ze, req_client_spawn_t=req, client_ready_t=ready, reached=reached,
                phase=("before_req_client_spawn" if t < req else "after_req_client_spawn") if reached and req is not None else None,
                delivered=delivered, respawn_offset_s=round(t - solo_t, 2) if respawn else None,
                enter_world_offset_s=round(enter - solo_t, 2) if None not in (enter, solo_t) else None)


def signed_bits(word, width):
    sign = 1 << (width - 1)
    return (word & (sign - 1)) - (word & sign)


def server_update_xy(body: bytes):
    """Decode ID, x/y in eighths and raw signed (dx, dy, dz, delta heading, animation).
    Layout from bf50825 common/patches/rof2_structs.h:1625 PlayerPositionUpdateServer_Struct."""
    y, deltas, x, rotation, animation = struct.unpack_from("<5I", body, 4)
    motion = (signed_bits(deltas >> 13, 13), signed_bits(animation >> 10, 13),
              signed_bits(deltas, 13), signed_bits(rotation, 10), signed_bits(animation, 10))
    return int.from_bytes(body[:2], "little"), signed_bits(x, 19) / 8, signed_bits(y >> 12, 19) / 8, motion


def peer_relays(zone, nm, peer):
    """Collect the position (x, y, z) and motion updates sent about this peer; z is the 19-bit field after the delta
    heading (rof2_structs.h:1625)."""
    seen = [(r["t"], bytes.fromhex(r["body"])) for r in zone if r["dir"] == "s2c"
            and nm(r) == "OP_ClientUpdate" and len(r.get("body") or "") >= 48]
    out = []
    for t, body in seen:
        who, x, y, motion = server_update_xy(body)
        if who == peer:
            out.append((t, (x, y, signed_bits(int.from_bytes(body[16:20], "little") >> 10, 19) / 8), motion))
    return out


def standing_resend(zone, peer_zone, nm, relays):
    """Measure resends while the peer stands still (bf50825 zone/client_process.cpp:115 and
    zone/client.cpp BroadcastPositionUpdate; Handle_OP_ClientUpdate relays changes immediately)."""
    ready = next((r["t"] for r in zone if r["dir"] == "c2s" and nm(r) == "OP_ClientReady"), None)
    if ready is None or not peer_zone:
        return []
    end = next((r["t"] for r in peer_zone if r["dir"] == "c2s" and nm(r) == "OP_Logout"), peer_zone[-1]["t"])
    stretches = []
    for r in peer_zone:
        if r["dir"] == "c2s" and nm(r) == "OP_ClientUpdate":
            pos = O.decode_client_update(bytes.fromhex(r["body"]))["position"]
            if not stretches or pos != stretches[-1][1]:
                stretches.append((r["t"], pos))
    windows = []
    for (start, pos), (stop, _) in zip(stretches, stretches[1:] + [(end, None)]):
        lo, hi = max(start, ready), min(stop, end, zone[-1]["t"])
        if hi - lo < 20:
            continue
        seen = [r for r in relays if lo <= r[0] <= hi]
        marks = [lo] + [t for t, _, _ in seen] + [hi]
        late = [(t, xy, m) for t, xy, m in seen if t >= start + 2.5]
        windows.append(dict(max_silence_s=round(max(b - a for a, b in zip(marks, marks[1:])), 4),
                            resend_gaps_s=[round(b[0] - a[0], 4) for a, b in zip(late[1:], late[2:])],
                            motion_zero=all(not any(m) for _, _, m in late),
                            position_within_1=all(math.dist(xyz, pos) <= 1 for _, xyz, _ in late)))
    return windows


def peer_camp(zone, peer_zone, nm, peer):
    """Observe the camper's sit relays and despawn (bf50825 zone/client_packet.cpp:14815,14848
    and zone/mob.cpp:5555). Mask only the two-byte spawn ID."""
    camp = next((r["t"] for r in reversed(peer_zone) if r["dir"] == "c2s" and nm(r) == "OP_Camp"), None)
    logout = next((r["t"] for r in reversed(peer_zone) if r["dir"] == "c2s" and nm(r) == "OP_Logout"), None)
    sit_body = struct.pack("<HHI", peer, 14, 110).hex() if peer is not None else None
    sit = next((r["t"] for r in reversed(peer_zone) if camp is not None and r["t"] <= camp and r["dir"] == "c2s"
                and nm(r) == "OP_SpawnAppearance" and r["body"] == sit_body), None)
    seen = [r for r in zone if r["dir"] == "s2c" and nm(r) in ("OP_SpawnAppearance", "OP_DeleteSpawn")
            and len(r["body"]) >= 4 and int.from_bytes(bytes.fromhex(r["body"][:4]), "little") == peer]
    sits = [r for r in seen if nm(r) == "OP_SpawnAppearance" and sit is not None and logout is not None
            and sit <= r["t"] <= logout]
    deletes = [r for r in seen if nm(r) == "OP_DeleteSpawn" and camp is not None and r["t"] >= camp]
    return dict(sit_relays=[r["body"][4:] for r in sits], sit_relay_s=max((round(r["t"] - sit, 4) for r in sits), default=None),
                deletes=[r["body"][4:] for r in deletes],
                delete_after_logout_s=round(deletes[0]["t"] - logout, 4) if deletes and logout is not None else None)


def peer_position_offset(zone, peer_zone, nm, relays, until):
    """How far the other player's last position this client was sent (before ``until``) is from where the other player
    last said it was: native relays each move (native run 6, 20261204T093637Z: 24 updates), so a client stopping behind
    the other is held where the other really is. Also the number of such updates after this client's ClientReady."""
    ready = next((r["t"] for r in zone if r["dir"] == "c2s" and nm(r) == "OP_ClientReady"), None)
    seen = [(t, xyz[:2]) for t, xyz, _ in relays if t <= until]
    own = [O.decode_client_update(bytes.fromhex(r["body"]))["position"] for r in peer_zone
           if r["dir"] == "c2s" and nm(r) == "OP_ClientUpdate" and r["t"] <= until]
    offset = round(math.dist(seen[-1][1], own[-1][:2]), 2) if seen and own else None
    return dict(peer_position_offset=offset,
                peer_updates_after_ready=sum(1 for t, _ in seen if ready is not None and t > ready))


def shared_facts(transcript, names, characters, fight_cap, roster):
    rows = [json.loads(line) for line in Path(transcript).read_text().splitlines()]
    nm = lambda r: names.get(r["opcode"], r["opcode"])
    clients, zones, worlds, labels = {}, {}, {}, {}
    for c, mine in split(rows, names, characters).items():
        app = [r for r in mine if r.get("layer") == "app"]
        worlds[c] = [r for r in app if r["stream"] == "world"]
        sessions = zone_sessions(mine, ("zone",))
        zone = zones[c] = sessions[0][1] if sessions else []
        player = player_spawn_id(zone, nm)
        labels[c], initial = session_spawns(zone, nm, roster, "zone", player)
        clients[c] = dict(stream_facts(mine, app, nm, STOCK_STREAMS), player=player, zone_sessions=len(sessions),
                          spawns={str(k): v for k, v in labels[c].items()}, entry_spawns=initial,
                          solo=None)
        single_zone_loot(clients[c], sessions, nm, roster, 1 if c == characters[0] else 0)
    mark_peer_visibility(clients, characters)
    first, second = characters
    for c, peer in (characters, characters[::-1]):
        clients[c]["shared"] = shared_round(zones[c], worlds[c], nm, labels[c], clients[c]["player"], clients[peer]["player"])
    death = next((r for r in zones[first] if r["dir"] == "s2c" and nm(r) == "OP_Death"), None)
    if death:
        entity = r_entity(death)
        clients[first]["solo"] = dict(target=labels[first].get(entity, f"entity {entity}"), death_t=death["t"],
                                      death_set=[nm(r) for r in death_burst(zones[first], nm, death["t"])])
    for c, peer in (characters, characters[::-1]):
        mine = clients[c]["shared"]
        until = mine["attack_on_t"] or max((r["t"] for r in zones[c] if r["dir"] == "c2s"), default=0)
        peer_id = clients[peer]["player"]
        relays = peer_relays(zones[c], nm, peer_id)
        mine.update(peer_position_offset(zones[c], zones[peer], nm, relays, until))
        clients[c]["standing_resend"] = standing_resend(zones[c], zones[peer], nm, relays)
        clients[c]["peer_camp"] = peer_camp(zones[c], zones[peer], nm, peer_id)
    a, b = (clients[c]["shared"] for c in characters)
    same = a["target_id"] is not None and a["target_id"] == b["target_id"]
    attacks = [a["attack_on_t"], b["attack_on_t"]]
    shared_kill = same and None not in attacks and all(s["death"] and s["death_t"] >= max(attacks) for s in (a, b))
    within_cap = shared_kill and all(s["death_t"] - max(attacks) <= fight_cap for s in (a, b))
    return dict(characters=list(characters), clients=clients, shared_kill=shared_kill, kill_within_cap=within_cap,
                mid_entry=mid_entry(zones[first], zones[second], worlds[second], [clients[first], clients[second]], nm))


# The death set's experience packets: native sends them to the top damager only (OP_SimpleMessage is its
# "You gain experience" line).
EXP_PACKETS = ("OP_SimpleMessage", "OP_ExpUpdate")
# Death-set packets whose bodies carry no spawn ID, so they compare across servers byte for byte: the rest state, the
# extended-target clear, the id-0 OP_DeleteSpawn and the experience message.
ID_FREE_PAYLOADS = ("OP_RestState", "OP_XTargetResponse", "OP_DeleteSpawn", "OP_SimpleMessage")
CHANCE_TYPES = {"OP_Damage", "OP_SimpleMessage", "OP_AggroMeterUpdate"}


def death_set_without_exp(shared):
    """The death set's packets other than the experience, as a multiset (sorted): their order is not stable."""
    return sorted(op for op in shared["death_set"] if op not in EXP_PACKETS)


def exp_packets(shared):
    return sorted(op for op in shared["death_set"] if op in EXP_PACKETS)


def payloads_without_exp(shared):
    return [p for p in shared.get("death_set_payloads", []) if p[0] not in EXP_PACKETS]


def exp_payloads(shared):
    return [p for p in shared.get("death_set_payloads", []) if p[0] in EXP_PACKETS]


def peer_damage_sent(shared):
    """Whether this client was sent an OP_Damage involving the other player (native: never)."""
    return any("peer" in key for key in shared["damage"])


def compare_shared(run, references):
    differences = loot_differences(run, references=references)
    # One corpse, one fate: both clients were in the zone through the empty corpse's 1 s decay.
    fates = {c["fate"] for v in run["clients"].values() for c in (v.get("loot") or {}).get("corpses", [])
             if c["id"] == (v.get("shared") or {}).get("target_id")}
    if len(fates) > 1:
        differences.append(dict(check="corpse_agreed", run=sorted(fates), native="one fate"))
    if not references:
        return differences

    def check(name, value, expected):
        if value != expected:
            differences.append(dict(check=name, run=value, native=expected))

    mid = run["mid_entry"]
    check("mid_entry.reached", mid["reached"], True)
    check_agreed(check, "mid_entry.phase", mid["phase"], [r["mid_entry"]["phase"] for r in references])

    def deliveries(f):
        # A multiset: native sends the held OP_ZoneEntry and an OP_ClientUpdate in one tick after ClientReady, in
        # either order (native 20261204T100057Z).
        return sorted(row[:2] for row in f["mid_entry"]["delivered"])

    check_agreed(check, "mid_entry.delivered", deliveries(run), [deliveries(r) for r in references])
    every = [v["shared"] for r in references for v in r["clients"].values()]
    # Native gives the experience to the top damager, whoever landed the final blow (bf50825 zone/attack.cpp
    # NPC::Death, GetDamageTopOnHateList): exactly one client gets it.
    gets_exp = lambda s: s["exp_update"] is not None
    check_agreed(check, "experience_recipients", sum(gets_exp(v["shared"]) for v in run["clients"].values()),
                 [sum(gets_exp(v["shared"]) for v in r["clients"].values()) for r in references])
    # Both clients are sent the same OP_Death: one sees the final blow as its own, the other as the other player's.
    blows = lambda f: sorted(str(v["shared"]["final_blow"]) for v in f["clients"].values())
    check_agreed(check, "final_blows", blows(run), [blows(r) for r in references])
    for c in run["characters"]:
        mine = run["clients"][c]
        shared = mine["shared"]

        def client_check(name, value, expected):
            check(f"{c}.{name}", value, expected)

        theirs = [r["clients"][c] for r in references]
        if theirs:
            spawn_checks(mine, theirs, client_check)
            # Server types against every reference client: which combat packets a client gets follows the rolls
            # (native run 3: Clientcd's only hit was the killing blow, so it got no OP_Damage, and no experience).
            # Whether a client gets OP_Damage, OP_SimpleMessage or OP_AggroMeterUpdate at all follows the rolls and its
            # role (native run 3's Clientcd got none), and the role checks below cover them: not required as missing.
            pooled = [v for r in references for v in r["clients"].values()]
            for diff in server_type_differences(mine, pooled, STOCK_STREAMS):
                run_types = diff["run"]
                if diff["check"].endswith("_missing"):
                    run_types = [t for t in run_types if t not in CHANCE_TYPES]
                if run_types:
                    client_check(diff["check"], run_types, diff["native"])
            for key in ("login_disconnects_answered", "world_disconnects_answered"):
                check_agreed(client_check, key, mine[key], [v[key] for v in theirs])
        client_check("peer_seen", mine["peer_seen"], True)
        peer = mine["peer_camp"]
        for key in ("sit_relays", "deletes"):
            check_agreed(client_check, "peer_camp." + key, peer[key], [v["peer_camp"][key] for v in theirs])
        if peer["sit_relays"]:
            client_check("peer_camp.sit_relay_s", peer["sit_relay_s"] <= 0.5, True)
        if peer["deletes"]:
            delay = peer["delete_after_logout_s"]
            client_check("peer_camp.delete_after_logout_s", delay is not None and 0 <= delay <= 0.5, True)
        windows = mine["standing_resend"]
        client_check("standing_resend.windows", bool(windows), True)
        client_check("standing_resend.max_silence_s", all(w["max_silence_s"] <= 10.3 for w in windows), True)
        client_check("standing_resend.resend_gaps_s", all(9.9 <= gap <= 10.2 for w in windows
                                                          for gap in w["resend_gaps_s"]), True)
        for key in ("motion_zero", "position_within_1"):
            client_check("standing_resend." + key, all(w[key] for w in windows), True)
        client_check("kill_within_cap", run["kill_within_cap"], True)
        camp, back = shared.get("camp_to_logout_s"), shared.get("return_s")
        client_check("camp_to_logout_29.5_30.5s", camp is not None and CAMP_TO_LOGOUT[0] <= camp <= CAMP_TO_LOGOUT[1], True)
        client_check("character_select_within_2s", back is not None and back <= RETURN_S, True)
        # Every client, whatever its role: both swung, so both are on the NPC's hate list and get the same death set
        # apart from the experience packets (native runs 2-4).
        for key, value in (("target", None), ("target_answered", None), ("attack_on", None), ("death", None),
                           ("death_set_without_exp", death_set_without_exp), ("after_death", None),
                           ("logout_set", None), ("peer_damage_sent", peer_damage_sent),
                           ("death_set_payloads_without_exp", payloads_without_exp),
                           # what the other player's swings looked like: its animation actions (native: 05)
                           ("peer_animation_actions", lambda v: v.get("animation_actions", {}).get("peer", []))):
            get = value or (lambda v, key=key: v.get(key))
            check_agreed(client_check, key, get(shared), [get(v) for v in every])
        # The other player where it is: its last relayed position within a unit of its own (native: 0.0-0.1).
        check_agreed(client_check, "peer_position_current",
                     shared.get("peer_position_offset") is not None and shared["peer_position_offset"] <= 1.0,
                     [v.get("peer_position_offset") is not None and v["peer_position_offset"] <= 1.0 for v in every])
        if all(v.get("target_clear_s") is not None for v in every):
            clear = shared.get("target_clear_s")
            client_check("target_clear_within_1s", clear is not None and clear <= ATTACK_OFF_S, True)
        if all(v["attack_off_s"] is not None for v in every):
            off = shared["attack_off_s"]
            client_check("attack_off_within_1s", off is not None and off <= ATTACK_OFF_S, True)
        # The final blow: the death's fields and the sequence name the killer as self or peer.
        role = shared["final_blow"]
        blow = [v for v in every if v["final_blow"] == role]
        if not blow:
            client_check("final_blow_pool", role, "no reference with this role")
        for key in ("death_fields", "sequence") if blow else ():
            check_agreed(client_check, key, shared.get(key), [v.get(key) for v in blow])
        # The experience: its packets in the death set against references with the same role. The ExpUpdate body
        # carries the character's total, so Clientab's includes its solo kill (native: 0x75 after two kills, 0x3a
        # after one): it is compared with the same character's references that got the experience, when there are any.
        exp = [v for v in every if gets_exp(v) == gets_exp(shared)]
        if not exp:
            client_check("experience_pool", gets_exp(shared), "no reference with this role")
        else:
            for key, get in (("exp_packets", exp_packets), ("exp_payloads", exp_payloads)):
                check_agreed(client_check, key, get(shared), [get(v) for v in exp])
        same = [v["shared"]["exp_update"] for v in theirs if gets_exp(v["shared"]) == gets_exp(shared)]
        if same:
            check_agreed(client_check, "exp_update", shared["exp_update"], same)
    return differences
