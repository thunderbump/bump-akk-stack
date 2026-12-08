"""Host for the Qeynos2 stock-client hold.

Runs each server in its own container on a disposable rootless daemon.
A sealed hold uses private loopback. An interactive hold forwards the three
game ports from ``fixture.HOLD_ADDRESS`` into RootlessKit's network namespace.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import compare  # noqa: E402
import fixture as F  # noqa: E402

REPO = HERE.parent.parent
HARNESS_FILES = ("guest.py", "fixture.py", "servertrace.py", "checks.py", "observer.py",
                 "transcript.py", "native.py")
DEFAULT_STATE_ROOT = Path.home() / ".local/state/eqemu-rust-journey"
DEFAULT_IMAGE = "sha256:630e294d6568c1b5f253f2967c5704b52ee3d0e5f73db0ba2ab01de77e71e873"
RESULT_SCHEMA = "qeynos2-journey-result/v1"
LABEL = "eqemu-rust-journey=1"
UNIT_PREFIX = "eqemu-rust-journey-"

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_ENVIRONMENT = 3
EXIT_CLEANUP = 4

HOLD_GUEST_TIMEOUT = 3300  # native.HOLD_TIMEOUT plus startup, inside DAEMON_RUNTIME_MAX
HOLD_ACCOUNT = "stockcap"
# The second stock client's account and character (central-enys), on a hold run with --second-account. Native's
# seed creates the character; the Rust server does not admit a second account before central-obxs.
HOLD_ACCOUNT_2, HOLD_CHARACTER_2 = "stockcap2", "Clientcd"
HOLD_MEMORY_MAX = {False: "4G", True: "6G"}  # the hold's daemon unit, by --second-account: a second 1536 MB client
STOCK_CLIENT_FILES = ("eqgame.exe", "eqmain.dll", "EQGraphicsDX9.dll")
NATIVE_BINARIES = ("loginserver", "world", "zone", "shared_memory")
DAEMON_START_TIMEOUT = 60
DAEMON_RUNTIME_MAX = 3600
BUILD_TIMEOUT = 1800
CONTAINER_LIMITS = ["--memory", "2g", "--memory-swap", "2g", "--cpus", "1", "--pids-limit", "256"]


class UsageError(Exception):
    pass


class EnvironmentFailure(Exception):
    pass


def utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def file_identity(path: Path) -> dict:
    return {"path": str(path), "sha256": sha256(path), "bytes": path.stat().st_size}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def harness_identity() -> dict:
    out = {"files": {name: sha256(HERE / name) for name in HARNESS_FILES}}
    out["files"]["host.py"] = sha256(HERE / "host.py")
    try:
        out["commit"] = git(REPO, "rev-parse", "HEAD")
        rel = str(HERE.relative_to(REPO))
        out["dirty"] = bool(git(REPO, "status", "--porcelain", "--", rel, "scripts/qeynos2-journey"))
    except (subprocess.CalledProcessError, FileNotFoundError, ValueError):
        out["commit"] = None
        out["dirty"] = None
    return out


def outside_repo(path: Path) -> Path:
    path = path.expanduser().resolve()
    if path == REPO or REPO in path.parents:
        raise UsageError(f"{path} is inside the source tree; keep run artifacts under ~/.local/state")
    return path


def write_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str) + "\n")
    os.replace(tmp, path)


@contextlib.contextmanager
def harness_lock(state_root: Path):
    """Serialize commands that share the harness Docker data root."""
    state_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = (state_root / "lock").open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise EnvironmentFailure(f"another journey command holds {state_root / 'lock'}")
    try:
        yield
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


class Daemon:
    """One rootless dockerd in a transient user systemd unit.

    The unit has ``RuntimeMaxSec`` so a daemon outlives a killed host process
    by at most an hour. ``stop`` is idempotent, never raises and reports what
    it verified. ``started`` is set before ``systemd-run`` so an interruption
    while the unit is being created still leads to a stop attempt.
    """

    def __init__(self, state_root: Path, run_id: str, network: bool = False, memory_max: str = "4G"):
        uid = os.getuid()
        # With RootlessKit's default --detach-netns, `--network host` is the real host namespace. Without it,
        # dockerd and a host-network container share RootlessKit's own namespace (loopback plus a slirp4netns
        # tap), and only ports added through its API reach it; they arrive from 127.0.0.1 (builtin port driver).
        self.network = network
        self.memory_max = memory_max
        self.unit = f"{UNIT_PREFIX}{run_id}.service"
        runtime = Path(f"/run/user/{uid}")
        self.data_root = state_root / "docker-data"
        self.exec_root = runtime / f"{UNIT_PREFIX}{run_id}-exec"
        self.rootlesskit_dir = runtime / f"{UNIT_PREFIX}{run_id}-rootlesskit"
        self.pidfile = runtime / f"{UNIT_PREFIX}{run_id}.pid"
        self.socket = runtime / f"{UNIT_PREFIX}{run_id}.sock"
        self.started = False
        self.record = {"unit": self.unit, "socket": str(self.socket), "data_root": str(self.data_root)}

    def docker(self, *args, timeout=120, check=True, **kw) -> subprocess.CompletedProcess:
        process = subprocess.run(["docker", "--host", f"unix://{self.socket}", *args], capture_output=True,
                                 text=True, timeout=timeout, **kw)
        if check and process.returncode != 0:
            raise EnvironmentFailure(f"docker {args[0]} failed: {process.stderr.strip()[-500:]}")
        return process

    def start(self) -> None:
        active = subprocess.run(["systemctl", "--user", "list-units", "--plain", "--no-legend",
                                 "--state=active,activating,deactivating,reloading",
                                 f"{UNIT_PREFIX}*"], capture_output=True, text=True).stdout.strip()
        if active:
            raise EnvironmentFailure(f"journey daemon unit already active: {active}")
        self.data_root.mkdir(mode=0o700, exist_ok=True)
        argv = [
            "systemd-run", "--user", "--quiet", f"--unit={self.unit}", "--collect",
            "--property=Delegate=yes", f"--property=MemoryMax={self.memory_max}", "--property=TasksMax=1024",
            f"--property=RuntimeMaxSec={DAEMON_RUNTIME_MAX}", "--property=TimeoutStopSec=60",
            f"--setenv=DOCKERD_ROOTLESS_ROOTLESSKIT_STATE_DIR={self.rootlesskit_dir}",
            *(["--setenv=DOCKERD_ROOTLESS_ROOTLESSKIT_DETACH_NETNS=false"] if self.network else []),
            "/usr/bin/dockerd-rootless.sh", f"--data-root={self.data_root}", f"--exec-root={self.exec_root}",
            f"--pidfile={self.pidfile}", f"--host=unix://{self.socket}", "--storage-driver=overlay2",
            "--feature=containerd-snapshotter=false", "--bridge=none", "--iptables=false", "--ip6tables=false",
            "--ip-forward=false", "--ip-masq=false", "--userland-proxy=false",
        ]
        self.record["argv"] = argv
        self.started = True
        process = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        if process.returncode != 0:
            raise EnvironmentFailure(f"systemd-run failed: {process.stderr.strip()}")
        deadline = time.monotonic() + DAEMON_START_TIMEOUT
        while True:
            if self.socket.exists():
                info = self.docker("info", "--format", "{{json .}}", check=False)
                if info.returncode == 0:
                    data = json.loads(info.stdout)
                    if "name=rootless" not in data.get("SecurityOptions", []):
                        raise EnvironmentFailure("daemon is not rootless")
                    self.record["engine"] = {k: data.get(k) for k in
                                             ("ServerVersion", "Driver", "DockerRootDir", "CgroupVersion")}
                    break
            if time.monotonic() > deadline:
                raise EnvironmentFailure(f"daemon socket not ready after {DAEMON_START_TIMEOUT}s")
            time.sleep(0.25)
        leftovers = self.docker("ps", "-aq", "--filter", f"label={LABEL}").stdout.split()
        if leftovers:
            self.docker("rm", "-f", *leftovers)
            self.record["removed_stale_containers"] = leftovers
        others = self.docker("ps", "-aq").stdout.split()
        if others:
            raise EnvironmentFailure(f"harness data root holds unexpected containers: {others}")

    def rootlesskit(self, method: str, path: str, body=None):
        """One call to RootlessKit's API socket (the daemon's port forwarding)."""
        connection = http.client.HTTPConnection("rootlesskit", timeout=30)
        sock = socket.socket(socket.AF_UNIX)
        sock.settimeout(30)
        sock.connect(str(self.rootlesskit_dir / "api.sock"))
        connection.sock = sock
        try:
            connection.request(method, path, None if body is None else json.dumps(body),
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            data = response.read()
        finally:
            connection.close()
        if response.status >= 300:
            raise EnvironmentFailure(f"rootlesskit {method} {path}: {response.status} {data[:300]!r}")
        return json.loads(data)

    def publish_udp(self, address: str, ports) -> list:
        """Forward ``address:port`` UDP on the host to the same port in the daemon's namespace; verify the list."""
        for port in ports:
            self.rootlesskit("POST", "/v1/ports", {"proto": "udp", "parentIP": address, "parentPort": port,
                                                   "childPort": port})
        published = self.rootlesskit("GET", "/v1/ports")
        specs = sorted((p["spec"]["parentIP"], p["spec"]["parentPort"], p["spec"]["proto"]) for p in published)
        if specs != sorted((address, port, "udp") for port in ports):
            raise EnvironmentFailure(f"rootlesskit forwards {specs}")
        self.record["published"] = [p["spec"] for p in published]
        return published

    def stop(self) -> dict:
        out = {"unit": self.unit, "started": self.started}
        if not self.started:
            out["complete"] = True
            return out
        try:
            stop = subprocess.run(["systemctl", "--user", "stop", self.unit], capture_output=True, text=True,
                                  timeout=120)
            out["stop_returncode"] = stop.returncode
            show = subprocess.run(["systemctl", "--user", "show", self.unit, "-p", "ActiveState", "--value"],
                                  capture_output=True, text=True, timeout=30)
            state = show.stdout.strip()
            out["active_state_after"] = state
            subprocess.run(["systemctl", "--user", "reset-failed", self.unit], capture_output=True, timeout=30)
            for path in (self.exec_root, self.rootlesskit_dir):
                if path.exists():
                    shutil.rmtree(path, ignore_errors=True)
            out["socket_absent"] = not self.socket.exists()
            out["exec_root_absent"] = not self.exec_root.exists()
            out["rootlesskit_dir_absent"] = not self.rootlesskit_dir.exists()
            out["complete"] = (show.returncode == 0 and state in ("inactive", "failed")
                               and out["socket_absent"] and out["rootlesskit_dir_absent"])
        except Exception as error:  # cleanup must not raise
            out["error"] = f"{type(error).__name__}: {error}"
            out["complete"] = False
        self.started = not out["complete"]
        return out


class Container:
    def __init__(self, daemon: Daemon, name: str):
        self.daemon = daemon
        self.name = name
        self.created = False
        self.argv = None

    def create(self, image: str, mounts: list[tuple[Path, str, bool]], argv: list[str], workdir="/",
               network: str = "none") -> None:
        args = ["create", "--name", self.name, "--label", LABEL, "--pull", "never", "--network", network,
                *CONTAINER_LIMITS, "--user", "0", "--cap-drop", "ALL", "--cap-add", "NET_RAW",
                "--security-opt", "no-new-privileges", "--read-only", "--tmpfs", "/tmp:rw,nosuid,size=256m",
                "--workdir", workdir]
        for src, dst, readonly in mounts:
            args += ["--mount", f"type=bind,src={src},dst={dst}" + (",readonly" if readonly else "")]
        args += ["--entrypoint", argv[0], image, *argv[1:]]
        self.argv = args
        # Mark before creating: an interruption after Docker accepts the
        # request must still lead to removal by this unique name.
        self.created = True
        self.daemon.docker(*args)

    def run(self, log: Path, timeout: int) -> dict:
        timed_out = False
        with log.open("wb") as handle:
            process = subprocess.Popen(["docker", "--host", f"unix://{self.daemon.socket}", "start", "-a", self.name],
                                       stdout=handle, stderr=subprocess.STDOUT)
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                self.daemon.docker("stop", "-t", "30", self.name, check=False, timeout=60)
                process.wait(timeout=60)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
        state = json.loads(self.daemon.docker("inspect", "--format", "{{json .State}}", self.name).stdout)
        return {"exit": state.get("ExitCode"), "oom_killed": state.get("OOMKilled"), "timed_out": timed_out,
                "status": state.get("Status")}

    def remove(self) -> dict:
        """Remove by name and verify; never raises."""
        if not self.created:
            return {"complete": True, "created": False}
        out = {"created": True}
        try:
            self.daemon.docker("rm", "-f", self.name, check=False, timeout=90)
            listing = self.daemon.docker("ps", "-aq", "--filter", f"name=^{self.name}$", check=False, timeout=30)
            out["verify_returncode"] = listing.returncode
            remaining = listing.stdout.split()
            out["complete"] = listing.returncode == 0 and not remaining
        except Exception as error:
            out["error"] = f"{type(error).__name__}: {error}"
            out["complete"] = False
        self.created = not out["complete"]
        return out


def store_input(source: Path, target: Path, store: Path, mode: int = 0o500) -> None:
    """Place ``source`` at ``target`` as a hardlink to its one copy in ``store`` (named by its sha256).

    The store keeps each input binary once (central-3mbr); ``result.json`` still records the hashes. A copy whose
    hash differs from the source's is refused. On another filesystem the run gets a plain copy instead.
    """
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    digest = sha256(source)
    stored = store / digest
    if not stored.exists():
        tmp = store / f".tmp-{secrets.token_hex(8)}"
        shutil.copyfile(source, tmp)
        if sha256(tmp) != digest:
            tmp.unlink()
            raise UsageError(f"{source} changed while copying")
        tmp.chmod(mode)  # read-only: every run linked to it shares the inode
        os.replace(tmp, stored)
    try:
        os.link(stored, target)
    except OSError:
        shutil.copyfile(stored, target)
        target.chmod(mode)


def stage_inputs(args, run_dir: Path) -> dict:
    inputs = run_dir / "inputs"
    inputs.mkdir(mode=0o700)
    # Beside the default runs/ folder; a run under another --output-root still uses it (or copies across filesystems).
    store = Path(getattr(args, "state_root", None) or run_dir.parent.parent).expanduser().resolve() / "inputs-store"
    identity = {}
    native = getattr(args, "native", None)
    if not native:
        source = Path(args.server).expanduser().resolve()
        if not source.is_file():
            raise UsageError(f"--server {args.server} is not a file")
        target = inputs / "server"
        store_input(source, target, store)
        record = file_identity(source)
        copied = sha256(target)
        if copied != record["sha256"]:
            raise UsageError("--server changed while copying")
        record["revision"] = args.server_revision
        identity["server"] = record
    if not args.maps:
        raise UsageError("run requires --maps")
    maps = Path(args.maps).expanduser().resolve()
    if not maps.is_dir():
        raise UsageError(f"--maps {args.maps} is not a directory")
    (inputs / "maps").mkdir(mode=0o700)
    files = {}
    pinned_maps = F.PINNED_MAPS
    if not native or getattr(args, "zoning", False):
        pinned_maps = pinned_maps | F.ZONING_MAPS
    for name, pinned in pinned_maps.items():
        source = maps / name
        if not source.is_file():
            raise UsageError(f"--maps lacks {name}")
        store_input(source, inputs / "maps" / name, store, mode=0o400)
        digest = sha256(inputs / "maps" / name)
        files[name] = {"sha256": digest, "bytes": source.stat().st_size, "pinned": digest == pinned}
    identity["maps"] = {"dir": str(maps), "files": files}
    unpinned = [n for n, f in files.items() if not f["pinned"]]
    if unpinned and not args.allow_unpinned_maps:
        raise UsageError(f"maps differ from the pinned fixture: {unpinned} (pass --allow-unpinned-maps to run anyway)")
    if native:
        identity["native"] = stage_native(Path(native).expanduser().resolve(), inputs / "native")
    harness = run_dir / "harness"
    harness.mkdir(mode=0o700)
    for name in HARNESS_FILES:
        store_input(HERE / name, harness / name, store, mode=0o400)
        if sha256(harness / name) != sha256(HERE / name):  # the guest runs this copy: it must be the checkout's
            raise UsageError(f"staged harness file {name} differs from the checkout")
    return identity


def tree_files(root: Path) -> dict:
    """{relative path: sha256} for every regular file under root."""
    return {str(p.relative_to(root)): sha256(p) for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink()}


def stage_native(bundle: Path, target: Path) -> dict:
    """Copy a prepare-native bundle and check every file against its manifest."""
    manifest_path = bundle / "manifest.json"
    if not manifest_path.is_file():
        raise UsageError(f"--native {bundle} has no manifest.json (make it with prepare-native)")
    manifest = json.loads(manifest_path.read_text())
    shutil.copytree(bundle, target, symlinks=True)
    files = tree_files(target)
    files.pop("manifest.json")
    if files != manifest["files"]:
        changed = sorted(k for k in set(files) | set(manifest["files"]) if files.get(k) != manifest["files"].get(k))
        raise UsageError(f"native bundle differs from its manifest: {changed[:5]}")
    pinned = F.NATIVE_RELEASES.get(manifest["source"]["commit"])
    binaries = {name: files[f"bin/{name}"] for name in NATIVE_BINARIES}
    if pinned != binaries:
        raise UsageError(f"native bundle binaries are not the pinned release for {manifest['source']['commit'][:12]} "
                         "(fixture.NATIVE_RELEASES)")
    return {"bundle": str(bundle), "manifest_sha256": sha256(manifest_path), "source": manifest["source"],
            "binaries": binaries, "perl_image": manifest.get("perl_image"), "db_sha256": files["db.sql.gz"],
            "release_pin_matches": True}


def fixture_identity() -> dict:
    return {
        "mode": F.SERVER_MODE, "character": F.CHARACTER, "zone_id": F.ZONE_ID, "zone": F.ZONE_NAME,
        "seed_xyz": list(F.SEED_XYZ), "seed_heading": F.SEED_HEADING, "rat_spawn_id": F.RAT_SPAWN_ID,
        "rat_npc_type": F.RAT_NPC_TYPE, "pinned_maps": F.PINNED_MAPS,
    }


GUEST_JSON_LIMIT = 16 * 1024 * 1024


def read_guest_json(path: Path) -> dict | None:
    """Read a guest-written JSON file only if it is a bounded regular file."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > GUEST_JSON_LIMIT:
        raise EnvironmentFailure(f"{path.name} is not a regular file of at most {GUEST_JSON_LIMIT} bytes")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise EnvironmentFailure(f"{path.name} is not a JSON object")
    return data


def milestone_table(guest_rows: list[dict] | None, pre: dict, cleanup_ok: bool | None) -> list[dict]:
    table = []
    for name in F.HOST_PRE:
        table.append(pre.get(name, {"name": name, "status": "not_run"}))
    rows = {m["name"]: m for m in (guest_rows or []) if isinstance(m, dict) and "name" in m}
    for name in F.GUEST:
        table.append(rows.get(name, {"name": name, "status": "not_run"}))
    if cleanup_ok is None:
        table.append({"name": "cleanup", "status": "not_run"})
    else:
        table.append({"name": "cleanup", "status": "pass" if cleanup_ok else "fail"})
    return table


def container_consistent(run: dict, guest: dict) -> str | None:
    """Why the container's ending contradicts the guest report, or None."""
    if run.get("oom_killed") or run.get("timed_out"):
        return f"container OOM-killed or timed out: {run}"
    expected = 0 if guest.get("status") == "PASS" else 1
    if run.get("exit") != expected:
        return f"container exit {run.get('exit')} disagrees with guest status {guest.get('status')}"
    return None


def hold_manifest(result: dict, guest_rows) -> dict:
    """What a stock-client capture was made with (central-9lwd)."""
    hold = next((m for m in guest_rows or [] if isinstance(m, dict) and m.get("name") == "hold"), {})
    native = (result.get("identity") or {}).get("native") or {}
    rust = (result.get("identity") or {}).get("server")
    return {
        "schema": "qeynos2-stock-capture/v1", "run_id": result["run_id"], "status": result["status"],
        "stock_client": result["stock_client"],
        "server_kind": result.get("server_kind"),
        "native": {k: native.get(k) for k in ("source", "binaries", "manifest_sha256", "perl_image")} if native else None,
        "dump_sha256": native.get("db_sha256"),
        "native_rules": result.get("native_rules") or [],
        "rust": {"revision": rust.get("revision"), "sha256": rust.get("sha256")}
        if rust else None,
        "stack": {k: result["harness"].get(k) for k in ("commit", "dirty")},
        "sealed": result.get("sealed"),
        "fixture": F.HOLD_FIXTURE,
        **({"merchant_seed": result["merchant_seed"]} if "merchant_seed" in result else {}),
        **({"zoning_fixture": F.ZONING_FIXTURE} if result.get("zoning") else {}),
        "published": ((result.get("environment") or {}).get("daemon") or {}).get("published"),
        "hold": {k: (hold.get("evidence") or {}).get(k) for k in ("address", "ready_utc", "stop_utc", "restart") if k in (hold.get("evidence") or {})},
        "transcript": ((result.get("guest") or {}).get("transcript")),
    }


class Interrupted(Exception):
    pass


SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
_received: list[int] = []


def install_signal_handlers():
    """Turn the first signal into ``Interrupted``; later ones are only recorded."""
    def handler(signum, frame):
        _received.append(signum)
        if len(_received) == 1:
            raise Interrupted(f"received signal {signum}")
    for sig in SIGNALS:
        signal.signal(sig, handler)


@contextlib.contextmanager
def signals_deferred():
    """Cleanup runs to completion: signals arriving now are recorded, not raised."""
    previous = {sig: signal.getsignal(sig) for sig in SIGNALS}
    for sig in SIGNALS:
        signal.signal(sig, lambda signum, frame: _received.append(signum))
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def command_run(args) -> int:
    state_root = Path(args.state_root).expanduser().resolve()
    run_id = stamp() + "-" + secrets.token_hex(3)
    output_root = outside_repo(Path(args.output_root) if args.output_root else state_root / "runs")
    output_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    started = time.monotonic()
    result = {
        "schema": RESULT_SCHEMA, "run_id": run_id, "label": args.label, "status": "FAIL",
        "argv": sys.argv[1:], "server_kind": "native" if args.native else "rust",
        "exit_code": None, "first_failed_milestone": None, "failure": None, "started_utc": utc(),
        "harness": harness_identity(), "fixture": fixture_identity(), "image": args.image,
        "variant": "hold",
        # The guest starts one-client zoning in the zoning mode (central-ujpq).
        "server_mode": None if args.native else (F.ZONING_SERVER_MODE if getattr(args, "zoning", False)
                                                 and not getattr(args, "second_account", False) else F.SERVER_MODE),
    }
    pre: dict = {}
    state = {"run_dir": None, "daemon": None, "container": None}
    guest = None
    guest_rows = None
    cleanup: dict = {}
    host_error = None  # (milestone, type, message, exit code)

    def clean():
        """Idempotent: keeps the first complete record of each step, retries incomplete ones."""
        with signals_deferred():
            for key, owner, act in (("container", state["container"], lambda c: c.remove()),
                                    ("daemon", state["daemon"], lambda d: d.stop())):
                if owner is not None and not cleanup.get(key, {}).get("complete"):
                    cleanup[key] = act(owner)

    install_signal_handlers()
    try:
        at = time.monotonic()
        try:
            if bool(args.native) == bool(args.server):
                raise UsageError("pass exactly one of --server (Rust) and --native (a prepare-native bundle)")
            if args.native_rule and not args.native:
                raise UsageError("--native-rule needs --native")
            for rule in args.native_rule:
                if not re.fullmatch(F.NATIVE_RULE, rule):
                    raise UsageError(f"--native-rule {rule!r}: give Category:Name=value")
            result["native_rules"] = list(args.native_rule)
            if not args.stock_client:
                raise UsageError("the hold needs --stock-client")
            if args.second_account and not args.sealed:
                raise UsageError("--second-account is a sealed hold option: it needs --sealed")
            if getattr(args, "merchant", False) and (not args.sealed or args.second_account or args.zoning):
                raise UsageError("--merchant needs a single-client sealed Qeynos2 hold")
            if args.zoning and not args.sealed:
                raise UsageError("--zoning needs --sealed")
            if args.server and not re.fullmatch(r"[0-9a-f]{40}", args.server_revision or ""):
                raise UsageError("a Rust hold needs --server-revision FULL_40_CHARACTER_SHA: the manifest names the "
                                 "Rust commit")
            server = Path(args.native or args.server).expanduser()
            server = server / "bin/zone" if args.native else server
            short = sha256(server)[:8] if server.is_file() else "missing"
            run_dir = output_root / f"{run_id}-{'native' if args.native else 'server'}-{short}"
            run_dir.mkdir(mode=0o700)
            state["run_dir"] = run_dir
            result["artifacts"] = {"dir": str(run_dir)}
            result["identity"] = stage_inputs(args, run_dir)
            result["sealed"] = bool(args.sealed)
            if getattr(args, "merchant", False):
                result["fixture"]["seed_xyz"] = list(F.MERCHANT_XYZ)
                result["merchant_seed"] = {"xyz": list(F.MERCHANT_XYZ), "heading": 0, "bind_xyz": list(F.SEED_XYZ),
                                           "slot": 28, "item": F.MERCHANT_ITEM}
            if args.zoning:
                result["zoning"] = True
            if args.raw_datagrams:
                result["raw_datagrams"] = True
            client_dir = Path(args.stock_client).expanduser().resolve()
            result["stock_client"] = {"dir": str(client_dir),
                                      "files": {name: file_identity(client_dir / name)
                                                for name in STOCK_CLIENT_FILES}}
            # A throwaway login for the hand-played client, on the account the guest seeds the character on.
            # It lives only in the run's (deleted) database; the host removes this file after the run.
            hold_file = run_dir / "inputs/hold.json"
            hold_file.write_text(json.dumps({"account": HOLD_ACCOUNT, "password": secrets.token_hex(6)}))
            hold_file.chmod(0o600)
            if args.second_account:  # the second stock client's login, which native's seed gives a character
                second = run_dir / "inputs/hold2.json"
                second.write_text(json.dumps({"account": HOLD_ACCOUNT_2, "password": secrets.token_hex(6),
                                              "character": HOLD_CHARACTER_2}))
                second.chmod(0o600)
            if result["harness"].get("dirty"):
                result["harness"]["warning"] = "harness files differ from the recorded commit"
            pre["inputs"] = {"name": "inputs", "status": "pass", "seconds": round(time.monotonic() - at, 3)}
        except (UsageError, OSError) as error:
            pre["inputs"] = {"name": "inputs", "status": "fail"}
            host_error = ("inputs", type(error).__name__, str(error), EXIT_USAGE)
        if host_error is None:
            at = time.monotonic()
            out = run_dir / "output"
            try:
                with harness_lock(state_root):
                    try:
                        state["daemon"] = daemon = Daemon(state_root, run_id, network=not args.sealed,
                                                       memory_max=HOLD_MEMORY_MAX[bool(args.second_account)])
                        daemon.start()
                        if daemon.docker("image", "inspect", args.image, check=False).returncode != 0:
                            raise EnvironmentFailure(f"image {args.image} missing; run 'prepare-image' first")
                        out.mkdir(mode=0o700)
                        state["container"] = container = Container(daemon, f"eqemu-rust-journey-{run_id}")
                        mounts = [(run_dir / "harness", "/journey", True), (run_dir / "inputs", "/inputs", True),
                                  (out, "/output", False)]
                        if args.native:
                            # The native zone's RUNPATH names this Perl (bump-EQEmu builds link /opt/eqemu-perl).
                            mounts.append((run_dir / "inputs/native/perl", "/opt/eqemu-perl", True))
                            argv = ["python3", "-B", "-s", "-E", "/journey/native.py", "--output", "/output",
                                    "--native", "/inputs/native", "--maps", "/inputs/maps"]
                            if args.sealed:
                                argv += ["--hold-address", "127.0.0.1"]
                            argv += [a for rule in args.native_rule for a in ("--rule", rule)]
                        else:
                            argv = (["python3", "-B", "-s", "-E",
                                     "/journey/guest.py", "--output", "/output",
                                     "--server", "/inputs/server", "--maps", "/inputs/maps"]
                                    + (["--hold-address", "127.0.0.1"] if args.sealed else []))
                        if args.zoning:
                            argv.append("--zoning")
                        if getattr(args, "merchant", False):
                            argv.append("--merchant")
                        if args.raw_datagrams:
                            argv.append("--raw-datagrams")
                        ready = {"hold": str(run_dir / "inputs/hold.json"),
                                 "ready_when": str(out / "progress.json") + " shows hold running",
                                 "stop": f"touch {out / 'hold-stop'}"}
                        if args.sealed:
                            # Nothing is published: one extra container joins with --network container:NAME
                            # on this daemon and reaches native on 127.0.0.1 (central-ojv4 automation).
                            ready |= {"docker_host": f"unix://{daemon.socket}", "container": container.name,
                                      "join_label": LABEL}
                            if args.second_account:
                                ready["hold2"] = str(run_dir / "inputs/hold2.json")
                        else:
                            daemon.publish_udp(F.HOLD_ADDRESS, F.NATIVE_PORTS)
                        print(json.dumps(ready), flush=True)
                        container.create(args.image, mounts, argv,
                                         network="host" if not args.sealed else "none")
                        result["environment"] = {"daemon": daemon.record, "container_argv": container.argv}
                        pre["environment"] = {"name": "environment", "status": "pass",
                                              "seconds": round(time.monotonic() - at, 3)}
                        run = container.run(run_dir / "guest.log", HOLD_GUEST_TIMEOUT)
                        result["container"] = run
                        guest = read_guest_json(out / "guest-result.json")
                        if guest is None:
                            progress = read_guest_json(out / "progress.json")
                            raise EnvironmentFailure(
                                f"guest wrote no result (container {run}); see guest.log"
                                + ("" if progress else "; no progress either"))
                        guest_rows = guest.get("milestones")
                        problem = container_consistent(run, guest)
                        if problem:
                            raise EnvironmentFailure(problem)
                    finally:
                        clean()
            except Exception as error:  # every host-side failure is an environment failure
                host_error = (None, type(error).__name__, str(error), EXIT_ENVIRONMENT)
    except Interrupted as error:
        host_error = (None, "Interrupted", str(error), EXIT_ENVIRONMENT)
    finally:
        try:
            clean()
        except Exception as error:  # never lose the result
            cleanup["error"] = f"{type(error).__name__}: {error}"
        run_dir = state["run_dir"]
        if host_error and host_error[0] is None:
            # Name the milestone that was running when the host-side failure hit.
            if "inputs" not in pre:
                pre["inputs"] = {"name": "inputs", "status": "fail"}
            elif "environment" not in pre:
                pre["environment"] = {"name": "environment", "status": "fail"}
            elif guest is None:
                progress = None
                with contextlib.suppress(Exception):
                    progress = read_guest_json(run_dir / "output" / "progress.json")
                guest_rows = [dict(m) for m in (progress or {}).get("milestones", [])]
                running = [m for m in guest_rows if m.get("status") == "running"]
                if running:
                    running[0]["status"] = "fail"
                    running[0]["note"] = "guest ended during this milestone"
                else:
                    pre["environment"] = dict(pre["environment"], status="fail")
            else:
                # A guest report exists but the container ending contradicts it.
                pre["environment"] = dict(pre["environment"], status="fail")
        if guest:
            result["guest"] = {k: guest.get(k) for k in ("started_utc", "finished_utc", "processes",
                                                         "guest_processes_reaped", "log_redactions",
                                                         "transcript", "transcript_error")}
        cleanup_ok = None
        if pre.get("inputs", {}).get("status") == "pass":
            cleanup_ok = "error" not in cleanup and all(
                part.get("complete") for part in cleanup.values() if isinstance(part, dict))
            if guest is not None:
                cleanup_ok = cleanup_ok and bool(guest.get("guest_processes_reaped"))
        result["cleanup"] = cleanup
        table = milestone_table(guest_rows, pre, cleanup_ok)
        if guest is not None:
            # Run-level guest checks and any guest FAIL the rows do not show.
            reasons = [str(r)[:300] for r in (guest.get("verdict_failures") or [])][:10]
            if guest.get("status") != "PASS" and not reasons and all(
                    F.passing(m) for m in table):
                reasons = [f"guest status {guest.get('status')!r} with every milestone passing"]
            if reasons:
                table.insert(len(table) - 1, {"name": "guest_verdict", "status": "fail", "note": "; ".join(reasons)})
        result["milestones"] = table
        failed = [m for m in table if not F.passing(m)]
        first = next((m for m in failed if m["status"] == "fail"), failed[0] if failed else None)
        if first is None:
            exit_code = EXIT_PASS
            result["status"] = "PASS"
        else:
            result["first_failed_milestone"] = first["name"]
            guest_failure = (guest or {}).get("failure") or {}
            if guest_failure.get("milestone") == first["name"]:
                result["failure"] = {k: guest_failure.get(k) for k in ("milestone", "type", "message")}
                result["guest_traceback"] = guest_failure.get("traceback")
            elif host_error:
                result["failure"] = {"milestone": first["name"], "type": host_error[1], "message": host_error[2]}
            elif first["name"] == "guest_verdict":
                result["failure"] = {"milestone": "guest_verdict", "type": "GuestVerdict", "message": first["note"]}
            elif first["name"] == "cleanup":
                result["failure"] = {"milestone": "cleanup", "type": "CleanupIncomplete",
                                     "message": json.dumps(cleanup, default=str)}
            else:
                result["failure"] = {"milestone": first["name"], "type": "NotRun", "message": first.get("note")}
            if cleanup_ok is False:
                exit_code = EXIT_CLEANUP
            elif host_error:
                exit_code = host_error[3]
            else:
                exit_code = EXIT_FAIL
        result["exit_code"] = exit_code
        result["finished_utc"] = utc()
        result["seconds"] = round(time.monotonic() - started, 3)
        if run_dir and args.native:
            # The bundle copy holds the private dump, and output/native/db its import; the guest removes the
            # import, but a killed guest cannot. The bundle itself remains the source.
            private = [run_dir / "inputs/native", run_dir / "output/native/db", run_dir / "output/native/shared"]
            for path in private:
                shutil.rmtree(path, ignore_errors=True)
            result.setdefault("artifacts", {})["native_private_removed"] = not any(p.exists() for p in private)
        if run_dir:
            for name in ("hold.json", "hold2.json"):  # the stock clients' throwaway passwords
                (run_dir / "inputs" / name).unlink(missing_ok=True)
        if run_dir and run_dir.exists():
            logs = run_dir / "output" / "logs"
            artifacts = result.setdefault("artifacts", {})
            artifacts["logs"] = sorted(str(p) for p in logs.glob("*.log")) if logs.is_dir() else []
            artifacts["guest_log"] = str(run_dir / "guest.log")
            artifacts["evidence"] = str(run_dir / "output" / "evidence")
            artifacts["state"] = str(run_dir / "output" / "state")
            artifacts["result"] = str(run_dir / "result.json")
            write_json(run_dir / "result.json", result)
            if result.get("stock_client"):
                write_json(run_dir / "manifest.json", hold_manifest(result, guest_rows))
        summary = {k: result.get(k) for k in ("status", "exit_code", "first_failed_milestone")}
        summary["message"] = (result.get("failure") or {}).get("message")
        summary["result"] = str(run_dir / "result.json") if run_dir else None
        print(json.dumps(summary))
    return exit_code


def command_prepare_image(args) -> int:
    state_root = Path(args.state_root).expanduser().resolve()
    archive = Path(args.archive).expanduser().resolve()
    if not archive.is_file():
        print(f"--archive {archive} is not a file", file=sys.stderr)
        return EXIT_USAGE
    record = {"archive": str(archive), "image": args.image, "started_utc": utc(), "image_present": False}
    install_signal_handlers()
    with harness_lock(state_root):
        daemon = Daemon(state_root, "prepare-" + stamp())
        try:
            daemon.start()
            if daemon.docker("image", "inspect", args.image, check=False).returncode == 0:
                record["loaded"] = False
            else:
                load = daemon.docker("load", "-i", str(archive), timeout=1800)
                record["loaded"] = load.stdout.strip()
            ok = daemon.docker("image", "inspect", args.image, check=False).returncode == 0
            record["image_present"] = ok
        except Exception as error:
            record["error"] = f"{type(error).__name__}: {error}"
        finally:
            with signals_deferred():
                record["daemon_cleanup"] = daemon.stop()
    print(json.dumps(record, indent=2))
    return EXIT_PASS if record["image_present"] and record["daemon_cleanup"]["complete"] else EXIT_ENVIRONMENT


CORE_PACKAGE = "rof2-client"  # the client core's hold binary (central-00d6.2.7): package and bin target


def command_build_server(args) -> int:
    """Build and test one exact server commit offline, then copy out the binary, and the client core's binary when
    the build made one (``core_binary`` in build.json, for core-run --build). The workspace's default members include
    the core's crate, so the server's own ``cargo build`` builds its bin target once the commit has one."""
    state_root = Path(args.state_root).expanduser().resolve()
    repo = Path(args.repo).expanduser().resolve()
    try:
        commit = git(repo, "rev-parse", "--verify", args.commit + "^{commit}")
        tree = git(repo, "rev-parse", commit + "^{tree}")
    except subprocess.CalledProcessError as error:
        print(f"cannot resolve {args.commit}: {error.stderr.strip()}", file=sys.stderr)
        return EXIT_USAGE
    output_root = outside_repo(Path(args.output_root) if args.output_root else state_root / "builds")
    output_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    build_dir = output_root / f"{stamp()}-{commit[:8]}{'-patched' if args.patch else ''}"
    build_dir.mkdir(mode=0o700)
    source = build_dir / "source"
    source.mkdir(mode=0o700)
    archive = build_dir / "source.tar"
    subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", "-o", str(archive), commit], check=True)
    subprocess.run(["tar", "-xf", str(archive), "-C", str(source)], check=True)
    patch = None
    if args.patch:
        # A mutant: the patch is applied to the exported source, never committed.
        patch_file = Path(args.patch).expanduser().resolve()
        subprocess.run(["git", "apply", str(patch_file)], cwd=source, check=True)
        patch = {"path": str(patch_file), "sha256": sha256(patch_file)}
    out = build_dir / "output"
    out.mkdir(mode=0o700)
    record = {"schema": "qeynos2-journey-build/v1", "repo": str(repo), "commit": commit, "tree": tree,
              "archive_sha256": sha256(archive), "patch": patch, "image": args.image, "started_utc": utc()}
    # A patched build is expected to break tests, so its test exit is recorded instead of gating the binary.
    test = "cargo test --release --locked --offline > /output/tests.log 2>&1"
    if patch:
        test = f"rc=0; {test} || rc=$?; echo $rc > /output/tests.exit"
    script = ("set -eu; export CARGO_TARGET_DIR=/output/target; rustc -Vv > /output/toolchain.log; "
              "cargo build --release --locked --offline > /output/build.log 2>&1; " + test)
    code = EXIT_ENVIRONMENT
    install_signal_handlers()
    with harness_lock(state_root):
        daemon = Daemon(state_root, "build-" + stamp())
        container = None
        try:
            daemon.start()
            container = Container(daemon, f"eqemu-rust-journey-build-{commit[:8]}-{secrets.token_hex(3)}")
            container.create(args.image, [(source, "/source", True), (out, "/output", False)],
                             ["sh", "-c", script], workdir="/source")
            record["container"] = container.run(build_dir / "container.log", BUILD_TIMEOUT)
            binary = out / "target/release/bump-eqemu-rust"
            if record["container"]["exit"] == 0 and binary.is_file():
                final = build_dir / "bump-eqemu-rust"
                shutil.copyfile(binary, final)
                final.chmod(0o500)
                record["binary"] = file_identity(final)
                made = out / "target/release" / CORE_PACKAGE  # a new output folder: only this build wrote it
                if made.is_file():
                    final_core = build_dir / CORE_PACKAGE
                    shutil.copyfile(made, final_core)
                    final_core.chmod(0o500)
                    record["core_binary"] = file_identity(final_core)
                tests = (out / "tests.log").read_text(errors="replace")
                record["test_results"] = [l for l in tests.splitlines() if l.startswith("test result:")]
                if patch:
                    record["test_exit"] = int((out / "tests.exit").read_text())
                code = EXIT_PASS
            else:
                code = EXIT_FAIL
        except Exception as error:
            record["environment_error"] = f"{type(error).__name__}: {error}"
            code = EXIT_ENVIRONMENT
        finally:
            with signals_deferred():
                record["cleanup"] = {"container": container.remove() if container else {"complete": True},
                                     "daemon": daemon.stop()}
            if not all(p.get("complete") for p in record["cleanup"].values()):
                code = EXIT_CLEANUP
            record["finished_utc"] = utc()
            record["exit_code"] = code
            write_json(build_dir / "build.json", record)
    print(json.dumps({"exit_code": code, "binary": record.get("binary"), "core_binary": record.get("core_binary"),
                      "commit": commit,
                      "build": str(build_dir / "build.json")}, indent=2))
    return code


NATIVE_SOURCE_FILES = {"opcodes/patch_RoF2.conf": "utils/patches/patch_RoF2.conf",
                       "opcodes/opcodes.conf": "utils/patches/opcodes.conf",
                       "login/login_opcodes.conf": "loginserver/login_util/login_opcodes.conf",
                       "login/login_opcodes_sod.conf": "loginserver/login_util/login_opcodes_sod.conf",
                       "login/login_schema.sql": "loginserver/login_util/login_schema.sql"}


def command_prepare_native(args) -> int:
    """Assemble a pinned native bundle: binaries, their source's opcode and login files, Perl and a DB dump."""
    repo = Path(args.source_repo).expanduser().resolve()
    commit = git(repo, "rev-parse", "--verify", args.source_commit + "^{commit}")
    out = Path(args.output).expanduser().resolve()
    if out.exists():
        raise UsageError(f"--output {out} exists")
    out.mkdir(mode=0o700, parents=True)
    (out / "bin").mkdir()
    for name in NATIVE_BINARIES:
        shutil.copyfile(Path(args.bin).expanduser() / name, out / "bin" / name)
        (out / "bin" / name).chmod(0o500)
    for target, source in NATIVE_SOURCE_FILES.items():
        (out / target).parent.mkdir(exist_ok=True)
        (out / target).write_bytes(subprocess.run(["git", "-C", str(repo), "show", f"{commit}:{source}"],
                                                  check=True, capture_output=True).stdout)
    shutil.copyfile(Path(args.db).expanduser(), out / "db.sql.gz")
    # The zone refuses to start without the quest plugins (zone/main.cpp CheckForCompatibleQuestPlugins).
    shutil.copytree(Path(args.quests).expanduser(), out / "quests", symlinks=False)
    # The zone links the Perl its runtime image ships at /opt/eqemu-perl (system Docker, read-only use).
    container = subprocess.run(["docker", "create", args.perl_image, "true"], check=True, capture_output=True,
                               text=True).stdout.strip()
    try:
        subprocess.run(["docker", "cp", "-q", f"{container}:/opt/eqemu-perl", str(out / "perl")], check=True)
    finally:
        subprocess.run(["docker", "rm", container], check=True, capture_output=True)
    files = tree_files(out)
    manifest = {"schema": "qeynos2-journey-native/v1", "created_utc": utc(),
                "source": {"repo": str(repo), "commit": commit, "files": NATIVE_SOURCE_FILES},
                "bin_dir": str(Path(args.bin).expanduser().resolve()), "db": str(Path(args.db).expanduser().resolve()),
                "quests": str(Path(args.quests).expanduser().resolve()),
                "perl_image": args.perl_image, "files": files}
    pinned = F.NATIVE_RELEASES.get(commit)
    manifest["release_pin_matches"] = None if pinned is None else all(
        files[f"bin/{n}"] == pinned[n] for n in NATIVE_BINARIES)
    write_json(out / "manifest.json", manifest)
    print(json.dumps({"bundle": str(out), "commit": commit, "release_pin_matches": manifest["release_pin_matches"],
                      "files": len(files)}, indent=2))
    return EXIT_PASS


def du_bytes(path: Path) -> int:
    """Allocated disk use as du reports it (hardlinked files counted once)."""
    return int(subprocess.run(["du", "-sB1", str(path)], check=True, capture_output=True, text=True).stdout.split()[0])


def command_dedupe_inputs(args) -> int:
    """One-off pass: replace byte-identical input copies in existing runs with hardlinks to the store.

    Nothing that is not a byte-identical duplicate is removed: a file is replaced only by a hardlink to a store
    file with the same sha256, and every input is hashed again afterwards. Writes a JSON report with each file's
    hash before and after and the disk use before and after.
    """
    state_root = Path(args.state_root).expanduser().resolve()
    runs = outside_repo(Path(args.runs) if args.runs else state_root / "runs")
    store = state_root / "inputs-store"  # the same store `run` uses; on another filesystem the link fails
    store.mkdir(mode=0o700, exist_ok=True)
    out = Path(args.report).expanduser().resolve()
    if out.exists() or runs in out.parents or store in out.parents:
        raise UsageError(f"--report {out} must be a new file outside the runs and the store")
    report = {"runs": str(runs), "store": str(store), "started_utc": utc(),
              "bytes_before": {"runs": du_bytes(runs), "store": du_bytes(store), "both": du_bytes_pair(runs, store)}}
    files, linked, adopted = {}, 0, 0
    with harness_lock(state_root):
        for path in sorted([*runs.glob("*/inputs/**/*"), *runs.glob("*/harness/*")]):
            if not path.is_file() or path.is_symlink():
                continue
            before = sha256(path)
            stored = store / before
            if not stored.exists():
                os.link(path, stored)  # the store adopts this copy: no bytes move
                adopted += 1
            elif not os.path.samefile(path, stored):
                if sha256(stored) != before:
                    raise EnvironmentFailure(f"store file {stored} does not match its name")
                tmp = path.with_name(f".{path.name}.dedupe-{secrets.token_hex(4)}")
                os.link(stored, tmp)
                os.replace(tmp, path)
                linked += 1
            if stored.stat().st_mode & 0o222:  # read-only: every linked run shares the inode
                stored.chmod(stored.stat().st_mode & ~0o222)
            files[str(path.relative_to(runs))] = {"before": before, "after": sha256(path)}
    changed = [p for p, h in files.items() if h["before"] != h["after"]]
    report.update(files=len(files), replaced_by_links=linked, adopted_into_store=adopted, changed=changed,
                  bytes_after={"runs": du_bytes(runs), "store": du_bytes(store),
                               "both": du_bytes_pair(runs, store)},
                  finished_utc=utc())
    with out.open("x") as handle:  # a new file only: never replaces anything
        json.dump({**report, "hashes": files}, handle, indent=2)
    print(json.dumps(report, indent=2))
    return EXIT_PASS if not changed else EXIT_FAIL


def du_bytes_pair(a: Path, b: Path) -> int:
    """Disk use of two trees together, hardlinks shared between them counted once."""
    out = subprocess.run(["du", "-scB1", str(a), str(b)], check=True, capture_output=True, text=True).stdout
    return int(out.strip().splitlines()[-1].split()[0])


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="qeynos2-journey", description=__doc__)
    top.add_argument("--state-root", default=str(DEFAULT_STATE_ROOT),
                     help="harness state: Docker data root, lock, default runs/ and builds/")
    sub = top.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="start a stock-client hold")
    run.add_argument("--server", help="Rust server executable")
    run.add_argument("--native", help="a prepare-native bundle: run the pinned native server instead of Rust")
    run.add_argument("--maps", help="directory with qeynos2.map and qeynos2.wtr "
                     "(plus qeytoqrg.map and qeytoqrg.wtr for Rust or --zoning)")
    run.add_argument("--server-revision", help="full source revision the server was built from")
    run.add_argument("--label", help="free-form label recorded in the result")
    run.add_argument("--output-root", help="parent directory for the run directory")
    run.add_argument("--image", default=DEFAULT_IMAGE)
    run.add_argument("--allow-unpinned-maps", action="store_true")
    run.add_argument("--stock-client", help="hold only: the stock RoF2 client directory, hashed for the manifest")
    run.add_argument("--sealed", action="store_true",
                     help="hold only: publish nothing and advertise 127.0.0.1; one extra container joins "
                          "the hold's network namespace instead (the ready line names it and the daemon socket)")
    run.add_argument("--second-account", action="store_true",
                     help=f"sealed hold only: also a login for a second stock client ({HOLD_ACCOUNT_2}, "
                          f"{HOLD_CHARACTER_2}, in the ready line's hold2), which native seeds; the unit's memory "
                          f"cap is {HOLD_MEMORY_MAX[True]}")
    run.add_argument("--merchant", action="store_true", help="seed Clientab beside Tubal Weaver with a sword to sell")
    run.add_argument("--zoning", action="store_true",
                     help="sealed hold only: start Clientab near the Qeynos Hills zone line")
    run.add_argument("--raw-datagrams", action="store_true",
                     help="also keep every captured datagram, unredacted, in output/evidence/raw-datagrams.jsonl "
                          "(central-00d6.2.1); it stays in the run folder")
    run.add_argument("--native-rule", action="append", default=[], metavar="CATEGORY:NAME=VALUE",
                     help="native only, test use: override one rule_values row (diagnostics such as "
                          "Network:CompressZoneStream=false); recorded in result.json and the manifest")
    run.set_defaults(func=command_run)
    import stock  # noqa: E402 (stock imports this module)
    import core  # noqa: E402 (core imports this module)
    crun = sub.add_parser("core-run", help="the client core in a sealed hold: L0 compared with references-l0, or L1")
    crun.add_argument("--native", help="a prepare-native bundle")
    crun.add_argument("--server", help="a Rust server binary (build-server)")
    crun.add_argument("--server-revision", help="the Rust binary's 40-character commit")
    crun.add_argument("--maps", default=stock.DEFAULT_MAPS, help="directory with qeynos2.map and qeynos2.wtr "
                      "(plus qeytoqrg.map and qeytoqrg.wtr for Rust; default: %(default)s)")
    core_binary = crun.add_mutually_exclusive_group(required=True)
    core_binary.add_argument("--build", help="a build-server folder: its core_binary, checked against build.json")
    core_binary.add_argument("--binary", help="override: any core hold binary (central-00d6.2.7 contract, README)")
    crun.add_argument("--differences",
                      help="the core's listed differences (Rust repository): L0's, or with --script l1 the L1 file; "
                           "required for l0 and l1, unused by follow")
    crun.add_argument("--script", choices=core.SCRIPTS, default="l0",
                      help="the binary's script (central-00d6.4.6): l0 (default); l1, which replays a reference's "
                           "inputs with the client mounted read-only at /eq and is compared with references-l1; "
                           "follow, two cores on the hold's second account, Clientab following Clientcd")
    crun.add_argument("--inputs", help="with --script l1: the references-l1 run to replay (default: the first)")
    crun.add_argument("--image", default=DEFAULT_IMAGE, help="the journey image the binary runs in")
    crun.set_defaults(func=core.command_core_run)
    cdiff = sub.add_parser("core-diff", help="compare a transcript's client rows with the l0 references, or its "
                                             "movement with the l1 references")
    cdiff.add_argument("transcript", help="a core-run's transcript.jsonl, or a reference's (compared with the others)")
    cdiff.add_argument("--references", required=True,
                       help="STATE_ROOT/stock-client/references-l0, or references-l1 for the movement comparison "
                            "(central-00d6.4.7), which also reads the inputs.jsonl beside each transcript")
    cdiff.add_argument("--differences", required=True, help="the core's listed differences (one file per level)")
    cdiff.add_argument("--stream", help="with references-l1: the core's stream.jsonl, for the own check")
    cdiff.add_argument("--opcodes", help="an opcode file for names (STATE_ROOT/stock-client/patch_RoF2.conf)")
    cdiff.add_argument("--output", required=True, help="directory for core-diff.json and core-diff.md")
    cdiff.set_defaults(func=core.command_core_diff)
    sprep = sub.add_parser("stock-prepare", help="copy and prepare the stock RoF2 client for stock-run (once)")
    sprep.add_argument("--source", default=str(stock.SOURCE), help="Brian's client folder, read only")
    sprep.add_argument("--opcodes", required=True, help="bump-EQEmu's utils/patches/patch_RoF2.conf, for packet names")
    sprep.add_argument("--image", default=stock.DEFAULT_IMAGE, help="the stock-client image (stock/Dockerfile)")
    sprep.add_argument("--rebuild-prefix", action="store_true", help="rebuild the Wine prefix too")
    sprep.add_argument("--no-large-address-aware", action="store_true",
                       help="leave the copy's eqgame.exe as Brian's; by default the copy (never the source) gets the "
                            "large-address-aware flag, without which the client can crash at its third character select (central-igif)")
    sprep.set_defaults(func=stock.command_stock_prepare)
    srun = sub.add_parser("stock-run", help="a sealed hold plus the scripted stock client, compared with native")
    srun.add_argument("--native", help="a prepare-native bundle")
    srun.add_argument("--server", help="a Rust server binary (build-server)")
    srun.add_argument("--server-revision", help="the Rust binary's 40-character commit")
    srun.add_argument("--maps", default=stock.DEFAULT_MAPS, help="directory with qeynos2.map and qeynos2.wtr "
                      "(plus qeytoqrg.map and qeytoqrg.wtr for Rust or --zoning; default: %(default)s)")
    srun.add_argument("--image", default=stock.DEFAULT_IMAGE, help="the stock-client image")
    srun.add_argument("--shared-fight", action="store_true",
                      help="fight the same Qeynos2 respawn with two clients (requires --clients 2)")
    srun.add_argument("--clients", type=int, choices=(1, 2), default=1,
                      help="2: a second stock client in the same hold. Both meet in Qeynos2 and target an NPC, "
                           "or fight and camp in separate zones with --zoning. --relog only together with --zoning.")
    srun.add_argument("--cpus", type=int, default=16, help="CPU quota for each client's software rendering")
    srun.add_argument("--fight-cap", type=int, default=90, help="seconds from attack on before the script moves on")
    srun.add_argument("--restart", action="store_true", help="restart the server and one client between rounds, optionally with --zoning for the Hills hunt")
    srun.add_argument("--relog", action="store_true", help="also play the log-back-in round (central-expg): Enter "
                      "World again, kill the respawned rat, camp again. With --zoning, hunt and re-enter the Hills. With --clients 2 --zoning, Clientab instead Enters "
                      "World again after its return camp and camps without a fight (central-6uof). The client can crash at "
                      "its third character select under Wine/DXVK (central-igif)")
    srun.add_argument("--zoning", action="store_true",
                      help="cross into Qeynos Hills, target the fixture mob and cross back to camp. With --clients 2, "
                           "Clientab fights in the Hills while Clientcd fights and camps in Qeynos2, then returns to Qeynos2 "
                           "at its earned level and camps there. "
                           "With one client and --relog or --restart, hunt and camp in the Hills, then re-enter.")
    srun.add_argument("--merchant", action="store_true", help="sell to Tubal Weaver, buy an item and check both on relog")
    srun.add_argument("--death", action="store_true", help="die to the Hills wisp, respawn at bind, then revisit the corpse and camp")
    srun.add_argument("--create", action="store_true", help="create a character, enter Qeynos2, camp and quit")
    srun.add_argument("--l0", action="store_true",
                      help="one client, no input in the zone (central-00d6.2.1): Enter World, idle, camp, Enter World "
                           "again from character select, idle, camp, quit. Not compared: references-l0 is the real "
                           "client's record for the client core")
    srun.add_argument("--l1", action="store_true",
                      help="one client, native only (central-00d6.4.1): one Qeynos2 entry that runs up to "
                           "a_large_rat003 straight ahead, says a line, walks, turns, runs, taps and walks into the x -1100 "
                           "wall, then camps and quits; inputs.jsonl has every input on the capture's clock. Not compared: "
                           "references-l1 is the client core's")
    srun.add_argument("--raw-datagrams", action="store_true",
                      help="run the hold with --raw-datagrams: every captured datagram, unredacted, in its "
                           "output/evidence/raw-datagrams.jsonl")
    srun.add_argument("--kick", action="store_true",
                      help="one client: close in on the rat, Kick it twice (the client's own reuse apart), then kill it (central-k2i1)")
    srun.add_argument("--target-change", action="store_true",
                      help="one client: mid-fight, target the other rat, clear the target and re-target, without a new "
                           "/attack on (central-k2i1)")
    srun.set_defaults(func=stock.command_stock_run)
    prep = sub.add_parser("prepare-image", help="load the runtime image into the harness data root")
    prep.add_argument("--archive", required=True)
    prep.add_argument("--image", default=DEFAULT_IMAGE)
    prep.set_defaults(func=command_prepare_image)
    cmp = sub.add_parser("compare", help="compare a Rust run with a native run under the central-yzof rules")
    cmp.add_argument("rust", help="Rust stock-run directory")
    cmp.add_argument("--references", required=True, help="directory of native stock captures")
    cmp.add_argument("--differences", required=True, help="the Rust repo's native-differences.json")
    cmp.add_argument("--opcodes", help="EQEmu opcode file for names (a native bundle's opcodes/patch_RoF2.conf)")
    cmp.add_argument("--output", help="write the full JSON report here")
    cmp.add_argument("--emit", help="write the unlisted differences here as rows in the file's format")
    cmp.set_defaults(func=compare.command_compare)
    dedupe = sub.add_parser("dedupe-inputs", help="one-off: hardlink identical input copies in runs to the store")
    dedupe.add_argument("--runs", help="the runs folder (default STATE_ROOT/runs)")
    dedupe.add_argument("--report", required=True, help="write the JSON report (hashes before/after, disk use) here")
    dedupe.set_defaults(func=command_dedupe_inputs)
    native = sub.add_parser("prepare-native", help="assemble a pinned native server bundle for run --native")
    native.add_argument("--bin", required=True, help="directory with loginserver, world, zone and shared_memory")
    native.add_argument("--source-repo", required=True, help="the native source checkout the binaries were built from")
    native.add_argument("--source-commit", required=True)
    native.add_argument("--db", required=True, help="gzip SQL dump of a database at the binaries' schema version")
    native.add_argument("--quests", required=True, help="the server's quest tree (plugins and lua_modules included)")
    native.add_argument("--perl-image", required=True, help="the binaries' runtime image (system Docker), for Perl")
    native.add_argument("--output", required=True)
    native.set_defaults(func=command_prepare_native)
    build = sub.add_parser("build-server", help="build and test one server commit in the same image")
    build.add_argument("--repo", required=True)
    build.add_argument("--commit", required=True)
    build.add_argument("--output-root")
    build.add_argument("--patch", help="apply this diff to the exported source first (a mutant build); "
                       "recorded with its hash, and tests no longer gate the binary")
    build.add_argument("--image", default=DEFAULT_IMAGE)
    build.set_defaults(func=command_build_server)
    return top


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.func(args)
    except UsageError as error:
        print(str(error), file=sys.stderr)
        return EXIT_USAGE
    except EnvironmentFailure as error:
        print(str(error), file=sys.stderr)
        return EXIT_ENVIRONMENT
