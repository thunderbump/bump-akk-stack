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
        self.assertEqual([v["revision"] for v in F.VALIDATION_CLIENTS.values() if v.get("wait_route")],
                         ["eb68b874a8cc2eb785511f712b4a572e23616e1c"])
        contract = [v["revision"] for v in F.VALIDATION_CLIENTS.values() if v.get("launcher_contract")]
        self.assertEqual(contract, ["eb68b874a8cc2eb785511f712b4a572e23616e1c", "4e01bd7345576ef511e86f928a5015eeed828653", "fb883ca5fcf02806fce18a5b4902f7f3fb87a3a9",
                                    "ca15a3941a90742aa4425f0b2a2ddb7a6e0c8d38",
                                    "a297c1a2491590dc31f8bfd0fb0a525c45855d4e",
                                    "ab56712f65c455990b4d05d882da733a5347e584",
                                    "1097f4689e4889c59fba7a1244d962c353406b31"])
        confirm = [v["revision"] for v in F.VALIDATION_CLIENTS.values() if v.get("attack_confirmation")]
        self.assertEqual(confirm, ["eb68b874a8cc2eb785511f712b4a572e23616e1c", "4e01bd7345576ef511e86f928a5015eeed828653", "fb883ca5fcf02806fce18a5b4902f7f3fb87a3a9",
                                   "ca15a3941a90742aa4425f0b2a2ddb7a6e0c8d38",
                                   "a297c1a2491590dc31f8bfd0fb0a525c45855d4e"])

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

    def test_not_applicable_only_for_api_self_check(self):
        na = {"name": "observer_self_check", "status": "not_applicable"}
        self.assertTrue(F.passing(na, "client-api"))
        self.assertFalse(F.passing(na, "observer"))
        self.assertFalse(F.passing({"name": "entry", "status": "not_applicable"}, "client-api"))
        self.assertFalse(F.passing({"name": "entry", "status": "not_run"}, "client-api"))

    def test_not_applicable_attack_receipt_only_when_not_required(self):
        na = {"name": "attack_receipt", "status": "not_applicable"}
        self.assertTrue(F.passing(na, "observer", "auto"))
        self.assertFalse(F.passing(na, "observer", "required"))
        self.assertFalse(F.passing({"name": "kill", "status": "not_applicable"}, "observer", "auto"))
        self.assertFalse(F.passing({"name": "attack_receipt", "status": "fail"}, "observer", "auto"))

    def test_kill_respawn_table(self):
        table = host.milestone_table(None, {}, None, "kill-respawn")
        names = [m["name"] for m in table]
        self.assertEqual(names, list(F.milestones("kill-respawn")))
        self.assertEqual(names[names.index("hit") + 1:names.index("camp")], ["kill", "attack_receipt", "death", "no_swing_after_death", "respawn"])
        self.assertEqual(F.VARIANTS["kill-respawn"]["server_mode"], "qeynos2-hunting-fast")
        self.assertEqual(F.VARIANTS["routine"]["server_mode"], "qeynos2-hunting")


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

    def __init__(self, state_root, run_id, network=False):
        self.started = False
        self.record = {}
        self.network = network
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

    def test_a_sealed_rust_hold_publishes_nothing_and_advertises_loopback(self):
        stock = self.root / "stock"
        stock.mkdir()
        for name in host.STOCK_CLIENT_FILES:
            (stock / name).write_bytes(name.encode())
        self.argv += ["--variant", "hold", "--sealed", "--stock-client", str(stock), "--server-revision", "a" * 40]
        code, result = self.run_with(guest=guest_result(names=F.VARIANTS["hold"]["milestones"]))
        self.assertEqual((code, result["status"], result["sealed"]), (0, "PASS", True))
        self.assertFalse(FakeDaemon.last.network)
        self.assertEqual(FakeContainer.last_network, "none")
        self.assertEqual(FakeContainer.last_argv[-2:], ["--hold-address", "127.0.0.1"])
        manifest = json.loads((next((self.root / "runs").glob("*")) / "manifest.json").read_text())
        self.assertEqual((manifest["sealed"], manifest["published"], manifest["fixture"]), (True, None, F.HOLD_FIXTURE))

    def test_a_rust_hold_needs_its_revision_and_plain_observer_evidence(self):
        stock = str(self.root / "stock")
        for extra in ([], ["--server-revision", "main"], ["--server-revision", "a" * 40, "--census"],
                      ["--server-revision", "a" * 40, "--evidence", "client-api"]):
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

    def test_census_selects_its_entry_point(self):
        self.run_with(guest=guest_result())
        self.assertIn("/journey/guest.py", FakeContainer.last_argv)
        for p in (self.root / "runs").glob("*/result.json"):
            p.unlink()
        self.argv.append("--census")
        code, result = self.run_with(guest=guest_result())
        self.assertEqual(code, 0)
        self.assertTrue(result["census"])
        self.assertIn("/journey/census.py", FakeContainer.last_argv)
        self.assertNotIn("/journey/guest.py", FakeContainer.last_argv)

    def test_unpinned_client_runs_launcher_contract_auto(self):
        code, result = self.run_with(guest=guest_result())
        self.assertEqual(result["launcher_contract"], "auto")
        i = FakeContainer.last_argv.index("--launcher-contract")
        self.assertEqual(FakeContainer.last_argv[i + 1], "auto")
        self.assertEqual(result["attack_confirmation"], "auto")
        i = FakeContainer.last_argv.index("--attack-confirmation")
        self.assertEqual(FakeContainer.last_argv[i + 1], "auto")

    def kill_na(self):
        return guest_result(names=F.VARIANTS["kill-respawn"]["milestones"],
                            statuses={"attack_receipt": "not_applicable"})

    def test_attack_receipt_not_applicable_verdict(self):
        """not_applicable attack_receipt passes only when confirmation is not required."""
        self.argv += ["--variant", "kill-respawn"]
        code, result = self.run_with(guest=self.kill_na())
        self.assertEqual((code, result["status"], result["attack_confirmation"]), (0, "PASS", "auto"))
        for p in (self.root / "runs").glob("*/result.json"):
            p.unlink()
        self.argv += ["--attack-confirmation", "required"]
        code, result = self.run_with(guest=self.kill_na())
        self.assertEqual((code, result["status"], result["first_failed_milestone"]),
                         (host.EXIT_FAIL, "FAIL", "attack_receipt"))

    def test_attack_receipt_on_request_even_for_a_pinned_client(self):
        # central-yzof.5: the receipt check verifies the client, so a pin no longer turns it on.
        pin = {"revision": "f" * 40, "role": "routine", "attack_confirmation": True}
        self.argv += ["--variant", "kill-respawn"]
        with mock.patch.dict(F.VALIDATION_CLIENTS, {host.sha256(self.root / "client"): pin}):
            code, result = self.run_with(guest=self.kill_na())
        self.assertEqual((code, result["attack_confirmation"]), (0, "auto"))

    def test_ctl_variant_stages_the_cli_beside_the_client(self):
        (self.root / "ctl").write_bytes(b"ctl-bytes")
        self.argv += ["--variant", "ctl", "--ctl", str(self.root / "ctl")]
        code, result = self.run_with(guest=guest_result(names=F.VARIANTS["ctl"]["milestones"]))
        run = next((self.root / "runs").glob("*/inputs/ctl"))
        self.assertEqual(sorted(p.name for p in run.iterdir()), ["eqoxide-headless", "eqoxide-headless-ctl"])
        self.assertEqual((run / "eqoxide-headless").read_bytes(), (self.root / "client").read_bytes())
        self.assertEqual(result["identity"]["ctl"]["sha256"], host.sha256(self.root / "ctl"))
        i = FakeContainer.last_argv.index("--ctl")
        self.assertEqual(FakeContainer.last_argv[i + 1], "/inputs/ctl/eqoxide-headless-ctl")

    def test_ctl_must_match_the_client_pin(self):
        (self.root / "ctl").write_bytes(b"ctl-bytes")
        self.argv += ["--variant", "ctl", "--ctl", str(self.root / "ctl")]
        client = host.sha256(self.root / "client")
        for pinned, expected in ((host.sha256(self.root / "ctl"), True), ("0" * 64, False)):
            pin = {"revision": "f" * 40, "role": "routine", "ctl_sha256": pinned}
            with mock.patch.dict(F.VALIDATION_CLIENTS, {client: pin}):
                code, result = self.run_with(guest=guest_result(names=F.VARIANTS["ctl"]["milestones"]))
            if expected:
                self.assertTrue(result["identity"]["ctl"]["matches_client_pin"])
            else:
                self.assertEqual(code, host.EXIT_USAGE)
            for f in (self.root / "runs").glob("*/result.json"):
                f.unlink()

    def test_ctl_variant_needs_the_cli(self):
        self.argv += ["--variant", "ctl"]
        code, result = self.run_with(guest=guest_result())
        self.assertEqual(code, host.EXIT_USAGE)

    def test_ctl_wait_variant_needs_the_cli(self):
        self.argv += ["--variant", "ctl-wait"]
        code, result = self.run_with(guest=guest_result())
        self.assertEqual(code, host.EXIT_USAGE)

    def test_ctl_wait_is_observer_only(self):
        (self.root / "ctl").write_bytes(b"ctl-bytes")
        self.argv += ["--variant", "ctl-wait", "--ctl", str(self.root / "ctl"), "--evidence", "client-api"]
        code, result = self.run_with(guest=guest_result())
        self.assertEqual(code, host.EXIT_USAGE)
        self.assertIn("observer mode only", result["failure"]["message"])

    def test_parked_waits_passed_to_the_guest(self):
        self.argv += ["--variant", "kill-respawn", "--parked-waits", "16"]
        code, result = self.run_with(guest=guest_result(names=F.VARIANTS["kill-respawn"]["milestones"]))
        i = FakeContainer.last_argv.index("--parked-waits")
        self.assertEqual((FakeContainer.last_argv[i + 1], result["parked_waits"]), ("16", 16))

    def test_parked_waits_bounds_and_variants(self):
        for extra in (["--parked-waits", "17"], ["--parked-waits", "-1"], ["--parked-waits", "8"],
                      ["--parked-waits", "4", "--variant", "login-failure"]):
            with self.subTest(extra=extra):
                saved = list(self.argv)
                self.argv += extra
                code, result = self.run_with(guest=guest_result())
                self.argv[:] = saved
                self.assertEqual(code, host.EXIT_USAGE)
                for f in (self.root / "runs").glob("*/result.json"):
                    f.unlink()

    def test_wait_features_refused_for_a_pinned_client_without_the_route(self):
        client = host.sha256(self.root / "client")
        for pin, extra, expected in (({"revision": "a" * 40, "role": "historical"}, ["--parked-waits", "16"], False),
                                     ({"revision": "b" * 40, "role": "routine", "wait_route": True},
                                      ["--parked-waits", "16"], True)):
            with self.subTest(pin=pin["revision"][:1]):
                saved = list(self.argv)
                self.argv += extra
                with mock.patch.dict(F.VALIDATION_CLIENTS, {client: pin}):
                    code, result = self.run_with(guest=guest_result())
                self.argv[:] = saved
                if expected:
                    self.assertEqual(result["parked_waits"], 16)
                else:
                    self.assertEqual(code, host.EXIT_USAGE)
                    self.assertIn("POST /v2/player/wait", result["failure"]["message"])
                for f in (self.root / "runs").glob("*/result.json"):
                    f.unlink()

    def test_guest_verdict_failure_fails_the_host(self):
        """A run-level guest failure (parked waits, final leak scan) with every milestone row passing."""
        for failures in (["not every wait was parked after ['move']"], ["credential leak in the final scan after cleanup"],
                         []):
            with self.subTest(failures=failures):
                guest = {**guest_result(status="FAIL"), "verdict_failures": failures,
                         "parked_waits": {"problems": failures}}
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

    def test_no_wait_route_flag_for_an_old_pin_only(self):
        client = host.sha256(self.root / "client")
        for pin, flagged in ((None, False), ({"revision": "a" * 40, "role": "historical"}, True),
                             ({"revision": "b" * 40, "role": "routine", "wait_route": True}, False)):
            with self.subTest(pin=pin and pin["revision"][:1]):
                with mock.patch.dict(F.VALIDATION_CLIENTS, {client: pin} if pin else {}):
                    self.run_with(guest=guest_result())
                self.assertEqual("--no-wait-route" in FakeContainer.last_argv, flagged)
                for f in (self.root / "runs").glob("*/result.json"):
                    f.unlink()

    def test_no_parked_waits_by_default(self):
        code, result = self.run_with(guest=guest_result())
        self.assertNotIn("--parked-waits", FakeContainer.last_argv)
        self.assertEqual(result["parked_waits"], 0)

    def test_attack_confirmation_forced_for_candidate(self):
        self.argv += ["--attack-confirmation", "required"]
        code, result = self.run_with(guest=guest_result())
        self.assertEqual(result["attack_confirmation"], "required")
        i = FakeContainer.last_argv.index("--attack-confirmation")
        self.assertEqual(FakeContainer.last_argv[i + 1], "required")

    def test_census_refused_in_client_api_mode(self):
        code = quiet(host.main, self.argv + ["--census", "--evidence", "client-api"])
        self.assertEqual(code, host.EXIT_USAGE)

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
    def test_every_native_variant_builds_its_journey(self):
        import native  # noqa: E402 (tools/qeynos2-journey is on sys.path)
        for variant in F.NATIVE_VARIANTS:
            args = argparse.Namespace(output="/out", native="/n", client="/c", maps="/m", variant=variant,
                                      launcher_contract="auto", server=None, evidence="observer",
                                      attack_confirmation="auto")
            journey = native.NativeJourney(args)
            self.assertEqual(journey.milestones, F.NATIVE_VARIANTS[variant])
            self.assertEqual(journey.address, F.HOLD_ADDRESS if variant == "hold" else "127.0.0.1")
            self.assertEqual(journey.undecoded_fails, variant != "hold")

    def test_a_sealed_hold_advertises_loopback(self):
        import native  # noqa: E402
        args = argparse.Namespace(output="/out", native="/n", client="/c", maps="/m", variant="hold",
                                  launcher_contract="auto", server=None, evidence="observer",
                                  attack_confirmation="auto", hold_address="127.0.0.1")
        self.assertEqual(native.NativeJourney(args).address, "127.0.0.1")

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

