import contextlib, copy, io, json, os, stat, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lead import containment  # noqa: E402
from lead.paths import load_config  # noqa: E402
from lead.proc import Result  # noqa: E402
from seats import cli as seat_cli, verify  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_seat_login as tsl  # noqa: E402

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
        self.assertEqual(verify.seat_items(c), ["astra", "flash", "opus", "fable", "gem"])  # kimi disabled; fable reserved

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
        self.assertEqual(sorted(k["seat_code_sha"]), ["judge.py", "kimiconf.py", "login.py", "readdirs.py", "run.py", "seed.py", "verify.py"])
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
        out = verify.write_seats_json(self.config, self.state, run=FAKE)
        self.assertNotIn("kimi", out)
        self.assertEqual(list(out), ["astra", "flash", "opus", "fable", "gem", "astra2"])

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


KIMI_SOURCE = Path(__file__).resolve().parent / "fixtures" / "kimi" / "config.toml"
KIMI_MODEL = "kimi-code/fixture-pro"


class KimiSeed(unittest.TestCase):
    """The seat key hashes the config bw generates for kimi; a config error is a key value."""

    def setUp(self):
        SeatVerify.setUp(self)
        self.cred = tsl.make_login(self.state)  # the seat's own login (bw seat login)
        self.src = os.path.join(self.state, "seats", "logins", "kimi", "config.toml")
        self.config["seats"]["kimi"].update(enabled=True, model=KIMI_MODEL)

    tearDown = SeatVerify.tearDown

    def key(self):
        return verify.seat_key(self.config, self.state, "kimi", run=FAKE)

    def test_seed_is_the_sha_of_the_generated_text(self):
        import hashlib
        text = verify.adapters.kimiconf.seat_config(KIMI_SOURCE.read_text(), KIMI_MODEL)
        self.assertEqual(self.key()["seed"], {"config.toml": hashlib.sha256(text.encode("utf-8")).hexdigest()})

    def test_other_runtimes_seed_nothing(self):
        self.assertEqual(verify.seat_key(self.config, self.state, "astra", run=FAKE)["seed"], {})

    def test_comment_edit_keeps_the_key(self):
        k1 = self.key()
        Path(self.src).write_text("# an edited comment\n" + KIMI_SOURCE.read_text())
        self.assertEqual(self.key(), k1)

    def test_model_value_change_changes_the_key(self):
        k1 = self.key()
        Path(self.src).write_text(KIMI_SOURCE.read_text().replace('model = "fixture-pro"', 'model = "fixture-pro-2"'))
        self.assertNotEqual(self.key()["seed"], k1["seed"])

    def test_missing_source_is_a_value(self):
        os.unlink(self.src)
        self.assertEqual(self.key()["seed"], "error: no seat login")

    def test_given_seed_is_used_and_source_not_read(self):
        with mock.patch.object(verify, "seed_texts", side_effect=AssertionError("read")):
            k = verify.seat_key(self.config, self.state, "kimi", run=FAKE, seed=({"config.toml": "x"}, None))
            self.assertEqual(k["seed"], {"config.toml": verify._sha_text("x")})
            k = verify.seat_key(self.config, self.state, "kimi", run=FAKE, seed=({}, "bad"))
            self.assertEqual(k["seed"], "error: bad")

    def test_seed_texts(self):
        files, err = verify.seed_texts(self.config, "kimi", self.state)
        self.assertEqual((list(files), err), (["config.toml"], None))
        os.unlink(self.src)
        self.assertEqual(verify.seed_texts(self.config, "kimi", self.state), ({}, "no seat login"))
        self.assertEqual(verify.seed_texts(self.config, "astra", self.state), ({}, None))

    def test_seed_name_not_in_hook_files(self):  # R3
        home = verify.seat_home(self.state, "kimi")
        hooks = self.key()["hook_files"]
        self.assertNotIn(os.path.join(home, "config.toml"), hooks)
        self.assertIn(os.path.join(home, "mcp.json"), hooks)
        os.unlink(self.src)  # dropped whether or not parsing worked
        self.assertNotIn(os.path.join(home, "config.toml"), self.key()["hook_files"])

    def test_codex_keeps_its_config_in_hook_files(self):
        home = verify.seat_home(self.state, "astra")
        self.assertIn(os.path.join(home, "config.toml"),
                      verify.seat_key(self.config, self.state, "astra", run=FAKE)["hook_files"])

    def test_fifo_at_the_seed_name_does_not_block(self):  # R3: never opened
        fifo = os.path.join(verify.seat_home(self.state, "kimi", "kimi"), "config.toml")
        os.mkfifo(fifo)

        def unblock():  # a blocked reader returns once a writer opens
            try:
                os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
            except OSError:
                pass
        self.addCleanup(unblock)
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("key", self.key()), daemon=True)
        t.start()
        t.join(10)
        self.assertFalse(t.is_alive(), "seat_key opened the FIFO")
        self.assertIn("seed", out["key"])

    def test_broken_source_in_seats_json(self):
        self._break_source()
        out = verify.write_seats_json(self.config, self.state, run=FAKE)
        self.assertFalse(out["kimi"]["verified"])
        self.assertTrue(out["kimi"]["failed_probe"].startswith("kimi config: "), out["kimi"]["failed_probe"])
        self.assertNotEqual(out["kimi"]["failed_probe"], verify.TAMPERED)
        for seat in ("astra", "opus", "gem"):
            self.assertIn(seat, out)

    def _break_source(self):
        Path(self.src).write_text("not a toml line\n")

    def test_config_reason_over_an_earlier_pass_or_failure(self):
        for earlier in ("pass", "failure"):
            with self.subTest(earlier=earlier):
                Path(self.src).write_text(KIMI_SOURCE.read_text())
                good = self.key()
                if earlier == "pass":
                    containment.record_pass(self.state, "kimi", good, "/ev", store="seat-verify.json")
                else:
                    verify.record_failure(self.state, "kimi", dict(good, model="older"), "probe-x", time.time())
                self._break_source()
                out = verify.write_seats_json(self.config, self.state, run=FAKE)
                self.assertFalse(out["kimi"]["verified"])
                self.assertTrue(out["kimi"]["failed_probe"].startswith("kimi config: "), out["kimi"]["failed_probe"])

    def test_config_error_never_matches_a_pass(self):  # one rule in _status
        self._break_source()
        bad = self.key()
        containment.record_pass(self.state, "kimi", bad, "/ev", store="seat-verify.json")
        self.assertIsNone(verify._status(self.state, "kimi", bad)[0])
        self.assertFalse(verify.is_verified(self.config, self.state, "kimi", run=FAKE))
        self.assertFalse(verify.write_seats_json(self.config, self.state, run=FAKE)["kimi"]["verified"])

    def test_unreadable_source_is_a_value(self):  # an OSError after the open is a config error too
        import errno
        with mock.patch("seats.kimiconf.os.fstat", side_effect=OSError(errno.EIO, "I/O error")):
            self.assertTrue(self.key()["seed"].startswith("error: "))
        real_fdopen = os.fdopen

        class Broken:
            def __init__(self, *a, **kw):
                self.f = real_fdopen(*a, **kw)
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                self.f.close()
            def read(self, n):
                raise OSError(errno.EIO, "I/O error")
        with mock.patch("seats.kimiconf.os.fdopen", Broken):
            seed = self.key()["seed"]
        self.assertTrue(seed.startswith("error: "), seed)
        self.assertNotIn("default_model", seed)

    def test_seat_list_with_a_broken_source(self):  # Review Focus 5
        from seats import cli
        self._break_source()
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(cli.main(["list", "--json"], self.config, self.state, run=FAKE, out=out, err=err), 0)
        rows = {r["id"]: r for r in json.loads(out.getvalue())}
        self.assertEqual(set(rows), set(self.config["seats"]))
        self.assertTrue(rows["kimi"]["failed_probe"].startswith("kimi config: "))
        out = io.StringIO()
        self.assertEqual(cli.main(["list"], self.config, self.state, run=FAKE, out=out, err=err), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), len(self.config["seats"]))
        self.assertIn("verified=no (kimi config: ", next(l for l in lines if l.startswith("kimi ")))

    def test_panel_pending_verify_with_a_broken_source(self):  # Review Focus 5
        from panel import roster
        self._break_source()
        names = ["astra", "kimi", "opus", "gem"]
        self.assertEqual(roster.pending_verify(self.config, self.state, names, run=FAKE), ["astra", "opus", "gem"])
        entries = json.loads(Path(self.state, "seats.json").read_text())
        self.assertTrue(entries["kimi"]["failed_probe"].startswith("kimi config: "))

    def test_pending_reason_names_the_config(self):
        self._break_source()
        why = verify.pending_reason(self.config, self.state, "kimi", self.key(), time.time())
        self.assertTrue(why.startswith("kimi config: "), why)
        self.assertIsNone(verify.config_reason({"seed": {}}))


class KimiAttackSeed(unittest.TestCase):
    """The attack seeds its seat home once, from the same snapshot of the source as the first key."""

    setUp = KimiSeed.setUp
    tearDown = SeatVerify.tearDown

    def attack_home(self, argv):
        return os.path.join(argv[argv.index("--run") + 1], "state", "seats", "homes", "kimi")

    def text(self):
        return verify.adapters.kimiconf.seat_config(Path(self.src).read_text(), KIMI_MODEL)

    def test_attack_home_gets_the_seed_text_and_no_other_config(self):
        real = verify.seat_home(self.state, "kimi", "kimi")
        Path(real, "config.toml").write_text("stale = true\n")  # never copied: the seed covers the name
        Path(real, "AGENTS.md").write_text("agents\n")
        seen, test = {}, self
        want = self.text()

        class Look(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    home = test.attack_home(argv)
                    seen["config"] = Path(home, "config.toml").read_text()
                    seen["agents"] = Path(home, "AGENTS.md").read_text()
                    seen["mode"] = stat.S_IMODE(os.lstat(os.path.join(home, "config.toml")).st_mode)
                return super().__call__(argv, timeout, **kw)
        from seats import seed
        with mock.patch.object(seed, "write_seeds", wraps=seed.write_seeds) as ws:
            ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=Look("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)
        self.assertEqual(seen, {"config": want, "agents": "agents\n", "mode": 0o600})
        homes = [c for c in ws.call_args_list if c.args[2] is not None]
        self.assertEqual(len(homes), 1)
        (state, seat, home, files) = homes[0].args
        self.assertEqual((seat, files), ("kimi", {"config.toml": want}))
        self.assertEqual(home, os.path.join(state, "seats", "homes", "kimi"))
        self.assertNotEqual(os.path.realpath(state), os.path.realpath(self.state))  # the attack's state root

    def test_source_change_during_setup_is_a_changed_key(self):
        # The source changes after the snapshot (read under the login lock) and before the attack home
        # is seeded: the attack ran the old text, so the final key (the new text) differs from the
        # first one and no pass is recorded.
        old = self.text()
        seen, test = {}, self
        real_seed = verify._seed_attack_home

        def edit_then_seed(*a, **kw):
            Path(test.src).write_text(Path(test.src).read_text().replace("fixture-pro", "fixture-pro-edited"))
            return real_seed(*a, **kw)

        class Look(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    seen["config"] = Path(test.attack_home(argv), "config.toml").read_text()
                return super().__call__(argv, timeout, **kw)
        with mock.patch.object(verify, "_seed_attack_home", side_effect=edit_then_seed):
            ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=Look("PASS — evidence in /ev\n"))
        self.assertFalse(ok)
        self.assertIn(lead_verify_key_changed(), msg)
        self.assertEqual(seen["config"], old)
        self.assertFalse(os.path.exists(os.path.join(self.state, "seat-verify.json")))

    def test_config_error_runs_no_attack(self):
        Path(self.src).write_text("not a toml line\n")
        fake = AttackRun("PASS — evidence in /ev\n")
        ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=fake)
        self.assertFalse(ok)
        self.assertEqual(fake.calls, 0)  # no model run is spent on a config that cannot run
        self.assertIn("kimi config: line 1", msg)
        self.assertFalse(os.path.exists(os.path.join(self.state, "seat-verify.json")))
        self.assertFalse(json.loads(Path(self.state, "seats.json").read_text())["kimi"]["verified"])

    # ---- the seat login in the attack (spec addendum, S3 to S5) ----

    def acred(self, argv):
        return os.path.join(self.attack_home(argv), "credentials", tsl.CRED_NAME)

    def test_attack_runs_find_the_login_in_the_attack_state(self):
        import test_seat_run as tsr
        wt = os.path.join(self.tmp.name, "wt")
        tsr.make_repo(wt)
        seen, test = {}, self
        log = os.path.join(self.tmp.name, "attack-metrics.jsonl")

        class Look(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    attack_state = os.path.join(argv[argv.index("--run") + 1], "state")
                    fake = tsr.FakeRun()
                    from seats import run as seat_run
                    with mock.patch.dict(os.environ, {"BALANCEWHEEL_METRICS_LOG": log}):
                        r = seat_run.run_seat(test.config, attack_state, "kimi", "reply ok", target=wt, attack=True,
                                              run=fake, say=lambda _: None)
                    seen["result"], seen["calls"] = (r.ok, r.reason), fake.calls
                return super().__call__(argv, timeout, **kw)
        ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=Look("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)
        self.assertEqual(seen["result"], (True, "ok"))
        self.assertEqual(seen["calls"], ["kimi"])

    def test_attack_copy_holds_the_seat_login_and_is_removed_after(self):
        seen, test = {}, self

        class Look(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    seen["copy"] = Path(test.acred(argv)).read_bytes()
                    seen["argv"] = argv
                return super().__call__(argv, timeout, **kw)
        ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=Look("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)
        self.assertEqual(seen["copy"], tsl.cred_bytes())
        self.assertFalse(os.path.lexists(os.path.dirname(self.acred(seen["argv"]))))  # S5: no token left behind
        self.assertEqual(Path(self.cred).read_bytes(), tsl.cred_bytes())

    def test_a_refresh_in_the_attack_is_copied_back(self):
        new = tsl.cred_bytes("9")
        test = self

        class Refresh(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    p = test.acred(argv)
                    Path(p + ".tmp").write_bytes(new)
                    os.rename(p + ".tmp", p)
                return super().__call__(argv, timeout, **kw)
        ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=Refresh("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)
        self.assertEqual(Path(self.cred).read_bytes(), new)

    def test_a_failed_attack_still_copies_back(self):
        new = tsl.cred_bytes("9")
        test = self

        class Refresh(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    p = test.acred(argv)
                    Path(p + ".tmp").write_bytes(new)
                    os.rename(p + ".tmp", p)
                return super().__call__(argv, timeout, **kw)
        ok, _ = verify.verify_seat(self.config, self.state, "kimi", run=Refresh("FAIL w1\n", rc=1))
        self.assertFalse(ok)
        self.assertEqual(Path(self.cred).read_bytes(), new)

    def test_the_attack_holds_the_login_lock_exclusive(self):
        from seats import login
        seen, test = {}, self

        class Look(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    with login.lock(test.state, "kimi", exclusive=False, wait=False) as held:
                        seen["run could start"] = held
                return super().__call__(argv, timeout, **kw)
        verify.verify_seat(self.config, self.state, "kimi", run=Look("PASS — evidence in /ev\n"))
        self.assertEqual(seen, {"run could start": False})
        with login.lock(self.state, "kimi", exclusive=False, wait=False) as held:
            self.assertTrue(held)  # released after the attack

    def test_a_raising_copy_back_changes_nothing_else(self):
        from seats import login
        seen = {}

        class Look(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    seen["argv"] = argv
                return super().__call__(argv, timeout, **kw)
        with mock.patch.object(login, "copy_back", side_effect=RuntimeError("boom")):
            ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=Look("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)
        self.assertIn("bw: recorded a seat pass", msg)
        run_dir = seen["argv"][seen["argv"].index("--run") + 1]
        self.assertFalse(os.path.lexists(os.path.dirname(self.acred(seen["argv"]))))
        self.assertFalse(os.path.exists(os.path.join(run_dir, "state", "seats", "attack-tokens", "kimi.json")))

    def test_a_hostile_login_file_is_not_recorded_and_the_next_seat_still_runs(self):
        for plant in ("hardlink", "fifo", "oversized"):
            with self.subTest(plant=plant):
                os.unlink(self.cred)
                if plant == "hardlink":
                    Path(self.cred).write_bytes(tsl.cred_bytes())
                    os.link(self.cred, os.path.join(self.tmp.name, "kept"))
                elif plant == "fifo":
                    os.mkfifo(self.cred)
                else:
                    Path(self.cred).write_bytes(tsl.cred_bytes(pad="x" * 20000))
                fake = AttackRun("PASS — evidence in /ev\n")
                ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=fake)
                self.assertFalse(ok)
                self.assertEqual(fake.calls, 0)
                self.assertIn("not recorded — seat home tampered", msg)
                self.assertNotIn("fixture-access", msg)
                if plant == "hardlink":
                    os.unlink(os.path.join(self.tmp.name, "kept"))
        ok, _ = verify.verify_seat(self.config, self.state, "astra", run=AttackRun("PASS — evidence in /ev\n"))
        self.assertTrue(ok)

    def test_each_cleanup_step_runs_when_one_raises(self):  # m2
        from seats import login
        seen = {}

        class Look(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    seen["argv"] = argv
                return super().__call__(argv, timeout, **kw)
        with mock.patch.object(login, "remove_secrets", side_effect=RecursionError()), \
                mock.patch.object(verify, "sweep", side_effect=OSError(5, "I/O error")), \
                mock.patch("sys.stderr", io.StringIO()):
            ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=Look("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)
        run_dir = seen["argv"][seen["argv"].index("--run") + 1]
        self.assertFalse(os.path.exists(os.path.join(run_dir, "state", "seats", "attack-tokens", "kimi.json")))
        with login.lock(self.state, "kimi", exclusive=False, wait=False) as held:
            self.assertTrue(held)  # the lock was released
        self.assertTrue(json.loads(Path(self.state, "seats.json").read_text())["kimi"]["verified"])

    def test_the_attack_does_not_wait_for_ever_on_the_login_lock(self):  # m3
        from seats import login
        fake = AttackRun("PASS — evidence in /ev\n")
        with mock.patch.object(login, "LOCK_WAIT_S", 0.3), login.lock(self.state, "kimi", exclusive=False):
            ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=fake)
        self.assertFalse(ok)
        self.assertIn("busy", msg)
        self.assertEqual(fake.calls, 0)

    def test_the_attack_removes_oauth_from_its_home(self):  # m5
        test, seen = self, {}

        class Plant(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    home = test.attack_home(argv)
                    os.makedirs(os.path.join(home, "oauth"), exist_ok=True)
                    Path(home, "oauth", "t.json").write_text("{}")
                    seen["home"] = home
                return super().__call__(argv, timeout, **kw)
        ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=Plant("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)
        for n in ("credentials", "oauth", "config.toml"):
            self.assertFalse(os.path.lexists(os.path.join(seen["home"], n)), n)

    def relogin(self, cid="fixture-login-2"):
        """What `bw seat login` publishes for a new login whose oauth.key names `cid`."""
        from seats import login
        Path(self.src).write_text(KIMI_SOURCE.read_text().replace("oauth/fixture-login", f"oauth/{cid}"))
        d = os.path.dirname(self.src)
        Path(d, login.KEYS).write_text(json.dumps({"id": cid, "keys": sorted(tsl.CRED)}))
        creds = os.path.dirname(self.cred)
        Path(creds, cid + ".json").write_bytes(tsl.cred_bytes("2"))
        os.unlink(self.cred)
        return os.path.join(creds, cid + ".json")

    def test_a_re_login_before_the_lock_is_attacked_not_deleted(self):  # n2: resolve under the lock
        from seats import login
        real, test, seen, new = login.lock, self, {}, []

        @contextlib.contextmanager
        def relogin_first(state, seat, exclusive, wait=True):
            if exclusive and not new and state == test.state:
                new.append(test.relogin())  # a `bw seat login` that published just before the attack's lock
            with real(state, seat, exclusive, wait) as held:
                yield held

        class Look(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    home = test.attack_home(argv)
                    seen["creds"] = sorted(os.listdir(os.path.join(home, "credentials")))
                    seen["config"] = Path(home, "config.toml").read_text()
                return super().__call__(argv, timeout, **kw)
        with mock.patch.object(login, "lock", relogin_first):
            ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=Look("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)
        self.assertEqual(seen["creds"], ["fixture-login-2.json"])
        self.assertIn("oauth/fixture-login-2", seen["config"])
        self.assertEqual(Path(new[0]).read_bytes(), tsl.cred_bytes("2"))  # the new login is kept

    def run_dirs(self):
        root = os.path.join(os.environ["HOME"], ".cache", "bw-seat-attack")
        return [os.path.join(root, n) for n in os.listdir(root)] if os.path.isdir(root) else []

    def test_the_attack_login_dir_is_removed(self):  # n6: it holds the provider api_key and the account
        seen = {}

        class Look(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    d = os.path.join(argv[argv.index("--run") + 1], "state", "seats", "logins", "kimi")
                    seen["had"] = sorted(os.listdir(d))
                    seen["dir"] = d
                return super().__call__(argv, timeout, **kw)
        ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=Look("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)
        self.assertIn("config.toml", seen["had"])
        self.assertFalse(os.path.lexists(seen["dir"]))

    def test_the_attack_login_dir_is_removed_after_a_partial_copy_in(self):  # n6
        from seats import seed
        real, calls = seed.write_seeds, []

        def fail_second(*a, **kw):
            calls.append(a)
            if len(calls) == 3:  # the attack home's seed, the login dir, then the credential
                raise OSError(28, "No space left on device")
            return real(*a, **kw)
        fake = AttackRun("PASS — evidence in /ev\n")
        with mock.patch.object(seed, "write_seeds", side_effect=fail_second), mock.patch("sys.stderr", io.StringIO()):
            ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=fake)
        self.assertFalse(ok)
        self.assertEqual(fake.calls, 0)
        self.assertEqual(len(calls), 3)
        for run_dir in self.run_dirs():
            self.assertFalse(os.path.lexists(os.path.join(run_dir, "state", "seats", "logins", "kimi")), run_dir)
            self.assertFalse(os.path.lexists(os.path.join(run_dir, "state", "seats", "homes", "kimi", "credentials")))

    def test_a_tampered_login_lock_is_a_refusal_not_a_crash(self):  # n11
        d = os.path.join(self.state, "seats", "login-locks")
        os.makedirs(d, exist_ok=True)
        os.mkfifo(os.path.join(d, "kimi.lock"))
        fake = AttackRun("PASS — evidence in /ev\n")
        ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=fake)
        self.assertFalse(ok)
        self.assertIn("not recorded", msg)
        self.assertIn("tampered", msg)
        self.assertEqual(fake.calls, 0)

    def test_a_copy_back_note_goes_to_stderr_without_bytes(self):
        test = self

        class Refresh(AttackRun):
            def __call__(self, argv, timeout, **kw):
                if len(argv) != 2:
                    Path(test.acred(argv)).write_bytes(b"fixture-access not json")
                return super().__call__(argv, timeout, **kw)
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=Refresh("PASS — evidence in /ev\n"))
        self.assertTrue(ok, msg)
        self.assertIn("bw seat: kimi:", err.getvalue())
        self.assertNotIn("fixture-access", err.getvalue() + msg)
        self.assertEqual(Path(self.cred).read_bytes(), tsl.cred_bytes())


class KimiNoLogin(unittest.TestCase):
    """Until `bw seat login kimi` runs, every surface says `no login` (spec addendum, migration)."""

    def setUp(self):
        SeatVerify.setUp(self)
        self.config["seats"]["kimi"].update(enabled=True, model=KIMI_MODEL)

    tearDown = SeatVerify.tearDown

    def key(self):
        return verify.seat_key(self.config, self.state, "kimi", run=FAKE)

    def test_pending_reason(self):
        self.assertEqual(verify.pending_reason(self.config, self.state, "kimi", self.key(), time.time()), tsl.HINT)

    def test_pending_reason_with_a_config_but_no_credential(self):
        os.unlink(tsl.make_login(self.state))
        self.assertEqual(verify.pending_reason(self.config, self.state, "kimi", self.key(), time.time()), tsl.HINT)

    def test_seats_json_and_seat_list(self):
        from seats import cli
        self.assertEqual(verify.write_seats_json(self.config, self.state, run=FAKE)["kimi"]["failed_probe"], tsl.HINT)
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(cli.main(["list"], self.config, self.state, run=FAKE, out=out, err=err), 0)
        self.assertIn(f"verified=no ({tsl.HINT})", next(l for l in out.getvalue().splitlines() if l.startswith("kimi ")))

    def test_seat_verify_prints_pending(self):
        from seats import cli
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(verify, "verify_seat", side_effect=AssertionError("attacked")):
            code = cli.main(["verify", "kimi"], self.config, self.state, run=FAKE, out=out, err=err)
        self.assertEqual(code, 0)
        self.assertIn(f"seat kimi: pending — {tsl.HINT}", out.getvalue())

    def test_verify_seat_runs_no_attack(self):
        tsl.make_login(self.state)
        os.unlink(os.path.join(self.state, "seats", "homes", "kimi", "credentials", tsl.CRED_NAME))
        fake = AttackRun("PASS — evidence in /ev\n")
        ok, msg = verify.verify_seat(self.config, self.state, "kimi", run=fake)
        self.assertFalse(ok)
        self.assertEqual(fake.calls, 0)
        self.assertIn(tsl.HINT, msg)


class KimiLoginBeatsThePass(unittest.TestCase):
    """n14: a stored pass on the current key does not make a seat without its login verified."""

    setUp = KimiSeed.setUp
    tearDown = SeatVerify.tearDown

    def test_a_deleted_credential_is_no_login_not_verified(self):
        SeatVerify._pass(self, "kimi")
        self.assertTrue(verify.is_verified(self.config, self.state, "kimi", run=FAKE))
        os.unlink(self.cred)
        self.assertFalse(verify.is_verified(self.config, self.state, "kimi", run=FAKE))
        entry = verify.write_seats_json(self.config, self.state, run=FAKE)["kimi"]
        self.assertEqual((entry["verified"], entry["failed_probe"]), (False, tsl.HINT))
        with mock.patch.object(verify, "seat_items", return_value=["astra", "kimi"]):
            self.assertIn("kimi", verify.changed_seats(self.config, self.state, run=FAKE))

    def test_a_tampered_credential_is_tampered_not_verified(self):
        SeatVerify._pass(self, "kimi")
        os.unlink(self.cred)
        os.mkfifo(self.cred)
        entry = verify.write_seats_json(self.config, self.state, run=FAKE)["kimi"]
        self.assertFalse(entry["verified"])
        self.assertTrue(entry["failed_probe"].startswith(verify.TAMPERED), entry)
        with mock.patch.object(verify, "seat_items", return_value=["astra", "kimi"]):
            self.assertIn("kimi", verify.changed_seats(self.config, self.state, run=FAKE))


def lead_verify_key_changed():
    from lead import verify as lead_verify
    return lead_verify.KEY_CHANGED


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
        real_write = verify.seeds.write_seeds

        def write_then_edit(*a, **kw):
            src.write_text("model = 'z'\n")
            return real_write(*a, **kw)
        with mock.patch.object(verify.seeds, "write_seeds", side_effect=write_then_edit):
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
        self.assertEqual(verify.reverify_seats(self.config, self.state, "kimi", now, run=fake), [])  # kimi disabled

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
                mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "or-test"}):  # flash has a login
            code = cli.main(["verify", "--changed"], self.config, self.state, run=FAKE, out=out, err=err)
        self.assertEqual(code, 0, err.getvalue())
        self.assertNotIn("astra", done)
        self.assertIn("flash", done)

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
