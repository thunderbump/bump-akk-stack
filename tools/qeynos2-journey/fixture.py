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
ZONING_START_XYZ = (-625.0, 1300.0, 3.125)  # central-5xob, open ground south of the qeynos2.wtr north line
ZONING_START_HEADING = 0  # central-5xob, native north (+y)
HILLS_ZONE_ID = 4  # pinned dump: zone.zoneidnumber
HILLS_ZONE_NAME = "qeytoqrg"  # pinned dump: zone.short_name
HILLS_PORT = 7002  # central-5xob, native static zone port after Qeynos2's 7001
HILLS_RAT_SPAWN_ID = 4451  # pinned dump: spawn2.id, spawngroup 6386
HILLS_RAT_NPC_TYPE = 4024  # pinned dump: spawngroup 6386's sole spawnentry, level 3 a_large_field_rat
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
# The player's damage per landed hit: native's formula gives Clientab's club 1-8 (the Rust server gave 1-3
# before central-yzof.13).
DAMAGE_RANGE = (1, 8)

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

POSE_FORMATS = ("qeynos2-pose-v1", "qeynos2-pose-v2")  # v2 adds experience (bump-eqemu-rust central-yzof.14)
POSE_FILE = "clientab.pose"

# Headless clients coordination has selected, by executable SHA-256. Recorded
# in result.json as identity.client.validation_pin; never used as a gate.
VALIDATION_CLIENTS = {
    "76c7d51109020c95015916c428a73d0658f5867775fd42855bb42392097e19b8": {
        "revision": "eb68b874a8cc2eb785511f712b4a572e23616e1c", "role": "routine", "launcher_contract": True},
    "453b541394cbbf8f0eefcbe19e426926cc5bbe9e73ceb829e71419745a579665": {
        "revision": "4e01bd7345576ef511e86f928a5015eeed828653", "role": "previous_routine", "launcher_contract": True},
    "e95528a790a680b976443b4b5be5af3411c48b9606b77df67d5118d00403c7a4": {
        "revision": "fb883ca5fcf02806fce18a5b4902f7f3fb87a3a9", "role": "historical", "launcher_contract": True},
    "d9ac239ec71e5d08cc611d51ff249e1b3d85963714af5934b3483b59c67551bc": {
        "revision": "ca15a3941a90742aa4425f0b2a2ddb7a6e0c8d38", "role": "historical", "launcher_contract": True},
    "a946b53487819d8f84c87dbec09d642850fb7e162b492f6c713ce948fc7e159c": {
        "revision": "a297c1a2491590dc31f8bfd0fb0a525c45855d4e", "role": "historical", "launcher_contract": True},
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
# Pinned Hills maps for central-5xob, staged only for zoning holds.
ZONING_MAPS = {
    "qeytoqrg.map": "09a292cf182d37c6b0c98bda49777e84306fc9d40d788940b269cae0381ba942",
    "qeytoqrg.wtr": "79adf1c74d5343b8d679f7f356e7d181b83f1531d148ab1dacbcf7e59a528662",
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


def passing(milestone: dict) -> bool:
    return milestone.get("status") == "pass"


VARIANTS = {
    "routine": {"server_mode": SERVER_MODE, "milestones": GUEST},
    # One hand-played stock RoF2 client session on published ports (central-ojv4.3), as NATIVE_VARIANTS["hold"].
    # Both rats respawn after 10 s, as native's hold does (native.content_sql), for the stock client's second round.
    "hold": {"server_mode": "qeynos2-hunting-fast", "milestones": ("observer_self_check", "server_start", "hold")},
}


# The native baseline (native.py, central-92xq) checks outcomes only: it has
# no typed server trace, so its milestones are its own.
NATIVE_VARIANTS = {
    "routine": ("observer_self_check", "server_start", "entry", "move", "stop", "target", "hit", "camp",
                "restart", "relog"),
    # One hand-played stock RoF2 client session on published ports (central-9lwd): no headless journey.
    "hold": ("observer_self_check", "server_start", "hold"),
}
NATIVE_PORTS = (5999, 9000, 7001)  # native login, world and zone UDP ports, published in a hold run
# A test-only override of one native rule_values row (`run --native-rule`), e.g. Network:CompressZoneStream=false.
NATIVE_RULE = r"[A-Za-z]+:[A-Za-z0-9_]+=[A-Za-z0-9._-]+"
HOLD_ADDRESS = "192.168.1.230"  # the one host address a hold run publishes on (Brian, 2026-11-30)
# Set for the Rust server in a hold run: it advertises this address and binds NATIVE_PORTS (bump-eqemu-rust).
RUST_PUBLIC_HOST_ENV = "BUMP_EQEMU_RUST_PUBLIC_HOST"
# Native releases by source revision: the hash of each binary a native
# bundle must carry to be recorded as that pin (a different bundle is
# recorded, not refused). The spec is 3486590: bf50825 plus the two exit
# fixes on bump-EQEmu spec/bf50825 (PR 121, zone teardown at a tick boundary;
# PR 123, the event loop outlives handles closed at exit; central-jlnx), built
# with bf50825's release recipe; its manifest is in
# ~/.local/state/eqemu-rust-journey/native-releases/34865907d/. bf50825 is
# bump-EQEmu master as released in
# ~/.local/share/eqemu-login/records/release-manifest.json, kept for the
# runs and references recorded with it.
NATIVE_RELEASES = {
    "34865907d684df571c568948730f2ddadf520fe3": {
        "loginserver": "8676c05bee6e22c5746c737e6f8ed106424b8731b4cb7a972e12e8c5e955733e",
        "world": "f7e33ae5729caea419318eb61cc361b0b431182435f54f44661448fd840f6ad7",
        "zone": "8e467cd5b0ec0cef108b438986bf292b4a1beecc5a87e503313a66e0056b30c2",
        "shared_memory": "64c21216685451177e249996fde6aa4024fc10e18c3b9fbcbbc72228ecf4e74e"},
    "bf50825db4d61a7b45026f5335975316615454f2": {
        "loginserver": "9ac2883068a12325550d25866814d0fd5ce46acd0e2a4545920d986647a1386e",
        "world": "537d2b3b7969cfe9f44d33624e175cf3ab31d7634a13f217a2ebae90ad863d55",
        "zone": "14b2d696c349fdf27d225a9371660b1d87223d3fdd6869af230cc6b9557aa36a",
        "shared_memory": "dafd16f3429517db3e2dba35868b59fcb917094a26ff0aec38f00132a8c95323"},
}


# Rust servers by source revision. The binary hash is the build
# Stack's `build-server` produced for that revision; a different binary is
# recorded, not refused.
SERVER_REVISIONS = {
    # bump-eqemu-rust main after PR 37 (central-ojv4.1): the zone closes the session after OP_Logout, as native does,
    # so the client records server_disconnect at camp and relog; with PR 36's opt-in public host.
    "27e1fe2ad1126808b8a0a928fdb36fe09bf1b0bc": {
        "role": "routine",
        "binary_sha256": "69d2aefb26cdd1004fe6f4cd5f49fe9c3f81ee9c7d38bbf3abbec7a8c026b182"},
    # bump-eqemu-rust PR 24 on PR 23 on PR 22: no self echo, no OP_TargetCommand, respawn on 0x5089.
    # bump-eqemu-rust PR 30's merge (tree of 23b46f3): the world name Native Qeynos2, on PRs 27-29.
    "78f2d4505acf54c42fdf421a30b170571e9c3a7a": {
        "role": "previous",
        "binary_sha256": "6c95f5381e70c2766ed2343858a19ba0b8434048b1b0c0a3069e1c777af8cdd8"},
    # bump-eqemu-rust main after PR 28 (tree of f2bed59): native's self-spawn z lift and spawn fields.
    "4070fad4658ab938f99bf4c74fecde90902a1ea4": {
        "role": "historical",
        "binary_sha256": "6f26f9ed8ab67fb6e529cf490c8211914698f406ade6fcd14d12b467b9b30400"},
    "a869a55018cf84916a5e2cbf6d22b441f9b4d58f": {
        "role": "historical",
        "binary_sha256": "07135a76ed81ecafac7c4239359b7ef483497c8df005e2bd520b526c04cc5b34"},
    "98fc209e1e8e07bddf2d1a5d575319aa097b132b": {
        "role": "historical",
        "binary_sha256": "05e6144d393f956f24fe799d94dccabf679c0e9a07375ace52d5d4db2119f137"},
    "f44aee173cc9dde6c730018aac724f270507d17f": {
        "role": "historical",
        "binary_sha256": "ca977b73636a43374b853a33db8e720ba4601a1b1f1ab87744ac3e0e867d58fa"},
    "b395aee6ac435a8c4e166b7add2557264125c4b1": {
        "role": "historical",
        "binary_sha256": "c680d05228336ac290b5f017ab61bd59acd5b7827d8a9969a5789530eac6e915"},
}


READY_LINE_TIMEOUT = 2.0  # EQOXIDE_READY after the state poll reports Ready
STDOUT_LIMIT = 64 * 1024  # launcher stdout is three short records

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


RAT_XYZ = (-935.0, 1194.0, 9.125)  # spawn 10863's position
# Parity switches (central-w70t; Brian, 2026-12-04): each hides a native behaviour the Rust server does not port yet,
# identically on both servers, so the populated zones stay deterministic. Native applies native.PARITY_SQL[name]
# in this order (no_npc_quests deletes the zones' NPC scripts instead); bump-eqemu-rust's content export keys off the
# same names. The tuple lists the switches that are on; dropping one turns native's behaviour back on to check its
# port (no_loot came off in central-trsp).
PARITY_SWITCHES = ("no_day_night_spawns", "no_npc_movement", "no_aggro", "no_npc_spells", "fixed_npc_level",
                   "no_npc_quests")

# What a stock-client hold's NPCs do, the same on both servers (Brian, 2026-12-02, for the scripted client);
# hold manifests copy it. Both zones carry their full spawn content (central-w70t). The parity switches give every
# spawn pathgrid 0 (no spawn has a roam box) and every NPC type an aggro and assist radius of 1 and no NPC-to-NPC
# aggro, and native.content_sql gives npc_type 2011 FleeingImmunity (special ability 21). The Rust server mirrors that fixture (bump-eqemu-rust central-oftr). Positions are the
# spawn points: a native rat settles to the ground (z 9.0 to 4.375) and turns to face its attacker in combat.
# Names and entities are native's: spawngroup 7678 also spawns 10862 and 10864, which come first.
HOLD_FIXTURE = {
    "rats": [{"name": "a_large_rat001", "entity": 163, "native_spawn": 10863, "spawn_xyz": [-935.0, 1194.0, 9.0],
              "spawn_heading": 0},
             {"name": "a_large_rat003", "entity": 165, "native_spawn": 10865, "spawn_xyz": [-928.0, 1279.0, 9.0],
              "spawn_heading": 0}],
    "rats_path_when_idle": False,
    "npcs_flee": False,
    "npcs_aggro": False,
    "parity_switches": list(PARITY_SWITCHES),
    "respawn_seconds": 10,  # both rats, both servers: the log-back-in round fights the respawned rat (central-expg)
}

# The pinned dump's spawn2 position and the content SQL's rat settings. The rat's name suffix depends on the spawn
# rolls of earlier field-rat spawns, so it varies per run (central-w70t); it is entity 130 on native.
ZONING_FIXTURE = {
    "start": {"zone_id": ZONE_ID, "xyz": list(ZONING_START_XYZ), "heading": ZONING_START_HEADING},
    "hills": {"zone_id": HILLS_ZONE_ID, "zone": HILLS_ZONE_NAME, "port": HILLS_PORT,
              "rat": {"name": "a_large_field_rat", "entity": 130, "native_spawn": HILLS_RAT_SPAWN_ID,
                      "npc_type": HILLS_RAT_NPC_TYPE, "loottable_id": 5283, "mincash": 1000, "maxcash": 1999,
                      "spawn_xyz": [-624.88, -128.88, -3.4],
                      "pathgrid": 0, "flees": False, "damage": [1, 1], "hp": RAT_MAX_HP}},
}


def fixture_rats(entities: list[dict], *, live: bool = True) -> list[dict]:
    """Roster NPC rats at spawn 10863's XY. Qeynos2 can hold other rats (bump-eqemu-rust PR 21 adds
    spawn 10865), so the journey's rat is chosen by its spawn point, not by being the only one."""
    return [e for e in entities if e["name"].startswith(RAT_NAME_PREFIX) and e["npc"]
            and not (live and e["dead"]) and all(abs(a - b) <= 1.0 for a, b in zip(e["position"][:2], RAT_XYZ[:2]))]
