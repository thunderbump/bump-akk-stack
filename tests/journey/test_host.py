"""Host-side input identity, result table and path checks. No daemon or candidate execution."""

import argparse
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import shutil
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))

import fixture as F  # noqa: E402
import transcript  # noqa: E402
import host  # noqa: E402


class Inputs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "server").write_bytes(b"server-bytes")
        (self.root / "client").write_bytes(b"client-bytes")
        self.maps = self.root / "maps"
        self.maps.mkdir()
        (self.maps / "qeynos2.map").write_bytes(b"map")
        (self.maps / "qeynos2.wtr").write_bytes(b"wtr")
        self.run_dir = self.root / "run"
        self.run_dir.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def args(self, **kw):
        base = dict(server=str(self.root / "server"), client=str(self.root / "client"), maps=str(self.maps),
                    server_revision="abc", client_revision=None, allow_unpinned_maps=False)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_unpinned_maps_refused(self):
        with self.assertRaises(host.UsageError):
            host.stage_inputs(self.args(), self.run_dir)

    def test_identity_recorded_from_inputs(self):
        identity = host.stage_inputs(self.args(allow_unpinned_maps=True), self.run_dir)
        self.assertEqual(identity["server"]["sha256"], hashlib.sha256(b"server-bytes").hexdigest())
        self.assertEqual(identity["server"]["revision"], "abc")
        self.assertFalse(identity["maps"]["files"]["qeynos2.map"]["pinned"])
        self.assertEqual((self.run_dir / "inputs/client").read_bytes(), b"client-bytes")
        for name in host.HARNESS_FILES:
            self.assertTrue((self.run_dir / "harness" / name).is_file())

    def test_validation_pin_recorded_not_enforced(self):
        identity = host.stage_inputs(self.args(allow_unpinned_maps=True), self.run_dir)
        self.assertIsNone(identity["client"]["validation_pin"])
        roles = {v["role"] for v in F.VALIDATION_CLIENTS.values()}
        self.assertEqual(roles, {"routine", "older_client_check", "previous_routine", "historical"})
        self.assertEqual([v["revision"] for v in F.VALIDATION_CLIENTS.values() if v["role"] == "routine"],
                         ["eb68b874a8cc2eb785511f712b4a572e23616e1c"])
        self.assertEqual([v["revision"] for v in F.VALIDATION_CLIENTS.values() if v["role"] == "previous_routine"],
                         ["4e01bd7345576ef511e86f928a5015eeed828653"])
        contract = [v["revision"] for v in F.VALIDATION_CLIENTS.values() if v.get("launcher_contract")]
        self.assertEqual(contract, ["eb68b874a8cc2eb785511f712b4a572e23616e1c", "4e01bd7345576ef511e86f928a5015eeed828653", "fb883ca5fcf02806fce18a5b4902f7f3fb87a3a9",
                                    "ca15a3941a90742aa4425f0b2a2ddb7a6e0c8d38",
                                    "a297c1a2491590dc31f8bfd0fb0a525c45855d4e",
                                    "ab56712f65c455990b4d05d882da733a5347e584",
                                    "1097f4689e4889c59fba7a1244d962c353406b31"])

    def test_missing_inputs(self):
        with self.assertRaises(host.UsageError):
            host.stage_inputs(self.args(server=str(self.root / "nope")), self.run_dir)
        (self.maps / "qeynos2.wtr").unlink()
        with self.assertRaises(host.UsageError):
            second = self.root / "run2"
            second.mkdir()
            host.stage_inputs(self.args(allow_unpinned_maps=True), second)


class Paths(unittest.TestCase):
    def test_source_tree_refused(self):
        with self.assertRaises(host.UsageError):
            host.outside_repo(host.REPO / "runs")
        self.assertEqual(host.outside_repo(Path("/tmp")), Path("/tmp").resolve())

    def test_lock_is_exclusive(self):
        with tempfile.TemporaryDirectory() as tmp:
            with host.harness_lock(Path(tmp)):
                with self.assertRaises(host.EnvironmentFailure):
                    with host.harness_lock(Path(tmp)):
                        pass
            with host.harness_lock(Path(tmp)):
                pass


class Table(unittest.TestCase):
    def test_order_and_not_run(self):
        pre = {"inputs": {"name": "inputs", "status": "pass"}}
        guest = [{"name": "observer_self_check", "status": "pass"},
                 {"name": "server_start", "status": "fail"}]
        table = host.milestone_table(guest, pre, True)
        self.assertEqual([m["name"] for m in table], list(F.MILESTONES))
        self.assertEqual(table[1]["status"], "not_run")
        self.assertEqual(table[3]["status"], "fail")
        self.assertEqual(table[-1]["status"], "pass")
        self.assertEqual(host.milestone_table(None, pre, None)[-1]["status"], "not_run")


def quiet(fn, *args):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args)


def guest_result(status="PASS", fail_at=None, reaped=True, names=F.GUEST, statuses=None):
    rows, failure = [], None
    for name in names:
        if statuses and name in statuses:
            rows.append({"name": name, "status": statuses[name]})
        elif fail_at == name:
            rows.append({"name": name, "status": "fail"})
            failure = {"milestone": name, "type": "CheckFailed", "message": "boom", "traceback": "tb"}
        elif failure:
            rows.append({"name": name, "status": "not_run"})
        else:
            rows.append({"name": name, "status": "pass"})
    return {"status": status, "milestones": rows, "failure": failure,
            "first_failed_milestone": fail_at, "guest_processes_reaped": reaped}


class FakeDaemon:
    stop_complete = True

    def __init__(self, state_root, run_id, network=False, memory_max="4G"):
        self.started = False
        self.record = {}
        self.network = network
        self.memory_max = memory_max
        self.socket = Path("/run/fake.sock")
        type(self).last = self

    def publish_udp(self, address, ports):
        self.record["published"] = [{"parentIP": address, "parentPort": port, "proto": "udp"} for port in ports]

    def start(self):
        self.started = True

    def docker(self, *args, **kw):
        return argparse.Namespace(returncode=0, stdout="", stderr="")

    def stop(self):
        self.started = False
        return {"complete": type(self).stop_complete}


class FakeContainer:
    scenario = {}

    def __init__(self, daemon, name):
        self.name = name
        self.created = False
        self.argv = ["fake"]

    def create(self, image, mounts, argv, workdir="/", network="none"):
        self.created = True
        type(self).last_network = network
        type(self).saw_hold_file = (mounts[1][0] / "hold.json").is_file()
        type(self).saw_second_hold_file = (mounts[1][0] / "hold2.json").is_file()
        type(self).last_argv = argv
        self.out = mounts[2][0]

    def run(self, log, timeout):
        log.write_bytes(b"")
        sc = type(self).scenario
        if "guest" in sc:
            (self.out / "guest-result.json").write_text(json.dumps(sc["guest"]))
        if "progress" in sc:
            (self.out / "progress.json").write_text(json.dumps(sc["progress"]))
        return sc.get("run", {"exit": 0, "oom_killed": False, "timed_out": False})

    def remove(self):
        self.created = False
        return {"complete": True}


class RunVerdict(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        for name in ("server", "client"):
            (root / name).write_bytes(name.encode())
        (root / "maps").mkdir()
        for name in F.PINNED_MAPS:
            (root / "maps" / name).write_bytes(b"x")
        self.argv = ["--state-root", str(root / "state"), "run", "--server", str(root / "server"),
                     "--client", str(root / "client"), "--maps", str(root / "maps"), "--allow-unpinned-maps",
                     "--output-root", str(root / "runs")]
        self.root = root
        self.saved = host.Daemon, host.Container
        host.Daemon, host.Container = FakeDaemon, FakeContainer
        FakeDaemon.stop_complete = True

    def tearDown(self):
        host.Daemon, host.Container = self.saved
        self.tmp.cleanup()

    def run_with(self, **scenario):
        FakeContainer.scenario = scenario
        code = quiet(host.main, self.argv)
        result = json.loads(next((self.root / "runs").glob("*/result.json")).read_text())
        return code, result

    def test_hold_options_only_together_and_native_only(self):
        client_dir = self.root / "stock"
        for extra in (["--variant", "hold"],  # Rust server, no --stock-client
                      ["--stock-client", str(client_dir)],  # routine
                      ["--variant", "hold", "--stock-client", str(client_dir)]):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(quiet(host.main, self.argv + extra), host.EXIT_USAGE, extra)

    def test_a_rust_hold_publishes_and_names_the_rust_commit(self):
        stock = self.root / "stock"
        stock.mkdir()
        for name in host.STOCK_CLIENT_FILES:
            (stock / name).write_bytes(name.encode())
        names = F.VARIANTS["hold"]["milestones"]
        self.argv += ["--variant", "hold", "--stock-client", str(stock), "--server-revision", "a" * 40]
        code, result = self.run_with(guest=guest_result(names=names))
        self.assertEqual((code, result["status"]), (0, "PASS"))
        self.assertTrue(FakeDaemon.last.network)
        self.assertEqual((FakeContainer.last_network, FakeContainer.saw_hold_file), ("host", True))
        run_dir = next((self.root / "runs").glob("*"))
        self.assertFalse((run_dir / "inputs/hold.json").exists())
        manifest = json.loads((run_dir / "manifest.json").read_text())
        self.assertEqual((manifest["server_kind"], manifest["rust"]["revision"], manifest["native"]),
                         ("rust", "a" * 40, None))
        self.assertEqual([p["parentPort"] for p in manifest["published"]], list(F.NATIVE_PORTS))
        self.assertEqual({p["parentIP"] for p in manifest["published"]}, {F.HOLD_ADDRESS})

    def test_sealed_is_a_hold_option_only(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(quiet(host.main, self.argv + ["--sealed"]), host.EXIT_USAGE)

    def test_zoning_needs_a_sealed_hold(self):
        hold = ["--variant", "hold", "--stock-client", str(self.root / "stock")]
        for extra in ([], hold):
            with self.subTest(extra=extra):
                with contextlib.redirect_stdout(io.StringIO()) as stdout:
                    code = host.main(self.argv + extra + ["--zoning"])
                self.assertEqual(code, host.EXIT_USAGE)
                self.assertIn("--zoning", json.loads(stdout.getvalue())["message"])

    def test_a_two_account_zoning_hold_stages_the_hills_maps_and_records_the_fixture(self):
        stock = self.root / "stock"
        stock.mkdir()
        for name in host.STOCK_CLIENT_FILES:
            (stock / name).write_bytes(name.encode())
        for name in F.ZONING_MAPS:
            (self.root / "maps" / name).write_bytes(b"hills")
        self.argv += ["--variant", "hold", "--sealed", "--stock-client", str(stock), "--server-revision", "a" * 40,
                      "--second-account", "--zoning"]
        code, result = self.run_with(guest=guest_result(names=F.VARIANTS["hold"]["milestones"]))
        self.assertEqual((code, result["status"], result["zoning"]), (0, "PASS", True))
        self.assertEqual(FakeContainer.last_argv[-3:], ["--hold-address", "127.0.0.1", "--zoning"])
        self.assertTrue(FakeContainer.saw_second_hold_file)
        self.assertEqual((FakeContainer.last_network, FakeDaemon.last.memory_max), ("none", "6G"))
        run_dir = next((self.root / "runs").glob("*"))
        for name in F.ZONING_MAPS:
            self.assertEqual((run_dir / "inputs/maps" / name).read_bytes(), b"hills")
            self.assertFalse(result["identity"]["maps"]["files"][name]["pinned"])
        manifest = json.loads((run_dir / "manifest.json").read_text())
        self.assertEqual(manifest["fixture"], F.HOLD_FIXTURE)
        self.assertEqual(manifest["zoning_fixture"], F.ZONING_FIXTURE)

    def test_a_sealed_rust_hold_publishes_nothing_and_advertises_loopback(self):
        stock = self.root / "stock"
        stock.mkdir()
        for name in host.STOCK_CLIENT_FILES:
            (stock / name).write_bytes(name.encode())
        self.argv += ["--variant", "hold", "--sealed", "--stock-client", str(stock), "--server-revision", "a" * 40]
        code, result = self.run_with(guest=guest_result(names=F.VARIANTS["hold"]["milestones"]))
        self.assertEqual((code, result["status"], result["sealed"]), (0, "PASS", True))
        self.assertEqual((FakeDaemon.last.network, FakeDaemon.last.memory_max), (False, "4G"))
        self.assertEqual(FakeContainer.last_network, "none")
        self.assertEqual(FakeContainer.last_argv[-2:], ["--hold-address", "127.0.0.1"])
        manifest = json.loads((next((self.root / "runs").glob("*")) / "manifest.json").read_text())
        self.assertEqual((manifest["sealed"], manifest["published"], manifest["fixture"]), (True, None, F.HOLD_FIXTURE))
        self.assertNotIn("zoning_fixture", manifest)

    def test_a_second_account_is_a_sealed_hold_option_with_more_memory(self):
        stock = self.root / "stock"
        stock.mkdir()
        for name in host.STOCK_CLIENT_FILES:
            (stock / name).write_bytes(name.encode())
        hold = ["--variant", "hold", "--stock-client", str(stock), "--server-revision", "a" * 40]
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(quiet(host.main, self.argv + hold + ["--second-account"]), host.EXIT_USAGE)
        self.argv += hold + ["--sealed", "--second-account"]
        code, result = self.run_with(guest=guest_result(names=F.VARIANTS["hold"]["milestones"]))
        self.assertEqual((code, FakeDaemon.last.memory_max), (0, host.HOLD_MEMORY_MAX[True]))
        inputs = next((self.root / "runs").glob("*")) / "inputs"
        self.assertEqual(sorted(p.name for p in inputs.glob("hold*.json")), [])  # both throwaway logins removed

    def test_a_rust_hold_needs_its_revision_and_plain_observer_evidence(self):
        stock = str(self.root / "stock")
        for extra in ([], ["--server-revision", "main"]):
            with contextlib.redirect_stderr(io.StringIO()):
                code = quiet(host.main, self.argv + ["--variant", "hold", "--stock-client", stock] + extra)
            self.assertEqual(code, host.EXIT_USAGE, extra)

    def test_native_rule_is_native_only_and_validated(self):
        for extra in (["--native-rule", "Network:CompressZoneStream=false"],  # a Rust server
                      ["--native", str(self.root), "--native-rule", "Network:Compress'; DROP TABLE x;--=1"]):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(quiet(host.main, self.argv + extra), host.EXIT_USAGE, extra)

    def test_hold_manifest_copies_the_result(self):
        result = {"run_id": "r", "status": "PASS", "stock_client": {"files": {"eqgame.exe": {"sha256": "a"}}},
                  "identity": {"native": {"source": {"commit": "bf5"}, "binaries": {"zone": "z"}, "db_sha256": "d",
                                          "manifest_sha256": "m", "perl_image": "p"}},
                  "harness": {"commit": "c", "dirty": False},
                  "environment": {"daemon": {"published": [{"parentPort": 5999}]}},
                  "guest": {"transcript": {"rows": 3}}}
        rows = [{"name": "hold", "evidence": {"address": "192.168.1.230", "ready_utc": "t0", "stop_utc": "t1"}}]
        manifest = host.hold_manifest(result, rows)
        self.assertEqual((manifest["dump_sha256"], manifest["native"]["source"], manifest["stack"]["commit"]),
                         ("d", {"commit": "bf5"}, "c"))
        self.assertEqual(manifest["hold"], {"address": "192.168.1.230", "ready_utc": "t0", "stop_utc": "t1"})
        self.assertEqual(manifest["stock_client"], result["stock_client"])

    def test_pass(self):
        code, result = self.run_with(guest=guest_result())
        self.assertEqual((code, result["status"], result["first_failed_milestone"]), (0, "PASS", None))

    def test_journey_failure(self):
        code, result = self.run_with(guest=guest_result("FAIL", "camp"),
                                     run={"exit": 1, "oom_killed": False, "timed_out": False})
        self.assertEqual((code, result["first_failed_milestone"]), (host.EXIT_FAIL, "camp"))
        self.assertEqual(result["failure"]["message"], "boom")

    def test_oom_or_timeout_never_passes(self):
        for run in ({"exit": 137, "oom_killed": True, "timed_out": False},
                    {"exit": 0, "oom_killed": False, "timed_out": True},
                    {"exit": 2, "oom_killed": False, "timed_out": False}):
            code, result = self.run_with(guest=guest_result(), run=run)
            self.assertEqual(code, host.EXIT_ENVIRONMENT, run)
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["first_failed_milestone"], "environment")
            for p in (self.root / "runs").glob("*/result.json"):
                p.unlink()

    def test_crash_names_running_milestone(self):
        progress = {"milestones": [{"name": "observer_self_check", "status": "pass"},
                                   {"name": "server_start", "status": "pass"},
                                   {"name": "entry", "status": "running"}]}
        code, result = self.run_with(progress=progress, run={"exit": 137, "oom_killed": True, "timed_out": False})
        self.assertEqual((code, result["first_failed_milestone"]), (host.EXIT_ENVIRONMENT, "entry"))
        statuses = {m["name"]: m["status"] for m in result["milestones"]}
        self.assertEqual(statuses["environment"], "pass")
        self.assertEqual(statuses["entry"], "fail")

    def test_cleanup_incomplete_exit_4_with_result(self):
        FakeDaemon.stop_complete = False
        code, result = self.run_with(guest=guest_result())
        self.assertEqual((code, result["first_failed_milestone"]), (host.EXIT_CLEANUP, "cleanup"))

    def test_unreaped_guest_processes_fail_cleanup(self):
        code, result = self.run_with(guest=guest_result(reaped=False))
        self.assertEqual(code, host.EXIT_CLEANUP)

    def test_unpinned_client_runs_launcher_contract_auto(self):
        code, result = self.run_with(guest=guest_result())
        self.assertEqual(result["launcher_contract"], "auto")
        i = FakeContainer.last_argv.index("--launcher-contract")
        self.assertEqual(FakeContainer.last_argv[i + 1], "auto")

    def test_guest_verdict_failure_fails_the_host(self):
        """Run-level guest failures still fail the host when every milestone passes."""
        for failures in (["transcript incomplete: observer capture failed"],
                         ["transcript incomplete: datagram budget"], []):
            with self.subTest(failures=failures):
                guest = {**guest_result(status="FAIL"), "verdict_failures": failures}
                code, result = self.run_with(guest=guest, run={"exit": 1, "oom_killed": False, "timed_out": False})
                self.assertEqual((code, result["status"], result["first_failed_milestone"]),
                                 (host.EXIT_FAIL, "FAIL", "guest_verdict"))
                if failures:
                    self.assertIn(failures[0], result["failure"]["message"])
                for f in (self.root / "runs").glob("*/result.json"):
                    f.unlink()

    def test_passing_guest_has_no_verdict_row(self):
        code, result = self.run_with(guest={**guest_result(), "verdict_failures": []})
        self.assertNotIn("guest_verdict", [m["name"] for m in result["milestones"]])
        self.assertEqual(result["status"], "PASS")

    def test_symlinked_result_refused(self):
        target = self.root / "elsewhere.json"
        target.write_text(json.dumps(guest_result()))
        link = self.root / "link.json"
        os.symlink(target, link)
        with self.assertRaises(host.EnvironmentFailure):
            host.read_guest_json(link)


class Cli(unittest.TestCase):
    def test_usage_exit_writes_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = quiet(host.main, ["--state-root", tmp, "run", "--server", "/nonexistent", "--client",
                                     "/nonexistent", "--maps", tmp, "--output-root", tmp + "/runs"])
            self.assertEqual(code, host.EXIT_USAGE)
            results = list(Path(tmp, "runs").glob("*/result.json"))
            self.assertEqual(len(results), 1)
            result = json.loads(results[0].read_text())
            self.assertEqual(result["first_failed_milestone"], "inputs")
            self.assertEqual(result["exit_code"], host.EXIT_USAGE)
            self.assertEqual(result["milestones"][-1]["status"], "not_run")


class InputStore(unittest.TestCase):
    """central-3mbr: inputs are stored once by sha256 and hardlinked into runs."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.store = self.root / "inputs-store"

    def test_store_input_links_one_copy(self):
        source = self.root / "client"
        source.write_bytes(b"client bytes")
        first, second = self.root / "a", self.root / "b"
        host.store_input(source, first, self.store)
        host.store_input(source, second, self.store)
        stored = self.store / host.sha256(source)
        self.assertTrue(os.path.samefile(first, stored) and os.path.samefile(second, stored))
        self.assertEqual(first.read_bytes(), b"client bytes")
        self.assertEqual(len(list(self.store.iterdir())), 1)

    def test_dedupe_links_identical_copies_and_keeps_bytes(self):
        runs = self.root / "runs"
        for run, body in (("r1", b"same"), ("r2", b"same"), ("r3", b"other")):
            (runs / run / "inputs").mkdir(parents=True)
            (runs / run / "inputs" / "client").write_bytes(body)
        report = self.root / "report.json"
        args = argparse.Namespace(state_root=str(self.root), runs=str(runs), report=str(report))
        with mock.patch.object(host, "outside_repo", lambda p: Path(p).resolve()):
            self.assertEqual(host.command_dedupe_inputs(args), host.EXIT_PASS)
        r1, r2, r3 = (runs / r / "inputs" / "client" for r in ("r1", "r2", "r3"))
        self.assertTrue(os.path.samefile(r1, r2))
        self.assertFalse(os.path.samefile(r1, r3))
        self.assertEqual((r1.read_bytes(), r3.read_bytes()), (b"same", b"other"))
        data = json.loads(report.read_text())
        self.assertEqual((data["files"], data["changed"]), (3, []))
        stored = self.root / "inputs-store" / host.sha256(r1)
        self.assertFalse(stored.stat().st_mode & 0o222)  # the shared copy is read-only
        for bad in (report, runs / "r1" / "inputs" / "report.json"):  # existing file, or inside the runs
            with mock.patch.object(host, "outside_repo", lambda p: Path(p).resolve()), self.assertRaises(host.UsageError):
                host.command_dedupe_inputs(argparse.Namespace(state_root=str(self.root), runs=str(runs), report=str(bad)))



class NativeVariants(unittest.TestCase):
    HOLD_CONTENT_SQL = (
        "DELETE FROM spawn2 WHERE zone IN ('qeynos2','qeytoqrg') AND _condition<>0;\n"
        "UPDATE spawn2 SET pathgrid=0 WHERE zone IN ('qeynos2','qeytoqrg');\n"
        "UPDATE npc_types SET aggroradius=1, assistradius=1, npc_aggro=0 WHERE id IN "
        "(SELECT e.npcID FROM spawnentry e JOIN spawn2 s ON s.spawngroupID=e.spawngroupID WHERE s.zone IN ('qeynos2','qeytoqrg'));\n"
        "UPDATE npc_types SET npc_spells_id=0 WHERE id IN "
        "(SELECT e.npcID FROM spawnentry e JOIN spawn2 s ON s.spawngroupID=e.spawngroupID WHERE s.zone IN ('qeynos2','qeytoqrg'));\n"
        "UPDATE npc_types SET maxlevel=0 WHERE id IN "
        "(SELECT e.npcID FROM spawnentry e JOIN spawn2 s ON s.spawngroupID=e.spawngroupID WHERE s.zone IN ('qeynos2','qeytoqrg'));\n"
        "UPDATE npc_types SET loottable_id=0, skip_global_loot=1 WHERE id IN "
        "(SELECT e.npcID FROM spawnentry e JOIN spawn2 s ON s.spawngroupID=e.spawngroupID WHERE s.zone IN ('qeynos2','qeytoqrg'));\n"
        "UPDATE zone SET idle_when_empty=0 WHERE zoneidnumber IN (2,4) AND version=0;\n"
        "UPDATE rule_values SET rule_value='false' WHERE rule_name IN ('Zone:UseZoneController','Bots:Enabled',"
        "'Analytics:CrashReporting','Zone:StateSavingOnShutdown');\n"
        "DELETE FROM start_zones WHERE zone_id=2 AND player_class=7 AND player_race=1 AND player_deity=396;\n"
        "INSERT INTO start_zones (x,y,z,heading,zone_id,bind_id,player_choice,player_class,player_deity,player_race,"
        "start_zone,bind_x,bind_y,bind_z) VALUES (-925.0,1194.0,3.125,0,2,2,0,7,396,1,2,-925.0,1194.0,3.125);\n"
        "UPDATE npc_types SET mindmg=1, maxdmg=1 WHERE id=2011;\n"
        "UPDATE npc_types SET special_abilities=IF(special_abilities IS NULL OR special_abilities='', "
        "'21,1', CONCAT(special_abilities, '^21,1')) WHERE id=2011;\n"
        "UPDATE npc_types SET special_abilities=IF(special_abilities IS NULL OR special_abilities='', "
        "'21,1', CONCAT(special_abilities, '^21,1')) WHERE id=4024;\n"
        "UPDATE npc_types SET mindmg=1, maxdmg=1, hp=11 WHERE id=4024;\n"
        "UPDATE spawn2 SET respawntime=10, variance=0 WHERE id IN (10863,10865);\n"
    )

    def test_full_population_content_sql(self):
        import native
        self.assertEqual(native.content_sql("hold"), self.HOLD_CONTENT_SQL)
        self.assertEqual(native.content_sql("routine"), self.HOLD_CONTENT_SQL.rsplit("\n", 2)[0] + "\n")

    def test_zoning_content_sql_moves_the_start_and_sets_up_the_hills_rat(self):
        import native
        zoning_seed = self.HOLD_CONTENT_SQL.replace("-925.0,1194.0,3.125", "-625.0,1300.0,3.125")
        self.assertEqual(native.content_sql("hold", zoning=True), zoning_seed)
        self.assertEqual(F.ZONING_FIXTURE["hills"]["rat"]["damage"], [1, 1])

    def test_two_account_zoning_content_sql_seeds_both_monks_at_the_normal_start(self):
        import native
        self.assertEqual(native.content_sql("hold", zoning=True, second_account=True),
                         self.HOLD_CONTENT_SQL)

    def test_two_account_zoning_moves_only_clientab_after_both_seeds_and_verifies_the_row(self):
        import guest
        import native
        args = argparse.Namespace(output="/out", native="/n", client="/c", maps="/m", variant="hold",
                                  launcher_contract="auto", server=None, zoning=True)
        expected = "2\t-625\t1300\t3.125\t0"
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(guest, "HOLD_FILE_2", Path(tmp) / "hold2.json"):
            guest.HOLD_FILE_2.write_text(json.dumps({"account": "stockcap2", "password": "p2", "character": "Clientcd"}))
            for row in (expected, "", expected + "\n" + expected):
                with self.subTest(row=row):
                    journey = native.NativeJourney(args)
                    journey.profile = {"login": {"character_name": "Clientab", "character_create": native.CREATE}}
                    journey.zone, journey.endpoints = None, native.ENDPOINTS
                    calls = mock.Mock()
                    for seed in (calls.first, calls.second):
                        seed.stop.return_value = {"group_absent": True}
                    journey.start_client = mock.Mock(side_effect=[calls.first, calls.second])
                    journey.await_ready = mock.Mock(return_value={"self": {"server_position": list(F.SEED_XYZ)}})
                    journey.sql = calls.sql
                    calls.sql.side_effect = ["", row]
                    evidence = {}
                    if row == expected:
                        journey.seed_character(evidence)
                    else:
                        with self.assertRaisesRegex(guest.CheckFailed, "zoning start"):
                            journey.seed_character(evidence)
                    self.assertEqual(evidence["zoning_start"], row)
                    self.assertEqual(calls.mock_calls, [
                        mock.call.first.stop(F.CHILD_STOP_TIMEOUT), mock.call.second.stop(F.CHILD_STOP_TIMEOUT),
                        mock.call.sql("UPDATE character_data SET x=-625.0, y=1300.0, z=3.125, heading=0 "
                                      "WHERE name='Clientab';"),
                        mock.call.sql("SELECT zone_id,x,y,z,heading FROM character_data WHERE name='Clientab';",
                                      capture=True),
                    ])

    def test_every_native_variant_builds_its_journey(self):
        import native  # noqa: E402 (tools/qeynos2-journey is on sys.path)
        for variant in F.NATIVE_VARIANTS:
            args = argparse.Namespace(output="/out", native="/n", client="/c", maps="/m", variant=variant,
                                      launcher_contract="auto", server=None)
            journey = native.NativeJourney(args)
            self.assertEqual(journey.milestones, F.NATIVE_VARIANTS[variant])
            self.assertEqual(journey.address, F.HOLD_ADDRESS if variant == "hold" else "127.0.0.1")
            self.assertEqual(journey.undecoded_fails, variant != "hold")

    def test_a_sealed_hold_advertises_loopback(self):
        import native  # noqa: E402
        args = argparse.Namespace(output="/out", native="/n", client="/c", maps="/m", variant="hold",
                                  launcher_contract="auto", server=None,
                                  hold_address="127.0.0.1")
        self.assertEqual(native.NativeJourney(args).address, "127.0.0.1")

    def test_a_two_client_rust_hold_gives_the_server_both_accounts(self):
        import guest  # noqa: E402
        with tempfile.TemporaryDirectory() as tmp:
            second = Path(tmp) / "hold2.json"
            saved, guest.HOLD_FILE_2 = guest.HOLD_FILE_2, second
            try:
                args = argparse.Namespace(output="/out", server="/s", client="/c", maps="/m", variant="hold")
                journey = guest.Journey(args)
                self.assertEqual(journey.credentials_text("stockcap", "p1"), "stockcap\np1\n")  # one client
                second.write_text(json.dumps({"account": "stockcap2", "password": "p2", "character": "Clientcd"}))
                self.assertEqual(journey.credentials_text("stockcap", "p1"), "stockcap\np1\nstockcap2\np2\n")
                self.assertIn("p2", journey.secrets)
                routine = guest.Journey(argparse.Namespace(**{**vars(args), "variant": "routine"}))
                self.assertEqual(routine.credentials_text("u", "w"), "u\nw\n")  # only a hold reads hold2.json
            finally:
                guest.HOLD_FILE_2 = saved

    def test_a_hold_journey_logs_in_with_the_hosts_account(self):
        import guest  # noqa: E402
        with tempfile.TemporaryDirectory() as tmp:
            hold = Path(tmp) / "hold.json"
            hold.write_text(json.dumps({"account": "stockcap", "password": "p"}))
            saved, guest.HOLD_FILE = guest.HOLD_FILE, hold
            try:
                for variant, want in (("hold", ("stockcap", "p")), ("routine", ("u", "w"))):
                    args = argparse.Namespace(output="/out", server="/s", client="/c", maps="/m", variant=variant)
                    journey = guest.Journey(args)
                    self.assertEqual(journey.hold_login("u", "w"), want)
                    self.assertEqual(journey.max_datagrams,
                                     guest.HOLD_MAX_DATAGRAMS if variant == "hold" else transcript.MAX_DATAGRAMS)
            finally:
                guest.HOLD_FILE = saved


if __name__ == "__main__":
    unittest.main()

