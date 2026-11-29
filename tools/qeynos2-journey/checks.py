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


# ---- motion (bump-eqoxide fb883ca goto / face / jump, docs "Completions") ----

def server_quantize(value: float) -> float:
    """The Rust server's stored coordinate: truncated to 1/8 (b395aee src/rof2/play.rs ``quantize``)."""
    return math.trunc(value * 8.0) / 8.0


def wire_heading(api_degrees: float) -> int:
    """The client's wire heading for an API heading (degrees CCW, 0 = north).

    bump-eqoxide fb883ca action_loop.rs: ``cw = (360 - ccw) mod 360`` and
    ``wire = trunc(cw * 2048 / 360) & 0xfff`` (2048 units per circle; the
    Rust server keeps 11 bits).
    """
    cw = (360.0 - api_degrees) % 360.0
    return int(cw * 2048.0 / 360.0) & 0xFFF


def facing_degrees(me_xy, target_xy) -> float:
    """API heading (degrees CCW from north) from ``me`` toward ``target`` (x east, y north)."""
    dx, dy = target_xy[0] - me_xy[0], target_xy[1] - me_xy[1]
    return math.degrees(math.atan2(-dx, dy)) % 360.0


def is_rest(fields: dict) -> bool:
    """Zero delta and animation 0: the server's rest rule (b395aee play.rs ``at_rest``, less heading delta)."""
    return all(d == 0 for d in fields["delta"]) and fields["animation"] == 0


def completed_receipt(receipt: dict, *, kind: str, results: tuple) -> dict:
    """A goto/face receipt that is `applied_local`, done, and has a completion with an expected result."""
    require(receipt.get("terminal") is True and receipt.get("status") == "applied_local",
            f"{receipt.get('id')} receipt {receipt.get('status')} ({receipt.get('reason')}), expected applied_local")
    evidence = receipt.get("evidence") or {}
    require(evidence.get("kind") == kind, f"{receipt.get('id')} evidence {evidence}, expected kind {kind}")
    require(receipt.get("completion_pending") is False, f"{receipt.get('id')} completion_pending "
                                                        f"{receipt.get('completion_pending')!r}")
    completion = receipt.get("completion")
    require(isinstance(completion, dict) and completion.get("result") in results,
            f"{receipt.get('id')} completion {completion}, expected result in {results}")
    require(_uint(completion.get("at_ms")), f"{receipt.get('id')} completion at_ms {completion.get('at_ms')}")
    return completion


GOTO_COMPLETION_KEYS = {"result", "at_ms", "final_position", "distance_2d", "dz", "elapsed_ms", "corrections", "fell",
                        "server_position", "rest_update"}


def goto_completion(completion: dict, *, extra: tuple = ()) -> None:
    """The documented goto completion fields, with types."""
    keys = set(completion) - {"rest_update_missing", "superseded_by"}
    require(keys == GOTO_COMPLETION_KEYS | set(extra), f"goto completion keys {sorted(completion)}")
    require(isinstance(completion["final_position"], list) and len(completion["final_position"]) == 3,
            f"final_position {completion['final_position']}")
    require(isinstance(completion["distance_2d"], (int, float)) and completion["distance_2d"] >= 0,
            f"distance_2d {completion['distance_2d']}")
    require(_uint(completion["elapsed_ms"]) and _uint(completion["corrections"]), f"goto counters {completion}")
    require(type(completion["fell"]) is bool, f"fell {completion['fell']!r}")


def named_update(ref, rows_by_n: dict, *, owner: str, reasons: tuple) -> dict:
    """The client-trace row a completion names (``{n, seq}``), owned by ``owner``."""
    require(isinstance(ref, dict) and set(ref) == {"n", "seq"} and _uint(ref["n"]) and _uint(ref["seq"]),
            f"named update {ref}")
    row = rows_by_n.get(ref["n"])
    require(row is not None, f"client trace has no row {ref['n']}")
    f = row.get("fields") or {}
    require(row.get("dir") == "out" and row.get("opcode_name") == "OP_CLIENT_UPDATE" and row.get("command_id") == owner,
            f"row {ref['n']} is not an OP_CLIENT_UPDATE owned by {owner}: {row}")
    require(f.get("sequence") == ref["seq"], f"row {ref['n']} sequence {f.get('sequence')} != named {ref['seq']}")
    require(f.get("reason") in reasons, f"row {ref['n']} reason {f.get('reason')}, expected one of {reasons}")
    return row


def observed_update(updates: list[dict], row: dict) -> dict:
    """Exactly one observed client OP_ClientUpdate with the trace row's sequence, carrying its fields."""
    f = row["fields"]
    found = [u for u in updates if u["update_sequence"] == f["sequence"]]
    require(len(found) == 1, f"{len(found)} observed OP_ClientUpdate with sequence {f['sequence']}")
    u = found[0]
    f32 = lambda v: struct.unpack("<f", struct.pack("<f", v))[0]
    require(u["position"] == [f32(v) for v in f["position"]] and u["delta"] == [f32(v) for v in f["delta"]]
            and u["heading"] == f["heading"] and u["animation"] == f["animation"],
            f"observed update {u} differs from the client's trace row {f}")
    return u


def rest_is_final(later: list[dict]) -> None:
    """No moving update follows the rest: every update captured after it is zero delta, animation 0."""
    moving = [u for u in later if not is_rest(u)]
    require(not moving, f"moving updates after the rest: {moving[:3]}")


def sequences_progress(updates: list[dict]) -> None:
    """Each captured update's own sequence is one past the previous one (u16)."""
    seqs = [u["update_sequence"] for u in updates]
    bad = [(a, b) for a, b in zip(seqs, seqs[1:]) if (b - a) & 0xFFFF != 1]
    require(not bad, f"update sequences do not advance by one: {bad[:3]} in {seqs[:20]}")


def capture_complete(observed: list[int], traced: list[int], *, undrained: int = 1) -> None:
    """The observer captured every update the client traced, in order.

    ``observed`` and ``traced`` are the session's update sequences in capture
    and trace order. The capture must equal the trace's prefix of its length;
    at most ``undrained`` traced updates may not have been captured yet.
    """
    require(observed == traced[:len(observed)] and len(traced) - len(observed) <= undrained,
            f"observer captured {observed[-12:]} (of {len(observed)}), the client traced {traced[-12:]} "
            f"(of {len(traced)}): an update was dropped or not decoded")


STRIP_X = (-934.0, -924.0)
STRIP_Y, STRIP_Y_SLACK, FLOOR_Z, Z_SLACK = 1194.0, 0.5, 3.125, 1.0


def arc_rejections_accounted(updates: list[dict], lines, *, attempt: str) -> dict:
    """Every tolerated ``outside_hunting_approach`` line is one update above the server's z ceiling.

    The Rust server rejects a position off its strip or more than 1 from the
    floor z (b395aee src/rof2/play.rs). Its rejection line names no packet, so
    this accounts by count: every update in the window is on the strip in x/y,
    the lines are all ``outside_hunting_approach`` on ``attempt``, and there
    are exactly as many as updates whose z is out of range.
    """
    off = [u for u in updates if not (STRIP_X[0] <= u["position"][0] <= STRIP_X[1]
                                      and abs(u["position"][1] - STRIP_Y) <= STRIP_Y_SLACK)]
    require(not off, f"updates off the server's strip in x/y during the arc window: {off[:2]}")
    high = [u["update_sequence"] for u in updates if abs(u["position"][2] - FLOOR_Z) > Z_SLACK]
    wrong = [l.raw for l in lines if l.detail != "outside_hunting_approach" or l.attempt != attempt]
    require(not wrong, f"unexpected rejections in the arc window: {wrong}")
    require(len(lines) == len(high), f"{len(lines)} outside_hunting_approach lines for {len(high)} updates above "
                                     f"the ceiling ({high})")
    return {"rejected_sequences_by_rule": high,
            "accepted_sequences_by_rule": [u["update_sequence"] for u in updates if u["update_sequence"] not in high],
            "rejection_lines": len(lines), "attribution": "by count; the server's line names no packet"}


def overshoot(stop_xy, goal_xy, start_xy) -> float:
    """Server stop minus goal along the direction of travel (positive: past the goal)."""
    dx, dy = goal_xy[0] - start_xy[0], goal_xy[1] - start_xy[1]
    length = math.hypot(dx, dy)
    require(length > 0, "goto with no travel")
    return ((stop_xy[0] - goal_xy[0]) * dx + (stop_xy[1] - goal_xy[1]) * dy) / length


def server_stop_matches(stop_line, rest_position) -> None:
    """The server's ``stopped`` position is the rest's position as the server stores it."""
    want = [server_quantize(rest_position[0]), server_quantize(rest_position[1])]
    require(stop_line.xyz()[:2] == want, f"server stop {stop_line.raw} != rest {rest_position} stored as {want}")


def airborne_arc(updates: list[dict], *, ground_z: float, start_xy, rest_sequence: int, noise: float = 0.0) -> dict:
    """A jump in place on the wire: moving updates above ground, then one rest on landing.

    ``updates`` are the observed updates from the jump command until one second
    after the landing rest (no keepalive is due in that span). Requires at
    least one update above ``ground_z``, no zero-delta/animation-0 update
    while above ground, exactly one rest (``rest_sequence``) and that rest at
    ``start_xy`` and ``ground_z``.
    """
    above = [u for u in updates if u["position"][2] > ground_z + noise]
    require(above, f"no update above ground z {ground_z}: the arc was not seen")
    still_in_air = [u for u in above if all(d == 0 for d in u["delta"])]
    require(not still_in_air, f"zero-delta update while airborne: {still_in_air[:2]}")
    require(all(u["delta"][2] != 0 for u in above), f"an airborne update with no vertical motion: {above}")
    rests = [u for u in updates if is_rest(u)]
    require([u["update_sequence"] for u in rests] == [rest_sequence],
            f"rests {[u['update_sequence'] for u in rests]}, expected exactly the landing rest {rest_sequence}")
    rest = rests[0]
    drift = [u for u in updates if u["position"][:2] != list(start_xy)]
    require(not drift, f"a jump in place moved in x/y: {drift[:2]}")
    require(abs(rest["position"][2] - ground_z) <= noise and rest["position"][:2] == list(start_xy),
            f"landing rest at {rest['position']}, expected {list(start_xy)} at z {ground_z}")
    require(all(forward(u["update_sequence"], rest_sequence) for u in above), "an airborne update after the landing rest")
    return {"airborne_updates": len(above), "max_z": max(u["position"][2] for u in above),
            "rest_position": rest["position"]}


def simulate_server(updates: list[dict], area: str, start, *, areas: dict) -> list[list[tuple]]:
    """The Rust server's trace for each client update, by its position rule, from ``start`` at rest.

    Mirrors bump-eqemu-rust src/rof2/play.rs ``update`` at b395aee (``strip``)
    and f44aee1 (``box``, content.rs ``Walkable::settle``). Returns, per update,
    the lines it should produce: ``("rejected", reason)``, ``("moved", seq,
    x, y, z)`` and/or ``("stopped", seq, x, y, z)``. Not modelled: the speed
    budget (``movement_too_fast``), sequence order, camp and entity checks; a
    server line the model does not predict fails the comparison instead.
    Of the corrected reasons only the area rejection is modelled: a
    ``movement_too_fast`` or ``camp_in_progress`` line is not predicted, so it
    fails the comparison (no journey produces one).
    A missing ``heading_delta`` counts as 0; ``None`` (a client-trace row
    without its raw payload) makes the sample not at rest, so it fails loudly.
    """
    a = areas[area]
    strip = a["max_rise"] is None
    corrected = a.get("corrected", ())
    pose, moving = list(start), False
    out = []
    for u in updates:
        x, y, z = u["position"]
        pd, vd = u["delta"][:2], u["delta"][2]
        hd, anim, seq = u.get("heading_delta", 0), u["animation"], u["update_sequence"]
        inside = a["x"][0] <= x <= a["x"][1] and a["y"][0] <= y <= a["y"][1]
        if strip:
            grounded = abs(z - a["floor_z"]) <= a["snap"]
            settled = a["floor_z"] if inside and grounded else None
        else:
            if abs(z - a["floor_z"]) <= a["snap"]:
                settled, grounded = a["floor_z"], True
            elif a["floor_z"] < z <= a["floor_z"] + a["max_rise"]:
                settled, grounded = math.trunc(z * 8.0) / 8.0, False
            else:
                settled, grounded = None, False
            settled = settled if inside else None
        if settled is None:
            lines = [("rejected", a["rejection"])]
            if a["rejection"] in corrected:  # answered with the server's pose, unless rate-limited
                lines.append(("corrected?", a["rejection"], *pose))
            out.append(lines)
            continue
        new = [server_quantize(x), server_quantize(y), settled]
        planar = math.hypot(new[0] - pose[0], new[1] - pose[1])
        still = pd[0] == 0 and pd[1] == 0 and vd == 0 and anim == 0
        at_rest = still and hd == 0
        if strip:
            changed = planar > 0
            stop_ok = pd[0] == 0 and pd[1] == 0
        else:
            changed = planar > 0 or new[2] != pose[2]
            stop_ok = grounded and still
        lines = []
        if changed and at_rest and (strip or grounded):
            lines, moving = [("moved", seq, *new), ("stopped", seq, *new)], False
        elif changed:
            lines, moving = [("moved", seq, *new)], True
        elif moving and stop_ok:
            lines, moving = [("stopped", seq, *new)], False
        if lines:
            pose = new
        out.append(lines)
    return out


# The position update's own rejections (play.rs ``update`` at b395aee and f44aee1). Other
# gameplay rejections, such as a target for a dead ID, are not the position model's.
POSITION_REJECTIONS = {"wrong_player", "stale_sequence", "non_finite_position", "outside_hunting_approach",
                       "outside_walkable_area", "camp_in_progress", "movement_too_fast"}


def server_lines(lines) -> list[tuple]:
    """Server trace lines in the simulator's shape: moved/stopped and position rejections, in order."""
    out = []
    for l in lines:
        if l.kind == "gameplay" and l.outcome in ("moved", "stopped"):
            out.append((l.outcome, int(l.fields["sequence"]), *l.xyz()))
        elif l.kind == "entry" and l.stage == "gameplay" and l.detail in POSITION_REJECTIONS:
            out.append(("rejected", l.detail))
        elif l.kind == "gameplay" and l.outcome == "position_corrected":
            out.append(("corrected", l.fields["reason"], *l.xyz()))
    return out


def align_model(expected: list[list[tuple]], actual: list[tuple]) -> list[list[tuple]]:
    """Match the server's lines to the model's, update by update; returns the lines each update produced.

    A ``("corrected?", ...)`` entry is optional: the server answers a rejection
    with a ``corrected`` line at the same pose unless its 1 s rate limit holds
    it back (``correction_schedule`` checks which). Raises on any other
    difference.
    """
    out, j = [], 0
    for index, lines in enumerate(expected):
        got = []
        for line in lines:
            if line[0] == "corrected?":
                if j < len(actual) and actual[j] == ("corrected", *line[1:]):
                    got.append(actual[j])
                    j += 1
                continue
            if j >= len(actual) or actual[j] != line:
                flat = [l for ls in expected for l in ls]
                raise CheckFailed(f"server trace differs from its position rule at update {index}: expected {line}, "
                                  f"logged {actual[j] if j < len(actual) else 'nothing'} (logged {actual[max(0, j - 2):j + 3]}; "
                                  f"{len(flat)} expected lines, {len(actual)} logged)")
            got.append(line)
            j += 1
        out.append(got)
    require(j == len(actual), f"server logged lines the rule does not predict: {actual[j:j + 5]}")
    return out


def expected_self_replies(produced: list[list[tuple]]) -> list[tuple]:
    """The reliable self OP_ClientUpdate replies 98fc209 sends, in order, from ``align_model``'s lines.

    One echo for each sample that logged a moved or stopped line, at that
    pose, and one correction for each ``corrected`` line, at its pose. Checked
    against a live session: 86 replies, positions in order.
    """
    out = []
    for index, lines in enumerate(produced):
        pose = [l for l in lines if l[0] in ("moved", "stopped")]
        if pose:
            out.append(("echo", index, list(pose[-1][-3:])))
        out.extend(("correction", index, list(l[-3:])) for l in lines if l[0] == "corrected")
    return out


def match_self_replies(expected: list[tuple], replies: list[dict], updates: list[dict] | None = None) -> list[tuple]:
    """Every reliable self reply in sequence order is the expected one, with nothing extra or missing.

    ``replies`` are the session's server-to-client ``0x7dfc`` rows for the
    player (first copy per sequence). With ``updates`` (same clock as the
    replies' ``monotonic``), each reply must also come at or after the sample
    it answers, so an earlier echo at the same pose cannot pass as a later
    correction. Returns (kind, update index, reply).
    """
    seqs = [r["sequence"] for r in replies]
    require(all(forward(a, b) for a, b in zip(seqs, seqs[1:])), f"self replies out of order: {seqs[:20]}")
    require(len(replies) == len(expected), f"{len(replies)} reliable self updates for {len(expected)} expected "
                                           f"(echoes and corrections): an unsolicited or missing self update")
    out = []
    for (kind, index, pose), reply in zip(expected, replies):
        require(list(reply["position"]) == pose, f"self update {reply['sequence']} at {reply['position']}, "
                                                  f"expected the {kind} at {pose}")
        if updates is not None:
            require(reply["monotonic"] >= updates[index]["t"],
                    f"self update {reply['sequence']} ({kind}) at {reply['monotonic']:.3f} precedes the sample it "
                    f"answers at {updates[index]['t']:.3f}")
        out.append((kind, index, reply))
    return out


def correction_schedule(updates: list[dict], produced: list[list[tuple]], *, interval: float, slack: float) -> dict:
    """The server's corrections keep its 1 s rate limit, reset by an accepted sample.

    ``updates`` carry capture times ``t``; ``produced`` is ``align_model``'s
    lines per update. A correction may follow a rejection only if none was
    sent within ``interval`` (less ``slack``) since the last accepted sample,
    and a rejection without one must fall within ``interval`` (plus ``slack``)
    of the previous correction with no accepted sample between.
    """
    last, gaps, held = None, [], 0
    for u, lines in zip(updates, produced):
        rejected = any(l[0] == "rejected" for l in lines)
        if not rejected:
            last = None  # an accepted sample resets the limit
            continue
        if any(l[0] == "corrected" for l in lines):
            if last is not None:
                gaps.append(round(u["t"] - last, 3))
                require(u["t"] - last >= interval - slack,
                        f"corrections {u['t'] - last:.3f} s apart with no accepted sample between")
            last = u["t"]
        else:
            since = "with none before" if last is None else f"{u['t'] - last:.3f} s after the last"
            require(last is not None and u["t"] - last < interval + slack,
                    f"a rejected sample at {u['t']:.3f} got no correction, {since}")
            held += 1
    return {"correction_gaps_s": gaps, "rejections_held_by_rate_limit": held}


def model_agrees(expected: list[list[tuple]], actual: list[tuple]) -> bool:
    """Whether the server's lines match the model, optional corrections included."""
    try:
        align_model(expected, actual)
        return True
    except CheckFailed:
        return False


def server_matches_model(expected: list[list[tuple]], actual: list[tuple]) -> None:
    if any(l[0] == "corrected?" for ls in expected for l in ls):
        align_model(expected, actual)
        return
    flat = [line for lines in expected for line in lines]
    if flat != actual:
        first = next((i for i, (e, a) in enumerate(zip(flat, actual)) if e != a), min(len(flat), len(actual)))
        raise CheckFailed(f"server trace differs from its position rule at line {first}: expected "
                          f"{flat[max(0, first - 2):first + 3]}, logged {actual[max(0, first - 2):first + 3]} "
                          f"({len(flat)} expected, {len(actual)} logged)")


def arc_on_server(lines: list[tuple], *, floor_z: float, max_rise: float, landing_sequence: int) -> dict:
    """A jump as the box server logs it: one unbroken airborne run, then grounded, then one stop.

    ``lines`` are the server's lines (simulator shape) from the command until
    its rest. The airborne ``moved`` lines (z above the floor) form one
    unbroken run (a jump in place logs nothing grounded before it: the pose
    has not changed), all before the only
    ``stopped``, which is on ``landing_sequence`` right after the grounded
    ``moved`` on that sequence. Airborne z is on the 1/8 grid, at most
    ``floor_z + max_rise``, and the run from the floor through the airborne
    samples back to the floor rises to one peak and falls (the floor ends make
    one airborne sample enough: the client sends at most every 280 ms, so a
    0.53 s jump shows one or two).
    """
    moved = [(i, l) for i, l in enumerate(lines) if l[0] == "moved"]
    air = [i for i, l in moved if l[4] > floor_z]
    require(air, f"no airborne moved line: {lines}")
    require(air == list(range(air[0], air[-1] + 1)), f"airborne lines are not one unbroken run: {lines}")
    stops = [i for i, l in enumerate(lines) if l[0] == "stopped"]
    require([lines[i][1] for i in stops] == [landing_sequence],
            f"server stops {[lines[i] for i in stops]}, expected exactly one on {landing_sequence}")
    stop = stops[0]
    require(air[-1] < stop, f"an airborne line after the stop: {lines}")
    before = lines[stop - 1] if stop > 0 else None
    require(before is not None and before[0] == "moved" and before[1] == landing_sequence and before[4] == floor_z,
            f"the stop does not follow a grounded moved line on {landing_sequence}: {lines}")
    zs = [lines[i][4] for i in air]
    require(all(z * 8 == int(z * 8) and z <= floor_z + max_rise for z in zs),
            f"airborne z off the 1/8 grid or above floor + {max_rise}: {zs}")
    path = [floor_z] + zs + [floor_z]
    peak = path.index(max(path))
    require(all(a <= b for a, b in zip(path[:peak], path[1:peak + 1]))
            and all(a >= b for a, b in zip(path[peak:], path[peak + 1:])),
            f"z from the floor through the arc does not rise to one peak and fall: {path}")
    return {"airborne_z": zs, "airborne_samples": len(zs), "moved_lines": len(moved), "stop": landing_sequence}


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
