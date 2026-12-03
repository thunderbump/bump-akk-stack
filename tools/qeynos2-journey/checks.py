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


def player_damage(rows, player: int) -> list[dict]:
    """The player's own OP_Damage replies, first copy per (peer, sequence): hits (damage > 0) and misses (0).

    The rat's swings at the player (bump-eqemu-rust's native combat, as native) are not counted.
    """
    return [r for r in unique_replies(rows, "0x6f15") if r.get("source") == player]


def melee_wire(hits, proof: list[dict], *, player: int, rat: int, max_hp: int, misses=()) -> tuple[list, list]:
    """The player's swings on the wire match the trace's ``melee_hit`` and ``melee_miss`` lines.

    A miss has one OP_Damage with damage 0. Each landed hit has one OP_Damage
    with the matching damage and a health reply with the remaining HP percent.
    Health replies can repeat a percent the rat reached, including 100 % on target.
    Returns the landed damage rows and the health rows.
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
    require(len(damage_rows) == len(hits) and len(miss_rows) == len(misses),
            f"{len(damage_rows)} landed / {len(miss_rows)} missed OP_Damage for {len(hits)} hits "
            f"and {len(misses)} misses")
    for row in miss_rows:
        require(row["damage"] == 0 and row["type"] in PLAYER_DAMAGE_TYPES and row["spell"] == 0xFFFF,
                f"miss packet {row}")
    percents = {hp_percent(max_hp, max_hp)} | {hp_percent(int(l.fields["hp_after"]), max_hp) for l in hits}
    for line, d in zip(hits, damage_rows):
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

    Catches a duplicate OP_Damage sent under a new sequence after the hit milestone checked its counts.
    """
    swings = player_damage(rows, player)
    landed = [r for r in swings if r["damage"] > 0]
    require(len(landed) == len(hits) and len(swings) - len(landed) == len(misses),
            f"{len(landed)} landed / {len(swings) - len(landed)} missed OP_Damage for {len(hits)} hits "
            f"and {len(misses)} misses at the final check")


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


def hp_percent(hp: int, max_hp: int) -> int:
    return hp * 100 // max_hp
