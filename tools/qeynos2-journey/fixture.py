"""Pinned Qeynos2 hunting fixture used by the headless journey.

These values describe the fixture, not a server build. Build identity is
always measured from the binaries passed in. Sources: the server README and
tests/qeynos2.rs at 3939f187af2c357b759ad10ae5fb2d6ff4801077 and the
2026-11-24 fixture worklog in Operations.
"""

SERVER_MODE = "qeynos2-hunting-fast"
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
RAT_SPAWN_ID = 10863
RAT_NPC_TYPE = 2011
RAT_MAX_HP = 11
POSE_FORMATS = ("qeynos2-pose-v1", "qeynos2-pose-v2")  # v2 adds experience (bump-eqemu-rust central-yzof.14)
POSE_FILE = "clientab.pose"

# Headless clients coordination has selected, by executable SHA-256. Recorded
# in result.json as identity.client.validation_pin; never used as a gate.
VALIDATION_CLIENTS = {
    "76c7d51109020c95015916c428a73d0658f5867775fd42855bb42392097e19b8": {
        "revision": "eb68b874a8cc2eb785511f712b4a572e23616e1c", "role": "native_seed", "launcher_contract": True},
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
GUEST = ("server_start", "hold")
HOST_POST = ("cleanup",)
MILESTONES = HOST_PRE + GUEST + HOST_POST


def passing(milestone: dict) -> bool:
    return milestone.get("status") == "pass"


VARIANTS = {
    # One hand-played stock RoF2 client session on published ports (central-ojv4.3), as NATIVE_VARIANTS["hold"].
    # Both rats respawn after 10 s, as native's hold does (native.content_sql), for the stock client's second round.
    "hold": {"server_mode": SERVER_MODE, "milestones": GUEST},
}


# The native baseline (native.py, central-92xq) checks outcomes only: it has
# no typed server trace, so its milestones are its own.
NATIVE_VARIANTS = {
    # One hand-played stock RoF2 client session on published ports (central-9lwd): no headless journey.
    "hold": GUEST,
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


READY_LINE_TIMEOUT = 2.0  # EQOXIDE_READY after the state poll reports Ready
STDOUT_LIMIT = 64 * 1024  # launcher stdout is three short records

# Waits (seconds).
SERVER_START_TIMEOUT = 10.0
READY_TIMEOUT = 90.0
SERVER_STOP_TIMEOUT = 10.0
CHILD_STOP_TIMEOUT = 20.0
LOG_LIMIT_BYTES = 64 * 1024 * 1024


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
