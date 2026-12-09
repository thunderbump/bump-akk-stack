"""The scripted stock RoF2 client against a sealed hold, in one command (central-35hv).

``stock-prepare`` copies the stock client once from Brian's folder (never modifying it) into
``STATE_ROOT/stock-client/``, edits the copy for a 1024x768 window on 127.0.0.1:5999 with the chat log on, and
builds the Wine prefix inside the stock-client image. ``stock-run`` resets the copy's logs and settings, starts
``run --sealed`` for native or a Rust build, joins the client containers to the hold's network
namespace, runs ``stock/session.sh``, stops the hold, and compares the transcript with the native references
(``stockcompare``). No game file, prefix or Microsoft DLL is in the repository or an image.

``stock-run --clients 2`` (central-enys) plays two clients on two accounts in one hold: the second client has its
own instance under ``STATE_ROOT/stock-client/client2/`` (``instance``), which stock-prepare makes from the first.
One client with ``--zoning --relog`` or ``--zoning --restart`` hunts a field rat and re-enters the Hills.
With two clients and ``--zoning`` (central-iezo), Clientab crosses into Qeynos Hills during Clientcd's fight in Qeynos2. Each
client plays one fight; Clientcd camps in Qeynos2, and Clientab returns to Qeynos2 after its level-up and camps there
(central-4ahh). ``stock-run --l0`` (central-00d6.2.1) idles in Qeynos2 without input, camps, enters again, idles and
camps; ``--raw-datagrams`` keeps the hold's raw datagrams. Both refuse to start outside a loopback-only namespace, run
eqgame.exe directly without LaunchPad.exe, and use software rendering in user space with their prepared binaries.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import fixture as F
import host as H
import stockcompare as SC

SOURCE = Path("/home/bump/Projects/eqclient/Everquest-RoF2")
DEFAULT_IMAGE = "eqemu-stock-client:1"
# Maps loaded by the native zones.
DEFAULT_MAPS = "/home/bump/.local/state/eqemu-rust-journey/maps"
EQGAME_SHA256 = "2a8702ad9f722704f01355c0750be7d6f164a8b9c9128ba0cf286ea32b405b0e"  # the build Brian played
STOCK_DIR = H.HERE / "stock"
# eqclient.ini values for the 1024x768 Xvfb display (Brian's are for a 3440-wide desktop), and the chat log,
# which session.sh reads.
INI_VALUES = {"Log": "TRUE", "WindowedModeXOffset": "0", "RestoredXOffset": "0", "Width": "1024", "Height": "768",
              "WindowedWidth": "1024", "WindowedHeight": "768"}
EQHOST = "[LoginServer]\r\nHost=127.0.0.1:5999\r\n"
LAYOUT_FILES = ("UI_Clientab_nativeq2.ini", "Clientab_nativeq2.ini")  # client-written settings, not game files
# The second instance's game copy hardlinks these archive types to the first's (7.8 of 9.1 GB): the client only reads
# them. Every other file is its own copy, so whatever the client writes stays in its own instance.
LINKED_SUFFIXES = {".eqg", ".s3d", ".mp3", ".zon", ".pfs"}
CLIENT_LIMITS = ["--memory", "1536m", "--memory-swap", "1536m", "--pids-limit", "512"]  # the hold's unit caps 4G in all
HOLD_READY_TIMEOUT = 600  # native imports its database before the hold runs
SESSION_TIMEOUT = 1200  # session.sh's own waits add up to about 15 minutes at most
HOLD_EXIT_TIMEOUT = 300


def stock_root(args) -> Path:
    """STATE_ROOT/stock-client, resolved in full, so a symlink there cannot point the lock or the copy elsewhere."""
    return (Path(args.state_root).expanduser() / "stock-client").resolve()


def instance(root: Path, n: int) -> Path:
    """Client n's folder: its game/, pristine/, prefix64/ and home/. The first is the stock root itself."""
    return root if n == 1 else root / f"client{n}"


def set_ini(text: str, values: dict[str, str]) -> str:
    """Replaces each ``Key=value`` line's value; every key must already be present."""
    for key, value in values.items():
        text, n = re.subn(rf"(?m)^{re.escape(key)}=[^\r\n]*", f"{key}={value}", text)
        if not n:
            raise H.UsageError(f"eqclient.ini has no {key}=")
    return text


def outside_source(args, source: Path) -> Path:
    """The resolved stock root, refused (before any lock or write) when it and Brian's folder contain each other."""
    root = stock_root(args)
    if root.is_relative_to(source) or source.is_relative_to(root):
        raise H.UsageError(f"the source {source} and the stock state {root} must not contain each other")
    return root


def command_stock_prepare(args) -> int:
    with H.harness_lock(outside_source(args, Path(args.source).expanduser().resolve())):  # one stock command at a time
        return prepare(args)


def set_large_address_aware(exe: Path) -> None:
    """Sets IMAGE_FILE_LARGE_ADDRESS_AWARE (0x0020) in the copy's PE header, so the 32-bit client may use up to
    4 GB of address space under 64-bit Wine (central-igif). Only ever called on the prepared copy."""
    # Only a regular file of its own: a symlink or a hard link could lead back to the source (rsync -a keeps both).
    if exe.is_symlink() or not exe.is_file() or exe.stat().st_nlink != 1:
        raise H.UsageError(f"{exe} is not a regular, independent file; refusing to patch it")
    data = bytearray(exe.read_bytes())
    pe = int.from_bytes(data[0x3C:0x40], "little")
    if data[pe:pe + 4] != b"PE\0\0":
        raise H.UsageError(f"{exe} has no PE header at {pe:#x}")
    flags = int.from_bytes(data[pe + 22:pe + 24], "little") | 0x0020
    data[pe + 22:pe + 24] = flags.to_bytes(2, "little")
    # A temporary file created exclusively in the copy (never a path rsync could have brought in as a link), then
    # renamed over the copy: a new file, whatever the old one was linked to.
    fd, patched = tempfile.mkstemp(dir=exe.parent, prefix=".eqgame-laa-")
    with os.fdopen(fd, "wb") as handle:
        handle.write(bytes(data))
    os.chmod(patched, exe.stat().st_mode & 0o777)
    os.replace(patched, exe)


def prepare(args) -> int:
    root = stock_root(args)
    source = Path(args.source).expanduser().resolve()
    game = root / "game"
    # The copy must be a real directory of its own: rsync would follow a game/ link into the source, and the
    # large-address-aware patch would then rewrite Brian's eqgame.exe.
    if game.is_symlink() or (game.exists() and (not game.is_dir() or game.resolve() != game)):
        raise H.UsageError(f"{game} is a link or not a directory of its own; refusing to copy into it")
    if game.is_relative_to(source) or not (source / "eqgame.exe").is_file():
        raise H.UsageError(f"--source {source} must hold eqgame.exe and must not contain {game}")
    if H.sha256(source / "eqgame.exe") != EQGAME_SHA256:
        raise H.UsageError(f"{source}/eqgame.exe is not the pinned build {EQGAME_SHA256[:12]}")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    record = {"source": str(source), "started_utc": H.utc(), "image": args.image}
    # Read-only on the source: rsync writes only under game/. /eq is Brian's own Proton prefix.
    subprocess.run(["rsync", "-a", "--delete", "--exclude=/eq", f"{source}/", f"{game}/"], check=True)
    ini = game / "eqclient.ini"
    ini.write_bytes(set_ini(ini.read_bytes().decode("latin-1"), INI_VALUES).encode("latin-1"))
    (game / "eqhost.txt").write_bytes(EQHOST.encode())
    # Clientab's window layout and hotbars, as the client wrote them in the hand-tuned session the click positions
    # were measured in. Without them the client opens its Copy Layout window over the 3D view on every login.
    for name in LAYOUT_FILES:
        shutil.copy2(STOCK_DIR / name, game / name)
    record["eqgame_sha256_source"] = H.sha256(source / "eqgame.exe")
    # On by default (central-igif): without it the client crashed at its third character select in 3 of 7 two-round
    # runs; with it, in 0 of 15 (runs/bump-akk-stack/20261202-stock-laa/report.md, 20261203-stock-defaults and
    # 20261202-igif-repro/findings.md).
    if not args.no_large_address_aware:
        set_large_address_aware(game / "eqgame.exe")
    record["large_address_aware"] = not args.no_large_address_aware
    record["eqgame_sha256"] = H.sha256(game / "eqgame.exe")  # the copy the client runs
    # What stock-run restores before each session: the top-level files and the settings files' contents.
    pristine = root / "pristine"
    shutil.rmtree(pristine, ignore_errors=True)
    pristine.mkdir()
    names = sorted(p.name for p in game.iterdir() if p.is_file())
    (pristine / "files.json").write_text(json.dumps(names))
    for name in names:
        if name.lower().endswith(".ini"):
            shutil.copy2(game / name, pristine / name)
    shutil.copy2(args.opcodes, root / "patch_RoF2.conf")
    prefix = root / "prefix64"
    if args.rebuild_prefix:
        shutil.rmtree(prefix, ignore_errors=True)
    if not prefix.is_dir():
        H.install_signal_handlers()
        with H.harness_lock(Path(args.state_root).expanduser().resolve()):
            daemon = H.Daemon(Path(args.state_root).expanduser().resolve(), "stock-prepare-" + H.stamp())
            try:
                daemon.start()
                (root / "home").mkdir(exist_ok=True)
                built = daemon.docker(
                    "run", "--rm", "--label", H.LABEL, "--pull", "never", "--network", "none", "--cap-drop", "ALL",
                    "--security-opt", "no-new-privileges", "--tmpfs", "/tmp:rw,nosuid,nodev,mode=1777",
                    "--mount", f"type=bind,src={game},dst=/state/game,readonly",
                    "--mount", f"type=bind,src={root},dst=/state",
                    "--mount", f"type=bind,src={STOCK_DIR},dst=/stock,readonly",
                    "--entrypoint", "/bin/sh", args.image, "/stock/prefix.sh", timeout=900)
                found = re.findall(r"([0-9a-f]{64})\s+\S*d3dx9_30\.dll", built.stdout)
                record["d3dx9_30_sha256"] = found[-1] if found else None
            finally:
                with H.signals_deferred():
                    record["daemon_cleanup"] = daemon.stop()
    record["client2"] = prepare_second(root, record, args.rebuild_prefix)
    record["finished_utc"] = H.utc()
    H.write_json(root / "prepared.json", record)
    print(json.dumps(record, indent=2))
    return H.EXIT_PASS


def link_copy(src: Path, dst: Path) -> dict:
    """``dst`` as a copy of ``src``: files with LINKED_SUFFIXES hardlinked, every other file copied, links kept."""
    counts = {"linked": 0, "copied": 0}
    for folder, dirs, files in os.walk(src):
        here = dst / Path(folder).relative_to(src)
        here.mkdir(exist_ok=True)
        for name in dirs + files:
            path, target = Path(folder) / name, here / name
            if path.is_symlink():
                target.symlink_to(os.readlink(path))
            elif name in files and path.suffix.lower() in LINKED_SUFFIXES:
                os.link(path, target)
                counts["linked"] += 1
            elif name in files:
                shutil.copy2(path, target)
                counts["copied"] += 1
        dirs[:] = [d for d in dirs if not (Path(folder) / d).is_symlink()]
    return counts


def prepare_second(root: Path, record: dict, rebuild_prefix: bool) -> dict:
    """The second client's instance (central-enys): the game copy remade from the first (link_copy) with the second
    character's layout files, its own pristine record, and a copy of the first's Wine prefix."""
    second = instance(root, 2)
    second.mkdir(mode=0o700, exist_ok=True)
    game = second / "game"
    shutil.rmtree(game, ignore_errors=True)
    out = link_copy(root / "game", game)
    for name in LAYOUT_FILES:
        shutil.copy2(STOCK_DIR / name, game / name.replace(F.CHARACTER, H.HOLD_CHARACTER_2))
    pristine = second / "pristine"
    shutil.rmtree(pristine, ignore_errors=True)
    pristine.mkdir()
    names = sorted(p.name for p in game.iterdir() if p.is_file())
    (pristine / "files.json").write_text(json.dumps(names))
    for name in names:
        if name.lower().endswith(".ini"):
            shutil.copy2(game / name, pristine / name)
    if rebuild_prefix:
        shutil.rmtree(second / "prefix64", ignore_errors=True)
    if not (second / "prefix64").is_dir():  # Wine's drive links (dosdevices) stay links
        shutil.copytree(root / "prefix64", second / "prefix64", symlinks=True)
    (second / "home").mkdir(exist_ok=True)
    out["eqgame_sha256"] = H.sha256(game / "eqgame.exe")
    return out


def reset_game(root: Path, loot=False, death=False) -> None:
    """Puts the copy back as stock-prepare left it: no logs, no new top-level files, the settings files restored."""
    game, pristine = root / "game", root / "pristine"
    keep = set(json.loads((pristine / "files.json").read_text()))
    for path in game.iterdir():
        if path.is_file() and path.name not in keep:
            path.unlink()
    for path in pristine.iterdir():
        if path.name != "files.json":
            shutil.copy2(path, game / path.name)
    if loot or death:
        ini = game / "eqclient.ini"
        action = b"STRAFE_RIGHT" if death else b"TARGETCORPSE"
        # X keycode 94 maps to DirectInput OEM_102 on the stock Xvfb display.
        ini.write_bytes(ini.read_bytes().replace(b"[KeyMaps]", b"[KeyMaps]\r\nKEYMAPPING_" + action + b"_1=86", 1))
    shutil.rmtree(game / "Logs", ignore_errors=True)
    (game / "Logs").mkdir()


def wait_for(predicate, timeout: float, what: str, process: subprocess.Popen):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        if process.poll() is not None:
            raise H.EnvironmentFailure(f"the hold ended (exit {process.returncode}) before {what}")
        time.sleep(0.5)
    raise H.EnvironmentFailure(f"timed out after {timeout}s waiting for {what}")


def hold_running(run_dir: Path) -> bool:
    try:  # the guest rewrites progress.json in place: a poll can read it half-written
        progress = H.read_guest_json(run_dir / "output/progress.json") or {}
    except ValueError:
        return False
    return any(m.get("name") == "hold" and m.get("status") == "running" for m in progress.get("milestones", []))


# Forward the client's restart request to the hold and signal when the server is ready or the restart fails.
def relay_restart(client, output, session, hold, deadline):
    while session.poll() is None and time.monotonic() < deadline:
        if hold.poll() is not None:
            (client / "restart-failed").touch()
            return
        if (client / "restart-request").exists():
            (output / "hold-restart").touch()
            try:
                wait_for((output / "evidence/restart.json").is_file, 180, "server restart", hold)
            except H.EnvironmentFailure:
                (client / "restart-failed").touch()
            else:
                (client / "restart-done").touch()
            return
        time.sleep(0.5)


def summary(path: Path) -> dict:
    out = {}
    for line in (path.read_text().splitlines() if path.is_file() else []):
        for item in line.split():
            key, _, value = item.partition("=")
            out[key] = value
    return out


def command_stock_run(args) -> int:
    with H.harness_lock(outside_source(args, SOURCE.resolve())):  # one stock command at a time: they share the copy
        return stock_run(args)


def both_received_say(clients: dict, characters: list[str]) -> bool:
    return all(len(clients.get(c, {}).get("say", [])) == 1 for c in characters)


def two_zoning_path(clients: dict, characters: list[str], relog: bool = False) -> bool:
    paths = [clients.get(c, {}).get("path") for c in characters]
    return paths == [SC.ZONING_PATH + (["zone"] if relog else []), ["zone"]]


def two_zoning_complete(clients: dict, characters: list[str], relog: bool = False) -> bool:
    if not two_zoning_path(clients, characters, relog):
        return False
    sessions = clients[characters[0]].get("sessions", [])
    if relog and (len(sessions) != 4 or not sessions[3].get("camped")):
        return False
    replies = [s.get("zone_change_reply") or {} for s in sessions[:2]]
    if [(r.get("zone_id"), r.get("success")) for r in replies] != [(F.HILLS_ZONE_ID, 1), (F.ZONE_ID, 1)]:
        return False
    for character in characters:
        client = clients[character]
        played = client.get("round") or {}
        if not (client.get("peer_seen") and played.get("kill_within_cap")
                and played.get("camp_to_logout_s") is not None):
            return False
    return True


def hunt_complete(facts, reference=False):
    """The Hills hunt was played: the client considered the rat before attacking (a native reference also has the
    reply), killed it within the cap, camped, and re-entered and camped again."""
    if facts.get("path") != SC.HUNT_PATH:
        return False
    outbound, hills, reentry = facts["sessions"]
    reply = outbound.get("zone_change_reply") or {}
    fight = hills["fight"]
    considered = {r["direction"] for r in hills["consider"]}
    return bool(outbound["zone_change"] and (reply.get("zone_id"), reply.get("success")) == (F.HILLS_ZONE_ID, 1)
                and considered >= ({"c2s", "s2c"} if reference else {"c2s"})
                and fight.get("kill_within_cap") and fight.get("camp_to_logout_s") is not None
                and reentry["camped"] and reentry["first_position"])


def l1_inputs(log: Path, guest: dict | None) -> list[dict]:
    """session.sh's input log (``WALL_CLOCK KIND KEY_OR_TEXT`` per line, read just before xdotool sends) on the
    capture's clock: ``{"t", "kind", "key" | "text"}``, ``t`` the wall time less the capture's ``started_unix`` (both
    containers read the host's real-time clock). ``kind`` is key_down, key_up, key (one press) or command (a typed
    line, timed at the Return that sends it)."""
    start = guest["transcript"]["started_unix"]
    out = []
    for line in log.read_text().splitlines():
        wall, kind, rest = line.split(" ", 2)
        out.append({"t": round(float(wall) - start, 4), "kind": kind,
                    ("text" if kind == "command" else "key"): rest})
    return out


def read_roster(directory: Path) -> dict:
    path = directory / "spawn-roster.json"
    try:
        roster = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise H.UsageError(f"cannot read spawn roster {path}: {error}") from error
    if not isinstance(roster, dict) or not all(isinstance(roster.get(z), list) for z in (F.ZONE_NAME, F.HILLS_ZONE_NAME)):
        raise H.UsageError(f"expected both zone lists in {path}")
    if any("level" not in entry for rows in roster.values() for row in rows for entry in row["entries"]):
        raise H.UsageError(f"missing NPC level in {path}")
    path = directory / "loot-roster.json"
    try:
        loot = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise H.UsageError(f"cannot read loot roster {path}: {error}") from error
    if not isinstance(loot, dict) or not all(isinstance(loot.get(k), list) for k in ("npcs", "tables", "drops", "global", "tints")):
        raise H.UsageError(f"expected NPC, table, drop, global and tint lists in {path}")
    return dict(roster, loot=loot)


def stock_run(args) -> int:
    root = stock_root(args)
    if not (root / "prepared.json").is_file():
        raise H.UsageError(f"{root} is not prepared: run stock-prepare first")
    if bool(args.native) == bool(args.server):
        raise H.UsageError("pass exactly one of --native BUNDLE and --server BIN --server-revision SHA")
    two = getattr(args, "clients", 1) == 2
    zoning = getattr(args, "zoning", False)
    shared = getattr(args, "shared_fight", False)
    restart = getattr(args, "restart", False)
    if restart and (args.relog or two or shared or args.kick or args.target_change):
        raise H.UsageError("--restart requires one client, optionally with --zoning")
    if shared and (not two or zoning or args.relog):
        raise H.UsageError("--shared-fight requires --clients 2 and cannot be used with --zoning or --relog")
    two_zoning = two and zoning
    kick, retarget = getattr(args, "kick", False), getattr(args, "target_change", False)
    if (kick or retarget) and (two or zoning or args.relog or (kick and retarget)):
        raise H.UsageError("--kick and --target-change are one-client modes: not together, nor with --clients 2, "
                           "--zoning or --relog")
    l0, l1 = getattr(args, "l0", False), getattr(args, "l1", False)
    if (l0 or l1) and (two or zoning or args.relog or restart or shared or kick or retarget or (l0 and l1)):
        raise H.UsageError("--l0 and --l1 are one-client modes of their own (only --raw-datagrams goes with them)")
    create = getattr(args, "create", False)
    if create and (two or zoning or args.relog or restart or shared or kick or retarget or l0 or l1):
        raise H.UsageError("--create requires one client and its own session")
    death = getattr(args, "death", False)
    if death and (two or zoning or args.relog or restart or shared or kick or retarget or l0 or l1 or create):
        raise H.UsageError("--death requires one client and its own session")
    merchant = getattr(args, "merchant", False)
    if merchant and (two or zoning or args.relog or restart or shared or kick or retarget or l0 or l1 or create or death):
        raise H.UsageError("--merchant requires one client and its own session")
    step = create or death or merchant
    if l1 and not args.native:
        raise H.UsageError("--l1 records the real client against native only (--native BUNDLE)")
    hunt = zoning and not two and (args.relog or restart)
    hunt_cap = args.fight_cap if hunt else None
    if two and args.relog and not zoning:
        raise H.UsageError("--clients 2 --relog requires --zoning")
    if two and not (instance(root, 2) / "pristine/files.json").is_file():
        raise H.UsageError(f"{instance(root, 2)} is not prepared: run stock-prepare again for the second client")
    names = SC.opcode_names(root / "patch_RoF2.conf")
    characters = [F.CHARACTER, H.HOLD_CHARACTER_2]
    # Native runs promoted by hand (README): with none, a native run still plays and reports, without comparing.
    rounds = 2 if args.relog or restart else 1
    # The references that play the rounds asked for, parsed once: the same set is checked here, compared and reported.
    suffix = ("-two" if two else "") + ("-zoning" if zoning else "")
    if zoning and args.relog:
        suffix += "-relog"
    if shared:
        suffix = "-two-shared"
    if kick or retarget:
        suffix = "-kick" if kick else "-target-change"
    if restart:
        suffix += "-restart"
    if l0 or l1:
        suffix = "-l0" if l0 else "-l1"
    if create:
        suffix = "-create"
    if death:
        suffix = "-death"
    if merchant:
        suffix = "-merchant"
    reference_dir = root / f"references{suffix}"
    # l0 and l1 references are for the client core (central-00d6.2.6, .4.1): such a stock-run reads and compares none.
    found = [] if l0 or l1 else sorted(p for p in reference_dir.glob("*") if (p / "transcript.jsonl").is_file())
    rosters = [] if step else found
    roster = read_roster(rosters[0]) if rosters else None
    for directory in rosters[1:]:
        other = read_roster(directory)
        if other["loot"] != roster["loot"]:
            raise H.UsageError(f"loot-roster.json differs between {found[0]} and {directory}")
        if other != roster:
            raise H.UsageError(f"spawn-roster.json differs between {found[0]} and {directory}")
    if step:
        if create:
            step_facts, step_complete, step_compare = SC.create_facts, SC.create_complete, SC.compare_create
        elif death:
            step_facts, step_complete, step_compare = SC.death_facts, SC.death_complete, SC.compare_death
        else:
            step_facts, step_complete, step_compare = SC.merchant_facts, SC.merchant_complete, SC.compare_merchant
        parsed = [(p, step_facts(p / "transcript.jsonl", names)) for p in found]
        eligible = [(p, f) for p, f in parsed if step_complete(f)]
    elif shared:
        parsed = [(p, SC.shared_facts(p / "transcript.jsonl", names, characters, args.fight_cap, roster)) for p in found]
        eligible = [(p, f) for p, f in parsed if f["shared_kill"] and f["mid_entry"]["reached"]]
    elif two_zoning:
        parsed = [(p, SC.two_zoning_facts(p / "transcript.jsonl", names, characters, args.fight_cap, roster)) for p in found]
        eligible = [(p, f) for p, f in parsed if two_zoning_path(f["clients"], characters, args.relog)]
    elif two:
        parsed = [(p, SC.two_facts(p / "transcript.jsonl", names, characters, roster)) for p in found]
        eligible = [(p, f) for p, f in parsed if both_received_say(f["clients"], characters)]
    elif zoning:
        parsed = [(p, SC.zoning_facts(p / "transcript.jsonl", names, roster, hunt_cap)) for p in found]
        if hunt:
            eligible = [(p, f) for p, f in parsed if hunt_complete(f, reference=True) and ("restart_at" in f) == restart]
        else:
            eligible = [(p, f) for p, f in parsed if f["path"] == SC.ZONING_PATH]
    else:
        parsed = [(p, SC.facts(p / "transcript.jsonl", names, args.fight_cap, roster)) for p in found]
        eligible = [(p, f) for p, f in parsed if len(f.get("rounds", [])) >= rounds]
    references = [p for p, _ in eligible]
    if not args.native and not eligible and not (l0 or l1):
        required = ("trades and carries the result through relog" if merchant else
                    "dies, respawns at bind and visits the corpse" if death else "creates the character and camps"
                    if create else "reaches the shared kill and mid-entry respawn"
                    if shared else "plays the two-client zoning paths" if two_zoning else "plays the zoning path" if zoning
                    else "delivers the say to both clients" if two else f"plays {rounds} round(s)")
        raise H.UsageError(f"no native reference in {reference_dir} {required}: a Rust run is compared "
                           "with native, so promote a native stock-run first (README, Scripted stock client)")
    out = root / "runs" / f"{H.stamp()}-{'native' if args.native else 'rust'}{suffix}"
    clients = [1, 2] if two else [1]
    evidence = {n: out / ("client" if n == 1 else f"client{n}") for n in clients}
    for n in clients:
        evidence[n].mkdir(parents=True, mode=0o700)
        loot = shared or two_zoning or not (two or zoning or l0 or l1 or step)
        reset_game(instance(root, n), loot=loot, death=death)
    if two:
        (out / "barrier").mkdir(mode=0o700)
    server = (["--native", args.native] if args.native else
              ["--server", args.server, "--server-revision", args.server_revision or ""])
    hold_argv = [sys.executable, "-I", "-B", str(H.REPO / "scripts/qeynos2-journey"), "--state-root", args.state_root,
                 "run", *server, "--maps", args.maps, "--sealed", "--stock-client", str(root / "game"),
                 "--label", f"stock-run-{out.name}"]
    if two:
        hold_argv.append("--second-account")
    if merchant:
        hold_argv.append("--merchant")
    if zoning or death:
        hold_argv.append("--zoning")
    if getattr(args, "raw_datagrams", False):
        hold_argv.append("--raw-datagrams")
    prepared = json.loads((root / "prepared.json").read_text())
    result = {"schema": "qeynos2-stock-run/v1", "started_utc": H.utc(), "dir": str(out), "image": args.image,
              "server": "native" if args.native else "rust", "server_revision": args.server_revision,
              "restart": restart, "kick": kick, "target_change": retarget, "relog": bool(args.relog), "clients": len(clients),
              # The client build: Brian's eqgame.exe and the copy's (the large-address-aware flag, if set, changes it).
              "client_build": {k: v for k, v in prepared.items()
                               if k in ("eqgame_sha256_source", "eqgame_sha256", "large_address_aware")},
              "references": [str(p) for p in references], "status": "FAIL"}
    if two:
        result["characters"] = characters
        result["client_build"]["client2_eqgame_sha256"] = (prepared.get("client2") or {}).get("eqgame_sha256")
    if zoning:
        result["zoning"] = True
    if shared:
        result["shared_fight"] = True
    if death:
        result["death"] = True
    if merchant:
        result["merchant"] = True
    if create:
        result["create"] = True
    if l0 or l1:
        result["l0" if l0 else "l1"] = True
    if getattr(args, "raw_datagrams", False):
        result["raw_datagrams"] = True
    hold = subprocess.Popen(hold_argv, stdout=subprocess.PIPE, stderr=open(out / "hold.stderr", "wb"), text=True)
    run_dir, docker = None, None
    container = {n: f"eqemu-stock-client-{out.name}" + ("" if n == 1 else f"-{n}") for n in clients}
    try:
        ready = json.loads(hold.stdout.readline() or "{}")
        if "docker_host" not in ready or (two and "hold2" not in ready):
            raise H.EnvironmentFailure("the hold printed no sealed ready line; see hold.stderr")
        run_dir = Path(ready["hold"]).parent.parent
        result["hold_run"] = str(run_dir)
        docker = ["docker", "--host", ready["docker_host"]]
        wait_for(lambda: hold_running(run_dir), HOLD_READY_TIMEOUT, "the hold milestone", hold)
        sessions = {}
        for n in clients:
            inst = instance(root, n)
            argv = [*docker, "run", "--rm", "--name", container[n], "--label", ready["join_label"], "--pull", "never",
                    *CLIENT_LIMITS, "--cpus", str(args.cpus), "--network", f"container:{ready['container']}",
                    "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                    "--tmpfs", "/tmp:rw,nosuid,nodev,mode=1777",
                    "--mount", f"type=bind,src={inst / 'game'},dst=/state/game",
                    "--mount", f"type=bind,src={inst / 'prefix64'},dst=/state/prefix64",
                    "--mount", f"type=bind,src={inst / 'home'},dst=/state/home",
                    "--mount", f"type=bind,src={evidence[n]},dst=/out",
                    "--mount", f"type=bind,src={STOCK_DIR},dst=/stock,readonly",
                    "--mount", f"type=bind,src={ready['hold' if n == 1 else 'hold2']},dst=/hold.json,readonly",
                    "--env", "HOME=/state/home", "--env", "WINEPREFIX=/state/prefix64", "--env", "WINEARCH=win64",
                    "--env", f"LP_NUM_THREADS={args.cpus}", "--env", "WINEDLLOVERRIDES=winemenubuilder.exe=d;mscoree=d;mshtml=d",
                    "--env", "VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.json", "--env", f"FIGHT_CAP={args.fight_cap}",
                    "--env", f"RELOG={1 if args.relog and n == 1 else 0}"]
            if two:  # its own display (X's abstract socket is per network namespace), the barrier, the other client
                argv += ["--env", f"DISPLAY_NUM={98 + n}", "--env", f"PEER={characters[2 - n]}",
                         "--env", f"AFTER_PEER={1 if n == 2 else 0}",
                         "--mount", f"type=bind,src={out / 'barrier'},dst=/barrier"]
            if two and not (shared or two_zoning) and n == 1:
                argv += ["--env", f"TWO_CLIENT_SAY={F.TWO_CLIENT_SAY}"]
            if restart:
                argv += ["--env", "RESTART=1"]
            if shared:
                argv += ["--env", "SHARED_FIGHT=1"]
                if "ENTER_DELAY" in os.environ:
                    argv += ["--env", f"ENTER_DELAY={os.environ['ENTER_DELAY']}"]
            if two_zoning:
                argv += ["--env", "TWO_ZONES=1"]
            if kick or retarget:
                argv += ["--env", "KICK=1" if kick else "TARGET_CHANGE=1"]
            if merchant:
                argv += ["--env", "MERCHANT=1"]
            if death:
                argv += ["--env", "DEATH=1"]
            if (zoning or death) and n == 1:
                argv += ["--env", "ZONING=1"]
            if create:
                argv += ["--env", f"CREATE_CHARACTER={F.CREATED_CHARACTER}"]
            if l0 or l1:
                argv += ["--env", "L0=1" if l0 else "L1=1"]
            argv += ["--entrypoint", "/stock/session.sh", args.image]
            result["client_argv" if n == 1 else f"client{n}_argv"] = argv
            sessions[n] = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        deadline = time.monotonic() + SESSION_TIMEOUT + (600 if restart else 0)
        if restart:
            relay_restart(evidence[1], run_dir / "output", sessions[1], hold, deadline)
        for n, session in sessions.items():
            key = "client_exit" if n == 1 else f"client{n}_exit"
            try:
                output = session.communicate(timeout=max(1, deadline - time.monotonic()))[0]
                result[key] = session.returncode
                (out / ("client.stderr" if n == 1 else f"client{n}.stderr")).write_text(output)
            except subprocess.TimeoutExpired:
                session.kill()
                session.communicate()
                result[key] = "timeout"
    except H.EnvironmentFailure as error:
        result["error"] = str(error)
    finally:
        if docker:
            for n in clients:
                try:
                    subprocess.run([*docker, "rm", "-f", container[n]], capture_output=True, timeout=60)
                except subprocess.TimeoutExpired:
                    result["client_cleanup"] = "docker rm timed out"  # the hold's daemon stop removes it
        if run_dir:
            (run_dir / "output/hold-stop").touch()
        try:
            rest = hold.communicate(timeout=HOLD_EXIT_TIMEOUT)[0]
        except subprocess.TimeoutExpired:
            hold.terminate()
            rest = hold.communicate(timeout=120)[0]
        result["hold_exit"] = hold.returncode
        (out / "hold.stdout").write_text(rest or "")
    client_summary = summary(evidence[1] / "summary.txt")
    result["client"] = client_summary
    if two:
        result["client2"] = summary(evidence[2] / "summary.txt")
    hold_result = H.read_guest_json(run_dir / "result.json") if run_dir else None
    result["hold_status"] = (hold_result or {}).get("status")
    transcript = run_dir / "output/evidence/transcript.jsonl" if run_dir else None
    if transcript and transcript.is_file() and (l0 or l1):
        result["facts"] = SC.l0_facts(transcript, names)
    elif transcript and transcript.is_file() and step:
        facts = result["facts"] = step_facts(transcript, names)
        result["differences"] = step_compare(facts, [f for _, f in eligible])
    elif transcript and transcript.is_file() and roster is None:
        roster = read_roster(transcript.parent)  # first native run, before promotion
    if l1 and run_dir:
        try:
            inputs = l1_inputs(evidence[1] / "inputs.txt", H.read_guest_json(run_dir / "output/guest-result.json"))
        except (OSError, ValueError, KeyError, TypeError) as error:
            result["inputs_error"] = str(error)
        else:
            (out / "inputs.jsonl").write_text("".join(json.dumps(i) + "\n" for i in inputs))
            result["inputs"] = len(inputs)
    if transcript and transcript.is_file() and two:
        rows = [json.loads(line) for line in transcript.read_text().splitlines()]
        for character, mine in SC.split(rows, names, characters).items():  # one transcript per client
            (out / f"transcript-{character}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in mine))
        facts = (SC.shared_facts(transcript, names, characters, args.fight_cap, roster) if shared
                 else SC.two_zoning_facts(transcript, names, characters, args.fight_cap, roster) if two_zoning
                 else SC.two_facts(transcript, names, characters, roster))
        result["facts"] = facts
        compare = SC.compare_shared if shared else SC.compare_two_zoning if two_zoning else SC.compare_two
        result["differences"] = compare(facts, [f for _, f in eligible])
    elif transcript and transcript.is_file() and not (l0 or l1 or step):
        facts = SC.zoning_facts(transcript, names, roster, hunt_cap) if zoning else SC.facts(transcript, names, args.fight_cap, roster)
        result["facts"] = facts
        refs = [f for _, f in eligible]
        result["differences"] = SC.compare_zoning(facts, refs) if zoning else SC.compare(facts, refs, rounds=rounds)
    if two:
        # Both sessions reached every step, the hold passed, and each client was sent the other's live spawn.
        client_facts = (result.get("facts") or {}).get("clients") or {}
        if shared:
            facts = result.get("facts") or {}
            played = (facts.get("kill_within_cap") and facts["mid_entry"]["reached"]
                      and all(client_facts[c]["zone_sessions"] == 1 and client_facts[c]["peer_seen"]
                              and client_facts[c]["shared"].get("camp_to_logout_s") is not None for c in characters))
        elif two_zoning:  # and Clientab crossed during Clientcd's fight, measured
            played = (two_zoning_complete(client_facts, characters, args.relog)
                      and ((result.get("facts") or {}).get("stagger") or {}).get("zoned_during_peer_fight") is True)
        else:
            played = (both_received_say(client_facts, characters)
                      and all(client_facts[c]["peer_seen"] for c in characters))
        if (client_summary.get("result") == "pass" and result["client2"].get("result") == "pass"
                and result["hold_status"] == "PASS" and played):
            result["status"] = "PASS"
    elif step:
        if (client_summary.get("result") == "pass" and result["hold_status"] == "PASS"
                and step_complete(result.get("facts") or {})):
            result["status"] = "PASS"
    elif hunt:
        if (client_summary.get("result") == "pass" and result["hold_status"] == "PASS"
                and hunt_complete(result.get("facts") or {})):
            result["status"] = "PASS"
    elif l0 or l1:
        complete = SC.l0_complete if l0 else SC.l1_complete
        if (client_summary.get("result") == "pass" and result["hold_status"] == "PASS"
                and complete(result.get("facts") or {}) and (l0 or result.get("inputs"))):
            result["status"] = "PASS"
    elif zoning:
        facts = result.get("facts") or {}
        if (client_summary.get("result") == "pass" and result["hold_status"] == "PASS"
                and facts.get("path") == SC.ZONING_PATH):
            outbound, hills, back = facts["sessions"]
            replied = [s["zone_change_reply"] or {} for s in (outbound, hills)]
            destinations = [(r.get("zone_id"), r.get("success")) for r in replied]
            if (outbound["zone_change"] and hills["zone_change"]
                    and destinations == [(F.HILLS_ZONE_ID, 1), (F.ZONE_ID, 1)] and back["camped"]):
                result["status"] = "PASS"
    else:
        # The session must reach every step, the hold must pass, and the fight must end within the cap: on
        # native the kill, on a server without the death set the rat's despawn.
        played = (result.get("facts") or {}).get("rounds") or []
        result["status"] = ("PASS" if client_summary.get("result") == "pass" and result["hold_status"] == "PASS"
                            and len(played) == rounds
                            and all(r.get("kill_within_cap") for r in played)
                            # the log-back-in round must start where the camp left the client, measured
                            and (rounds == 1 or SC.relog_ok(result["facts"], 2)) else "FAIL")
    result["finished_utc"] = H.utc()
    if run_dir and (run_dir / "manifest.json").is_file():
        manifest = H.read_guest_json(run_dir / "manifest.json")
        manifest["stock_mode"] = suffix.lstrip("-") or "default"
        H.write_json(run_dir / "manifest.json", manifest)
    H.write_json(out / "stock-result.json", result)
    (out / "report.md").write_text(report(result))
    keys = ("status", "dir", "hold_run", "client") + (("client2",) if two else ())
    print(json.dumps({k: result.get(k) for k in keys}
                     | {"differences": [d["check"] for d in result.get("differences", [])]}, indent=1))
    return H.EXIT_PASS if result["status"] == "PASS" else H.EXIT_FAIL


def report(result: dict) -> str:
    facts = result.get("facts") or {}
    line = lambda d: " ".join(f"{k}={v}" for k, v in (d or {}).items())
    lines = [f"# Stock-client run: {result['status']} ({result['server']})", "",
             f"- Hold: `{result.get('hold_run')}` ({result.get('hold_status')}); client: `{line(result.get('client'))}`"
             + (f"; client 2: `{line(result.get('client2'))}`" if "client2" in result else ""),
             f"- Compared with {len(result['references'])} native reference runs." if result["references"] else
             "- No native references." if result.get("create") or result.get("death") or result.get("merchant") else
             "- No native references. Loot is checked against the rosters.", "", "## Facts", ""]
    for key, value in facts.items():
        if key not in ("server_types", "rounds", "clients", "sessions", "other_session_loot"):
            lines.append(f"- {key}: `{json.dumps(value)}`")
    for character, client in (facts.get("clients") or {}).items():  # a two-client run
        lines += ["", f"### {character}", ""]
        lines += [f"- {key}: `{json.dumps(value)}`" for key, value in client.items()
                  if key not in ("server_types", "sessions", "round", "shared", "entry_spawns", "spawns", "loot", "other_session_loot")]
        for i, session in enumerate(client.get("sessions") or [], 1):
            lines += ["", f"#### Session {i}", ""]
            lines += [f"- {key}: `{json.dumps(value)}`" for key, value in session.items() if key not in ("entry_spawns", "loot")]
        if "shared" in client:
            lines += ["", "#### Shared fight", ""]
            lines += [f"- {key}: `{json.dumps(value)}`" for key, value in client["shared"].items()]
        if "round" in client:
            lines += ["", "#### Round", ""]
            lines += [f"- {key}: `{json.dumps(value)}`" for key, value in (client["round"] or {}).items()]
            if client["round"] is None:
                lines.append("- No round captured.")
    for i, facts_round in enumerate(facts.get("rounds") or [], 1):
        lines += ["", f"### Round {i}", ""]
        lines += [f"- {key}: `{json.dumps(value)}`" for key, value in facts_round.items() if key not in ("entry_spawns", "loot")]
    for i, session in enumerate(facts.get("sessions") or [], 1):
        lines += ["", f"### Session {i} ({session['stream']})", ""]
        lines += [f"- {key}: `{json.dumps(value)}`" for key, value in session.items() if key not in ("stream", "entry_spawns", "loot")]
    lines += ["", "## Differences from native", ""]
    diffs = result.get("differences")
    lines += [f"- {d['check']}: run `{json.dumps(d['run'])}`, native `{json.dumps(d['native'])}`" for d in diffs or []]
    if diffs == []:
        lines.append("- none")
    elif diffs is None:
        lines.append("- not compared")
    return "\n".join(lines) + "\n"
