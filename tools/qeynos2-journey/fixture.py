"""Pinned Qeynos2 hunting fixture used by the headless journey.

These values describe the fixture, not a server build. Build identity is
always measured from the binaries passed in. Sources: the server README and
tests/qeynos2.rs at 3939f187af2c357b759ad10ae5fb2d6ff4801077 and the
2026-11-24 fixture worklog in Operations.
"""

SERVER_MODE = "qeynos2-hunting"
CHARACTER = "Clientab"
ZONE_ID = 2
ZONE_NAME = "qeynos2"
# One world name for both servers (Brian, 2026-11-30): the native fixture's, which bump-eqemu-rust uses from PR 30.
WORLD_NAME = "Native Qeynos2"
WORLD_HOST = "127.0.0.1"

# Server model-origin seed pose on an empty state directory.
SEED_XYZ = (-925.0, 1194.0, 3.125)
SEED_HEADING = 0
# Headless subtracts this from wire Z to report its feet position.
CLIENT_FEET_OFFSET = 3.125
# Native lifts the player's own zone-entry spawn by 6/8 of a unit (bump-EQEmu client_packet.cpp:1757-1759), and
# the Rust server does too from bump-eqemu-rust PR 28 (f2bed59): a 3.125 pose goes out as 3.875.
SELF_SPAWN_Z_LIFT = 0.75

RAT_NAME_PREFIX = "a_large_rat"
RAT_SPAWN_ID = 10863
RAT_NPC_TYPE = 2011
RAT_MAX_HP = 11
RAT_INCARNATION = 1
DAMAGE_RANGE = (1, 3)

# The one movement command of the journey.
MOVE = {"kind": "move_for", "east": -1, "north": 0, "duration_ms": 200}
ATTACK_LEASE_MS = 2000

ENTRY_STAGES = (
    "login_accepted",
    "world_selected",
    "world_authenticated",
    "character_selected",
    "zone_endpoint",
    "zone_entered",
    "client_ready",
)

POSE_FORMAT = "qeynos2-pose-v1"
POSE_FILE = "clientab.pose"

# Headless clients coordination has selected, by executable SHA-256. Recorded
# in result.json as identity.client.validation_pin; never used as a gate.
# `attack_confirmation` marks a client whose attack-on receipt becomes
# `confirmed` by its first attributed swing (bump-eqoxide PR 13); the
# kill-respawn variant then asserts that receipt (`attack_receipt`). `wait_route` marks a client with
# POST /v2/player/wait (bump-eqoxide PR 20): only such a pinned client may run `ctl-wait` or
# `--parked-waits`.
VALIDATION_CLIENTS = {
    "76c7d51109020c95015916c428a73d0658f5867775fd42855bb42392097e19b8": {
        "revision": "eb68b874a8cc2eb785511f712b4a572e23616e1c", "role": "routine", "launcher_contract": True,
        "attack_confirmation": True, "wait_route": True,
        "ctl_sha256": "6394bc0b51943b5a8785d219e2c31c98089ceb7bb8da263d64f64f7835060c29"},
    "453b541394cbbf8f0eefcbe19e426926cc5bbe9e73ceb829e71419745a579665": {
        "revision": "4e01bd7345576ef511e86f928a5015eeed828653", "role": "previous_routine", "launcher_contract": True,
        "attack_confirmation": True,
        "ctl_sha256": "cd76a5efadf14f3dcda841f1cbef3d64e2473e474e3ab8f67951c5d96e43d757"},
    "e95528a790a680b976443b4b5be5af3411c48b9606b77df67d5118d00403c7a4": {
        "revision": "fb883ca5fcf02806fce18a5b4902f7f3fb87a3a9", "role": "historical", "launcher_contract": True,
        "attack_confirmation": True},
    "d9ac239ec71e5d08cc611d51ff249e1b3d85963714af5934b3483b59c67551bc": {
        "revision": "ca15a3941a90742aa4425f0b2a2ddb7a6e0c8d38", "role": "historical", "launcher_contract": True,
        "attack_confirmation": True},
    "a946b53487819d8f84c87dbec09d642850fb7e162b492f6c713ce948fc7e159c": {
        "revision": "a297c1a2491590dc31f8bfd0fb0a525c45855d4e", "role": "historical", "launcher_contract": True,
        "attack_confirmation": True},
    "a58dcdcdec6130e36b19192b745b337fd753ae02fb98eebc5f36e57b9ef9cb6b": {
        "revision": "ab56712f65c455990b4d05d882da733a5347e584", "role": "historical", "launcher_contract": True},
    "ae3b5fbb3abadee6b87f174c05636713ec2641ca3b40a4c1df26aab06554e5fd": {
        "revision": "1097f4689e4889c59fba7a1244d962c353406b31", "role": "historical", "launcher_contract": True},
    "61a029a44de603a59d6b64c0094420a461f8ea999d76c4cc09a5ea279599c639": {
        "revision": "74394d3754cfcccd7b47df8967e0367a544e0c22", "role": "historical"},
    "af425c5748312f9d67a0a3c0fa94f04f2031f8d73383f1dfbb5ba7af72b65aa9": {
        "revision": "64492b63f8fb7f6f2f33c835b7211328d79957ff", "role": "historical"},
    "b8d56995fe2843bea1ccb6687e31f0b15783e393b47ba3cbe066fcda381a6c8b": {
        "revision": "9623e8a451b8794ec56649271b738eddb5ca1c20", "role": "historical"},
    "de96afb5d6458fe9c0601cccb02b2d2430891ec98203943da5d68ec2fd14be50": {
        "revision": "fea4596cd14e9b61883e58966ad7d26150715914", "role": "historical"},
    "6271c614d1668d2966f68867e2cdab50df6b94f4c8339a37c1750c564c460505": {
        "revision": "d034b7eafae6a0c9cbd4461da6a09a847d61ba4a", "role": "older_client_check"},
}

# Pinned map inputs. The client's geometry digest is the .map SHA-256.
PINNED_MAPS = {
    "qeynos2.map": "040343c54e3b02bfd1637ce8fca8839dd676e17c41fb24c042ccfa0bd649435c",
    "qeynos2.wtr": "237d114e3b60a839c9ee0b2cba23dc4221057afc7add8aabae55ee61e89c4bdc",
}

# Ordered journey milestones. The host owns inputs, environment and cleanup;
# the guest owns the rest.
HOST_PRE = ("inputs", "environment")
GUEST = (
    "observer_self_check",
    "server_start",
    "entry",
    "move",
    "stop",
    "target",
    "hit",
    "camp",
    "restart",
    "relog",
)
HOST_POST = ("cleanup",)
MILESTONES = HOST_PRE + GUEST + HOST_POST
# Milestone statuses that do not fail a run. `not_applicable` is used for
# observer_self_check in client-api evidence mode, which has no known-traffic
# control (the result says so: known_traffic_control: false), and for
# attack_receipt when attack confirmation is not required (an older client).
def passing(milestone: dict, evidence_mode: str, attack_confirmation: str = "auto") -> bool:
    """`not_applicable` passes only for those two milestones in those two modes."""
    if milestone.get("status") == "pass":
        return True
    if milestone.get("status") != "not_applicable":
        return False
    name = milestone.get("name")
    return ((name == "observer_self_check" and evidence_mode == "client-api")
            or (name == "attack_receipt" and attack_confirmation != "required"))

# Journey variants. "routine" is the default ~40 s run. "kill-respawn" uses the
# server's fast-respawn mode (bump-eqemu-rust 75e8ffd src/main.rs:22-25,
# src/rof2/content.rs:166) and adds five milestones between hit and camp.
KILL_RESPAWN = GUEST[:GUEST.index("hit") + 1] + ("kill", "attack_receipt", "death", "no_swing_after_death", "respawn") \
    + GUEST[GUEST.index("hit") + 1:]
# Motion: goto, face and jump (bump-eqoxide fb883ca), all on the server's strip.
MOTION = ("observer_self_check", "server_start", "entry", "goto_stopped", "goto_arrived", "goto_timeout",
          "goto_z_mismatch", "face_heading", "face_entity", "jump", "jump_stop", "camp", "restart", "relog")
# On the box profile (bump-eqemu-rust f44aee1) the motion variant also goes
# 30-60 units, jumps while running, approaches the rat from the north and
# leaves the accepted area.
MOTION_BOX = MOTION[:MOTION.index("jump_stop") + 1] + (
    "goto_long", "jump_running", "goto_outside", "approach_rat", "target", "hit", "kill", "attack_receipt",
    "death", "no_swing_after_death", "respawn") + MOTION[MOTION.index("camp"):]
VARIANTS = {
    "routine": {"server_mode": SERVER_MODE, "milestones": GUEST},
    # A wrong password ends a launcher-contract client with exit 4 (login_failed).
    "login-failure": {"server_mode": SERVER_MODE,
                      "milestones": ("observer_self_check", "server_start", "login_failure")},
    "kill-respawn": {"server_mode": "qeynos2-hunting-fast", "milestones": KILL_RESPAWN},
    "motion": {"server_mode": SERVER_MODE, "milestones": MOTION},
    # One session driven through eqoxide-headless-ctl (bump-eqoxide 4e01bd7), and a short-password launch.
    "ctl": {"server_mode": SERVER_MODE,
            "milestones": ("observer_self_check", "server_start", "ctl_launch", "ctl_goto", "ctl_resume", "ctl_wait",
                           "ctl_camp", "ctl_bad_password", "ctl_stop", "ctl_files", "ctl_redaction")},
    "ctl-short": {"server_mode": SERVER_MODE, "milestones": ("observer_self_check", "server_start", "ctl_short")},
    "ctl-wait": {"server_mode": SERVER_MODE,
                 "milestones": ("observer_self_check", "server_start", "wait_launch", "wait_motion", "wait_combat",
                                "wait_timeout", "wait_limit", "wait_cli", "wait_report")},
}
CTL_VARIANTS = ("ctl", "ctl-short", "ctl-wait")


def variant_milestones(variant: str, area: str | None = None) -> tuple:
    if variant == "motion" and area in BOX_AREAS:
        return MOTION_BOX
    return VARIANTS[variant]["milestones"]


def variant_server_mode(variant: str, area: str | None = None) -> str:
    """The box motion run kills the rat and waits for its respawn: the fast-respawn mode."""
    if variant == "motion" and area in BOX_AREAS:
        return "qeynos2-hunting-fast"
    return VARIANTS[variant]["server_mode"]


# The native baseline (native.py, central-92xq) checks outcomes only: it has
# no typed server trace, so its milestones are its own.
NATIVE_VARIANTS = {
    "routine": ("observer_self_check", "server_start", "entry", "move", "stop", "target", "hit", "camp",
                "restart", "relog"),
    "kill-respawn": ("observer_self_check", "server_start", "entry", "move", "stop", "target", "hit", "kill",
                     "respawn", "camp", "restart", "relog"),
}
# Native releases by source revision: the hash of each binary a native
# bundle must carry to be recorded as that pin (a different bundle is
# recorded, not refused). bf50825 is bump-EQEmu master as released in
# ~/.local/share/eqemu-login/records/release-manifest.json.
NATIVE_RELEASES = {
    "bf50825db4d61a7b45026f5335975316615454f2": {
        "loginserver": "9ac2883068a12325550d25866814d0fd5ce46acd0e2a4545920d986647a1386e",
        "world": "537d2b3b7969cfe9f44d33624e175cf3ab31d7634a13f217a2ebae90ad863d55",
        "zone": "14b2d696c349fdf27d225a9371660b1d87223d3fdd6869af230cc6b9557aa36a",
        "shared_memory": "dafd16f3429517db3e2dba35868b59fcb917094a26ff0aec38f00132a8c95323"},
}


def milestones(variant: str, area: str | None = None) -> tuple:
    return HOST_PRE + variant_milestones(variant, area) + HOST_POST


# Rust servers by source revision. `area` is the server's accepted movement
# area, which the motion variant's goals and checks follow; `run --server-area`
# overrides it, and a motion run needs one. The binary hash is the build
# Stack's `build-server` produced for that revision; a different binary is
# recorded, not refused.
SERVER_REVISIONS = {
    # bump-eqemu-rust PR 24 on PR 23 on PR 22: no self echo, no OP_TargetCommand, respawn on 0x5089.
    # Its box reaches y 1339 (PR 21); no goal goes past y 1244, so box-corrected still models it.
    # bump-eqemu-rust PR 30's merge (tree of 23b46f3): the world name Native Qeynos2, on PRs 27-29.
    "78f2d4505acf54c42fdf421a30b170571e9c3a7a": {
        "role": "routine", "area": "box-corrected",
        "binary_sha256": "6c95f5381e70c2766ed2343858a19ba0b8434048b1b0c0a3069e1c777af8cdd8"},
    # bump-eqemu-rust main after PR 28 (tree of f2bed59): native's self-spawn z lift and spawn fields.
    "4070fad4658ab938f99bf4c74fecde90902a1ea4": {
        "role": "previous", "area": "box-corrected",
        "binary_sha256": "6f26f9ed8ab67fb6e529cf490c8211914698f406ade6fcd14d12b467b9b30400"},
    "a869a55018cf84916a5e2cbf6d22b441f9b4d58f": {
        "role": "historical", "area": "box-corrected",
        "binary_sha256": "07135a76ed81ecafac7c4239359b7ef483497c8df005e2bd520b526c04cc5b34"},
    "98fc209e1e8e07bddf2d1a5d575319aa097b132b": {
        "role": "historical", "area": "box-corrected",
        "binary_sha256": "05e6144d393f956f24fe799d94dccabf679c0e9a07375ace52d5d4db2119f137"},
    "f44aee173cc9dde6c730018aac724f270507d17f": {
        "role": "historical", "area": "box",
        "binary_sha256": "ca977b73636a43374b853a33db8e720ba4601a1b1f1ab87744ac3e0e867d58fa"},
    "b395aee6ac435a8c4e166b7add2557264125c4b1": {
        "role": "historical", "area": "strip",
        "binary_sha256": "c680d05228336ac290b5f017ab61bd59acd5b7827d8a9969a5789530eac6e915"},
}
# The server's position rule (bump-eqemu-rust src/rof2/play.rs ``update``).
# strip (b395aee): x/y on the strip and |z - floor| <= snap, z stored as the
# floor, a stop needs only a zero planar delta. box (f44aee1, content.rs
# ``Walkable``): x/y in the box; z within snap of the floor is grounded and
# snaps to it, up to floor + max_rise it is airborne and truncated to 1/8; a z
# change is a move; only a grounded sample can stop.
SERVER_AREAS = {
    "strip": {"x": (-934.0, -924.0), "y": (1193.5, 1194.5), "floor_z": 3.125, "snap": 1.0, "max_rise": None,
              "rejection": "outside_hunting_approach"},
    "box": {"x": (-985.0, -865.0), "y": (1134.0, 1254.0), "floor_z": 3.125, "snap": 1.0, "max_rise": 8.0,
            "rejection": "outside_walkable_area"},
    # 98fc209: the box, and a rejected position for these reasons is answered with a reliable self
    # OP_ClientUpdate at the server's pose and a `position_corrected` line, at most once a second
    # until a sample is accepted (play.rs take_correction, front/zone.rs CORRECTED_REJECTIONS).
    "box-corrected": {"x": (-985.0, -865.0), "y": (1134.0, 1254.0), "floor_z": 3.125, "snap": 1.0, "max_rise": 8.0,
                      "rejection": "outside_walkable_area",
                      "corrected": ("outside_walkable_area", "movement_too_fast", "camp_in_progress"),
                      "correction_interval": 1.0},
}
BOX_AREAS = ("box", "box-corrected")


# Kill-and-respawn timing. Swings repeat every 3.5 s (src/rof2/melee.rs:10);
# fast respawn is 10 s (src/main.rs:22-29, src/rof2/content.rs:166). Lease
# renewals go at fixed offsets after each observed hit, clear of the next due
# swing. After the death a LeaseKeeper renews every HOLD_RENEW seconds so the
# client's attack stays on through the respawn (renewals send nothing from
# bump-eqoxide 74394d3); the server keeps auto-attack waiting with no target
# (b395aee src/rof2/zone.rs:535) and resumes it on the re-target.
KILL_HITS = (4, 11)  # 11 HP at 1-3 per hit, counting the routine first hit
KILL_LEASE_MS = 5000
# The camp command's own OP_AutoAttack 0 comes within this of the command; a lease expiry cannot
# (the lease is renewed just before the camp and lasts KILL_LEASE_MS).
CAMP_ATTACK_OFF_S = 2.0
# The camp command must follow the renewal within this, so 1 + 2 s stays well inside the 5 s lease even if the
# client starts the lease slightly before the renewal request (central-lo29).
CAMP_COMMAND_AFTER_RENEWAL_S = 1.0
RENEW_AFTER_HIT = (1.0, 2.0, 3.0)  # seconds after each observed hit; the next swing is due at 3.5
KILL_TIMEOUT = 60.0
REPEAT_DELAY = 3.5  # server swing interval, src/rof2/melee.rs:10
STALE_OBSERVE = 4.5  # observe one swing interval plus margin after the death
ROSTER_TIMEOUT = 3.0
RESPAWN_TIMEOUT = 20.0  # after the death was first observed
RESPAWN_DELAY_RANGE = (5.0, 20.0)  # delete-to-new-spawn wire gap accepted
STALE_TARGET_WAIT = 2.0
FAST_RESPAWN = 10.0  # src/rof2/content.rs:166
RESPAWN_MARGIN = 1.0  # the dead-ID probe must finish this long before it
HOLD_RENEW = 2.0  # lease renewal interval after the kill (lease 5 s, respawn 10 s)
RECEIPT_SETTLE = 2.0  # wait for a renewal receipt to become terminal
REARM_COMMAND = "journey-attack-k1"  # the attack that turns attack on again in `kill`
TARGET_COMMAND = "journey-target-1"  # the target the re-arm attacks under
# Attack confirmation (bump-eqoxide a297c1a docs/headless-player.md "Attack
# receipts"): the confirming swing is a weapon swing (damage type 0, 1, 4 or
# 36, no spell), a hit or miss, arriving >= 400 ms after the on's cumulative ACK.
MELEE_DAMAGE_TYPES = (0, 1, 4, 36)
NO_SPELL = 0xFFFF
MIN_ACK_TO_SWING_MS = 400
OBSERVER_TIME_SLACK = 0.010  # observer vs client capture-time jitter, against the client's timing claim
CLIENT_TIME_SLACK = 0.0005  # client-clock times are whole ms; absorbs float rounding only
# The client stamps the ACK when it processes it, so it may understate the
# ACK-to-swing gap by its processing delay (live: about 5 ms); a bound, not a
# native figure. In client-api mode there is no independent ACK time: the
# implied ACK (swing arrival minus the claim) must fall within this of the
# on's send (live: about 11 ms on loopback), or a false claim could hide a
# skipped swing. A fixture assumption, recorded in the evidence.
MAX_CLAIM_UNDERSTATE = 0.250
MAX_SEND_TO_ACK_MS = 250
RIPOSTE_HOLD_MS = 250  # a qualifying swing is held this long before it confirms (a297c1a docs)
REARM_POLL = 0.1  # receipt sampling interval for the re-arm during the kill
RESUME_TIMEOUT = 4.5  # re-target to resumed swing: the timer is already past due
READY_LINE_TIMEOUT = 2.0  # EQOXIDE_READY after the state poll reports Ready
CAMP_TRACE_POLL = 0.1  # client-trace refresh interval during the camp (client-api blind window)
STDOUT_LIMIT = 64 * 1024  # launcher stdout is three short records
OBSERVER_SETTLE = 0.5  # observer drain after the client exits
LOGIN_FAILURE_TIMEOUT = 30.0

# Waits (seconds).
SERVER_START_TIMEOUT = 10.0
READY_TIMEOUT = 90.0
MOTION_EXPIRE_TIMEOUT = 2.0
# The older client d034b7e sends its resting position only at a 1300 ms
# keepalive and the first stationary packet about 1300 ms later, so the
# server's stopped sample can lag the stop command by ~2.6 s. Clients fea4596,
# 9623e8a, 64492b6, 74394d3, 1097f46 and ab56712 (the verified revisions) send
# a rest update on the first step at rest.
STOP_TIMEOUT = 8.0
STOP_QUIET = 0.5
TARGET_TIMEOUT = 3.0
HIT_TIMEOUT = 2.0
ATTACK_OBSERVE = 2.3
WIRE_ACK_TIMEOUT = 3.0
CAMP_TIMEOUT = 60.0
SERVER_STOP_TIMEOUT = 10.0
CHILD_STOP_TIMEOUT = 20.0
LOG_LIMIT_BYTES = 64 * 1024 * 1024


# Motion variant. The Rust server accepts positions only for x in [-934, -924]
# and |y - 1194| <= 0.5, z within 1 of 3.125 (b395aee src/rof2/play.rs
# ``hunting_xy``), so a goto longer than about 10 units is unreachable here.
GOTO_TOLERANCE = 1.0  # the API minimum
GOTO_TIMEOUT_MS = 5000
GOTO_COMPLETION_TIMEOUT = 6.0
GOTO_STOP_GOAL = (-933.75, 1194.0)  # from the seed at -925: 8.75 units west
GOTO_STOP_AFTER = 0.1  # seconds after the goto's claim was read (settled receipt); the walk takes about 0.25 s
GOTO_ARRIVE_GOAL = (-932.5, 1194.0)
GOTO_TIMEOUT_GOAL = (-924.25, 1194.0)
GOTO_SHORT_TIMEOUT_MS = 100
GOTO_Z_GOAL = (-931.0, 1194.0)
GOTO_Z_ABOVE = 10.0  # goal z above the body's feet; the strip is flat
GOTO_Z_TOLERANCE = 1.0
STOP_FLUSH_BOUND_MS = 280  # the stop-flush figure Stack measured at fea4596 (6/6 within 280 ms)
SERVER_STEP = 0.125  # the server truncates coordinates to 1/8
MOTION_SETTLE = 0.2
REST_FINAL_WATCH = 0.35  # past one 280 ms moving throttle: a stray moving update after a rest would show
GROUND_WIRE_Z = 3.125  # the strip's floor on the wire (the state reports feet, 3.125 lower)
# The client's collision floor across the field is flat to float noise: a live
# rest 50 units north had wire z 3.1249924 (feet -7.6e-6). Far below the
# server's 1/8 grid and any real elevation.
GROUND_Z_NOISE = 0.01
SERVER_STOP_WAIT = 2.0
CAPTURE_DRAIN = 1.0  # wait for the observer to hold every traced update
SERVER_STOP_POLL = 0.005  # server log polling while timing its stop
EVENT_TIMEOUT = 5.0
FACE_COMPLETION_TIMEOUT = 3.0
FACE_HEADING = 180.0  # degrees CCW from north: south
FACE_ENTITY_DEGREES = 1.0
ARC_REJECTION = "outside_hunting_approach"  # the server's answer to a sample above z 4.125
JUMP_LAND_TIMEOUT = 3.0
JUMP_AFTER_LAND = 1.0  # watch this long after the landing rest; the next keepalive is 1.3 s after it
STRIP_MIDDLE_X = -929.0
JUMP_STOP_WEST = (-933.5, 1194.0)
JUMP_STOP_EAST = (-924.5, 1194.0)

# Box profile (f44aee1) motion goals, all on the flat field (content.rs QEYNOS2_FIELD).
GOTO_LONG_NORTH = 50.0  # units north of wherever jump_stop ended
JUMP_RUN_WEST = 40.0
JUMP_RUN_AFTER = 0.4  # seconds into the run before the jump
RAT_XYZ = (-935.0, 1194.0, 9.125)  # content.rs LARGE_RAT; melee reach 8 in 3-D (melee.rs REACH)


def fixture_rats(entities: list[dict], *, live: bool = True) -> list[dict]:
    """Roster NPC rats at spawn 10863's XY. Qeynos2 can hold other rats (bump-eqemu-rust PR 21 adds
    spawn 10865), so the journey's rat is chosen by its spawn point, not by being the only one."""
    return [e for e in entities if e["name"].startswith(RAT_NAME_PREFIX) and e["npc"]
            and not (live and e["dead"]) and all(abs(a - b) <= 1.0 for a, b in zip(e["position"][:2], RAT_XYZ[:2]))]
APPROACH_RAT_GOAL = (-935.0, 1198.0)  # north of the rat: planar <= 5.29 keeps it in reach at dz 6
OUTSIDE_GOAL_X = -995.0  # 10 units past the box's west edge
RETURN_GOAL_X = -975.0
MELEE_REACH = 8.0  # bump-eqemu-rust f44aee1 src/rof2/melee.rs REACH, 3-D
MODEL_SYNC = 1.0  # wait this long for the server's lines to catch up with its rule
JUMP_AIR_MS = 450  # under the documented 0.52 s in the air (docs "No rest update in mid-air")
JUMP_STOP_BOX_WEST = 20.0  # box profile: jump_stop's goto lasts about 0.57 s, past the jump and the stop
FEET_TO_ORIGIN = 3.125  # RoF2 model origin above the feet (the state reports feet, the wire the origin)
# box-corrected: leaving the box (bump-eqemu-rust 98fc209, central-87y2.14)
OUTSIDE_NEAR = 30.0  # goal this far past the west edge: corrections bring the pair together at rest
OUTSIDE_FAR = 80.0  # well beyond 45: the goto keeps being corrected and ends on its timeout
OUTSIDE_FAR_TIMEOUT_MS = 4000
OUTSIDE_FAR_REPEATS = 5
CONVERGE_TIMEOUT = 6.0  # wait this long after the goto for the client to rest and match the server
CORRECTION_SLACK = 0.02  # capture-time jitter allowed against the server's 1 s interval: a violation
# smaller than this is not detectable (the trace has no timestamps)
RETURN_MIN_STEP = 5.0
CORRECTION_QUIET = 0.1  # a snapshot ending on a correctable rejection must stay unchanged this long

# ctl variants (bump-eqoxide 4e01bd7 eqoxide-headless-ctl)
CTL_LAUNCH_TIMEOUT_MS = 120000
CTL_GOTO_GOAL = (-940.0, 1194.0)
CTL_MOVE = {"east": -1, "north": 0, "duration_ms": 200}
CTL_EVENT_TIMEOUT = 10.0
CTL_PENDING_TIMEOUT = 5.0
CTL_RESUME_TRIES = 3  # attempts to deliver an interrupted PUT to the frozen client
CTL_SEND_GRACE = 0.1  # after the CLI connects, its PUT is written at once; allow this before killing it
CTL_SPEED = 35.0  # the headless client's run speed (units/s): one 200 ms move travels about 7
CTL_TRAVEL_SLACK = 1.0
# ctl-short draws a 7-character lowercase password per run (ctl.short_password); none is committed.
CTL_STATE_SETTLE = 2.0  # wait this long for a state snapshot that shows the goto at rest
CTL_SUPERVISOR_EXIT = 1.0  # after the stops, let supervisors finish their records before the /proc sweep
CTL_EVENT_DRAIN = 1.0

# ctl-wait variant and parked waits (bump-eqoxide eb68b87, POST /v2/player/wait)
WAIT_LIMIT = 16  # concurrent waits; the 17th gets 429 wait_limit_reached
WAIT_DEADLINE_SLACK = 0.5  # a CLI return later than its timeout by more than this is flagged
WAIT_CAUSE_TIMEOUT = 1.0  # how long to look for a wait's cause in the observer's rows
WAIT_FAR_GOAL = (-980.0, 1194.0)  # inside the box, out of reach in WAIT_FAR_TIMEOUT_MS
WAIT_FAR_TIMEOUT_MS = 300
WAIT_PROMPT_MS = 2000  # the impossible wait (30 s timeout) must return well inside this
WAIT_LEG2 = (-940.0, 1198.0)
WAIT_MOVE = {"east": 1, "north": 0, "duration_ms": 100}  # about 3.5 units east, toward the rat's north side
WAIT_FACE_HEADING = 90.0
WAIT_RENEWAL_LEASE_MS = 500
WAIT_PLAIN_TIMEOUT_MS = 500
WAIT_PARK_TIMEOUT = 10.0
WAIT_PARK_SETTLE = 0.3  # after the 16th connection, let its body be read and registered
WAIT_REUSE_TIMEOUT_MS = 8000  # 16 waits started at once after the kill: each must time out, none refused
WAIT_REAP_TIMEOUT = 20.0
WAIT_HOLD_SLACK_MS = 20  # observer capture vs the client's arrival time of the swing
PARKED_WAIT_TIMEOUT_MS = 120000  # the route's maximum; a parker re-registers at once
PARKED_RETRY = 0.1
PARKED_PROBE_TRIES = 5
PARKED_REPLY_LIMIT = 1 << 20  # a parked wait reply larger than this is recorded as unexpected
PARKED_READY_TIMEOUT = 3.0  # at a client's Ready, how long its parkers may take to reconnect
