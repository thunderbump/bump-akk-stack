"""The scripted stock-client session against native (central-35hv), from sealed-hold transcripts.

``facts`` reads one transcript: the zone session that sent OP_Camp, its target, attack, kill, attack off,
camp and logout, the return to world, and movement samples. ``compare`` checks a run's facts against one or
more native reference runs under the rules agreed on 2026-12-02 (native runs 1-3):

- exact: the order of the required events from the target to the logout, with the client's payloads
  (``sequence``); the target is answered with OP_MobHealth; one OP_AutoAttack on; the death set and the logout set
  (opcodes, in order); attack off after the kill; the camp-to-logout interval; the return to character select;
  the client's login and world session_disconnects answered.
- a death within the fight cap, not a hit count (native's hits are random).
- movement and the corpse's lifetime are reported, not checked: movement depends on the client's frame
  timing, and an empty corpse decays after 1 s while one with loot stays (zone/corpse.cpp:172-173).

It also lists the server packet types every reference sent and the run did not, and the reverse, per stream,
except timer-driven types (``TIMER_TYPES``).
"""
import json
import math
import re
import statistics
from pathlib import Path

import observer as O

CAMP_TO_LOGOUT = (29.5, 30.5)  # native 29.99-30.09 s (the client's 30 s countdown)
TARGET_REPLY_S = 1.0  # native answered in 16-38 ms
ATTACK_OFF_S = 1.0  # native 47-191 ms after OP_Death
RETURN_S = 2.0  # OP_WorldClientReady after OP_Logout: native 0.69-0.81 s
LOGOUT_SET_S = 0.1  # native's set followed OP_Logout within 37 ms
DISCONNECT_REPLY_S = 0.1  # native answers a client's session_disconnect within 15 ms
# Server packets sent on a timer, whose presence depends on how long the session lasted (native's stamina tick
# appeared in one of the handed-off native runs and none of the 2026-12-02 references): reported, not checked.
TIMER_TYPES = {"OP_Stamina"}


def opcode_names(path: Path) -> dict[str, str]:
    """``0xabcd -> OP_Name`` from an EQEmu opcode patch file; the first name for a value wins."""
    names = {}
    for line in Path(path).read_text().splitlines():
        match = re.match(r"\s*(OP_\w+)\s*=\s*0x([0-9a-fA-F]+)", line)
        if match and int(match.group(2), 16):
            names.setdefault(f"0x{int(match.group(2), 16):04x}", match.group(1))
    return names


def facts(transcript: Path, names: dict[str, str], fight_cap: float) -> dict:
    rows = [json.loads(line) for line in Path(transcript).read_text().splitlines()]
    nm = lambda r: names.get(r["opcode"], r["opcode"])
    app = [r for r in rows if r.get("layer") == "app"]
    out = {"server_types": {}}
    for stream in ("login", "world", "zone"):
        # Rows without a checked CRC are the seed client's leftovers, not the stock client's.
        out["server_types"][stream] = sorted({nm(r) for r in app if r["stream"] == stream and r["dir"] == "s2c"
                                              and r.get("crc") is not None})
    # Native answers a client's session_disconnect with its own (twice) on login and world.
    session = [r for r in rows if r.get("layer") == "session" and r.get("kind") == "session_disconnect"]
    for stream in ("login", "world"):
        asked = [r for r in session if r["stream"] == stream and r["dir"] == "c2s"]
        out[f"{stream}_disconnects_answered"] = all(
            any(a["stream"] == stream and a["dir"] == "s2c" and a["client"] == r["client"]
                and 0 <= a["t"] - r["t"] <= DISCONNECT_REPLY_S for a in session) for r in asked)
    camps = [r for r in app if r["stream"] == "zone" and r["dir"] == "c2s" and nm(r) == "OP_Camp"]
    if not camps:
        out["zone_session"] = None
        return out
    port = camps[-1]["client"]
    out["zone_session"] = port
    zone = [r for r in app if r["stream"] == "zone" and r["client"] == port]
    c2s = lambda n: [r for r in zone if r["dir"] == "c2s" and nm(r) == n]
    s2c = lambda n: [r for r in zone if r["dir"] == "s2c" and nm(r) == n]
    body = lambda r: bytes.fromhex(r.get("body") or "")

    targets = [r for r in c2s("OP_TargetMouse") if body(r)[:4] != bytes(4)]
    target = targets[-1] if targets else None
    out["target"] = body(target)[:4].hex() if target else None
    entity = int.from_bytes(body(target)[:2], "little") if target else None
    if target:
        replies = [r for r in s2c("OP_MobHealth") if target["t"] <= r["t"] <= target["t"] + TARGET_REPLY_S
                   and int.from_bytes(body(r)[:2], "little") == entity]
        out["target_answered"] = bool(replies)
    on = [r for r in c2s("OP_AutoAttack") if body(r)[:1] == b"\x01"]
    out["attack_on"] = len(on)
    if on and entity is not None:
        start = on[-1]["t"]
        deaths = [r for r in s2c("OP_Death") if int.from_bytes(body(r)[:2], "little") == entity and r["t"] >= start]
        gone = [r for r in s2c("OP_DeleteSpawn") if int.from_bytes(body(r)[:2], "little") == entity and r["t"] >= start]
        out["death"] = bool(deaths)
        end = deaths[0]["t"] if deaths else (gone[0]["t"] if gone else None)
        out["kill_s"] = round(end - start, 2) if end is not None else None
        out["kill_within_cap"] = end is not None and end - start <= fight_cap
        if deaths:
            d = deaths[0]["t"]
            out["death_set"] = [nm(r) for r in zone if r["dir"] == "s2c" and abs(r["t"] - d) < 0.005
                                and nm(r) != "OP_ClientUpdate"]
            corpse = [r for r in s2c("OP_DeleteSpawn") if d + 0.01 < r["t"] < d + 5]
            out["corpse_removed_s"] = round(corpse[0]["t"] - d, 2) if corpse else None
        else:
            out["death_set"] = []
        if end is not None:
            dmg = [body(r) for r in s2c("OP_Damage") if start <= r["t"] <= end + 0.005]
            out["hits_on_target"] = sum(1 for b in dmg if int.from_bytes(b[0:2], "little") == entity)
            out["hits_by_target"] = sum(1 for b in dmg if int.from_bytes(b[2:4], "little") == entity)
            off = [r for r in c2s("OP_AutoAttack") if body(r)[:1] == b"\x00" and r["t"] >= end]
            out["attack_off_s"] = round(off[0]["t"] - end, 3) if off else None
    camp, logout = c2s("OP_Camp"), c2s("OP_Logout")
    if logout:
        lo = logout[-1]["t"]
        out["camp_to_logout_s"] = round(lo - camp[-1]["t"], 2)
        out["logout_set"] = [nm(r) for r in zone if r["dir"] == "s2c" and lo <= r["t"] <= lo + LOGOUT_SET_S
                             and nm(r) != "OP_ClientUpdate"]
        ready = [r for r in app if r["stream"] == "world" and r["dir"] == "c2s" and nm(r) == "OP_WorldClientReady"
                 and r["t"] > lo]
        out["return_s"] = round(ready[0]["t"] - lo, 3) if ready else None
    out["sequence"] = sequence(zone, nm, target, out, logout[-1]["t"] if logout else None)
    out["movement"] = movement([O.decode_client_update(body(r)) | {"t": r["t"]} for r in c2s("OP_ClientUpdate")])
    return out


def sequence(zone: list[dict], nm, target, out: dict, logout_t) -> list[str]:
    """The required events from the final target to the logout, in time order, with the client's payloads:
    the target (and native's health reply), every OP_AutoAttack, the death set, OP_Camp and OP_Logout (and
    native's logout set)."""
    if target is None:
        return []
    events = [(target["t"], f"c2s OP_TargetMouse {target['body']}")]
    entity = int.from_bytes(bytes.fromhex(target["body"])[:2], "little")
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
        events.append((deaths[0]["t"], f"s2c death set {death_fields(zone, nm, deaths[0], entity)}"))
    if out.get("logout_set") and logout_t is not None:
        events.append((logout_t + LOGOUT_SET_S / 2, "s2c logout set"))
    return [name for _, name in sorted(events, key=lambda e: e[0])]


def death_fields(zone: list[dict], nm, death: dict, entity: int) -> str:
    """OP_Death's content (bf50825 Death_Struct, 32 bytes): the dead spawn and the killer as roles (the killer must be
    the one entity the client's own OP_ClientUpdates name), since spawn IDs differ between servers, then every other field exactly except the damage (offset 24), which is the roll."""
    body = bytes.fromhex(death["body"])
    killer = int.from_bytes(body[4:8], "little")
    # The player's own spawn ID, from the stock client's OP_ClientUpdates (not from the server's reply packets).
    player = {O.decode_client_update(bytes.fromhex(r["body"]))["entity"] for r in zone
              if r["dir"] == "c2s" and nm(r) == "OP_ClientUpdate"}
    who = "player" if len(player) == 1 and killer in player else f"entity {killer}"
    return f"(target killed by {who}; {(body[8:24] + body[28:]).hex()})"


def movement(updates: list[dict]) -> dict:
    """The client's own sampling: update-sequence rate while moving, and each stop's first packet."""
    size = lambda u: math.hypot(*u["delta"][:2])
    rates = [(b["update_sequence"] - a["update_sequence"]) / (b["t"] - a["t"])
             for a, b in zip(updates, updates[1:]) if a["animation"] and b["animation"] and b["t"] > a["t"]]
    stops = [round(size(a) / size(p), 3) for p, a in zip(updates, updates[1:])
             if p["animation"] and not a["animation"] and size(p)]
    return {"sequence_per_s_moving": round(statistics.median(rates), 1) if rates else None, "stop_ratios": stops}


def compare(run: dict, references: list[dict]) -> list[dict]:
    """Differences between a run's facts and every reference's, as {check, run, native} rows."""
    out = []

    def check(name, value, expected):
        if value != expected:
            out.append({"check": name, "run": value, "native": expected})

    if run.get("zone_session") is None:
        return [{"check": "zone_session_with_camp", "run": None, "native": "present"}]
    ref = references[0]
    for key in ("sequence", "target_answered", "attack_on", "death", "death_set", "logout_set",
                "login_disconnects_answered", "world_disconnects_answered"):
        values = {json.dumps(r.get(key)) for r in references}
        if len(values) == 1:  # only what every reference agrees on is checked exactly
            check(key, run.get(key), ref.get(key))
    check("kill_within_cap", run.get("kill_within_cap"), True)
    off = run.get("attack_off_s")
    check("attack_off_within_1s", off is not None and off <= ATTACK_OFF_S, True)
    camp = run.get("camp_to_logout_s")
    check("camp_to_logout_29.5_30.5s", camp is not None and CAMP_TO_LOGOUT[0] <= camp <= CAMP_TO_LOGOUT[1], True)
    back = run.get("return_s")
    check("character_select_within_2s", back is not None and back <= RETURN_S, True)
    for stream in ("login", "world", "zone"):
        every = set.intersection(*[set(r["server_types"][stream]) for r in references])
        anyone = set.union(*[set(r["server_types"][stream]) for r in references])
        every, anyone = every - TIMER_TYPES, anyone | TIMER_TYPES
        mine = set(run["server_types"][stream])
        if every - mine:
            out.append({"check": f"{stream}_server_types_missing", "run": sorted(every - mine), "native": "sent"})
        if mine - anyone:
            out.append({"check": f"{stream}_server_types_extra", "run": sorted(mine - anyone), "native": "not sent"})
    return out
