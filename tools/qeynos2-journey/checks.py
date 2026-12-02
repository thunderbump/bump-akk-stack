"""Pure assertions for the Qeynos2 journey. No clock, no processes, no sockets."""

from __future__ import annotations

import math
import struct


class CheckFailed(AssertionError):
    """A journey expectation did not hold."""


def require(condition, message: str) -> None:
    if not condition:
        raise CheckFailed(message)


def forward(previous: int, current: int) -> bool:
    """True when a u16 sequence moved forward by less than half the space."""
    return 0 < ((current - previous) & 0xFFFF) < 0x8000


def ordered_movement(lines, attempt: str, start_xyz) -> tuple[list, object]:
    """Check the server's moved/stopped gameplay lines for one attempt.

    Requires one or more ``moved`` samples followed by exactly one ``stopped``
    sample, all on ``attempt``. Each ``moved`` sample must step strictly west
    of the previous accepted pose with Y unchanged, sequences must move
    forward, and the stop must equal the *final* accepted sample (not the
    first). A rest sample at a new position (zero deltas, animation 0)
    makes the server log ``moved`` and then ``stopped`` for the same sample,
    with the same sequence and position; that final pair counts as one
    sample. Z is the client's own (bump-eqemu-rust PR 33 commits it on the
    1/8 grid, no floor snap), so it is not compared. The client's first,
    still sample can land a grid step under the seed's z (3.12497 truncates
    to 3.0): the server then logs a ``moved``/``stopped`` pair at the seed's
    X/Y before the move, which is skipped. Returns ``(moved_lines, stopped_line)``.
    """
    moves = [l for l in lines if l.outcome in ("moved", "stopped")]
    require(moves, "no server moved/stopped samples")
    require(all(l.attempt == attempt for l in moves), "moved/stopped on another attempt")
    previous_sequence = None
    if (len(moves) > 2 and [l.outcome for l in moves[:2]] == ["moved", "stopped"]
            and moves[0].fields["sequence"] == moves[1].fields["sequence"]
            and moves[0].xyz() == moves[1].xyz() and moves[0].xyz()[:2] == [float(v) for v in start_xyz[:2]]):
        # The still first sample's settle, before the move: the move's samples continue from it.
        require(all(math.isfinite(v) for v in moves[0].xyz()), "non-finite server pose")
        previous_sequence = int(moves[0].fields["sequence"])
        require(0 <= previous_sequence <= 0xFFFF, "sequence outside u16")
        start_xyz, moves = moves[1].xyz(), moves[2:]
    require(len(moves) >= 2, "no server moved sample before stop")
    require(all(l.outcome == "moved" for l in moves[:-1]), "a sample followed the stop")
    require(moves[-1].outcome == "stopped", "server has not reported stopped")
    last = [float(v) for v in start_xyz]
    for line in moves:
        xyz = line.xyz()
        require(all(math.isfinite(v) for v in xyz), "non-finite server pose")
        sequence = int(line.fields["sequence"])
        require(0 <= sequence <= 0xFFFF, "sequence outside u16")
        same_sample = (line.outcome == "stopped" and previous_sequence == sequence
                       and xyz == last)
        if previous_sequence is not None and not same_sample:
            require(forward(previous_sequence, sequence), "position sequence not forward")
        previous_sequence = sequence
        if line.outcome == "moved":
            require(xyz[0] < last[0], f"moved sample not west of previous: {xyz} vs {last}")
            require(xyz[1] == last[1], f"moved sample changed Y: {xyz} vs {last}")
        else:
            require(xyz == last, f"stop {xyz} differs from final accepted sample {last}")
        last = xyz
    return moves[:-1], moves[-1]


def unique_replies(rows, opcode: str) -> list[dict]:
    """Server replies of one opcode, first copy per (peer, sequence)."""
    seen = set()
    out = []
    for row in rows:
        if row.get("direction") != "server_to_client" or row.get("opcode") != opcode:
            continue
        key = (row["dst_port"], row["sequence"])
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


def no_self_updates(rows: list[dict], player: int) -> list[dict]:
    """The server sends the player no reliable OP_ClientUpdate (0x7dfc) for accepted samples.

    Native sends none (bump-EQEmu bf50825 transcript 20261130T052210Z-4ddacb), and from
    bump-eqemu-rust PR 22 neither does the Rust zone. Returns the offending rows' summaries, empty when none.
    """
    return [{"sequence": r["sequence"], "position": r["position"]}
            for r in unique_replies(rows, "0x7dfc") if r["entity"] == player]


def parse_pose(raw: bytes) -> dict:
    """Parse the server's ``clientab.pose`` record: v1 has seven fields, v2 (bump-eqemu-rust central-yzof.14)
    adds the character's experience as an eighth."""
    text = raw.decode("ascii")
    fields = text.strip().split()
    shape = {"qeynos2-pose-v1": 7, "qeynos2-pose-v2": 8}.get(fields[0] if fields else None)
    require(text.endswith("\n") and len(fields) == shape, f"pose record shape: {text!r}")
    return {
        "format": fields[0],
        "character": fields[1],
        "zone": int(fields[2]),
        "xyz": [float(v) for v in fields[3:6]],
        "heading": int(fields[6]),
        "experience": int(fields[7]) if shape == 8 else None,
    }


def pose_line_matches(line, pose: dict) -> bool:
    return (
        line.fields["character"] == pose["character"]
        and int(line.fields["zone"]) == pose["zone"]
        and line.xyz() == pose["xyz"]
        and int(line.fields["heading"]) == pose["heading"]
    )


def hit_chain(hits, died, *, attempt: str, player: int, rat: int, incarnation: int, spawn_id: int,
              npc_type: int, max_hp: int, damage_range: tuple, hit_range: tuple) -> list[int]:
    """Check every melee_hit from the first swing to the death.

    All hits are on ``attempt`` from ``player`` to ``rat``'s ``incarnation``
    and precede ``died``. HP starts at ``max_hp``; each hit_before equals the
    previous hp_after, hp_after = max(0, hp_before - damage), damage is within
    ``damage_range``, the chain ends at 0 and the count is within ``hit_range``.
    Returns the damages.
    """
    low, high = hit_range
    require(low <= len(hits) <= high, f"{len(hits)} hits to kill a {max_hp} HP rat")
    hp, damages = max_hp, []
    for line in hits:
        damage = int(line.fields["damage"])
        require(line.attempt == attempt and int(line.fields["source_entity"]) == player
                and int(line.fields["target_entity"]) == rat
                and int(line.fields["incarnation"]) == incarnation
                and int(line.fields["spawn_id"]) == spawn_id
                and int(line.fields["npc_type"]) == npc_type, f"hit attribution {line.raw}")
        require(damage_range[0] <= damage <= damage_range[1], f"damage {line.raw}")
        require(hp > 0, f"hit on a rat already at 0 HP: {line.raw}")
        require(int(line.fields["hp_before"]) == hp and int(line.fields["hp_after"]) == max(0, hp - damage),
                f"HP chain broken at {line.raw} (expected hp_before={hp})")
        require(line.index < died.index, f"hit after death: {line.raw}")
        hp = int(line.fields["hp_after"])
        damages.append(damage)
    require(hp == 0, f"rat HP ends at {hp}")
    return damages


def player_damage(rows, player: int) -> list[dict]:
    """The player's own OP_Damage replies, first copy per (peer, sequence): hits (damage > 0) and misses (0).

    The rat's swings at the player (bump-eqemu-rust's native combat, as native) are not counted.
    """
    return [r for r in unique_replies(rows, "0x6f15") if r.get("source") == player]


def melee_wire(hits, proof: list[dict], *, player: int, rat: int, max_hp: int, misses=()) -> tuple[list, list]:
    """The player's swings on the wire match the trace's ``melee_hit`` and ``melee_miss`` lines.

    Two server behaviours pass (central-yzof.13/.14 move the Rust server to native's):
    - Native: a miss is one OP_Damage with damage 0 and no health reply; a landed hit is one OP_Damage with
      native's skill type (0 for Clientab's club) and a health reply; the killing blow sends neither, only
      the death set, so its OP_DeleteSpawn (id 0, or the rat's) must be among the replies.
    - The Rust server before that: type 4, and the killing blow has its OP_Damage and a 0 % health reply.
    Every landed OP_Damage pairs in sequence order with a trace hit (target, source, type, spell, damage).
    Each landed hit that left the rat alive, and a killing blow that sent OP_Damage, has a health reply with
    its percent; every health reply for the rat is 100 % (native answers a target with one) or a percent the
    HP chain reached (native may repeat one). Returns the landed damage rows and the health rows.
    """
    replies = [p["reply"] for p in proof]
    swings = [r for r in player_damage(replies, player) if r["target"] == rat]
    damage_rows = [r for r in swings if r["damage"] > 0]
    miss_rows = [r for r in swings if r["damage"] <= 0]
    health_rows = [r for r in unique_replies(replies, "0x37b1") if r["entity"] == rat]
    require(swings, "no player OP_Damage reply")
    base = min(swings + health_rows, key=lambda r: r["monotonic"])["sequence"]

    def ordered(rows):
        return sorted(rows, key=lambda r: (r["sequence"] - base) & 0xFFFF)

    damage_rows, health_rows = ordered(damage_rows), ordered(health_rows)
    killed = bool(hits) and int(hits[-1].fields["hp_after"]) == 0
    with_packets = list(hits)
    deleted = [r for r in unique_replies(replies, "0x7280") if r["entity"] in (rat, 0)]
    if killed and len(damage_rows) == len(hits) - 1 and deleted:
        with_packets = list(hits[:-1])  # native: the killing blow sends the death set, not OP_Damage
    require(len(damage_rows) == len(with_packets) and len(miss_rows) == len(misses),
            f"{len(damage_rows)} landed / {len(miss_rows)} missed OP_Damage for {len(hits)} hits "
            f"and {len(misses)} misses")
    for row in miss_rows:
        require(row["damage"] == 0 and row["type"] in PLAYER_DAMAGE_TYPES and row["spell"] == 0xFFFF,
                f"miss packet {row}")
    percents = {hp_percent(max_hp, max_hp)} | {hp_percent(int(l.fields["hp_after"]), max_hp) for l in hits}
    for line, d in zip(with_packets, damage_rows):
        damage, after = int(line.fields["damage"]), int(line.fields["hp_after"])
        require((d["target"], d["source"], d["spell"], d["damage"]) == (rat, player, 0xFFFF, damage)
                and d["type"] in PLAYER_DAMAGE_TYPES, f"damage packet {d} for {line.raw}")
        require(any(h["percent"] == hp_percent(after, max_hp) for h in health_rows),
                f"no health reply at {hp_percent(after, max_hp)} % for {line.raw}")
    stray = [h for h in health_rows if h["percent"] not in percents]
    require(not stray, f"health replies at percents the HP chain never reached: {stray}")
    return damage_rows, health_rows


# The player's melee OP_Damage type: native sends the weapon's skill (0, 1H blunt, for Clientab's club); the Rust
# server sent 4 until central-yzof.13.
PLAYER_DAMAGE_TYPES = (0, 4)


def combat_replies_match(rows: list[dict], hits, misses, *, player: int) -> None:
    """The player's OP_Damage replies, counted again late, match the trace's swings.

    Catches a duplicate OP_Damage sent under a new sequence after the hit or kill milestone already
    checked its counts. A killing blow may have no OP_Damage (native sends the death set instead).
    """
    swings = player_damage(rows, player)
    landed = [r for r in swings if r["damage"] > 0]
    kills = sum(1 for l in hits if int(l.fields["hp_after"]) == 0)
    require(len(hits) - kills <= len(landed) <= len(hits) and len(swings) - len(landed) == len(misses),
            f"{len(landed)} landed / {len(swings) - len(landed)} missed OP_Damage for {len(hits)} hits "
            f"({kills} kills) and {len(misses)} misses at the final check")


def auto_attack_window(sources: dict, *, died_at: float, rearm_command: str) -> None:
    """Exactly one OP_AutoAttack 1 (the re-arm, before the death) and no 0, per source.

    ``sources`` maps a source name to rows with ``on`` (0/1). Observer rows carry
    ``sequence`` and host-monotonic ``t``. Client-trace rows carry ``command_id``,
    ``wire_seq`` and ``n``. Any row whose on/off byte is not 0 or 1 fails. When
    both sources are present, the re-arm must have the same reliable sequence in
    both.
    """
    rearm = {}
    for source, rows in sources.items():
        bad = [r for r in rows if r.get("on") not in (0, 1)]
        require(not bad, f"{source}: undecodable OP_AutoAttack rows {bad}")
        ons = [r for r in rows if r["on"] == 1]
        offs = [r for r in rows if r["on"] == 0]
        require(len(ons) == 1, f"{source}: {len(ons)} OP_AutoAttack 1 between the re-arm and the resumed damage "
                               f"(expected exactly the re-arm): {rows}")
        require(not offs, f"{source}: OP_AutoAttack 0 while attack was held: {offs}")
        on = ons[0]
        if "t" in on:
            require(on["t"] < died_at, f"{source}: the only OP_AutoAttack 1 is after the death: {on}")
            rearm[source] = on["sequence"]
        else:
            require(on.get("command_id") == rearm_command,
                    f"{source}: the only OP_AutoAttack 1 is not the re-arm {rearm_command}: {on}")
            rearm[source] = on.get("wire_seq")
    if len(rearm) > 1:
        require(len(set(rearm.values())) == 1, f"sources disagree on the re-arm sequence: {rearm}")


def camp_attack_off(sources: dict, *, command_id: str | None = None) -> None:
    """Camping with attack on sends exactly one OP_AutoAttack 0 and no 1, per source.

    Rows carry ``on`` (0/1, anything else fails) and a reliable ``sequence``
    (observer) or ``wire_seq`` (client trace); both sources must agree on it.
    """
    seqs = {}
    for source, rows in sources.items():
        bad = [r for r in rows if r.get("on") not in (0, 1)]
        require(not bad, f"{source}: undecodable OP_AutoAttack rows at camp {bad}")
        offs = [r for r in rows if r["on"] == 0]
        ons = [r for r in rows if r["on"] == 1]
        require(len(offs) == 1 and not ons, f"{source}: camp with attack on sent {len(offs)} off / {len(ons)} on: {rows}")
        off = offs[0]
        if "command_id" in off and command_id is not None:
            require(off["command_id"] == command_id and off.get("wire_seq") is not None,
                    f"{source}: the camp attack-off is not from {command_id}: {off}")
        seqs[source] = off.get("sequence", off.get("wire_seq"))
    if len(seqs) > 1:
        require(len(set(seqs.values())) == 1, f"sources disagree on the camp attack-off sequence: {seqs}")


def earlier_hits(rows: list[dict], *, player: int, rat: int, start: float, before: float,
                 landed: bool = True) -> list[int]:
    """Sequences of the server OP_Damage hits (damage > 0) by the player on the rat captured in [start, before),
    or with ``landed=False`` its misses (damage 0).

    One per hit: the observer captures every copy of a retransmitted packet, so copies are counted once.
    """
    seen = []
    for r in rows:
        if (r.get("opcode") == "0x6f15" and r["direction"] == "server_to_client" and r.get("source") == player
                and r.get("target") == rat and ((r.get("damage") or 0) > 0) == landed
                and start <= r["monotonic"] < before
                and r["sequence"] not in seen):
            seen.append(r["sequence"])
    return seen


def renewal_ok(receipt: dict, extends: str) -> str | None:
    """Why a terminal lease-renewal receipt is not a clean `lease_extended`, or None."""
    if not receipt.get("terminal"):
        return "not terminal"
    if receipt.get("status") != "applied_local":
        return f"status {receipt.get('status')} ({receipt.get('reason')})"
    evidence = receipt.get("evidence") or {}
    if evidence.get("kind") != "lease_extended" or evidence.get("extends") != extends:
        return f"evidence {evidence}"
    return None


def _uint(value) -> bool:
    return type(value) is int and value >= 0


def attack_confirmed(receipt: dict, *, rat: int, target_command: str, min_ack_to_swing_ms: int) -> list[int]:
    """Check a confirmed attack-on receipt's fields; return its ``packets`` [on, swing].

    The receipt shape is bump-eqoxide a297c1a docs/headless-player.md
    "Attack receipts". Every field is checked for type and value; bools are
    not integers here.
    """
    require(receipt.get("terminal") is True and receipt.get("status") == "confirmed",
            f"attack receipt {receipt.get('status')} ({receipt.get('reason')}), terminal={receipt.get('terminal')}, "
            "expected confirmed")
    ev = receipt.get("evidence")
    require(isinstance(ev, dict), f"attack receipt evidence {ev}")
    keys = {"kind", "target_entity", "target_command", "combat_id", "ack_to_swing_ms", "loss_since_on", "packets"}
    require(set(ev) == keys, f"attack evidence keys {sorted(ev)} != {sorted(keys)}")
    require(ev["kind"] == "attributed_swing", f"attack evidence kind {ev['kind']}")
    require(type(ev["target_entity"]) is int and ev["target_entity"] == rat,
            f"attack evidence target_entity {ev['target_entity']} != rat {rat}")
    require(ev["target_command"] == target_command,
            f"attack evidence target_command {ev['target_command']} != {target_command}")
    require(_uint(ev["combat_id"]), f"attack evidence combat_id {ev['combat_id']}")
    require(_uint(ev["ack_to_swing_ms"]) and ev["ack_to_swing_ms"] >= min_ack_to_swing_ms,
            f"attack evidence ack_to_swing_ms {ev['ack_to_swing_ms']} (< {min_ack_to_swing_ms} or not an integer)")
    loss = ev["loss_since_on"]
    require(isinstance(loss, dict) and set(loss) == {"inbound_gaps", "resent"}
            and loss["inbound_gaps"] == 0 and type(loss["inbound_gaps"]) is int and _uint(loss["resent"]),
            f"attack evidence loss_since_on {loss}")
    packets = ev["packets"]
    require(isinstance(packets, list) and len(packets) == 2 and all(_uint(n) for n in packets)
            and packets[0] < packets[1], f"attack evidence packets {packets} (expected [on, swing])")
    return packets


def confirming_rows(packets: list[int], rows: list[dict], *, on_command: str, player: int, rat: int,
                    melee_types: tuple, no_spell: int) -> tuple[dict, dict]:
    """The client-trace rows the evidence names: its own on and the swing.

    ``rows`` are client packet-trace rows; outbound OP_AUTO_ATTACK rows carry
    ``first_byte`` (wire.ApiSource.outbound). The on must be the command's
    reliable OP_AutoAttack 1; the swing a reliable inbound OP_Damage from
    ``player`` on ``rat``, a weapon type, no spell, a hit or miss (damage >= 0).
    """
    by_n = {}
    for row in rows:
        require(row.get("n") not in by_n, f"client trace row n={row.get('n')} twice")
        by_n[row.get("n")] = row
    on, swing = by_n.get(packets[0]), by_n.get(packets[1])
    require(on is not None, f"client trace has no row {packets[0]} (the evidence's on)")
    require(swing is not None, f"client trace has no row {packets[1]} (the evidence's swing)")
    require(on.get("dir") == "out" and on.get("opcode_name") == "OP_AUTO_ATTACK" and on.get("reliable")
            and on.get("command_id") == on_command and on.get("first_byte") == 1 and _uint(on.get("wire_seq")),
            f"evidence on row {on} is not {on_command}'s reliable OP_AutoAttack 1")
    f = swing.get("fields") or {}
    require(swing.get("dir") == "in" and swing.get("opcode_name") == "OP_DAMAGE" and swing.get("reliable")
            and _uint(swing.get("wire_seq")), f"evidence swing row {swing} is not a reliable inbound OP_Damage")
    require(f.get("source") == player and f.get("target") == rat and f.get("type") in melee_types
            and f.get("spell") == no_spell and type(f.get("damage")) is int and f["damage"] >= 0,
            f"evidence swing {f} is not a weapon hit or miss from {player} on {rat}")
    return on, swing


DAMAGE_BODY = ("source", "target", "type", "spell", "damage")


def swing_matches_wire(swing: dict, damage_rows: list[dict], hits, *, player: int, rat: int,
                       incarnation: int, all_rows: list[dict] | None = None) -> dict:
    """The evidence swing is one wire OP_Damage, paired with one server melee_hit.

    ``damage_rows`` and ``hits`` are the kill's ordered, already-paired damage
    replies and server ``melee_hit`` lines (``melee_wire``). ``all_rows`` are
    the evidence source's rows before deduplication: every copy of the
    swing's sequence to that peer must carry the same body, so a conflicting
    later copy cannot hide behind the first. Returns the index and the
    matched pair.
    """
    f = swing["fields"]
    found = [i for i, d in enumerate(damage_rows) if d["sequence"] == swing["wire_seq"]]
    if found and all_rows is not None:
        one_damage_body(all_rows, swing["wire_seq"], damage_rows[found[0]].get("dst_port"))
    require(len(found) == 1, f"{len(found)} wire OP_Damage replies with the evidence swing's sequence "
                             f"{swing['wire_seq']}")
    i = found[0]
    d, hit = damage_rows[i], hits[i]
    require((d["source"], d["target"], d["type"], d["spell"], d["damage"])
            == (f["source"], f["target"], f["type"], f["spell"], f["damage"]),
            f"wire OP_Damage {d} differs from the client's evidence swing {f}")
    require(d["source"] == player and d["target"] == rat, f"wire OP_Damage {d} is not from {player} on {rat}")
    require(int(hit.fields["source_entity"]) == player and int(hit.fields["target_entity"]) == rat
            and int(hit.fields["incarnation"]) == incarnation and int(hit.fields["damage"]) == f["damage"],
            f"server line {hit.raw} does not match the evidence swing {f}")
    return {"index": i, "wire": d, "server": hit.raw}


def one_damage_body(rows: list[dict], sequence: int, peer) -> None:
    """Every captured copy of one OP_Damage sequence to ``peer`` carries the same body."""
    copies = [r for r in rows if r.get("direction") == "server_to_client" and r.get("opcode") == "0x6f15"
              and r.get("sequence") == sequence and r.get("dst_port") == peer]
    bodies = {(tuple(r.get(k) for k in DAMAGE_BODY), r.get("payload_hex")) for r in copies}
    require(len(bodies) == 1, f"{len(copies)} copies of OP_Damage sequence {sequence} with "
                              f"{len(bodies)} different bodies")


def observer_on_ack(rows: list[dict], sequence: int) -> dict | None:
    """The observer's first copy of the client's OP_AutoAttack 1 ``sequence`` and the server ACK covering it.

    The ACK is the first server-to-client session ACK to that client port,
    captured at or after the on's first copy, whose wrap-aware value covers
    ``sequence``. Returns None when the on was not seen; ``ack`` is None when
    no covering ACK was seen.
    """
    sent = [r for r in rows if r.get("opcode") == "0x109d" and r.get("direction") == "client_to_server"
            and r.get("on") == 1 and r.get("sequence") == sequence]
    if not sent:
        return None
    first = sent[0]
    acks = [r for r in rows if r.get("direction") == "server_to_client" and "ACK" in r
            and r.get("dst_port") == first["src_port"] and r["monotonic"] >= first["monotonic"]
            and ((r["ACK"] - sequence) & 0xFFFF) < 0x8000]
    return {"on": first, "copies": len(sent), "ack": acks[0] if acks else None}


def implied_ack_ms(*, on_at: int, swing_at: int, claimed_ms: int, max_send_to_ack_ms: int) -> int:
    """Client clock: the ACK time the claim implies, which must follow the on's send by at most the bound.

    With no independent ACK time (client-api mode), this bound stops a false
    claim from moving the implied ACK past an earlier qualifying swing.
    """
    ack = swing_at - claimed_ms
    require(0 <= ack - on_at <= max_send_to_ack_ms,
            f"client trace: on sent {on_at} ms, swing {swing_at} ms, claim {claimed_ms} ms implies the ACK "
            f"{ack - on_at} ms after the send (allowed 0..{max_send_to_ack_ms})")
    return ack


def transactions_unblocked(state: dict) -> dict:
    """No inventory transaction is blocked at the end of a session.

    ``transactions_blocked_until_relog`` (every client) must be False.
    ``transactions_blocked_by`` (bump-eqoxide ca15a39+, ``{command, reason}``
    or null) must be null when present; its absence is recorded, so older
    clients still run. Nothing in the journey sends an inventory-changing
    request, so either being set is a finding against the client.
    """
    require("transactions_blocked_until_relog" in state, "state has no transactions_blocked_until_relog")
    flag = state["transactions_blocked_until_relog"]
    present = "transactions_blocked_by" in state
    by = state.get("transactions_blocked_by")
    require(flag is False, f"transactions_blocked_until_relog is {flag!r} (blocked by {by!r})")
    require(by is None, f"transactions_blocked_by is {by!r}")
    return {"transactions_blocked_until_relog": flag, "transactions_blocked_by": by, "by_present": present}


def rearm_states(states: list[str]) -> None:
    """The re-arm's sampled receipt states: accepted (optional), then sent, then confirmed.

    ``states`` is the sequence of distinct consecutive statuses read while
    the kill ran. `sent` must be seen before `confirmed`; nothing else may
    appear and no state may come back.
    """
    order = ["accepted", "sent", "confirmed"]
    require(all(s in order for s in states) and states == sorted(states, key=order.index)
            and len(set(states)) == len(states),
            f"re-arm receipt states {states} are not accepted -> sent -> confirmed")
    require(states[-2:] == ["sent", "confirmed"], f"re-arm receipt states {states}: sent never seen before confirmed")


def attack_timing(*, ack_t: float, swing_t: float, earlier_ts: list[float], claimed_ms: int, min_ms: int,
                  slack: float, max_understate: float) -> dict:
    """The confirming swing's timing in one clock, against the client's claim.

    ``ack_t`` is when the cumulative ACK of the on arrived, ``swing_t`` when
    the swing arrived, and ``earlier_ts`` when every earlier swing from the
    player on the rat after the on arrived (all in seconds, one clock).
    Requires the swing at least ``min_ms`` (less ``slack``) after the ACK,
    a claim no larger than the measured gap (plus ``slack``) and no more than
    ``max_understate`` below it, and every earlier swing less than
    ``min_ms`` (plus ``slack``) after the ACK. The bound is one-sided
    because the client stamps the ACK when it processes it, so its claim
    can only understate the gap (bump-eqoxide a297c1a transport.rs
    ``mark_rows_acked``). In this fixture nothing else disqualifies a
    swing (no ripostes, no casts, and no inbound gaps, asserted by
    ``loss_since_on``), so an earlier swing past the bound means the client
    skipped the first qualifying swing.
    """
    gap = swing_t - ack_t
    require(gap >= min_ms / 1000 - slack, f"swing {gap * 1000:.1f} ms after the on's ACK, under {min_ms} ms")
    require(claimed_ms / 1000 <= gap + slack,
            f"swing {gap * 1000:.1f} ms after the on's ACK; the client claims more, {claimed_ms} ms")
    require(gap - claimed_ms / 1000 <= max_understate,
            f"swing {gap * 1000:.1f} ms after the on's ACK; the client claims {claimed_ms} ms, "
            f"more than {max_understate * 1000:.0f} ms less")
    after = [round(t - ack_t, 4) for t in earlier_ts]
    early = [a for a in after if a >= min_ms / 1000 + slack]
    require(not early, f"earlier swings {early} s after the on's ACK already qualified; the client confirmed a later one")
    return {"ack_to_swing_s": round(gap, 4), "claim_understated_s": round(gap - claimed_ms / 1000, 4),
            "earlier_swings_after_ack_s": after}


def secret_forms(value: str):
    """A secret's raw, JSON-escaped (as serde_json writes it, and ASCII-only) and percent-encoded forms."""
    import json as _json
    import urllib.parse as _parse
    seen = []
    every = "".join(f"%{b:02X}" for b in value.encode())
    unicode = "".join(f"\\u{ord(c):04x}" for c in value)
    for form, needle in (("raw", value), ("json_escaped", _json.dumps(value, ensure_ascii=False)[1:-1]),
                         ("json_ascii_escaped", _json.dumps(value, ensure_ascii=True)[1:-1]),
                         ("percent_encoded", _parse.quote(value, safe="")),
                         ("percent_encoded_lower", _parse.quote(value, safe="").lower()),
                         ("form_encoded", _parse.quote_plus(value, safe="")),
                         ("percent_every_byte", every), ("percent_every_byte_lower", every.lower()),
                         ("unicode_escaped", unicode), ("unicode_escaped_upper", unicode.upper().replace("\\U", "\\u"))):
        if needle and needle not in [n for _, n in seen]:
            seen.append((form, needle))
    return seen


def _unescape(text: str) -> str:
    """Undo JSON string escapes wherever they occur in plain text (mixed and partial escapes too)."""
    import re as _re
    text = _re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    return _re.sub(r'\\(["\\/bfnrt])', lambda m: {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}.get(m.group(1), m.group(1)), text)


def _decodings(text: str) -> list[str]:
    import urllib.parse as _parse
    out = []
    for base in (text, _unescape(text)):
        out += [base, _parse.unquote(base), _parse.unquote_plus(base)]
    return list(dict.fromkeys(out))


def _parse_json(text: str):
    """One JSON document, or JSON lines; duplicate keys kept (as lists of pairs). None if neither."""
    import json as _json
    hook = lambda pairs: {"__pairs__": pairs}
    try:
        return [_json.loads(text, object_pairs_hook=hook)]
    except ValueError:
        pass
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return None
    try:
        return [_json.loads(l, object_pairs_hook=hook) for l in lines]
    except ValueError:
        return None


def secret_in(data, value: str) -> list[str]:
    """Where ``value`` shows in one CLI output or file: forms found in its strings, keys or text.

    JSON (one document or JSON lines, duplicate keys kept) is checked in its string values and
    object keys only, each decoded (escapes, percent, form), per coordination's ruling: numbers,
    booleans and null are not secret-bearing. Anything else is checked as text: decoded the same
    way, and for every encoded form of the secret.
    """
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    documents = _parse_json(text)
    found = []

    def check(s):
        for decoded in _decodings(s):
            for form, needle in secret_forms(value):
                if needle in decoded and form not in found:
                    found.append(form)
    if documents is None:
        check(text)
        return found

    def strings(node):
        if isinstance(node, str):
            yield node
        elif isinstance(node, list):
            for item in node:
                yield from strings(item)
        elif isinstance(node, dict):
            for key, item in node.get("__pairs__", node.items()):
                yield key
                yield from strings(item)
    for document in documents:
        for s in strings(document):
            check(s)
    return found


def json_scalars(node, path: tuple = ()) -> dict:
    """Every number, boolean and null in a JSON document, by tuple path, as (JSON type, value)."""
    out = {}
    if isinstance(node, dict):
        for key, item in node.items():
            out.update(json_scalars(item, path + (key,)))
    elif isinstance(node, list):
        for i, item in enumerate(node):
            out.update(json_scalars(item, path + (i,)))
    elif not isinstance(node, str):
        kind = "null" if node is None else "bool" if isinstance(node, bool) else "number"
        out[path] = (kind, node)
    return out


def hp_percent(hp: int, max_hp: int) -> int:
    return hp * 100 // max_hp
