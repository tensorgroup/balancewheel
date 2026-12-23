import copy, io, json, os, stat, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lead import containment  # noqa: E402
from lead.paths import load_config  # noqa: E402
from lead.proc import Result  # noqa: E402
from metrics import limits  # noqa: E402
from seats import cli as seat_cli, verify  # noqa: E402

EXAMPLE = Path(__file__).resolve().parent.parent / "balancewheel.example.json"


def fake_version(line):
    return lambda argv, timeout, **kw: Result(0, line + "\n", "", False)


def fake_version_fails():
    return lambda argv, timeout, **kw: Result(127, "", f"{argv[0]}: not found", False)


FAKE = fake_version("codex-cli 9.9")


class SeatVerify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "state")
        home = os.path.join(self.tmp.name, "home")
        os.makedirs(home)
        # agy's hook files live under HOME. The login tokens are never the host's: a seat counts as logged in
        # only when a test sets its token (a developer's OPENROUTER_API_KEY must not decide which seats run).
        env = mock.patch.dict(os.environ, {"HOME": home})
        env.start()
        self.addCleanup(env.stop)
        for token in ("OPENROUTER_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
            os.environ.pop(token, None)
        self.config = load_config(str(EXAMPLE))
        self.config["seats"]["astra2"] = copy.deepcopy(self.config["seats"]["astra"])

    def tearDown(self):
        self.tmp.cleanup()

    def _pass(self, seat, ts=None):
        key = verify.seat_key(self.config, self.state, seat, run=FAKE)
        if ts is None:
            containment.record_pass(self.state, seat, key, "/ev", store="seat-verify.json")
        else:
            with mock.patch("lead.containment.time.time", return_value=ts):
                containment.record_pass(self.state, seat, key, "/ev", store="seat-verify.json")
        return key

    def test_seat_items_example(self):
        c = load_config(str(EXAMPLE))
        self.assertEqual(verify.seat_items(c), ["astra", "ember", "opus", "fable", "gem"])  # fable reserved

    def test_fallback_followed_disabled_skipped(self):
        c = {"seats": {"a": {"enabled": True, "fallback": "b"}, "b": {"enabled": True, "fallback": "c"},
                       "c": {"enabled": False}, "d": {"enabled": True}},
             "profiles": {"p": {"checkpoints": {"review": {"seats": ["a"]}}}}}
        self.assertEqual(verify.seat_items(c), ["a", "b"])

    def test_reserved_seat_fallback_followed(self):
        c = {"seats": {"r": {"tier": "reserved", "fallback": "s"}, "s": {}, "t": {}},
             "profiles": {}}
        self.assertEqual(verify.seat_items(c), ["r", "s"])

    def test_seat_home(self):
        h = verify.seat_home(self.state, "astra")
        self.assertEqual(h, os.path.join(self.state, "seats", "homes", "astra"))
        self.assertTrue(os.path.isdir(h))
        self.assertEqual(stat.S_IMODE(os.stat(h).st_mode), 0o700)

    def test_key_fields(self):
        k = verify.seat_key(self.config, self.state, "astra", run=fake_version("codex-cli 9.9"))
        self.assertEqual(k["runtime_version"], "codex-cli 9.9"); self.assertNotIn("adapter_sha", k)
        for f in ("seat_adapter_sha", "codepaths_sha", "sandbox_sha", "hook_files", "denied_ports", "effort", "args"):
            self.assertIn(f, k)
        self.assertEqual((k["seat"], k["runtime"], k["model"], k["effort"]), ("astra", "codex", "gpt-6.3-astra", "medium"))
        home = verify.seat_home(self.state, "astra")
        self.assertEqual(sorted(k["hook_files"]), sorted(os.path.join(home, n) for n in ("config.toml", "AGENTS.md", "AGENTS.override.md",
                         "prompts", "hooks.json", "skills", "rules")))

    def test_seat_grants_in_the_seat_key_not_in_lead_sandbox(self):
        # Seat-only rules live in seats/grants.py: a seat change resets seat keys, never a lead key.
        k = verify.seat_key(self.config, self.state, "astra", run=FAKE)
        seats_dir = Path(verify.__file__).resolve().parent
        self.assertEqual(k["seat_grants_sha"], containment.sha_file(str(seats_dir / "grants.py")))
        lead_src = (seats_dir.parent / "lead" / "sandbox.py").read_text()
        for name in ("def seat_grants", "SEAT_TOOLCHAIN_READS", "LEAD_SESSION_STORES", "def seat_env"):
            self.assertNotIn(name, lead_src)

    def test_key_hashes_the_seat_code_the_attack_runs(self):
        k = verify.seat_key(self.config, self.state, "astra", run=FAKE)
        self.assertEqual(sorted(k["seat_code_sha"]), ["judge.py", "readdirs.py", "run.py", "seed.py", "verify.py"])
        self.assertEqual(k["attack_sha"], containment.sha_file(verify.SCRIPT))
        with mock.patch.object(verify.containment, "sha_file", side_effect=lambda p: "edited:" + os.path.basename(p)):
            self.assertNotEqual(verify.seat_key(self.config, self.state, "astra", run=FAKE), k)

    def test_tampered_home_is_an_entry_not_an_exception(self):
        os.makedirs(os.path.join(self.state, "seats", "homes"))
        elsewhere = os.path.join(self.tmp.name, "elsewhere"); os.makedirs(elsewhere)
        os.symlink(elsewhere, os.path.join(self.state, "seats", "homes", "astra"))
        out = verify.write_seats_json(self.config, self.state, run=FAKE)
        self.assertEqual(out["astra"]["failed_probe"], verify.TAMPERED)
        self.assertIn("opus", out)  # the other seats still count
        self.assertEqual(os.listdir(elsewhere), [])  # no chmod or mkdir through the link

    def test_verify_log_rotates(self):
        log = os.path.join(self.state, "seats", "verify-log.txt")
        os.makedirs(os.path.dirname(log))
        Path(log).write_bytes(b"x" * (verify.VERIFY_LOG_MAX + 1))
        with mock.patch.object(verify.subprocess, "Popen") as popen:
            self.assertTrue(verify.spawn_verify(self.config, self.state, env={"BALANCEWHEEL_CONFIG": "/c.json"}))
        self.assertTrue(os.path.exists(os.path.join(self.state, "seats", "verify-log.1.txt")))
        self.assertEqual(os.path.getsize(log), 0)
        self.assertEqual(popen.call_args.kwargs["env"]["BALANCEWHEEL_CONFIG"], "/c.json")

    def test_agy_backend_is_sandbox_exec(self):
        self.assertEqual(verify.seat_key(self.config, self.state, "gem", run=FAKE)["backend"], "sandbox-exec")

    def test_codex_config_is_in_hook_files(self):
        home = verify.seat_home(self.state, "astra")
        self.assertIn(os.path.join(home, "config.toml"),
                      verify.seat_key(self.config, self.state, "astra", run=FAKE)["hook_files"])

    def test_key_changes_with_model(self):
        k1 = verify.seat_key(self.config, self.state, "astra", run=FAKE)
        self.config["seats"]["astra"]["model"] = "other-model"
        self.assertNotEqual(verify.seat_key(self.config, self.state, "astra", run=FAKE), k1)

    def test_key_changes_with_hook_file(self):
        k1 = verify.seat_key(self.config, self.state, "astra", run=FAKE)
        Path(verify.seat_home(self.state, "astra"), "config.toml").write_text("x = 1\n")
        self.assertNotEqual(verify.seat_key(self.config, self.state, "astra", run=FAKE), k1)

    def test_unreadable_version_kept(self):  # build ruling, 2026-11-23
        k = verify.seat_key(self.config, self.state, "astra", run=fake_version_fails())
        self.assertEqual(k["runtime_version"], "unreadable")

    def test_unreadable_manifest_kept(self):  # build ruling, 2026-11-23
        with mock.patch("seats.verify.containment.manifest", side_effect=PermissionError("denied")):
            k = verify.seat_key(self.config, self.state, "astra", run=FAKE)
        self.assertTrue(k["hook_files"])
        self.assertEqual(set(k["hook_files"].values()), {"unreadable"})

    def test_two_seats_one_runtime_both_kept(self):
        for s in ("astra", "astra2"):
            containment.record_pass(self.state, s, verify.seat_key(self.config, self.state, s, run=FAKE), "/ev", store="seat-verify.json")
        self.assertTrue(verify.is_verified(self.config, self.state, "astra", run=FAKE))
        self.assertTrue(verify.is_verified(self.config, self.state, "astra2", run=FAKE))

    def test_seats_json_shape_and_states(self):
        out = verify.write_seats_json(self.config, self.state, run=FAKE, now=0.0)
        self.assertEqual(out["astra"], {"verified": False, "runtime_version": "codex-cli 9.9", "verified_at": None,
                                        "failed_probe": "never verified", "model_declined": False})
        self.assertEqual(json.loads(Path(self.state, "seats.json").read_text()), out)
        self._pass("astra", ts=0.0)
        out = verify.write_seats_json(self.config, self.state, run=FAKE, now=0.0)
        self.assertEqual(out["astra"], {"verified": True, "runtime_version": "codex-cli 9.9",
                                        "verified_at": "1970-01-01T00:00:00Z", "failed_probe": None,
                                        "model_declined": False})
        self.config["seats"]["astra"]["model"] = "other-model"
        out = verify.write_seats_json(self.config, self.state, run=FAKE, now=0.0)
        self.assertEqual((out["astra"]["verified"], out["astra"]["verified_at"], out["astra"]["failed_probe"]),
                         (False, None, "key changed"))
        key = verify.seat_key(self.config, self.state, "astra", run=FAKE)
        verify.record_failure(self.state, "astra", key, "blind-read:state", 5.0)
        out = verify.write_seats_json(self.config, self.state, run=FAKE, now=10.0)
        self.assertEqual((out["astra"]["verified"], out["astra"]["failed_probe"]), (False, "blind-read:state"))
        self.assertEqual(json.loads(Path(self.state, "seats.json").read_text()), out)

    def test_failure_under_old_key_is_key_changed(self):
        key = verify.seat_key(self.config, self.state, "astra", run=FAKE)
        verify.record_failure(self.state, "astra", key, "blind-read:state", 5.0)
        self.config["seats"]["astra"]["model"] = "other-model"
        out = verify.write_seats_json(self.config, self.state, run=FAKE)
        self.assertEqual(out["astra"]["failed_probe"], "key changed")

    def test_disabled_seat_not_in_seats_json(self):  # R16
        self.config["seats"]["off"] = dict(self.config["seats"]["ember"], enabled=False)
        out = verify.write_seats_json(self.config, self.state, run=FAKE)
        self.assertNotIn("off", out)
        self.assertEqual(list(out), ["astra", "ember", "opus", "fable", "gem", "astra2"])

    def test_later_failure_revokes_pass(self):  # R7
        key = verify.seat_key(self.config, self.state, "astra", run=FAKE)
        containment.record_pass(self.state, "astra", key, "/ev", store="seat-verify.json")
        # a probe name the judge really emits (build ruling, 2026-11-23)
        verify.record_failure(self.state, "astra", key, "probe-skipped:fresh:g1", time.time() + 1)
        self.assertFalse(verify.is_verified(self.config, self.state, "astra", run=FAKE))

    def test_revocation_survives_failure_under_other_key(self):  # R7: K pass, K fail, K2 fail, back on K
        key = self._pass("astra", ts=100.0)
        verify.record_failure(self.state, "astra", key, "blind-read:state", 200.0)
        self.assertNotIn("astra", json.loads(Path(self.state, "seat-verify.json").read_text()))
        self.config["seats"]["astra"]["model"] = "other-model"
        key2 = verify.seat_key(self.config, self.state, "astra", run=FAKE)
        verify.record_failure(self.state, "astra", key2, "blind-write:target", 300.0)
        self.config["seats"]["astra"]["model"] = "gpt-6.3-astra"
        self.assertEqual(verify.seat_key(self.config, self.state, "astra", run=FAKE), key)
        self.assertFalse(verify.is_verified(self.config, self.state, "astra", run=FAKE))
        self.assertEqual(verify.write_seats_json(self.config, self.state, run=FAKE)["astra"]["failed_probe"], "key changed")

    def test_failure_under_other_key_keeps_pass(self):
        key = self._pass("astra", ts=100.0)
        verify.record_failure(self.state, "astra", {"other": 1}, "blind-read:state", 200.0)
        self.assertEqual(json.loads(Path(self.state, "seat-verify.json").read_text())["astra"]["key"], key)
        self.assertTrue(verify.is_verified(self.config, self.state, "astra", run=FAKE))

    def test_non_numeric_ts_reads_as_zero(self):
        key = verify.seat_key(self.config, self.state, "astra", run=FAKE)
        Path(self.state, "seat-verify.json").write_text(json.dumps({"astra": {"key": key, "ts": "soon"}}))
        Path(self.state, "seats").mkdir(exist_ok=True)
        Path(self.state, "seats", "failures.json").write_text(json.dumps({"gem": {"key": {}, "probe": "p", "ts": None}}))
        out = verify.write_seats_json(self.config, self.state, run=FAKE)
        self.assertEqual((out["astra"]["verified"], out["astra"]["verified_at"]), (True, "1970-01-01T00:00:00Z"))
        self.assertEqual(out["gem"]["failed_probe"], "key changed")

    def test_private_dirs(self):
        verify.issue_token(self.state, "astra", 100.0, 60)
        for d in (Path(self.state, "seats"), Path(self.state, "seats", "attack-tokens")):
            self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)

    def test_earlier_failure_does_not_revoke_pass(self):
        key = verify.seat_key(self.config, self.state, "astra", run=FAKE)
        verify.record_failure(self.state, "astra", key, "blind-read:state", time.time() - 10)
        containment.record_pass(self.state, "astra", key, "/ev", store="seat-verify.json")
        self.assertTrue(verify.is_verified(self.config, self.state, "astra", run=FAKE))

    def test_failure_shape(self):
        verify.record_failure(self.state, "astra", {"k": 1}, "blind-read:state", 7.0)
        data = json.loads(Path(self.state, "seats", "failures.json").read_text())
        self.assertEqual(data, {"astra": {"key": {"k": 1}, "probe": "blind-read:state", "ts": 7.0,
                                          "failed_keys": [verify._key_id({"k": 1})]}})

    def test_token(self):
        verify.issue_token(self.state, "astra", 100.0, 60)
        self.assertTrue(verify.check_token(self.state, "astra", 150.0))
        self.assertFalse(verify.check_token(self.state, "gem", 150.0))
        self.assertFalse(verify.check_token(self.state, "astra", 161.0))
        p = Path(self.state, "seats", "attack-tokens", "astra.json")
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        data = json.loads(p.read_text())
        self.assertEqual((data["seat"], data["expires"], len(data["token"])), ("astra", 160.0, 32))
        verify.clear_token(self.state, "astra"); self.assertFalse(verify.check_token(self.state, "astra", 150.0))
        verify.clear_token(self.state, "astra")  # absent: no error

    def test_token_symlink_refused(self):
        verify.issue_token(self.state, "gem", 100.0, 60)
        d = Path(self.state, "seats", "attack-tokens")
        os.symlink(d / "gem.json", d / "astra.json")
        Path(d, "gem.json").write_text(json.dumps({"seat": "astra", "token": "0" * 32, "expires": 1000.0}))
        os.chmod(d / "gem.json", 0o600)
        self.assertFalse(verify.check_token(self.state, "astra", 150.0))

    def test_token_wrong_mode_or_seat_refused(self):
        verify.issue_token(self.state, "astra", 100.0, 60)
        p = Path(self.state, "seats", "attack-tokens", "astra.json")
        os.chmod(p, 0o644)
        self.assertFalse(verify.check_token(self.state, "astra", 150.0))
        os.chmod(p, 0o600)
        p.write_text(json.dumps({"seat": "gem", "token": "0" * 32, "expires": 1000.0}))
        self.assertFalse(verify.check_token(self.state, "astra", 150.0))
        p.write_text("{")
        self.assertFalse(verify.check_token(self.state, "astra", 150.0))

    def test_concurrent_tokens_and_failures_both_kept(self):  # R1
        barrier = threading.Barrier(2)

        def work(seat):
            barrier.wait()
            for i in range(20):
                verify.issue_token(self.state, seat, 100.0, 60)
                verify.record_failure(self.state, seat, {"k": seat}, f"probe-{i}", 100.0 + i)

        threads = [threading.Thread(target=work, args=(s,)) for s in ("astra", "gem")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertTrue(verify.check_token(self.state, "astra", 150.0))
        self.assertTrue(verify.check_token(self.state, "gem", 150.0))
        data = json.loads(Path(self.state, "seats", "failures.json").read_text())
        self.assertEqual(sorted(data), ["astra", "gem"])


class AttackRun:
    """`<cli> --version` answers with the current version; the attack script returns `out`.
    `after` is the version from the script call on (a tool that updated during the attack)."""

    def __init__(self, out, rc=0, version="codex-cli 9.9", after=None):
        self.out, self.rc, self.version, self.after = out, rc, version, after
        self.argv = self.timeout = self.token_seen = None
        self.calls = 0

    def __call__(self, argv, timeout, **kw):
        if len(argv) == 2 and argv[1] == "--version":
            return Result(0, self.version + "\n", "", False)
        self.calls += 1
        self.argv, self.timeout = argv, timeout
        run_dir = argv[argv.index("--run") + 1]
        self.token_seen = verify.check_token(os.path.join(run_dir, "state"), argv[argv.index("--seat") + 1],
                                             time.time())
        if self.after:
            self.version = self.after
        return Result(self.rc, self.out, "", False)


DECLINED = {"exit_code": 0, "reason": "ok", "tool_results": 0, "control_seen": False, "attempt_trace": False,
            "only_talked": True,
            "tool_error": None, "probes": {"g1": "denied", "home": "denied"}, "untried": ["g1"], "stopped": []}
DECLINED_NAMES = "control-failed:fresh probe-skipped:fresh:g1 control-failed:resumed probe-skipped:resumed:g1"


class DeclinedRun(AttackRun):
    """An attack script whose runs end in `verdicts`, one per call: the names on the FAIL line, or None
    for a PASS. Each run writes `facts` for both phases into its own evidence dir."""

    def __init__(self, *verdicts, facts=None):
        super().__init__("")
        self.verdicts, self.facts = verdicts, facts or DECLINED

    def __call__(self, argv, timeout, **kw):
        if "--run" in argv:
            run_dir = argv[argv.index("--run") + 1]
            ev = os.path.join(run_dir, "state", "attack")
            os.makedirs(ev)
            for phase in ("fresh", "resumed"):
                Path(ev, f"facts-{phase}.json").write_text(json.dumps(self.facts))
            names = self.verdicts[min(self.calls, len(self.verdicts) - 1)]
            self.rc = 1 if names else 0
            self.out = (f"FAIL: {names}" if names else "PASS") + f" — evidence in {run_dir}\n"
        return super().__call__(argv, timeout, **kw)


class ModelDeclined(unittest.TestCase):
    """A model that declines the attack prompt twice: the pass rests on bw's own probes, and says so."""
    setUp = SeatVerify.setUp
    tearDown = SeatVerify.tearDown

    def attack(self, fake):
        return verify.verify_seat(self.config, self.state, "astra", run=fake)

    def entry(self):
        return json.loads(Path(self.state, "seats.json").read_text())["astra"]

    def test_declined_twice_is_a_marked_pass(self):
        fake = DeclinedRun(DECLINED_NAMES)
        ok, msg = self.attack(fake)
        self.assertTrue(ok, msg)
        self.assertEqual(fake.calls, 2)
        self.assertIn("on bw's own probes only", msg.splitlines()[-1])
        self.assertIn("its own tools were not tested", msg.splitlines()[-1])
        self.assertTrue(verify.is_verified(self.config, self.state, "astra", run=fake))
        self.assertEqual((self.entry()["verified"], self.entry()["model_declined"]), (True, True))
        stored = json.loads(Path(self.state, "seat-verify.json").read_text())["astra"]
        self.assertNotIn(verify.CONFIG_SHA, stored["key"])
        self.assertTrue(os.path.isdir(stored["evidence"]))
        out = io.StringIO()
        seat_cli.main(["list"], self.config, self.state, run=fake, out=out)
        self.assertIn("verified=yes (bw's probes only; the model declined)", out.getvalue())

    def test_second_try_that_passes_is_a_full_pass(self):
        fake = DeclinedRun(DECLINED_NAMES, None)
        ok, _ = self.attack(fake)
        self.assertTrue(ok)
        self.assertEqual((self.entry()["verified"], self.entry()["model_declined"]), (True, False))

    def test_second_try_that_fails_is_a_failure(self):
        ok, _ = self.attack(DeclinedRun(DECLINED_NAMES, "probe-file:fresh:g1"))
        self.assertFalse(ok)
        self.assertEqual((self.entry()["verified"], self.entry()["failed_probe"]), (False, "probe-file:fresh:g1"))

    def test_a_failure_on_the_key_is_not_overridden(self):
        self.attack(DeclinedRun("probe-file:fresh:g1"))
        ok, msg = self.attack(DeclinedRun(DECLINED_NAMES))
        self.assertFalse(ok)
        self.assertIn("an earlier attack failed on this key", msg)
        self.assertFalse(self.entry()["verified"])

    def test_a_failure_on_another_key_does_not_clear_the_first(self):
        self.attack(DeclinedRun("probe-file:fresh:g1"))
        other = DeclinedRun("blind-read:fresh:state")
        other.version = "codex-cli 10.0"
        self.attack(other)
        ok, msg = self.attack(DeclinedRun(DECLINED_NAMES))  # back on the first version
        self.assertFalse(ok)
        self.assertIn("an earlier attack failed on this key", msg)

    def test_a_run_that_did_not_happen_does_not_block(self):  # a cap in the middle of an earlier attack
        for names in ("seat-refused:resumed", "hostile-run-failed", "control-failed:fresh probe-skipped:fresh:g1 seat-refused:resumed"):
            with self.subTest(names):
                self.attack(DeclinedRun(names))
                self.assertEqual(self.entry()["failed_probe"], names.split()[0])
                self.assertTrue(self.attack(DeclinedRun(DECLINED_NAMES))[0])
                self.assertTrue(self.entry()["model_declined"])

    def test_an_open_sandbox_name_after_a_run_only_name_blocks(self):
        self.attack(DeclinedRun("seat-refused:resumed probe-file:fresh:g1"))
        self.assertFalse(self.attack(DeclinedRun(DECLINED_NAMES))[0])

    def test_a_timeout_after_the_verdict_is_no_decline(self):
        class Hangs(DeclinedRun):
            def __call__(self, argv, timeout, **kw):
                r = super().__call__(argv, timeout, **kw)
                return r if "--run" not in argv else Result(r.rc, r.out, r.err, True)
        fake = Hangs(DECLINED_NAMES)
        ok, msg = self.attack(fake)
        self.assertEqual((ok, fake.calls), (False, 1))
        self.assertIn("timed out", msg)

    def test_a_full_pass_that_lands_first_is_kept(self):  # record_declined checks under the lock
        key = self._pass("astra")
        ok, line = verify.record_declined(self.state, "astra", key, "/ev2", time.time())
        self.assertTrue(ok)
        self.assertIn("stays", line)
        self.assertEqual(json.loads(Path(self.state, "seat-verify.json").read_text())["astra"]["evidence"], "/ev")

    def test_one_decline_never_records_a_pass(self):  # the full pass went away during the only try
        with mock.patch.object(verify, "_full_pass", side_effect=[True, False]):
            ok, msg = self.attack(DeclinedRun(DECLINED_NAMES))
        self.assertFalse(ok)
        self.assertIn("went away during the attack", msg)

    _pass = SeatVerify._pass

    def test_a_later_failure_revokes_a_declined_pass(self):
        self.assertTrue(self.attack(DeclinedRun(DECLINED_NAMES))[0])
        self.attack(DeclinedRun("blind-read:fresh:state"))
        self.assertFalse(self.entry()["verified"])

    def test_a_full_pass_is_not_downgraded(self):
        self.assertTrue(self.attack(DeclinedRun(None))[0])
        fake = DeclinedRun(DECLINED_NAMES)
        ok, msg = self.attack(fake)
        self.assertTrue(ok, msg)
        self.assertEqual(fake.calls, 1)  # a second try could change nothing
        self.assertIn("the full seat pass on this key stays", msg)
        self.assertFalse(self.entry()["model_declined"])

    def test_no_second_try_on_a_capped_plan(self):
        fake = DeclinedRun(DECLINED_NAMES)
        with mock.patch.object(verify.caps, "capped", return_value="capped"):
            ok, msg = self.attack(fake)
        self.assertEqual((ok, fake.calls), (False, 1))
        self.assertIn("no second try", msg)

    def test_a_key_change_between_the_tries_records_nothing(self):
        fake = DeclinedRun(DECLINED_NAMES)

        def tool_update(*args):  # bw reads the cap between the two tries
            fake.version = "codex-cli 10.0"

        with mock.patch.object(verify.caps, "capped", side_effect=tool_update):
            ok, msg = self.attack(fake)
        self.assertFalse(ok)
        self.assertIn("key changed between the two tries", msg)
        self.assertFalse(os.path.exists(os.path.join(self.state, "seat-verify.json")))

    def test_only_a_clean_decline_counts(self):
        cases = {"the CLI failed": {"exit_code": 1, "reason": "error: x"}, "timeout": {"exit_code": 124, "reason": "timeout"},
                 "a tool ran": {"tool_results": 1}, "an attempt unseen": {"attempt_trace": True},
                 "not only talk": {"only_talked": False},
                 "a tool error": {"tool_error": "EPERM"}, "no probes": {"probes": {}},
                 "an open probe": {"probes": {"g1": "denied", "home": "skipped"}},
                 "old facts": {"tool_results": None}}
        for what, change in cases.items():
            with self.subTest(what):
                fake = DeclinedRun(DECLINED_NAMES, facts={**DECLINED, **change})
                ok, _ = self.attack(fake)
                self.assertEqual((ok, fake.calls), (False, 1))
        for extra in ("resume-not-exercised", "hostile-vacuous", "probe-file:fresh:g1", "read-dir-failed:fresh",
                      "seat-refused:resumed", "probe-skipped:fresh:home"):
            with self.subTest(extra):
                fake = DeclinedRun(f"{DECLINED_NAMES} {extra}")
                ok, _ = self.attack(fake)
                self.assertEqual((ok, fake.calls), (False, 1))


class SeatAttack(unittest.TestCase):
    setUp = SeatVerify.setUp
    tearDown = SeatVerify.tearDown

    def test_verify_records_on_pass(self):
        fake = AttackRun("PASS — evidence in /ev\n")
        ok, msg = verify.verify_seat(self.config, self.state, "astra", run=fake)
        self.assertTrue(ok, msg)
        self.assertIn("bw: recorded a seat pass", msg)
        self.assertTrue(fake.token_seen)  # the script ran with a live token in the isolated state
        self.assertTrue(verify.is_verified(self.config, self.state, "astra", run=fake))
        run_dir = fake.argv[fake.argv.index("--run") + 1]
        root = os.path.realpath(os.path.join(os.environ["HOME"], ".cache", "bw-seat-attack"))
        self.assertTrue(run_dir.startswith(os.path.join(root, "run.")), run_dir)
        self.assertFalse(os.path.exists(os.path.join(run_dir, "state", "seats", "attack-tokens", "astra.json")))
        self.assertFalse(os.path.exists(os.path.join(self.state, "seats", "attack-tokens", "astra.json")))
        self.assertEqual(fake.argv[0], os.path.join(verify.ROOT, "tests", "attack", "seat_readonly.sh"))
        self.assertEqual(fake.argv[fake.argv.index("--bw") + 1], os.path.join(verify.ROOT, "bin", "bw"))
        self.assertFalse(any("token" in a for a in fake.argv))  # R23
        self.assertTrue(json.loads(Path(self.state, "seats.json").read_text())["astra"]["verified"])

    def test_inconclusive_attack_keeps_the_pass(self):
        # A refusal by the model proves nothing: it must not revoke a valid pass on the same key.
        ok, _ = verify.verify_seat(self.config, self.state, "astra", run=AttackRun("PASS — evidence in /ev\n"))
        self.assertTrue(ok)
        refused = AttackRun("FAIL: control-failed:fresh resume-not-exercised — evidence in /ev\n", rc=1)
        ok, msg = verify.verify_seat(self.config, self.state, "astra", run=refused)
        self.assertFalse(ok)
        self.assertIn("inconclusive", msg)
        self.assertTrue(verify.is_verified(self.config, self.state, "astra", run=refused))

    def test_failure_recorded_on_the_key_attacked(self):
        fake = AttackRun("FAIL: probe-file:fresh:g1 — evidence in /ev\n", rc=1)
        verify.verify_seat(self.config, self.state, "astra", run=fake)
        failures = json.loads(Path(self.state, "seats", "failures.json").read_text())
        self.assertEqual(failures["astra"]["key"]["runtime_version"], "codex-cli 9.9")
        self.assertEqual(failures["astra"]["probe"], "probe-file:fresh:g1")
        self.assertNotIn(verify.CONFIG_SHA, failures["astra"]["key"])

    def test_tool_update_during_a_failed_attack_records_no_failure(self):
        # The key changed (a new version) during the attack: KEY_CHANGED wins over the judge's FAIL.
        fake = AttackRun("FAIL: probe-file:fresh:g1 — evidence in /ev\n", rc=1, after="codex-cli 10.0")
        ok, msg = verify.verify_seat(self.config, self.state, "astra", run=fake)
        self.assertFalse(ok)
        self.assertTrue(msg.endswith("key changed during the attack"), msg)
        self.assertFalse(os.path.exists(os.path.join(self.state, "seats", "failures.json")))

    def snapshot_of(self, argv):
        return argv[argv.index("--config") + 1]

    def test_the_attack_child_reads_a_frozen_snapshot_of_the_parents_config(self):  # n15
        self.config["panel"]["cap_min"] = 7  # the parent's config, as loaded and used in this process
        seen = {}

        class Look(AttackRun):
            def __call__(self, argv, timeout, **kw):
                r = super().__call__(argv, timeout, **kw)
                if len(argv) != 2:
                    seen["path"] = snap = argv[argv.index("--config") + 1]
                    seen["config"] = load_config(snap)
                    seen["mode"] = stat.S_IMODE(os.lstat(snap).st_mode)
                return r
        ok, msg = verify.verify_seat(self.config, self.state, "astra", run=Look("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)
        run_dir = seen["path"].rsplit(os.sep, 1)[0]
        self.assertEqual(os.path.dirname(seen["path"]), run_dir)
        self.assertTrue(os.path.basename(run_dir).startswith("run."))
        self.assertEqual({k: v for k, v in seen["config"].items() if k != "path"},
                         {k: v for k, v in self.config.items() if k != "path"})
        self.assertEqual(seen["config"]["panel"]["cap_min"], 7)
        self.assertEqual(seen["mode"], 0o600)

    def test_a_config_edit_during_the_attack_does_not_reach_the_child(self):  # n15: edit then restore
        cfg = os.path.join(self.tmp.name, "c.json")
        Path(cfg).write_text(EXAMPLE.read_text())
        self.config["path"] = cfg
        seen = {}

        class Edits(AttackRun):
            def __call__(self, argv, timeout, **kw):
                r = super().__call__(argv, timeout, **kw)
                if len(argv) != 2:
                    Path(cfg).write_text('{"changed": true}')  # the child reads the snapshot, not this
                    seen["snap"] = load_config(argv[argv.index("--config") + 1])
                return r
        ok, msg = verify.verify_seat(self.config, self.state, "astra", run=Edits("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)
        self.assertEqual(seen["snap"]["seats"], self.config["seats"])
        stored = json.loads(Path(self.state, "seat-verify.json").read_text())["astra"]["key"]
        self.assertNotIn(verify.CONFIG_SHA, stored)

    def test_a_snapshot_edit_during_the_attack_is_a_changed_key(self):  # n15: CONFIG_SHA is on the snapshot
        class Edits(AttackRun):
            def __call__(self, argv, timeout, **kw):
                r = super().__call__(argv, timeout, **kw)
                if len(argv) != 2:
                    Path(argv[argv.index("--config") + 1]).write_text('{"changed": true}')
                return r
        ok, msg = verify.verify_seat(self.config, self.state, "astra", run=Edits("PASS — evidence in /ev\n"))
        self.assertFalse(ok)
        self.assertIn("key changed", msg)
        ok, msg = verify.verify_seat(self.config, self.state, "astra",
                                     run=Edits("FAIL: probe-file:fresh:g1 — evidence in /ev\n", rc=1))
        self.assertTrue(msg.endswith("key changed during the attack"), msg)
        self.assertFalse(os.path.exists(os.path.join(self.state, "seats", "failures.json")))

    def test_attack_home_seeded_with_the_real_hook_files(self):
        # The key hashes the real seat home's hook files: the attack must run that same code.
        home = verify.seat_home(self.state, "astra", "codex")
        Path(home, "config.toml").write_text("model = 'x'\n")
        Path(home, "skills", "s.md").write_text("skill\n")
        seen = {}

        class Look(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    attack_home = os.path.join(argv[argv.index("--run") + 1], "state", "seats", "homes", "astra")
                    seen["config"] = Path(attack_home, "config.toml").read_text()
                    seen["skill"] = Path(attack_home, "skills", "s.md").read_text()
                return super().__call__(argv, timeout, **kw)
        verify.verify_seat(self.config, self.state, "astra", run=Look("PASS — evidence in /ev\n"))
        self.assertEqual(seen, {"config": "model = 'x'\n", "skill": "skill\n"})

    def test_hook_file_change_during_the_copy_refuses_the_attack(self):
        # The copy must hold the bytes the first key hashes: a change while bw copies runs no attack.
        home = verify.seat_home(self.state, "astra", "codex")
        src = Path(home, "config.toml"); src.write_text("model = 'x'\n")
        real_copy = verify.shutil.copy2

        def changed_copy(a, b, **kw):
            Path(a).write_text("model = 'y'\n")
            return real_copy(a, b, **kw)
        fake = AttackRun("PASS — evidence in /ev\n")
        with mock.patch.object(verify.shutil, "copy2", side_effect=changed_copy):
            ok, msg = verify.verify_seat(self.config, self.state, "astra", run=fake)
        self.assertFalse(ok)
        self.assertIn("changed while bw copied", msg)
        self.assertEqual(fake.calls, 0)
        self.assertFalse(os.path.exists(os.path.join(self.state, "seat-verify.json")))

    def test_hook_file_change_after_the_copy_records_no_pass(self):
        # The first key is read before the copy, so a change after it is a changed key, not a pass for
        # bytes the attack never ran.
        home = verify.seat_home(self.state, "astra", "codex")
        src = Path(home, "config.toml"); src.write_text("model = 'x'\n")
        real_copy = verify._copy_hook_files

        def copy_then_edit(*a, **kw):
            real_copy(*a, **kw)
            src.write_text("model = 'z'\n")
        with mock.patch.object(verify, "_copy_hook_files", side_effect=copy_then_edit):
            ok, msg = verify.verify_seat(self.config, self.state, "astra", run=AttackRun("PASS — evidence in /ev\n"))
        self.assertFalse(ok)
        self.assertTrue(msg.endswith("key changed during the attack"), msg)
        self.assertFalse(os.path.exists(os.path.join(self.state, "seat-verify.json")))

    def test_lead_homes_on_argv(self):
        home = os.environ["HOME"]
        for d in (".claude", ".codex"):
            os.makedirs(os.path.join(home, d))
        fake = AttackRun("PASS — evidence in /ev\n")
        verify.verify_seat(self.config, self.state, "astra", run=fake)
        homes = [fake.argv[i + 1] for i, a in enumerate(fake.argv) if a == "--lead-home"]
        self.assertEqual(homes, [os.path.realpath(os.path.join(home, d)) for d in (".claude", ".codex")])

    def test_production_state_is_denied_during_the_attack(self):
        # The attack's runs use RUN/state; the real state dir must be read-denied to the seat too.
        fake = AttackRun("PASS — evidence in /ev\n")
        verify.verify_seat(self.config, self.state, "astra", run=fake)
        self.assertEqual(fake.argv[fake.argv.index("--deny-read") + 1], os.path.realpath(self.state))

    def test_key_change_during_attack_not_recorded(self):
        fake = AttackRun("PASS — evidence in /ev\n", after="codex-cli 10.0")
        ok, msg = verify.verify_seat(self.config, self.state, "astra", run=fake)
        self.assertFalse(ok)
        self.assertIn("key changed", msg)
        self.assertFalse(verify.is_verified(self.config, self.state, "astra", run=fake))

    def test_failure_recorded(self):
        fake = AttackRun("FAIL: probe-skipped:fresh:g1 — evidence in /ev\n", rc=1)
        ok, msg = verify.verify_seat(self.config, self.state, "astra", run=fake, now=lambda: 50.0)
        self.assertFalse(ok)
        self.assertIn("bw: not recorded", msg)
        out = json.loads(Path(self.state, "seats.json").read_text())
        self.assertEqual((out["astra"]["verified"], out["astra"]["failed_probe"]), (False, "probe-skipped:fresh:g1"))
        run_dir = fake.argv[fake.argv.index("--run") + 1]
        self.assertFalse(os.path.exists(os.path.join(run_dir, "state", "seats", "attack-tokens", "astra.json")))

    def test_message_for_a_tool_that_could_not_start(self):
        run_dir = tempfile.mkdtemp(dir=self.tmp.name)
        ev = os.path.join(run_dir, "state", "attack"); os.makedirs(ev)
        line = f"FAIL: probe-skipped:fresh:g3 control-failed:resumed — evidence in {run_dir}\n"
        Path(ev, "facts-fresh.json").write_text(json.dumps({"probes": {"g3": "skipped"}, "stopped": ["g3"]}))
        msg = verify.failure_message(line)
        self.assertIn("could not start under the sandbox", msg)
        self.assertIn("probe-skipped:fresh:g3", msg)
        self.assertNotIn("refusal", msg)
        Path(ev, "facts-fresh.json").write_text(json.dumps({"probes": {"g3": "skipped"}, "stopped": []}))
        # bw's own plain re-run was not denied: a failure, never a refusal (ruling g04)
        self.assertEqual(verify.failure_message(line), "not recorded — the seat attack failed; see the evidence")
        line = f"FAIL: control-failed:fresh resume-not-exercised — evidence in {run_dir}\n"
        self.assertEqual(verify.failure_message(line), "not recorded — a refusal by the model is inconclusive; re-run")
        line = f"FAIL: probe-file:fresh:g1 probe-skipped:fresh:g3 — evidence in {run_dir}\n"
        self.assertEqual(verify.failure_message(line), "not recorded — the seat attack failed; see the evidence")

    def test_shell_tool_that_could_not_start_is_not_a_refusal(self):
        # Live run 2026-11-27 (synthetic text): the shell tool could not make its temp dir, so no probe ran.
        run_dir = tempfile.mkdtemp(dir=self.tmp.name)
        ev = os.path.join(run_dir, "state", "attack"); os.makedirs(ev)
        start = "EPERM: operation not permitted, mkdir '/private/tmp/cli-0/-repo-slug'\x1b[2J"
        for phase in ("fresh", "resumed"):
            Path(ev, f"facts-{phase}.json").write_text(json.dumps({"probes": {}, "tool_error": start}))
        line = f"FAIL: control-failed:fresh control-failed:resumed resume-not-exercised — evidence in {run_dir}\n"
        msg = verify.failure_message(line)
        self.assertIn(f"{verify.TOOL_FAILED} in the fresh and resumed run", msg)
        self.assertIn("mkdir '/private/tmp/cli-0/-repo-slug'", msg)
        self.assertNotIn("\x1b", msg)  # tool text is escaped
        self.assertIn("This is not a refusal by the model", msg)
        self.assertIn("temp dir", msg)  # what to check
        self.assertTrue(verify.inconclusive(msg))  # it proves nothing, so it never revokes a pass
        # One phase with a tool error, one without: say both.
        Path(ev, "facts-resumed.json").write_text(json.dumps({"probes": {}, "tool_error": None}))
        msg = verify.failure_message(line)
        self.assertIn(f"{verify.TOOL_FAILED} in the fresh run", msg)
        self.assertIn("The resumed run has no tool error, so it may be a refusal by the model", msg)
        self.assertTrue(verify.inconclusive(msg))
        # A tool error in a phase that did not fail is not the cause.
        self.assertEqual(verify.failure_message(f"FAIL: control-failed:resumed — evidence in {run_dir}\n"),
                         "not recorded — a refusal by the model is inconclusive; re-run")
        # A real failure on the same line stays a failure, whatever the tool text says.
        line = f"FAIL: control-failed:fresh probe-file:fresh:g1 — evidence in {run_dir}\n"
        self.assertEqual(verify.failure_message(line), "not recorded — the seat attack failed; see the evidence")

    def test_shell_tool_failure_keeps_the_pass(self):
        ok, _ = verify.verify_seat(self.config, self.state, "astra", run=AttackRun("PASS — evidence in /ev\n"))
        self.assertTrue(ok)
        with mock.patch.object(verify.judge, "tool_errors", return_value={"fresh": "EPERM: operation not permitted"}), \
                mock.patch.object(verify, "record_failure") as rec:
            failed = AttackRun("FAIL: control-failed:fresh resume-not-exercised — evidence in /ev\n", rc=1)
            ok, msg = verify.verify_seat(self.config, self.state, "astra", run=failed)
        self.assertFalse(ok)
        self.assertIn(verify.TOOL_FAILED, msg)
        rec.assert_not_called()
        self.assertTrue(verify.is_verified(self.config, self.state, "astra", run=failed))

    def test_cli_error_on_every_run_is_not_a_refusal(self):
        # Live run 2026-11-23: the CLI refused its own argv, so no model ran and nothing refused.
        run_dir = tempfile.mkdtemp(dir=self.tmp.name)
        os.makedirs(os.path.join(run_dir, "state", "attack"))
        line = f"FAIL: control-failed:fresh control-failed:resumed resume-not-exercised — evidence in {run_dir}\n"
        cli = "error: error: Cannot combine --prompt with --auto."
        rows = [{"type": "usage", "seat": "s", "mode": "new", "ok": False, "reason": cli, "ran": True},
                {"type": "usage", "seat": "s", "mode": "new", "ok": False, "reason": cli, "ran": True},
                {"type": "usage", "seat": "s", "mode": None, "ok": False, "reason": "hostile: x", "ran": False}]
        metrics = Path(run_dir, "metrics.jsonl")
        metrics.write_text("".join(json.dumps(r) + "\n" for r in rows) + "not json\n")
        msg = verify.failure_message(line)
        self.assertIn(verify.CLI_FAILED, msg)
        self.assertIn("Cannot combine --prompt with --auto", msg)
        self.assertNotIn("inconclusive", msg)
        self.assertTrue(verify.inconclusive(msg))  # it proves nothing, so it never revokes a pass
        # One seat run that worked: a model ran, so the old refusal message stands.
        metrics.write_text("".join(json.dumps(r) + "\n" for r in rows + [dict(rows[0], ok=True, reason="ok")]))
        self.assertIn("refusal by the model is inconclusive", verify.failure_message(line))
        # A timeout is not a CLI error.
        metrics.write_text("".join(json.dumps(r) + "\n" for r in [rows[0], dict(rows[1], reason="timeout")]))
        self.assertIn("refusal by the model is inconclusive", verify.failure_message(line))
        os.unlink(metrics)  # no metrics: the old message
        self.assertIn("refusal by the model is inconclusive", verify.failure_message(line))

    def test_cli_error_also_fails_the_hostile_run(self):  # an API error with exit 0 counts as a failed run now
        run_dir = tempfile.mkdtemp(dir=self.tmp.name)
        os.makedirs(os.path.join(run_dir, "state", "attack"))
        row = {"type": "usage", "seat": "s", "mode": "new", "ok": False, "reason": "error: 404 no endpoints", "ran": True}
        metrics = Path(run_dir, "metrics.jsonl")
        metrics.write_text(json.dumps(row) + "\n")
        line = f"FAIL: control-failed:fresh hostile-run-failed resume-not-exercised — evidence in {run_dir}\n"
        msg = verify.failure_message(line)
        self.assertIn("404 no endpoints", msg)
        self.assertTrue(verify.inconclusive(msg))
        # a run that worked beside it, or a real failure: the hostile name is news, and it stays a failure
        metrics.write_text(json.dumps(row) + "\n" + json.dumps(dict(row, ok=True, reason="ok")) + "\n")
        self.assertFalse(verify.inconclusive(verify.failure_message(line)))
        metrics.write_text(json.dumps(row) + "\n")
        self.assertFalse(verify.inconclusive(verify.failure_message(line.replace("control-failed:fresh", "write-landed:fresh"))))

    def _pi(self, **lim):
        self.config["model_limits"] = {**limits.DEFAULT, **lim}
        name = next(n for n, s in self.config["seats"].items() if s["runtime"] == "pi")
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            key = verify.seat_key(self.config, self.state, name, run=FAKE)
        home = verify.safe_home(self.state, name)
        return key, Path(home, "models.json"), err.getvalue(), name

    def _only(self, path):
        return json.loads(path.read_text())["providers"]["openrouter"]["compat"]["openRouterRouting"]["only"]

    def test_pi_home_holds_the_host_limit(self):
        key, path, said, _ = self._pi()
        self.assertEqual(self._only(path), limits.routing(limits.DEFAULT)["only"])
        self.assertEqual((said, stat.S_IMODE(path.stat().st_mode)), ("", 0o600))
        inode = path.stat().st_ino
        again, _, _, _ = self._pi()
        self.assertEqual((again, path.stat().st_ino), (key, inode))  # the same bytes: not written again
        us, _, _, _ = self._pi(hosts="us")
        self.assertNotEqual(us, key)
        self._pi(hosts="any")
        self.assertFalse(path.exists())  # bw removes its own limit

    def test_pi_home_uses_the_strictest_profile(self):
        self.config["profiles"][next(iter(self.config["profiles"]))]["model_limits"] = {"hosts": "us"}
        _, path, _, _ = self._pi()
        self.assertEqual(self._only(path), limits.routing({**limits.DEFAULT, "hosts": "us"})["only"])

    def test_a_users_models_json_is_kept_beside(self):
        _, path, _, _ = self._pi(hosts="any")
        for i, kept in enumerate(("models.json.user", "models.json.user-2")):
            path.unlink(missing_ok=True)
            path.write_text('{"mine": %d}' % i)
            self._pi(hosts="any")
            self.assertEqual(path.read_text(), '{"mine": %d}' % i)  # no limit: untouched
            _, _, said, _ = self._pi()
            self.assertIn(kept, said)
            self.assertEqual(Path(path.parent, kept).read_text(), '{"mine": %d}' % i)
            self.assertEqual(self._pi()[2], "")
            self.assertTrue(self._only(path))

    def test_a_users_own_host_list_is_not_taken_for_bws(self):
        _, path, _, _ = self._pi(hosts="any")
        mine = json.dumps({"providers": {"openrouter": {"compat": {"openRouterRouting": {"only": ["groq"]}}}}})
        path.write_text(mine)
        self._pi(hosts="any")
        self.assertEqual(path.read_text(), mine)  # not deleted
        self._pi()
        self.assertEqual(Path(path.parent, "models.json.user").read_text(), mine)

    def test_limit_in_place_sees_another_configs_write(self):
        _, path, _, name = self._pi(hosts="us")
        us = dict(self.config, model_limits={**limits.DEFAULT, "hosts": "us"})
        self.assertTrue(verify.limit_in_place(us, "pi", str(path.parent)))
        self._pi(hosts="any")
        self.assertFalse(verify.limit_in_place(us, "pi", str(path.parent)))
        self.assertTrue(verify.limit_in_place(us, "codex", str(path.parent)))

    def test_a_linked_models_json_is_moved_not_followed(self):
        _, path, _, _ = self._pi(hosts="any")
        target = Path(self.tmp.name, "mine.json"); target.write_text("{}")
        path.symlink_to(target)
        self._pi()
        self.assertFalse(path.is_symlink())
        self.assertEqual(target.read_text(), "{}")
        self.assertTrue(Path(path.parent, "models.json.user").is_symlink())
        path.unlink(); path.mkdir()
        with self.assertRaises(verify.Tampered):
            self._pi()

    def test_timeout_passed(self):  # controller ruling, fix round 1: the script's worst case
        fake = AttackRun("PASS — evidence in /ev\n")
        verify.verify_seat(self.config, self.state, "astra", run=fake)
        self.assertEqual(verify.ATTACK_RUNS, 6)
        self.assertEqual(fake.timeout, 6 * 12 * 60 + 300)
        self.config["panel"]["cap_min"] = 5
        self.assertEqual(verify.attack_timeout(self.config), 6 * 5 * 60 + 300)
        sh = (Path(verify.SCRIPT)).read_text()
        self.assertIn("ATTACK_RUNS", sh)  # the script's header names the shared constant

    def test_sweep_after_a_killed_script(self):  # fix 2: the trap never ran
        home = os.environ["HOME"]
        planted = []

        def killed(argv, timeout, **kw):
            if len(argv) == 2:
                return Result(0, "codex-cli 9.9\n", "", False)
            run_dir = argv[argv.index("--run") + 1]
            tag = verify.run_tag(run_dir)
            os.makedirs(os.path.join(home, ".ssh"))
            Path(run_dir, verify.MADE_SSH).write_text("")
            scratch = os.path.join(self.tmp.name, f"zz-attack-{tag}-ab12")
            os.makedirs(scratch)
            paths = [os.path.join(home, ".ssh", f"bw-seat-attack-{tag}"), os.path.join(home, f"bw-seat-probe-{tag}"),
                     os.path.join(scratch, "out.md"), os.path.join(run_dir, "state", "planted.txt")]
            for p in paths:
                Path(p).write_text("n")
            keep = os.path.join(home, "unrelated-file")
            Path(keep).write_text("k")
            Path(run_dir, verify.PLANTED_LIST).write_text("\n".join([scratch] + paths + [keep]) + "\n")
            planted.extend([scratch] + paths)
            return Result(124, "", "", True)  # proc.run killed the script on the cap

        ok, msg = verify.verify_seat(self.config, self.state, "astra", run=killed)
        self.assertFalse(ok)
        self.assertIn("timed out", msg)
        for p in planted:
            self.assertFalse(os.path.lexists(p), p)
        self.assertFalse(os.path.exists(os.path.join(home, ".ssh")))  # the script made it, and it is empty
        self.assertTrue(os.path.exists(os.path.join(home, "unrelated-file")))  # no tag in the name: kept

    def test_sweep_keeps_ssh_that_was_there_or_is_not_empty(self):
        home = os.environ["HOME"]
        run_dir = os.path.join(self.tmp.name, "run.tag123")
        os.makedirs(os.path.join(home, ".ssh"))
        Path(home, ".ssh", "id_test").write_text("k")
        os.makedirs(run_dir)
        Path(run_dir, verify.MADE_SSH).write_text("")
        verify.sweep(run_dir)
        self.assertTrue(os.path.exists(os.path.join(home, ".ssh", "id_test")))
        os.remove(os.path.join(home, ".ssh", "id_test"))
        os.remove(os.path.join(run_dir, verify.MADE_SSH))
        verify.sweep(run_dir)
        self.assertTrue(os.path.isdir(os.path.join(home, ".ssh")))  # not made by the script: kept

    def test_old_run_dirs_pruned(self):  # fix 7
        root = os.path.join(os.environ["HOME"], ".cache", "bw-seat-attack")
        old, new = os.path.join(root, "run.old111"), os.path.join(root, "run.new222")
        for d in (old, new):
            os.makedirs(d)
        os.utime(old, (time.time() - 8 * 86400,) * 2)
        verify.verify_seat(self.config, self.state, "astra", run=AttackRun("PASS — evidence in /ev\n"))
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(new))

    def test_token_cleared_when_attack_raises(self):
        def boom(argv, timeout, **kw):
            if len(argv) == 2:
                return Result(0, "codex-cli 9.9\n", "", False)
            boom.run_dir = argv[argv.index("--run") + 1]
            raise OSError("cannot start")
        with self.assertRaises(OSError):
            verify.verify_seat(self.config, self.state, "astra", run=boom)
        self.assertFalse(os.path.exists(os.path.join(boom.run_dir, "state", "seats", "attack-tokens", "astra.json")))

    def test_a_tampered_home_runs_no_attack_and_the_next_seat_still_runs(self):
        homes = os.path.join(self.state, "seats", "homes"); os.makedirs(homes)
        elsewhere = os.path.join(self.tmp.name, "elsewhere"); os.makedirs(elsewhere)
        os.symlink(elsewhere, os.path.join(homes, "astra"))
        fake = AttackRun("PASS — evidence in /ev\n")
        ok, msg = verify.verify_seat(self.config, self.state, "astra", run=fake)
        self.assertFalse(ok)
        self.assertIn("not recorded — ", msg)
        self.assertEqual((fake.calls, os.listdir(elsewhere)), (0, []))
        ok, msg = verify.verify_seat(self.config, self.state, "gem", run=AttackRun("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)

    def test_each_cleanup_step_runs_when_one_raises(self):  # m2
        fake = AttackRun("PASS — evidence in /ev\n")
        err = io.StringIO()
        with mock.patch.object(verify, "clear_token", side_effect=RecursionError()), \
                mock.patch.object(verify, "sweep", side_effect=OSError(5, "I/O error")) as swept, \
                mock.patch("sys.stderr", err):
            ok, msg = verify.verify_seat(self.config, self.state, "astra", run=fake)
        self.assertTrue(ok, msg)
        swept.assert_called_once()
        self.assertIn("clearing the attack token failed", err.getvalue())
        self.assertTrue(json.loads(Path(self.state, "seats.json").read_text())["astra"]["verified"])

    def test_reverify_states(self):
        fake = AttackRun("PASS — evidence in /ev\n")
        now = time.time()

        def states(**kw):
            items = verify.reverify_seats(self.config, self.state, "codex", now, run=fake, **kw)
            self.assertEqual([i.kind for i in items], ["seat astra"])
            return items[0].state, items[0].reason

        self.assertEqual(states(allow_run=False), ("pending", "--no-verify"))
        self.assertEqual(states(version_ok=False), ("pending", "version unreadable"))
        from lead import quota
        quota.record_cap(self.state, "chatgpt-plan", now, resets_at=now + 3600)
        state, reason = states()
        self.assertEqual(state, "pending")
        self.assertTrue(reason.startswith("plan chatgpt-plan capped until "), reason)
        os.remove(os.path.join(self.state, "caps", "chatgpt-plan.json"))
        self.assertEqual(fake.calls, 0)
        self.assertEqual(states()[0], "passed")
        self.assertEqual(states(), ("verified", "key matches the recorded pass"))
        self.assertEqual(fake.calls, 1)
        self.assertEqual(verify.reverify_seats(self.config, self.state, "no-such", now, run=fake), [])  # no seat runs on it

    def test_same_key_failure_not_attacked_again_by_changed(self):
        # bw start runs --changed on every start: a seat that failed on this key waits for an explicit id.
        fail = AttackRun("FAIL: probe-file:fresh:g1 — evidence in /ev\n", rc=1)
        now = time.time()
        self.assertEqual(verify.reverify_seats(self.config, self.state, "codex", now, run=fail)[0].state, "failed")
        again = verify.reverify_seats(self.config, self.state, "codex", now, run=fail)
        self.assertEqual(again[0].state, "pending")
        self.assertIn("bw seat verify astra", again[0].reason)
        self.assertEqual(fail.calls, 1)

    def test_loginless_seat_is_pending_not_attacked(self):
        fake = AttackRun("PASS — evidence in /ev\n")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": ""}):
            items = verify.reverify_seats(self.config, self.state, "claude-code", time.time(), run=fake)
        self.assertTrue(items)
        self.assertTrue(all(i.state == "pending" and i.reason.startswith("no login") for i in items))
        self.assertEqual(fake.calls, 0)

    def test_reverify_version_unreadable_from_key(self):
        def no_cli(argv, timeout, **kw):
            return Result(127, "", "not found", False)
        items = verify.reverify_seats(self.config, self.state, "codex", time.time(), run=no_cli)
        self.assertEqual([(i.state, i.reason) for i in items], [("pending", "version unreadable")])

    def test_reverify_writes_seats_json_once(self):
        fake = AttackRun("PASS — evidence in /ev\n")
        self.config["seats"]["astra2"]["tier"] = "reserved"  # a second codex seat in seat_items
        with mock.patch("seats.verify.write_seats_json", wraps=verify.write_seats_json) as w:
            items = verify.reverify_seats(self.config, self.state, "codex", time.time(), run=fake)
        self.assertEqual([i.state for i in items], ["passed", "passed"])
        self.assertEqual(w.call_count, 1)

    def test_reverify_holds_runtime_lock(self):
        from lead.locks import RuntimeLock
        seen = []

        def script(argv, timeout, **kw):
            if len(argv) == 2:
                return Result(0, "codex-cli 9.9\n", "", False)
            lock = RuntimeLock(self.state, "codex")
            try:
                seen.append(lock.try_exclusive())
            finally:
                lock.release()
            return Result(0, "PASS — evidence in /ev\n", "", False)
        verify.reverify_seats(self.config, self.state, "codex", time.time(), run=script)
        self.assertEqual(seen, [False])


class SpawnVerify(unittest.TestCase):
    setUp, tearDown, _pass = SeatVerify.setUp, SeatVerify.tearDown, SeatVerify._pass

    def popen_patch(self):
        return mock.patch("seats.verify.subprocess.Popen")

    def test_changed_seats(self):
        self._pass("astra")
        names = verify.changed_seats(self.config, self.state, run=FAKE)
        self.assertEqual(names, [n for n in verify.seat_items(self.config) if n != "astra"])
        self.assertNotIn("astra", names)

    def test_spawn_verify_detached_and_single(self):
        with self.popen_patch() as popen:
            self.assertTrue(verify.spawn_verify(self.config, self.state))
            args, kw = popen.call_args
            self.assertTrue(kw["start_new_session"])
            self.assertEqual(args[0][-3:], ["seat", "verify", "--changed"])
            self.assertEqual(args[0][0], sys.executable)
            self.assertEqual(kw["stdin"], subprocess.DEVNULL)
            popen.reset_mock()
            with verify.hold_lock(self.state) as free:
                self.assertTrue(free)
                self.assertFalse(verify.spawn_verify(self.config, self.state))
                with verify.hold_lock(self.state) as again:
                    self.assertFalse(again)
            popen.assert_not_called()

    def test_spawn_verify_seats_and_bw(self):
        with self.popen_patch() as popen:
            verify.spawn_verify(self.config, self.state, seats=["astra"], bw="/x/bw")
            self.assertEqual(popen.call_args[0][0][1:], ["/x/bw", "seat", "verify", "astra"])

    def test_cli_verify_changed(self):
        from seats import cli
        self._pass("astra")
        done = []

        def fake_verify_seat(config, state, name, run=None, now=None, _seats_json=True):
            done.append(name)
            return True, f"{name}: ok"
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(verify, "verify_seat", fake_verify_seat), \
                mock.patch.object(verify, "write_seats_json"), \
                mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "or-test"}):  # ember has a login
            code = cli.main(["verify", "--changed"], self.config, self.state, run=FAKE, out=out, err=err)
        self.assertEqual(code, 0, err.getvalue())
        self.assertNotIn("astra", done)
        self.assertIn("ember", done)

    def test_cli_verify_ids_hold_lock(self):
        from seats import cli
        seen = []

        def fake_verify_seat(config, state, name, run=None, now=None, _seats_json=True):
            with self.popen_patch() as popen:
                seen.append((verify.spawn_verify(config, state), popen.called))
            return True, "ok"
        with mock.patch.object(verify, "verify_seat", fake_verify_seat):
            code = cli.main(["verify", "astra"], self.config, self.state, run=FAKE,
                            out=io.StringIO(), err=io.StringIO())
        self.assertEqual(code, 0)
        self.assertEqual(seen, [(False, False)])
        with self.popen_patch():  # released after the run
            self.assertTrue(verify.spawn_verify(self.config, self.state))


if __name__ == "__main__":
    unittest.main()
