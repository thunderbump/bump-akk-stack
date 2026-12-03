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
import struct
from pathlib import Path

import observer as O
from fixture import HILLS_ZONE_NAME

CAMP_TO_LOGOUT = (29.5, 30.5)  # native 29.99-30.09 s (the client's 30 s countdown)
TARGET_REPLY_S = 1.0  # native answered in 16-38 ms
ATTACK_OFF_S = 1.0  # native 47-191 ms after OP_Death
RETURN_S = 2.0  # OP_WorldClientReady after OP_Logout: native 0.69-0.81 s
LOGOUT_SET_S = 0.1  # native's set followed OP_Logout within 37 ms
DISCONNECT_REPLY_S = 0.1  # native answers a client's session_disconnect within 15 ms
# Server packets sent on a timer, whose presence depends on how long the session lasted (native's stamina tick
# appeared in one of the handed-off native runs and none of the 2026-12-02 references): reported, not checked.
TIMER_TYPES = {"OP_Stamina"}
DEATH_SET_S = 0.1  # the death set's closing OP_DeleteSpawn (id 0) may follow OP_Death in its own packet
RELOG_XY = 1.0  # the log-back-in round starts within a unit of where the camp left the client
ZONE_CHANGE_REPLY_S = 1.0  # native answered OP_ZoneChange in 7-33 ms (central-5xob native runs 1-3)
ZONE_X_KEPT = 1.0  # a zone point that keeps x: native's arrival x is the crossing x on the 1/8 grid
STOCK_STREAMS = ("login", "world", "zone")
ZONING_STREAMS = (*STOCK_STREAMS, HILLS_ZONE_NAME)
ZONING_PATH = ["zone", HILLS_ZONE_NAME, "zone"]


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
    out = stream_facts(rows, app, nm, STOCK_STREAMS)
    # One round per zone session that camped, in time order: the play, then the log-back-in round (central-expg).
    ports = []
    for r in app:
        if r["stream"] == "zone" and r["dir"] == "c2s" and nm(r) == "OP_Camp" and r["client"] not in ports:
            ports.append(r["client"])
    out["rounds"] = [round_facts(app, port, nm, fight_cap) for port in ports]
    # Log back in where the camp left off: the client's first position in a round against its last in the one before.
    out["relog_xy_offsets"] = [math.dist(a["last_position"][:2], b["first_position"][:2])  # unrounded: the gate
                               for a, b in zip(out["rounds"], out["rounds"][1:])
                               if a.get("last_position") and b.get("first_position")]
    return out


def stream_facts(rows: list[dict], app: list[dict], nm, streams: tuple[str, ...]) -> dict:
    # Rows without a checked CRC are the seed client's leftovers.
    out = {"server_types": {s: sorted({nm(r) for r in app if r["stream"] == s and r["dir"] == "s2c"
                                     and r.get("crc") is not None}) for s in streams}}
    # Native answers a client's session_disconnect with its own (twice) on login and world.
    session = [r for r in rows if r.get("layer") == "session" and r.get("kind") == "session_disconnect"]
    for stream in ("login", "world"):
        asked = [r for r in session if r["stream"] == stream and r["dir"] == "c2s"]
        out[f"{stream}_disconnects_answered"] = all(
            any(a["stream"] == stream and a["dir"] == "s2c" and a["client"] == r["client"]
                and 0 <= a["t"] - r["t"] <= DISCONNECT_REPLY_S for a in session) for r in asked)
    return out


def round_facts(app: list[dict], port: int, nm, fight_cap: float) -> dict:
    """One zone session that camped: its target, attack, kill, attack off, camp and logout, and the return."""
    out = {"zone_session": port}
    zone = [r for r in app if r["stream"] == "zone" and r["client"] == port]
    c2s = lambda n: [r for r in zone if r["dir"] == "c2s" and nm(r) == n]
    s2c = lambda n: [r for r in zone if r["dir"] == "s2c" and nm(r) == n]
    body = lambda r: bytes.fromhex(r.get("body") or "")

    targets = [r for r in zone if r["dir"] == "c2s" and nm(r) in ("OP_TargetMouse", "OP_TargetCommand")
               and body(r)[:4] != bytes(4)]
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
            burst = [r for r in zone if r["dir"] == "s2c" and abs(r["t"] - d) < 0.005 and nm(r) != "OP_ClientUpdate"]
            # The set ends with OP_DeleteSpawn for id 0, which native sometimes sends in a packet of its own
            # (32 ms later in a 2026-12-02 native relog run).
            if not any(nm(r) == "OP_DeleteSpawn" and body(r)[:4] == bytes(4) for r in burst):
                burst += [r for r in s2c("OP_DeleteSpawn") if d < r["t"] <= d + DEATH_SET_S and body(r)[:4] == bytes(4)][:1]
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
    logout = c2s("OP_Logout")
    out.update(camp_facts(app, zone, nm))
    out["sequence"] = sequence(zone, nm, target, out, logout[-1]["t"] if logout else None)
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


def sequence(zone: list[dict], nm, target, out: dict, logout_t) -> list[str]:
    """The required events from the final target to the logout, in time order, with the client's payloads:
    the target (and native's health reply), every OP_AutoAttack, the death set, OP_Camp and OP_Logout (and
    native's logout set)."""
    if target is None:
        return []
    # The target by the name the server spawned it under: native's hold logs its seed client in first, which takes
    # spawn ID 76, so every later ID (the stock client, a respawned rat) is one higher on native than on the Rust
    # server. The whole 4-byte ID must name a spawn; anything else stays a raw ID.
    entity = r_entity(target)
    who = spawn_names(zone, nm).get(entity, f"entity {entity}")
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
                       f"s2c death set {death_fields(zone, nm, deaths[0], entity)}"))
    if out.get("logout_set") and logout_t is not None:
        events.append((logout_t + LOGOUT_SET_S / 2, "s2c logout set"))
    return [name for _, name in sorted(events, key=lambda e: e[0])]


def spawn_names(zone: list[dict], nm) -> dict[int, str]:
    """Spawn ID -> name from the server's spawn packets (OP_ZoneEntry, OP_NewSpawn: the name, NUL, then the u32 ID)."""
    out = {}
    for r in zone:
        if r["dir"] == "s2c" and nm(r) in ("OP_ZoneEntry", "OP_NewSpawn"):
            body = bytes.fromhex(r.get("body") or "")
            end = body.find(b"\0")
            if end > 0 and len(body) >= end + 5:
                out[int.from_bytes(body[end + 1:end + 5], "little")] = body[:end].decode("latin-1")
    return out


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


def compare(run: dict, references: list[dict], rounds: int = 1) -> list[dict]:
    """Differences between a run's facts and every reference's first ``rounds`` rounds (1, or 2 with stock-run
    --relog), as {check, run, native} rows. Round 2's checks are named ``round2.<check>``. References may play more
    rounds than the run; each must play at least ``rounds``."""
    out = []

    def check(name, value, expected):
        if value != expected:
            out.append({"check": name, "run": value, "native": expected})

    references = [dict(r, rounds=r["rounds"][:rounds]) for r in references if len(r.get("rounds", [])) >= rounds]
    if not references:
        return [{"check": "references", "run": f"{rounds} rounds asked", "native": "no reference plays them"}]
    check("rounds", len(run.get("rounds", [])), rounds)
    if not run.get("rounds"):
        return out + [{"check": "zone_session_with_camp", "run": None, "native": "present"}]
    for key in ("login_disconnects_answered", "world_disconnects_answered"):
        ok, value = agreed([r.get(key) for r in references])
        if ok:
            check(key, run.get(key), value)
    for i, mine in enumerate(run["rounds"]):
        theirs = [r["rounds"][i] for r in references if len(r.get("rounds", [])) > i]
        if not theirs:
            continue
        name = (lambda c: c) if i == 0 else (lambda c, n=i + 1: f"round{n}.{c}")
        for key in ("sequence", "target_answered", "attack_on", "death", "death_set", "exp_update", "logout_set"):
            ok, value = agreed([t.get(key) for t in theirs])
            if ok:  # only what every reference agrees on is checked exactly
                check(name(key), mine.get(key), value)
        check(name("kill_within_cap"), mine.get("kill_within_cap"), True)
        off = mine.get("attack_off_s")
        check(name("attack_off_within_1s"), off is not None and off <= ATTACK_OFF_S, True)
        camp = mine.get("camp_to_logout_s")
        check(name("camp_to_logout_29.5_30.5s"), camp is not None and CAMP_TO_LOGOUT[0] <= camp <= CAMP_TO_LOGOUT[1],
              True)
        back = mine.get("return_s")
        check(name("character_select_within_2s"), back is not None and back <= RETURN_S, True)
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


def zoning_session(zone: list[dict], stream: str, port: int, nm) -> dict:
    changes = [r for r in zone if nm(r) == "OP_ZoneChange"]
    request = next((r for r in reversed(changes) if r["dir"] == "c2s"), None)
    reply = next((r for r in changes if r["dir"] == "s2c" and request and r["t"] >= request["t"]), None)
    updates = [O.decode_client_update(bytes.fromhex(r["body"]))["position"]
               for r in zone if r["dir"] == "c2s" and nm(r) == "OP_ClientUpdate"]
    return {
        "stream": stream, "client": port,
        "zone_change": zone_change(request) if request else None,
        "zone_change_reply": zone_change(reply) if reply else None,
        "zone_change_reply_s": round(reply["t"] - request["t"], 4) if reply else None,
        "first_position": updates[0] if updates else None,
        "last_position": updates[-1] if updates else None,
        **target_facts(zone, nm, spawn_names(zone, nm)),
        "camped": any(r["dir"] == "c2s" and nm(r) == "OP_Camp" for r in zone),
    }


def zoning_facts(transcript: Path, names: dict[str, str]) -> dict:
    """Trace the zone sessions and transfers, then the camp on the final session."""
    rows = [json.loads(line) for line in Path(transcript).read_text().splitlines()]
    nm = lambda r: names.get(r["opcode"], r["opcode"])
    app = [r for r in rows if r.get("layer") == "app"]
    out = stream_facts(rows, app, nm, ZONING_STREAMS)
    sessions = []
    active = {}
    for row in rows:
        stream = row.get("stream")
        if stream not in ("zone", HILLS_ZONE_NAME):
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
    out["sessions"] = [zoning_session(zone, stream, port, nm) for (stream, port), zone in sessions]
    out["path"] = [s["stream"] for s in out["sessions"]]
    if sessions:
        out["sessions"][-1].update(camp_facts(app, sessions[-1][1], nm))
    return out


def compare_zoning(run: dict, references: list[dict]) -> list[dict]:
    """Compare the outbound, Hills and return sessions with native zoning references."""
    if not references:
        return [{"check": "references", "run": "zoning", "native": "no zoning reference"}]
    out = []

    def check(name, value, expected):
        if value != expected:
            out.append({"check": name, "run": value, "native": expected})

    def exact(name, value, values):
        ok, expected = agreed(values)
        if ok:
            check(name, value, expected)

    for key in ("path", "login_disconnects_answered", "world_disconnects_answered"):
        exact(key, run.get(key), [r.get(key) for r in references])
    for i, mine in enumerate(run["sessions"], 1):
        if any(len(r["sessions"]) < i for r in references):
            break
        theirs = [r["sessions"][i - 1] for r in references]
        prefix = f"session{i}"
        for key in ("target", "target_answered", "camped"):
            exact(f"{prefix}.{key}", mine.get(key), [s.get(key) for s in theirs])
        exact(f"{prefix}.zone_change.zone_id", (mine.get("zone_change") or {}).get("zone_id"),
              [(s.get("zone_change") or {}).get("zone_id") for s in theirs])
        # The server's reply in full (native: the destination zone, success 1, no position).
        exact(f"{prefix}.zone_change_reply", mine.get("zone_change_reply"), [s.get("zone_change_reply") for s in theirs])
        if mine.get("zone_change"):
            reply = mine.get("zone_change_reply_s")
            check(f"{prefix}.zone_change_reply_within_1s", reply is not None and reply <= ZONE_CHANGE_REPLY_S, True)
        # Where the session starts: the start pose, then each zone point's y and z exactly where native agrees.
        first = mine.get("first_position") or []
        exact(f"{prefix}.first_position_yz", first[1:], [(s.get("first_position") or [])[1:] for s in theirs])
        if i == 1:
            exact(f"{prefix}.first_position_x", first[:1], [(s.get("first_position") or [])[:1] for s in theirs])
        else:  # the zone points keep x: the session starts where the client crossed the line before it
            last = run["sessions"][i - 2].get("last_position") or []
            check(f"{prefix}.x_kept_within_1", bool(first and last) and abs(first[0] - last[0]) <= ZONE_X_KEPT, True)
    last = (run["sessions"] or [{}])[-1]
    exact("logout_set", last.get("logout_set"), [(r["sessions"] or [{}])[-1].get("logout_set") for r in references])
    camp = last.get("camp_to_logout_s")
    check("camp_to_logout_29.5_30.5s", camp is not None and CAMP_TO_LOGOUT[0] <= camp <= CAMP_TO_LOGOUT[1], True)
    back = last.get("return_s")
    check("character_select_within_2s", back is not None and back <= RETURN_S, True)
    return out + server_type_differences(run, references, ZONING_STREAMS)


# ---- two clients (central-enys) ------------------------------------------------------------------------------------
# A two-client stock-run: the first client enters the zone, then the second logs in (session.sh waits for the first's
# zone entry before it launches); both target an NPC with F8 while both are in the zone, then both exit. Each client's
# rows are split out of the one hold transcript (``split``) and compared with the same client's rows in two-client
# native references (``compare_two``).

def split(rows: list[dict], names: dict[str, str], characters: list[str]) -> dict[str, list[dict]]:
    """Each client's rows, by session (stream and client port). A zone session belongs to the character its
    OP_ZoneEntry names. Login and world sessions carry no name in the clear, so they go by time: those that start
    before the first client's first zone session are its own, the rest the second's (the second launches only after
    the first is in the zone). Sessions without a checked CRC are the native seed clients' leftovers: in neither.
    Each session ends at its client's last packet (Brian, 2026-12-03): what the server sends after that went to a
    client that had exited, such as native's world-shutdown kick (OP_GMKick, OP_SimpleMessage) at the hold's stop."""
    nm = lambda r: names.get(r.get("opcode"), r.get("opcode"))
    sessions: dict[tuple, list[dict]] = {}
    for r in rows:
        if r.get("layer") in ("app", "session") and "stream" in r:
            sessions.setdefault((r["stream"], r["client"]), []).append(r)
    owner = {}
    for key, rs in sessions.items():
        if key[0] != "zone" or not any(r.get("crc") is not None for r in rs):
            continue
        for r in rs:
            if r.get("layer") == "app" and r["dir"] == "c2s" and nm(r) == "OP_ZoneEntry":
                name = bytes.fromhex(r.get("body") or "")[4:].split(b"\0")[0].decode("latin-1")
                if name in characters:
                    owner[key] = name
                break
    first_zone = [rs[0]["t"] for key, rs in sessions.items() if owner.get(key) == characters[0]]
    t1 = min(first_zone) if first_zone else float("inf")
    for key, rs in sessions.items():
        if key[0] != "zone" and any(r.get("crc") is not None for r in rs):
            owner[key] = characters[0] if rs[0]["t"] < t1 else characters[1]
    end = {key: max((r["t"] for r in rs if r["dir"] == "c2s"), default=float("-inf")) for key, rs in sessions.items()}
    return {c: [r for r in rows if r.get("layer") in ("app", "session") and "stream" in r
                and owner.get((r["stream"], r["client"])) == c and r["t"] <= end[(r["stream"], r["client"])]]
            for c in characters}


def client_facts(rows: list[dict], names: dict[str, str]) -> dict:
    """One client's zone session in a two-client run: its own spawn ID, every spawn it was sent, its target
    (by the name the server spawned it under) and native's health reply, and the server types per stream."""
    nm = lambda r: names.get(r["opcode"], r["opcode"])
    app = [r for r in rows if r.get("layer") == "app"]
    zone = [r for r in app if r["stream"] == "zone"]
    body = lambda r: bytes.fromhex(r.get("body") or "")
    out = {"server_types": {s: sorted({nm(r) for r in app if r["stream"] == s and r["dir"] == "s2c"
                                    and r.get("crc") is not None})
                            for s in ("login", "world", "zone")},
           "zone_sessions": len({r["client"] for r in zone})}
    own = {O.decode_client_update(body(r))["entity"] for r in zone if r["dir"] == "c2s" and nm(r) == "OP_ClientUpdate"}
    out["player"] = own.pop() if len(own) == 1 else None
    spawns = spawn_names(zone, nm)
    out["spawns"] = {str(k): v for k, v in sorted(spawns.items())}
    out.update(target_facts(zone, nm, spawns))
    return out


def target_facts(zone: list[dict], nm, spawns: dict[int, str]) -> dict:
    body = lambda r: bytes.fromhex(r.get("body") or "")
    targets = [r for r in zone if r["dir"] == "c2s" and nm(r) in ("OP_TargetMouse", "OP_TargetCommand")
               and body(r)[:4] != bytes(4)]
    target = targets[-1] if targets else None
    entity = r_entity(target) if target else None
    answered = bool(target) and any(
        nm(r) == "OP_MobHealth" and r["dir"] == "s2c" and target["t"] <= r["t"] <= target["t"] + TARGET_REPLY_S
        and int.from_bytes(body(r)[:2], "little") == entity for r in zone)
    return {"target": spawns.get(entity, f"entity {entity}") if target else None, "target_answered": answered}


def two_facts(transcript: Path, names: dict[str, str], characters: list[str]) -> dict:
    """Both clients' facts, and whether each was sent the other's spawn under the ID the other's own
    OP_ClientUpdates carry (so the spawn is the live client, not a stale one)."""
    rows = [json.loads(line) for line in Path(transcript).read_text().splitlines()]
    clients = {c: client_facts(rs, names) for c, rs in split(rows, names, characters).items()}
    for me, peer in (characters, characters[::-1]):
        ids = [int(k) for k, v in clients[me]["spawns"].items() if v == peer]
        clients[me]["peer_spawn_ids"] = ids
        clients[me]["peer_seen"] = clients[peer]["player"] is not None and clients[peer]["player"] in ids
    return {"characters": list(characters), "clients": clients}


def compare_two(run: dict, references: list[dict]) -> list[dict]:
    """Differences between a two-client run and two-client native references, per client (``CHARACTER.check``):
    one zone session; the other player's spawn seen as the live client; the target's name and native's health reply
    where every reference agrees; and the server packet types per stream as in ``compare``."""
    if not references:
        return [{"check": "references", "run": "two clients", "native": "no two-client reference"}]
    out = []
    for c in run["characters"]:
        mine = run["clients"][c]
        theirs = [r["clients"][c] for r in references]

        def check(name, value, expected):
            if value != expected:
                out.append({"check": f"{c}.{name}", "run": value, "native": expected})

        check("zone_sessions", mine["zone_sessions"], 1)
        check("peer_seen", mine["peer_seen"], True)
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
