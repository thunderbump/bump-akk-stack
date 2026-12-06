"""The Qeynos2 journeys against the pinned native EQEmu server (central-92xq).

Runs inside the same disposable container as the Rust journey. A pinned,
reviewed, non-candidate native bundle (``prepare-native``) is mounted at
``/inputs/native``. The guest starts a fresh MariaDB from the bundle's
database dump, then loginserver, world and one static Qeynos2 zone, all on
loopback. The client creates the fixture character on first login.

Content fixture, mirrored by the Rust server: Qeynos2 and the Hills carry their full spawn content, with every NPC
still and quiet (``content_sql``; README "Populated zones"). A human monk created for zone 2 starts at the Rust seed
pose. The rats fight back with min/max damage 1, so the monk survives the journey.

Native has no typed trace, so milestones check outcomes only: the client's
state and the application-layer transcript (``transcript.py``), which is the
evidence. Client receipts are never evidence.

The ``hold`` variant (central-9lwd) runs no headless journey. Native
advertises ``fixture.HOLD_ADDRESS``, the host publishes the UDP login,
world and zone ports there, and the guest seeds the character on the account
in ``/inputs/hold.json`` (and a second account's character from ``/inputs/hold2.json``, when the host
wrote one for a second stock client), then captures until the host creates
``/output/hold-stop``, while someone plays the stock RoF2 client by hand.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import re
import os
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import fixture as F
import guest
import transcript as T
from checks import CheckFailed, require

ROOT = Path("/output/native")
Endpoints = collections.namedtuple("Endpoints", "login world zone")
ENDPOINTS = Endpoints(*F.NATIVE_PORTS)
WORLD_LOGIN_PORT = 5998  # world's TCP link to loginserver
WORLD_LONG_NAME = F.WORLD_NAME
DB_VERSION = "9328\t9055\t0"  # bump-EQEmu bf50825 common/version.h:41-43
# A human monk of the Rust fixture's deity, created for zone 2 (world/worlddb.cpp GetStartZone, SoF+ query).
CREATE = {"race": 1, "class": 7, "gender": 0, "deity": 396, "start_zone": F.ZONE_ID,
          "str": 80, "sta": 80, "agi": 105, "dex": 85, "wis": 75, "int": 75, "cha": 75}
OP_DAMAGE = "0x6f15"  # patch_RoF2.conf
STARTUP_TIMEOUT = 180.0
RELOG_TOLERANCE = 0.5
SECOND_RAT_SPAWN_ID = 10865  # the Rust hunting modes' second rat (bump-eqemu-rust PR 21)
POLL = 0.5  # each transcript read decodes the whole capture so far: keep it off the one CPU


_ZONES = f"'{F.ZONE_NAME}','{F.HILLS_ZONE_NAME}'"
_ZONE_NPCS = f"(SELECT e.npcID FROM spawnentry e JOIN spawn2 s ON s.spawngroupID=e.spawngroupID WHERE s.zone IN ({_ZONES}))"
# The SQL of each parity switch (fixture.PARITY_SWITCHES; README "Populated zones"). Both zones keep native's full
# spawn content; each switch hides one native behaviour the Rust server does not port yet.
PARITY_SQL = {
    # Native toggles day/night spawns (7 Hills rows) on the EQ clock, which follows the wall clock.
    "no_day_night_spawns": [f"DELETE FROM spawn2 WHERE zone IN ({_ZONES}) AND _condition<>0"],
    # Path grids (no spawn has a roam box).
    "no_npc_movement": [f"UPDATE spawn2 SET pathgrid=0 WHERE zone IN ({_ZONES})"],
    # An aggro and assist radius of 1 (zone/aggro.cpp CheckWillAggro's range check, AIYellForHelp's assist range;
    # 0 loads as 70, zone/zonedb.cpp:1782-1789) and no NPC-to-NPC scan (npc_aggro: a Hills gnoll walked to a grizzly
    # and fought it, run 20261204T043118Z).
    "no_aggro": [f"UPDATE npc_types SET aggroradius=1, assistradius=1, npc_aggro=0 WHERE id IN {_ZONE_NPCS}"],
    # Idle NPCs cast self-buffs at random times.
    "no_npc_spells": [f"UPDATE npc_types SET npc_spells_id=0 WHERE id IN {_ZONE_NPCS}"],
    # maxlevel above level is a per-spawn level roll.
    "fixed_npc_level": [f"UPDATE npc_types SET maxlevel=0 WHERE id IN {_ZONE_NPCS}"],
    # Loot, global loot included, is rolled per spawn, and a worn drop or a light source in the loot
    # (zone/npc.cpp:836-850) changes the spawn's bytes (a klicnik worker's Fire Beetle Eye, 61%).
    "no_loot": [f"UPDATE npc_types SET loottable_id=0, skip_global_loot=1 WHERE id IN {_ZONE_NPCS}"],
    # No SQL: NativeJourney.configure deletes the zones' NPC scripts (timers, shouts, proximity, waypoints).
    "no_npc_quests": [],
}


def content_sql(variant: str, zoning: bool = False, second_account: bool = False) -> str:
    zoning_seed = zoning and not second_account
    start = F.ZONING_START_XYZ if zoning_seed else F.SEED_XYZ
    heading = F.ZONING_START_HEADING if zoning_seed else F.SEED_HEADING
    sql = [statement for switch in F.PARITY_SWITCHES for statement in PARITY_SQL[switch]] + [
        f"UPDATE zone SET idle_when_empty=0 WHERE zoneidnumber IN ({F.ZONE_ID},{F.HILLS_ZONE_ID}) AND version=0",
        "UPDATE rule_values SET rule_value='false' WHERE rule_name IN ('Zone:UseZoneController','Bots:Enabled',"
        "'Analytics:CrashReporting','Zone:StateSavingOnShutdown')",
        f"DELETE FROM start_zones WHERE zone_id={F.ZONE_ID} AND player_class={CREATE['class']} "
        f"AND player_race={CREATE['race']} AND player_deity={CREATE['deity']}",
        "INSERT INTO start_zones (x,y,z,heading,zone_id,bind_id,player_choice,player_class,player_deity,player_race,"
        "start_zone,bind_x,bind_y,bind_z) VALUES ({0},{1},{2},{3},{4},{4},0,{5},{6},{7},{4},{0},{1},{2})".format(
            *start, heading, F.ZONE_ID, CREATE["class"], CREATE["deity"], CREATE["race"]),
    ]
    # Native NPCs fight back: the rat (7 per hit) killed a level 1 monk about 21 s after the routine hit
    # (run 044525Z-c96b1a), during the camp. A rat with min/max damage 1 (0-2 a hit on the wire) keeps native
    # combat (hate list, swings, experience and loot) while the monk survives the journey. This is a fixture rule.
    sql.append(f"UPDATE npc_types SET mindmg=1, maxdmg=1 WHERE id={F.RAT_NPC_TYPE}")
    # Native NPCs also flee when hurt: at 9% the rat ran out of reach and the client got 37
    # TARGET_TOO_FAR messages (string 124) in 120 s (run 051727Z-e4c0c6). The Rust rat never flees, and
    # this client cannot chase. Ability 21 (FleeingImmunity, zone/fearpath.cpp:78) keeps it in reach.
    no_flee = ("UPDATE npc_types SET special_abilities=IF(special_abilities IS NULL OR special_abilities='', "
               "'21,1', CONCAT(special_abilities, '^21,1')) WHERE id={}")
    sql.append(no_flee.format(F.RAT_NPC_TYPE))
    # The Hills rat, as the Qeynos2 rat: it cannot flee, and the monk survives the fight. The Qeynos2 rat's 11 HP,
    # not the dump's 39: Clientab (level 1) missed half its swings on this level 3 rat and left it at 3 HP after
    # 65 s, whose near-empty health bar session.sh took for the target's despawn (central-iezo native run 2,
    # 20261203T234626Z).
    sql.append(no_flee.format(F.HILLS_RAT_NPC_TYPE))
    sql.append(f"UPDATE npc_types SET mindmg=1, maxdmg=1, hp={F.RAT_MAX_HP} WHERE id={F.HILLS_RAT_NPC_TYPE}")
    if zoning and variant == "hold":
        # No rat on the fight path drops coin in PEQ. Guarantee one platinum on the Hills corpse.
        rat = F.ZONING_FIXTURE["hills"]["rat"]
        sql.append("UPDATE loottable SET mincash={mincash}, maxcash={maxcash} WHERE id={loottable_id}".format(**rat))
    if variant == "hold":
        # The stock client's log-back-in round fights the rat it killed before its camp (central-expg): both rats
        # respawn after 10 s, as the Rust server's qeynos2-hunting-fast mode does.
        sql.append(f"UPDATE spawn2 SET respawntime=10, variance=0 WHERE id IN ({F.RAT_SPAWN_ID},{SECOND_RAT_SPAWN_ID})")
    return ";\n".join(sql) + ";\n"


ROSTER_SQL = f"""
SELECT s.zone,s.id,s.x,s.y,s.z,s.heading,n.name,e.chance,n.level
FROM spawn2 s JOIN spawnentry e ON e.spawngroupID=s.spawngroupID
JOIN npc_types n ON n.id=e.npcID
WHERE s.zone IN ('{F.ZONE_NAME}','{F.HILLS_ZONE_NAME}') AND s.version=0 AND e.chance>0
ORDER BY s.zone,s.id,n.id
"""


def spawn_roster(result: str) -> dict:
    """Group the ordered MariaDB batch output by zone and spawn2 row."""
    roster = {F.ZONE_NAME: [], F.HILLS_ZONE_NAME: []}
    for line in result.splitlines():
        zone, ident, x, y, z, heading, name, chance, level = line.split("\t")
        rows = roster[zone]
        if not rows or rows[-1]["id"] != int(ident):
            rows.append(dict(id=int(ident), x=float(x), y=float(y), z=float(z),
                             heading=float(heading), entries=[]))
        rows[-1]["entries"].append(dict(name=name, chance=int(chance), level=int(level)))
    return roster


_ZONE_NPC_IDS = (f"SELECT DISTINCT e.npcID FROM spawnentry e JOIN spawn2 s ON s.spawngroupID=e.spawngroupID "
                 f"WHERE s.zone IN ({_ZONES}) AND s.version=0 AND e.chance>0")
# Global loot (zone/loot.cpp LoadGlobalLoot, zone/global_loot_manager.cpp) rolls its own loot tables.
_LOOT_TABLE_IDS = (f"SELECT loottable_id FROM npc_types WHERE id IN ({_ZONE_NPC_IDS}) "
                   "UNION SELECT loottable_id FROM global_loot")
_TINT_COLUMNS = "red1h,grn1h,blu1h,red2c,grn2c,blu2c,red3a,grn3a,blu3a,red4b,grn4b,blu4b,red5g,grn5g,blu5g,red6l,grn6l,blu6l,red7f,grn7f,blu7f,red8x,grn8x,blu8x,red9x,grn9x,blu9x"
# What native's loot roll can show for each zone NPC type (central-trsp): the type's own appearance, its loot table
# (zone/loot.cpp AddLootTable), the table's lootdrops and their items' appearance fields (AddLootDrop). Content
# gates stay raw; the comparison applies them (Expansion:CurrentExpansion).
LOOT_SQL = {
    "npcs": ("SELECT id,name,level,race,class,loottable_id,IFNULL(skip_global_loot,0),light,texture,helmtexture,"
             "armtexture,bracertexture,handtexture,legtexture,feettexture,d_melee_texture1,d_melee_texture2,"
             "armortint_id,armortint_red,armortint_green,armortint_blue,IFNULL(npc_tint_id,0),bodytype "
             f"FROM npc_types WHERE id IN ({_ZONE_NPC_IDS}) ORDER BY id"),
    "tables": ("SELECT id,mincash,maxcash,avgcoin,min_expansion,max_expansion,IFNULL(content_flags,''),"
               "IFNULL(content_flags_disabled,'') FROM loottable WHERE id IN "
               f"({_LOOT_TABLE_IDS}) ORDER BY id"),
    "drops": ("SELECT t.loottable_id,t.lootdrop_id,t.multiplier,t.droplimit,t.mindrop,t.probability,"
              "d.min_expansion,d.max_expansion,IFNULL(d.content_flags,''),IFNULL(d.content_flags_disabled,''),"
              "e.item_id,e.item_charges,e.equip_item,e.chance,e.multiplier,e.npc_min_level,e.npc_max_level,"
              "e.trivial_min_level,e.trivial_max_level,e.min_expansion,e.max_expansion,IFNULL(e.content_flags,''),"
              "IFNULL(e.content_flags_disabled,''),i.Name,i.slots,i.material,i.idfile,i.color,i.light,i.itemtype,"
              "i.damage,i.nopet,i.ac,i.hp,i.elitematerial,i.herosforgemodel,i.loregroup "
              "FROM loottable_entries t JOIN lootdrop d ON d.id=t.lootdrop_id "
              "JOIN lootdrop_entries e ON e.lootdrop_id=t.lootdrop_id LEFT JOIN items i ON i.id=e.item_id "
              f"WHERE t.loottable_id IN ({_LOOT_TABLE_IDS}) "
              "ORDER BY t.loottable_id,t.lootdrop_id,e.item_id"),
    # Armour tint sets (zone/zonedb.cpp:1824-1866): a set tints every slot; otherwise armortint_red/green/blue tints
    # them all.
    "tints": (f"SELECT id,{_TINT_COLUMNS} FROM npc_types_tint WHERE id IN "
              f"(SELECT armortint_id FROM npc_types WHERE id IN ({_ZONE_NPC_IDS})) ORDER BY id"),
    "global": ("SELECT id,loottable_id,enabled,min_level,max_level,IFNULL(rare,0),IFNULL(raid,0),IFNULL(race,''),"
               "IFNULL(class,''),IFNULL(bodytype,''),IFNULL(zone,''),IFNULL(hot_zone,0),min_expansion,max_expansion,"
               "IFNULL(content_flags,''),IFNULL(content_flags_disabled,'') FROM global_loot ORDER BY id"),
}
LOOT_FIELDS = {
    "npcs": "id name level race class loottable_id skip_global_loot light texture helmtexture armtexture "
            "bracertexture handtexture legtexture feettexture d_melee_texture1 d_melee_texture2 armortint_id "
            "armortint_red armortint_green armortint_blue npc_tint_id bodytype",
    "tables": "id mincash maxcash avgcoin min_expansion max_expansion content_flags content_flags_disabled",
    "drops": "loottable_id lootdrop_id multiplier droplimit mindrop probability drop_min_expansion "
             "drop_max_expansion drop_content_flags drop_content_flags_disabled item_id item_charges equip_item "
             "chance item_multiplier npc_min_level npc_max_level trivial_min_level trivial_max_level min_expansion "
             "max_expansion content_flags content_flags_disabled item_name slots material idfile color light "
             "itemtype damage nopet ac hp elitematerial herosforgemodel loregroup",
    "tints": "id " + _TINT_COLUMNS.replace(",", " "),
    "global": "id loottable_id enabled min_level max_level rare raid race class bodytype zone hot_zone min_expansion "
              "max_expansion content_flags content_flags_disabled",
}


def _value(text: str):
    for kind in (int, float):
        try:
            return kind(text)
        except ValueError:
            pass
    return None if text == "NULL" else text


def loot_roster(results: dict[str, str]) -> dict:
    """Each LOOT_SQL result as a list of dicts, numbers parsed (MariaDB batch output)."""
    return {key: [dict(zip(LOOT_FIELDS[key].split(), map(_value, line.split("\t"))))
                  for line in text.splitlines()] for key, text in results.items()}


def tcp_link(pid_a: int, pid_b: int, port: int) -> bool:
    """An established loopback TCP connection to ``port`` between processes a and b (either way round)."""
    def inodes(pid):
        out = set()
        for fd in Path("/proc", str(pid), "fd").iterdir():
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith("socket:["):
                out.add(target[8:-1])
        return out

    try:
        a, b = inodes(pid_a), inodes(pid_b)
    except OSError:
        return False
    rows = [line.split() for line in Path("/proc/net/tcp").read_text().splitlines()[1:]]
    hexport = f"{port:04X}"
    for row in rows:
        if row[3] != "01" or not (row[1].endswith(":" + hexport) or row[2].endswith(":" + hexport)):
            continue
        for peer in rows:
            if peer[3] == "01" and peer[1] == row[2] and peer[2] == row[1]:
                if (row[9] in a and peer[9] in b) or (row[9] in b and peer[9] in a):
                    return True
    return False


class NativeJourney(guest.Journey):
    def __init__(self, args):
        super().__init__(args)
        self.native = Path(args.native)
        self.milestones = F.NATIVE_VARIANTS[self.variant]
        self.second_account = self.variant == "hold" and guest.HOLD_FILE_2.is_file()
        self.rules = getattr(args, "rule", None) or []
        self.db = None
        # The address native gives clients for world and zone. Loopback, except in a hold run.
        self.address = self.hold_address if self.variant == "hold" else "127.0.0.1"

    # ---- native processes -------------------------------------------------
    def sql(self, text: str, capture=False) -> str:
        out = subprocess.run(["mariadb", "--no-defaults", f"--socket={ROOT / 'mysql.sock'}", "-uroot",
                              "--batch", "--skip-column-names", "peq"],
                             input=text.encode(), capture_output=True, timeout=300)
        require(out.returncode == 0, f"sql failed: {out.stderr.decode(errors='replace')[:400]}")
        return out.stdout.decode().strip() if capture else ""

    def start_database(self, ev) -> None:
        at = time.monotonic()
        subprocess.run(["mariadb-install-db", "--no-defaults", "--user=root", f"--datadir={ROOT / 'db'}",
                        "--skip-test-db"], check=True, capture_output=True, timeout=300)
        self.db = guest.Child("database", [
            "mariadbd", "--no-defaults", "--user=root", f"--datadir={ROOT / 'db'}",
            f"--socket={ROOT / 'mysql.sock'}", f"--pid-file={ROOT / 'mysql.pid'}", "--bind-address=127.0.0.1",
            "--innodb-buffer-pool-size=256M", "--innodb-flush-log-at-trx-commit=0", "--skip-log-bin"],
            self.logs / "database.log")
        self.children.append(self.db)
        self.wait(lambda: (ROOT / "mysql.sock").exists(), 60, "mariadb socket", watch=[self.db])
        subprocess.run(["mariadb", "--no-defaults", f"--socket={ROOT / 'mysql.sock'}", "-uroot"], check=True,
                       timeout=60, input=b"CREATE DATABASE peq; CREATE USER peq@127.0.0.1; "
                                         b"GRANT ALL ON peq.* TO peq@127.0.0.1;")
        importer = subprocess.Popen(["mariadb", "--no-defaults", f"--socket={ROOT / 'mysql.sock'}", "-uroot", "peq"],
                                    stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        with gzip.open(self.native / "db.sql.gz", "rb") as dump:
            shutil.copyfileobj(dump, importer.stdin, 1 << 20)
        importer.stdin.close()
        err = importer.stderr.read()
        require(importer.wait(timeout=1800) == 0, f"database import failed: {err.decode(errors='replace')[:400]}")
        ev["import_seconds"] = round(time.monotonic() - at, 1)
        version = self.sql("SELECT version,bots_version,custom_version FROM db_version;", capture=True)
        ev["db_version"] = version
        require(version == DB_VERSION, f"db_version {version!r}, want {DB_VERSION!r}")
        content = content_sql(self.variant, self.zoning, self.second_account)
        ev["content_sql"] = content
        self.sql(content)
        ev["spawn_roster"] = self.save_evidence("spawn-roster", spawn_roster(self.sql(ROSTER_SQL, capture=True)))
        ev["loot_roster"] = self.save_evidence("loot-roster", loot_roster(
            {key: self.sql(query + ";", capture=True) for key, query in LOOT_SQL.items()}))
        ev["rules"] = {}
        for rule in self.rules:  # test-only overrides (`run --native-rule`), validated by F.NATIVE_RULE
            require(re.fullmatch(F.NATIVE_RULE, rule), f"rule {rule!r}")
            name, value = rule.split("=", 1)
            self.sql(f"UPDATE rule_values SET rule_value='{value}' WHERE rule_name='{name}';")
            rows = self.sql(f"SELECT ruleset_id, rule_value FROM rule_values WHERE rule_name='{name}';", capture=True)
            require(rows and all(line.split("\t")[1] == value for line in rows.splitlines()), f"rule {name}: {rows!r}")
            ev["rules"][name] = rows

    def configure(self) -> None:
        for name in ("shared", "logs", "maps/base", "maps/water"):
            (ROOT / name).mkdir(parents=True)
        shutil.copytree(self.native / "opcodes", ROOT / "opcodes")
        shutil.copytree(self.native / "quests", ROOT / "quests")
        # Parity switch no_npc_quests: no NPC scripts in the two zones. They move NPCs, shout and emote on timers
        # and proximity, which the Rust server does not port. Each zone's player script and quests/global stay.
        for zone in (F.ZONE_NAME, F.HILLS_ZONE_NAME) if "no_npc_quests" in F.PARITY_SWITCHES else ():
            for script in (ROOT / "quests" / zone).iterdir():
                if not script.name.startswith("player."):
                    script.unlink()
        shutil.copyfile(self.maps / "qeynos2.map", ROOT / "maps/base/qeynos2.map")
        shutil.copyfile(self.maps / "qeynos2.wtr", ROOT / "maps/water/qeynos2.wtr")
        if self.zoning:
            shutil.copyfile(self.maps / "qeytoqrg.map", ROOT / "maps/base/qeytoqrg.map")
            shutil.copyfile(self.maps / "qeytoqrg.wtr", ROOT / "maps/water/qeytoqrg.wtr")
        for name in ("login_opcodes.conf", "login_opcodes_sod.conf"):
            shutil.copyfile(self.native / "login" / name, ROOT / name)
        config = {"server": {
            "auto_database_updates": "false",
            # The zone advertises these too (zone/worldserver.cpp:156-160), and the login server picks
            # localaddress for a private or same-IP client (loginserver/world_server_manager.cpp:139-141).
            "world": {"shortname": "nativeq2", "longname": WORLD_LONG_NAME, "address": self.address,
                      "localaddress": self.address, "key": secrets.token_hex(16),
                      "tcp": {"ip": "127.0.0.1", "port": str(ENDPOINTS.world)},
                      "telnet": {"ip": "127.0.0.1", "port": "9001", "enabled": "false"},
                      "loginserver": {"host": "127.0.0.1", "port": str(WORLD_LOGIN_PORT)}},
            "database": {"host": "127.0.0.1", "port": "3306", "username": "peq", "password": "", "db": "peq"},
            "directories": {"quests": "quests", "plugins": "quests/plugins", "lua_modules": "quests/lua_modules",
                            "maps": "maps", "patches": "opcodes/", "opcodes": "opcodes/",
                            "shared_memory": "shared/", "logs": "logs/"}}}
        (ROOT / "eqemu_config.json").write_text(json.dumps(config))
        self.sql((self.native / "login" / "login_schema.sql").read_text())
        self.sql(f"INSERT INTO login_world_servers (id,long_name,short_name,login_server_list_type_id,"
                 f"login_server_admin_id,is_server_trusted) VALUES (1,'{WORLD_LONG_NAME}','nativeq2',3,0,0);")
        login = {
            "database": {"host": "127.0.0.1", "port": 3306, "db": "peq", "user": "peq", "password": ""},
            "account": {"auto_create_accounts": True},
            "worldservers": {"unregistered_allowed": True, "reject_duplicate_servers": True},
            "web_api": {"enabled": False},
            "security": {"mode": 14, "allow_password_login": True, "allow_token_login": False},
            "logging": {"trace": False, "world_trace": False, "dump_packets_in": False, "dump_packets_out": False},
            "client_configuration": {"titanium_port": WORLD_LOGIN_PORT, "sod_port": ENDPOINTS.login,
                                     "titanium_opcodes": "login_opcodes.conf",
                                     "sod_opcodes": "login_opcodes_sod.conf"}}
        (ROOT / "login.json").write_text(json.dumps(login))
        out = subprocess.run([str(self.native / "bin/shared_memory")], cwd=ROOT, capture_output=True, timeout=600)
        (self.logs / "shared_memory.log").write_bytes(out.stdout + out.stderr)
        require(out.returncode == 0, f"shared_memory exit {out.returncode}")

    def native_child(self, name: str, argv: list[str]) -> guest.Child:
        child = guest.Child(name, [str(self.native / "bin" / argv[0]), *argv[1:]], self.logs / f"{name}.log",
                            cwd=ROOT)
        self.children.append(child)
        return child

    def start_world_and_zone(self, suffix: str) -> None:
        self.world = self.native_child("world" + suffix, ["world"])
        self.wait(lambda: tcp_link(self.world.process.pid, self.login.process.pid, WORLD_LOGIN_PORT),
                  STARTUP_TIMEOUT, "world connected to loginserver", interval=0.5, watch=[self.login, self.world])
        self.zone = self.native_child("zone" + suffix, ["zone", f"{F.ZONE_NAME}:{ENDPOINTS.zone}"])
        self.server = self.zone  # what the base class watches
        self.wait(lambda: tcp_link(self.zone.process.pid, self.world.process.pid, ENDPOINTS.world),
                  STARTUP_TIMEOUT, "zone connected to world", interval=0.5, watch=[self.world, self.zone])
        if self.zoning:
            self.hills = self.native_child("hills" + suffix, ["zone", f"{F.HILLS_ZONE_NAME}:{F.HILLS_PORT}"])
            self.wait(lambda: tcp_link(self.hills.process.pid, self.world.process.pid, ENDPOINTS.world),
                      STARTUP_TIMEOUT, "Hills connected to world", interval=0.5, watch=[self.world, self.hills])

    # ---- transcript reads -------------------------------------------------
    def app_rows(self, opcode: str, direction: str = "s2c") -> list[dict]:
        with self.capture._lock:
            datagrams = list(self.capture.datagrams)
        return [r for r in T.decode(datagrams, self.capture.ports)
                if r["layer"] == "app" and r["stream"] == "zone" and r["dir"] == direction and r["opcode"] == opcode]

    def damage(self, source: int, target: int) -> list[dict]:
        out = []
        for r in self.app_rows(OP_DAMAGE):
            body = bytes.fromhex(r["body"])
            if len(body) >= 13 and int.from_bytes(body[0:2], "little") == target \
                    and int.from_bytes(body[2:4], "little") == source:
                out.append({"t": r["t"], "seq": r["seq"], "damage": int.from_bytes(body[9:13], "little", signed=True)})
        return out

    # ---- milestones ---------------------------------------------------------
    def m_server_start(self, ev):
        user, password = self.hold_login("jrny" + secrets.token_hex(8), secrets.token_hex(24))
        token = secrets.token_hex(32)
        self.secrets = [user, password, token]
        private = Path("/tmp/journey")
        private.mkdir(mode=0o700)
        self.profile_path = private / "client-profile.json"
        self.geometry_digest = "sha256:" + hashlib.sha256((self.maps / "qeynos2.map").read_bytes()).hexdigest()
        self.profile = {
            "login": {"login_host": "127.0.0.1", "login_port": 0, "world_port": 0, "username": user,
                      "password": password, "character_name": F.CHARACTER, "character_create": CREATE},
            "expected_world": {"name": WORLD_LONG_NAME, "host": self.address},
            "api_port": guest.API_PORT, "control_token": token, "maps_dir": str(self.maps),
        }
        self.api = guest.Api(token)
        ROOT.mkdir(mode=0o700)
        self.start_database(ev)
        self.configure()
        self.login = self.native_child("login", ["loginserver"])
        self.start_world_and_zone("1")
        self.endpoints = ENDPOINTS
        self.seed_character(ev)
        self.hold_watch = [self.login, self.world, self.zone]
        if self.zoning:
            self.hold_watch.append(self.hills)
        self.start_transcript(ENDPOINTS)
        ev["endpoints"] = ENDPOINTS._asdict()

    def seed_character(self, ev) -> None:
        """Create the character in a first session before capture starts, as the Rust fixture has it already.

        The journey's own first session then enters an existing character, like on the Rust server, so the
        comparison holds no ApproveName/CharacterCreate rows (agreed with the bump-eqemu-rust owner).
        """
        seed = self.start_client("client0-seed", self.endpoints)
        state = self.await_ready(self.zone, seed)
        ev["seed_ready_position"] = state["self"]["server_position"]
        seed.exit = seed.stop(F.CHILD_STOP_TIMEOUT)
        ev["seed_exit"] = seed.exit
        require(seed.exit["group_absent"], "seed client processes remain")
        if self.second_account:
            # The second stock client's account and character (central-enys), seeded the same way.
            second = json.loads(guest.HOLD_FILE_2.read_text())
            first = dict(self.profile["login"])
            self.secrets += [second["account"], second["password"]]
            self.profile["login"].update(username=second["account"], password=second["password"],
                                         character_name=second["character"])
            seed2 = self.start_client("client0-seed2", self.endpoints)
            state = self.await_ready(self.zone, seed2)
            ev["seed2"] = {"character": second["character"], "ready_position": state["self"]["server_position"]}
            seed2.exit = seed2.stop(F.CHILD_STOP_TIMEOUT)
            ev["seed2_exit"] = seed2.exit
            require(seed2.exit["group_absent"], "second seed client processes remain")
            self.profile["login"] = first
            if self.zoning:
                # Both monks share the start_zones row. Move only Clientab after both seeds have exited.
                x, y, z = F.ZONING_START_XYZ
                heading = F.ZONING_START_HEADING
                where = f"WHERE name='{F.CHARACTER}'"
                self.sql(f"UPDATE character_data SET x={x}, y={y}, z={z}, heading={heading} {where};")
                row = self.sql(f"SELECT zone_id,x,y,z,heading FROM character_data {where};", capture=True)
                ev["zoning_start"] = row
                require(tuple(map(float, row.split())) == (F.ZONE_ID, x, y, z, heading), f"zoning start {row!r}")
        del self.profile["login"]["character_create"]

    def m_entry(self, ev):
        self.client = self.start_client("client1", self.endpoints)
        state = self.await_ready(self.zone, self.client)
        ev["client_ready"] = {k: state.get(k) for k in ("phase", "zone", "geometry", "self")}
        self.player = state["self"]["id"]
        spawn = state["self"]["server_position"]
        require(spawn and spawn["position"][:2] == list(F.SEED_XYZ[:2]), f"spawn {spawn}")
        self.start_state = state

    def m_move(self, ev):
        before = len(self.app_rows("0x7dfc", "c2s"))
        self.api.command("journey-move-1", F.MOVE)
        moved_at, seen = time.monotonic(), False

        def expired():
            nonlocal seen
            active = self.api.state()["self"]["motion_active"]
            seen = seen or active
            return time.monotonic() - moved_at >= F.MOVE["duration_ms"] / 1000 and not active

        self.wait(expired, F.MOTION_EXPIRE_TIMEOUT + 0.2, "client movement lease expiry", interval=0.02,
                  watch=[self.zone, self.client])
        require(seen, "client never reported the movement active")
        self.wait(lambda: len(self.app_rows("0x7dfc", "c2s")) > before, F.STOP_TIMEOUT,
                  "client position update on the wire", interval=POLL, watch=[self.zone, self.client])

    def m_stop(self, ev):
        self.api.command("journey-stop-1", {"kind": "stop"})
        self.wait(lambda: not self.api.state()["self"]["motion_active"], F.STOP_TIMEOUT, "client at rest",
                  watch=[self.zone, self.client])
        time.sleep(F.STOP_QUIET)
        state = self.api.state()
        ev["client_self"] = state["self"]
        require(state["self"]["position"][0] < F.SEED_XYZ[0], f"client did not move west: {state['self']['position']}")
        self.stopped_state = state

    def m_target(self, ev):
        rats = F.fixture_rats(self.stopped_state["nearby"]["entities"])
        require(len(rats) == 1, f"{len(rats)} live rats in received roster")
        self.rat = rats[0]["id"]
        ev["roster_target"] = rats[0]
        self.api.command("journey-target-1", {"kind": "target", "entity_id": self.rat})
        self.wait(lambda: self.api.state()["self"]["target_id"] == self.rat, F.TARGET_TIMEOUT,
                  "client target set", watch=[self.zone, self.client])

    def m_hit(self, ev):
        self.api.command("journey-attack-1", {"kind": "attack", "lease_ms": F.ATTACK_LEASE_MS})
        try:
            swings = self.wait(lambda: self.damage(self.player, self.rat), F.HIT_TIMEOUT,
                               "player OP_Damage on the rat", interval=POLL, watch=[self.zone, self.client])
        finally:
            self.api.command("journey-attack-off-1", {"kind": "attack_off"})
        ev["swings"] = swings

    def m_camp(self, ev):
        self.camp_state = self.api.state()["self"]
        ev["client_self"] = self.camp_state
        camp_at = time.monotonic()
        self.api.command("journey-camp-1", {"kind": "camp"})
        self.wait(lambda: self.client.process.poll() is not None, F.CAMP_TIMEOUT + 1, "client exit after camp",
                  interval=0.2)
        code = self.client.process.poll()
        self.client.exit = self.client.stop(F.CHILD_STOP_TIMEOUT)
        ev["client_exit"] = {"exit": code, "seconds": round(time.monotonic() - camp_at, 3)}
        require(code == 0, f"client exited {code} after camp")
        # Native ends a completed camp by closing the session (2026-11-30 run 044338Z-e22fa5): the client
        # reports it as `server_disconnect`. The Rust server does the same from bump-eqemu-rust PR 37.
        self.check_exit_line(self.client, code, status="camped", command_id="journey-camp-1",
                             observed="server_disconnect", check_reason=True)

    def restart_server(self, ev):
        for child in (self.zone, self.world):
            child.exit = child.stop(F.SERVER_STOP_TIMEOUT)
            ev[child.name + "_exit"] = child.exit
            require(child.exit["group_absent"], f"{child.name} processes remain")
        self.start_world_and_zone("2")
        self.hold_watch[:] = [self.login, self.world, self.zone]

    def m_relog(self, ev):
        self.client = self.start_client("client2", self.endpoints)
        state = self.await_ready(self.zone, self.client)
        ev["client_ready"] = {k: state.get(k) for k in ("phase", "zone", "geometry", "self")}
        spawn = state["self"]["server_position"]["position"]
        camped = self.camp_state["position"]
        ev["relog_spawn"], ev["camp_position"] = spawn, camped
        require(all(abs(a - b) <= RELOG_TOLERANCE for a, b in zip(spawn[:2], camped[:2])),
                f"relog at {spawn}, camped at {camped}")
        self.client.exit = self.client.stop(F.CHILD_STOP_TIMEOUT)
        ev["client2_sigterm_exit"] = self.client.exit
        # Native answers OP_Logout by closing the session first (run 044813Z-dc3896), so the client
        # records server_disconnect, as with the Rust server from bump-eqemu-rust PR 37.
        self.check_exit_line(self.client, self.client.exit["exit"], status="signal_logout",
                             observed="server_disconnect", check_reason=True)

    def cleanup(self):
        super().cleanup()
        # The database holds the private seed's player data, and the rest is rebuilt per run.
        for name in ("db", "shared"):
            shutil.rmtree(ROOT / name, ignore_errors=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--native", required=True)
    parser.add_argument("--client", required=True)
    parser.add_argument("--maps", required=True)
    parser.add_argument("--variant", choices=sorted(F.NATIVE_VARIANTS), default="routine")
    parser.add_argument("--rule", action="append", default=[], help="NAME=VALUE: override one rule_values row")
    parser.add_argument("--launcher-contract", choices=("auto", "required"), default="auto")
    parser.add_argument("--hold-address", default=F.HOLD_ADDRESS,
                        help="hold only: the address native advertises (127.0.0.1 for a sealed hold)")
    parser.add_argument("--zoning", action="store_true")
    args = parser.parse_args(argv)
    args.server = None
    os.umask(0o077)

    def terminate(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    result = NativeJourney(args).run()
    print(json.dumps({"status": result["status"], "first_failed_milestone": result["first_failed_milestone"]}))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
