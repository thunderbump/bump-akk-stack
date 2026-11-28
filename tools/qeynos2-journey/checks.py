"""Pure assertions for the Qeynos2 journey. No clock, no processes, no sockets."""

from __future__ import annotations

import math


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
    of the previous accepted pose with Y and Z unchanged, sequences must move
    forward, and the stop must equal the *final* accepted sample (not the
    first). A rest sample at a new position (zero deltas, animation 0)
    makes the server log ``moved`` and then ``stopped`` for the same sample,
    with the same sequence and position; that final pair counts as one
    sample. Returns ``(moved_lines, stopped_line)``.
    """
    moves = [l for l in lines if l.outcome in ("moved", "stopped")]
    require(moves, "no server moved/stopped samples")
    require(all(l.attempt == attempt for l in moves), "moved/stopped on another attempt")
    require(len(moves) >= 2, "no server moved sample before stop")
    require(all(l.outcome == "moved" for l in moves[:-1]), "a sample followed the stop")
    require(moves[-1].outcome == "stopped", "server has not reported stopped")
    last = [float(v) for v in start_xyz]
    previous_sequence = None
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
            require(xyz[1:] == last[1:], f"moved sample changed Y/Z: {xyz} vs {last}")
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


def distinct_samples(moves: list) -> list:
    """moved/stopped lines with a same-sample stop folded into its moved line."""
    out = []
    for line in moves:
        if (out and line.outcome == "stopped" and out[-1].outcome == "moved"
                and int(line.fields["sequence"]) == int(out[-1].fields["sequence"])
                and line.xyz() == out[-1].xyz()):
            continue
        out.append(line)
    return out


def wire_positions(updates: list[dict], moves: list, player: int) -> None:
    """Each accepted sample has one matching 0x7dfc reply, in order.

    A ``moved``/``stopped`` pair from one rest sample has one reply.
    """
    samples = distinct_samples(moves)
    require(len(updates) == len(samples), f"{len(updates)} position replies for {len(samples)} samples")
    previous = None
    for reply, line in zip(updates, samples):
        require(reply["entity"] == player, f"position reply for entity {reply['entity']}")
        require(reply["position"] == line.xyz(), f"wire {reply['position']} != trace {line.xyz()}")
        if previous is not None:
            require(forward(previous, reply["sequence"]), "wire sequence not forward")
        previous = reply["sequence"]


def parse_pose(raw: bytes) -> dict:
    """Parse the server's ``clientab.pose`` record."""
    text = raw.decode("ascii")
    fields = text.strip().split()
    require(text.endswith("\n") and len(fields) == 7, f"pose record shape: {text!r}")
    return {
        "format": fields[0],
        "character": fields[1],
        "zone": int(fields[2]),
        "xyz": [float(v) for v in fields[3:6]],
        "heading": int(fields[6]),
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


def melee_wire(hits, proof: list[dict], *, player: int, rat: int, max_hp: int) -> tuple[list, list]:
    """Each trace hit has exactly one damage and one health reply that match it.

    ``proof`` is correlated replies from either evidence source. Replies are
    deduplicated by (peer, reliable sequence) and ordered by wrap-aware
    sequence before pairing with ``hits`` in trace order. Returns the ordered
    damage and health rows.
    """
    replies = [p["reply"] for p in proof]
    damage_rows = unique_replies(replies, "0x6f15")
    health_rows = unique_replies(replies, "0x37b1")
    require(damage_rows and health_rows, "no damage or health reply")
    # Wrap-aware order: count sequences from the earliest-captured reply.
    base = min(damage_rows + health_rows, key=lambda r: r["monotonic"])["sequence"]

    def ordered(rows):
        return sorted(rows, key=lambda r: (r["sequence"] - base) & 0xFFFF)

    damage_rows, health_rows = ordered(damage_rows), ordered(health_rows)
    require(len(damage_rows) == len(hits) and len(health_rows) == len(hits),
            f"{len(damage_rows)} damage / {len(health_rows)} health replies for {len(hits)} hits")
    for line, d, h in zip(hits, damage_rows, health_rows):
        damage, after = int(line.fields["damage"]), int(line.fields["hp_after"])
        require((d["target"], d["source"], d["type"], d["spell"], d["damage"]) == (rat, player, 4, 0xFFFF, damage),
                f"damage packet {d} for {line.raw}")
        require(h["entity"] == rat and h["percent"] == hp_percent(after, max_hp), f"health packet {h} for {line.raw}")
    return damage_rows, health_rows


def combat_replies_match(rows: list[dict], hits) -> None:
    """Exactly one damage and one health reply per trace hit, counted again late.

    Catches a duplicate damage or health reply sent under a new sequence after
    the hit or kill milestone already checked its counts.
    """
    damage = unique_replies(rows, "0x6f15")
    health = unique_replies(rows, "0x37b1")
    require(len(damage) == len(hits) and len(health) == len(hits),
            f"{len(damage)} damage / {len(health)} health replies for {len(hits)} hits at the final check")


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


def hp_percent(hp: int, max_hp: int) -> int:
    return hp * 100 // max_hp
