import errno, hashlib, io, json, os, socket, stat, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lead import containment, proc, runs, sandbox  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from lead.locks import RuntimeLock  # noqa: E402
from lead.paths import load_config  # noqa: E402
from lead.proc import Result  # noqa: E402
from seats import adapters, brief, caps, grants, kimiconf, run, seed, sessions, verify  # noqa: E402
from metrics import store  # noqa: E402

EXAMPLE = Path(__file__).resolve().parent.parent / "balancewheel.example.json"
FIX = Path(__file__).resolve().parent / "fixtures" / "seats"
CLI_RUNTIME = {"codex": "codex", "claude": "claude-code", "agy": "agy", "pi": "pi", "kimi": "kimi"}
OK_FIXTURES = ("ok", "resume")
KIMI_SOURCE = Path(__file__).resolve().parent / "fixtures" / "kimi" / "config.toml"
KIMI_MODEL = "kimi-code/fixture-pro"


class FakeRun:
    """git runs for real; `<cli> --version` answers; a seat run returns a fixture and records its call."""

    def __init__(self):
        self.queues, self.calls = {}, []
        self.argv = self.env = self.out_dir = self.stdin = self.timeout = self.cwd = None
        self.version_rc, self.raise_ = 0, None

    def queue(self, cli, name):
        self.queues.setdefault(cli, []).append(name)

    @staticmethod
    def cli(argv):
        i = argv.index("/usr/bin/env") + 1
        while "=" in argv[i]:
            i += 1
        return argv[i]

    def __call__(self, argv, timeout, cwd=None, env=None, stdin=subprocess.DEVNULL, out_dir=None, reap=False):
        if argv[0] == "git":
            return proc.run(argv, timeout, cwd=cwd, env=env)
        if len(argv) == 2 and argv[1] == "--version":
            if self.version_rc:
                return Result(self.version_rc, "", f"{argv[0]}: not found", False)
            return Result(0, f"{argv[0]} 9.9\n", "", False)
        assert hasattr(stdin, "read"), "stdin must be a file object, not a path"
        self.argv, self.env, self.out_dir, self.timeout, self.cwd = argv, env, out_dir, timeout, cwd
        self.reap = reap
        self.stdin = stdin.read()
        cli = self.cli(argv)
        self.calls.append(cli)
        if self.raise_:
            raise self.raise_
        q = self.queues.get(cli)
        name = q.pop(0) if q else "ok"
        if isinstance(name, Result):
            return name
        d = FIX / CLI_RUNTIME[cli]
        return Result(0 if name in OK_FIXTURES else 1, (d / f"{name}.stdout").read_text(),
                      (d / f"{name}.stderr").read_text(), False)


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True)


def lock_free(state, runtime):
    """True when nothing holds the runtime lock; the probe lock is released at once."""
    lock = RuntimeLock(state, runtime)
    try:
        return lock.try_exclusive()
    finally:
        lock.release()


def make_repo(path):
    os.makedirs(path)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "t@example.invalid")
    git(path, "config", "user.name", "t")
    Path(path, "README.md").write_text("# repo\n")
    os.makedirs(os.path.join(path, "sub"))
    Path(path, "sub", "mod.py").write_text("x = 1\n")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "init")


class SeatRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = os.path.realpath(self.tmp.name)
        self.state = os.path.join(root, "state")
        self.home = os.path.join(root, "home")
        os.makedirs(self.home)
        self.log = os.path.join(root, "metrics.jsonl")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("BW_", "BALANCEWHEEL_"))}
        env.update({"HOME": self.home, "BW_STATE_DIR": self.state, "BALANCEWHEEL_METRICS_LOG": self.log,
                    "CLAUDE_CODE_OAUTH_TOKEN": "tok-test", "OPENROUTER_API_KEY": "or-test"})
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        # Seat scratch dirs go under this test's temp dir, not the shared system temp root, where a
        # real seat run or another test process can hold an astra-* dir at any moment.
        t = mock.patch.object(grants, "_system_temp_root", return_value=root)
        t.start()
        self.addCleanup(t.stop)
        # Login files live under the temp HOME, not the real one (credentials are read at call time).
        auth = os.path.join(self.home, ".codex", "auth.json")
        os.makedirs(os.path.dirname(auth))
        Path(auth).write_text("{}")
        self.config = load_config(str(EXAMPLE))
        self.wt = os.path.join(root, "wt")
        make_repo(self.wt)
        self.fake = FakeRun()
        self.said = []
        for seat in ("astra", "gem", "opus"):
            self._pass(seat)

    def _pass(self, seat):
        """A pass on a fresh home: no code dirs are made before the key (the seat key makes them)."""
        key = verify.seat_key(self.config, self.state, seat, run=self.fake)
        containment.record_pass(self.state, seat, key, "/ev", store="seat-verify.json")
        return key

    def test_pass_on_fresh_home_survives_runs(self):
        import shutil
        shutil.rmtree(os.path.join(self.state, "seats", "homes", "astra"))
        os.remove(os.path.join(self.state, "seat-verify.json"))
        key = self._pass("astra")
        self.assertTrue(self.seat().ok)
        self.assertTrue(self.seat().ok)  # the first run did not change the key
        self.assertEqual(verify.seat_key(self.config, self.state, "astra", run=self.fake), key)

    def test_brief_diff_does_not_hide_cap(self):
        line = "ERROR: You have hit your usage limit."
        Path(self.wt, "README.md").write_text(f"# repo\n{line}\n")  # in the brief's diff, not in the prompt
        self.fake.queue("codex", Result(1, "", f"user\n{line}\n", False))
        r = self.seat(brief=True, fallback=False)
        self.assertIn(line, self.fake.stdin)
        self.assertEqual(r.reason, "usage cap")
        self.assertIsNotNone(caps.read(self.state, "astra", time.time()))

    def test_invalid_session_id_refused(self):
        r = self.seat(session_id="bad id;x")
        self.assertEqual((r.exit_code, r.reason, r.ran), (75, "refused: invalid session id", False))
        self.assertIsNone(self.fake.argv)

    def usage(self):
        if not os.path.exists(self.log):
            return []
        rows = [json.loads(line) for line in Path(self.log).read_text().splitlines() if line.strip()]
        return [r for r in rows if r.get("type") == "usage"]

    def runs(self):
        if not os.path.exists(self.log):
            return []
        return store.load(self.log)["runs"]

    def seat(self, seat="astra", prompt="review x", **kw):
        kw.setdefault("target", self.wt)
        kw.setdefault("run", self.fake)
        kw.setdefault("say", self.said.append)
        return run.run_seat(self.config, self.state, seat, prompt, **kw)

    def test_scratch_root_is_this_tests_own(self):
        # The real root is the per-user system temp dir, shared with real seat runs and other test
        # processes. A scratch-dir check must see only this test's dirs.
        self.assertTrue(grants.seat_scratch_root().startswith(os.path.realpath(self.tmp.name) + os.sep))

    def scratch_dirs(self, seat="astra"):
        return {n for n in os.listdir(grants.seat_scratch_root()) if n.startswith(seat + "-")}

    # ---- the run ----

    def test_ok_run(self):
        r = run.run_seat(self.config, self.state, "astra", "review x", target=self.wt, run=self.fake)
        self.assertEqual((r.ok, r.reason, r.exit_code, r.mode, r.session_id), (True, "ok", 0, "new", "sess-0001"))
        self.assertEqual(self.fake.argv[0], sandbox.backend()); self.assertNotIn("--allow-cwd", self.fake.argv)
        self.assertEqual(self.usage()[-1]["ran"], True)
        self.assertEqual(self.fake.out_dir, self.fake.env["TMPDIR"])  # R3: output files in the granted scratch
        self.assertEqual((r.seat, r.requested, r.stand_in_for, r.runtime), ("astra", "astra", None, "codex"))
        self.assertEqual((r.tokens_in, r.tokens_out, r.answer), (1200, 300, "No significant findings."))
        self.assertEqual(self.fake.cwd, self.wt)
        self.assertEqual(self.fake.timeout, 12 * 60)
        row = self.usage()[-1]
        self.assertEqual({k: row[k] for k in ("type", "seat", "model", "mode", "dir", "ok", "reason", "session_id",
                                              "tokens_in", "tokens_out")},
                         {"type": "usage", "seat": "astra", "model": self.config["seats"]["astra"]["model"], "mode": "new", "dir": self.wt,
                          "ok": True, "reason": "ok", "session_id": "sess-0001", "tokens_in": 1200, "tokens_out": 300})
        self.assertNotIn("stand_in_for", row); self.assertNotIn("cost_usd", row)
        self.assertEqual(sessions.get(self.state, "astra", self.wt, self.config["seats"]["astra"]["model"]), "sess-0001")
        self.assertEqual(len(self.usage()), 1)

    def test_lock_before_verification(self):  # R2
        calls = []
        real_shared, real_verified = RuntimeLock.shared, verify.seat_key

        def shared(lock):
            calls.append("lock")
            return real_shared(lock)

        def verified(*a, **kw):
            calls.append("verify")
            return real_verified(*a, **kw)

        with mock.patch.object(RuntimeLock, "shared", shared), mock.patch("seats.verify.seat_key", verified):
            r = self.seat()
        self.assertTrue(r.ok)
        self.assertEqual(calls[:2], ["lock", "verify"])
        self.assertEqual(calls.count("verify"), 1)  # the key is read once per run

    def test_runtime_lock_held_during_run(self):
        seen = []

        def during(argv, timeout, **kw):
            if argv[0] != "git" and "--version" not in argv:
                seen.append(lock_free(self.state, "codex"))
            return self.fake(argv, timeout, **kw)

        self.assertTrue(self.seat(run=during).ok)
        self.assertEqual(seen, [False])
        self.assertTrue(lock_free(self.state, "codex"))  # released after the run

    def test_seat_home_symlink_refused(self):  # R15
        home = os.path.join(self.state, "seats", "homes", "astra")
        other = os.path.join(self.tmp.name, "elsewhere")
        os.rename(home, other)  # same contents, so the seat key (hook manifests) still matches
        os.symlink(other, home)
        before = sorted(os.listdir(other))
        r = self.seat()
        self.assertEqual((r.exit_code, r.reason), (75, "sandbox: seat home tampered: astra"))
        self.assertEqual(sorted(os.listdir(other)), before)  # no credential link written there
        self.assertIsNone(self.fake.argv)
        self.assertEqual(self.usage()[-1]["ran"], False)

    def test_credential_link_tampered(self):
        home = os.path.join(self.state, "seats", "homes", "astra")
        Path(home, "auth.json").write_text("planted")
        r = self.seat()
        self.assertEqual((r.exit_code, r.reason), (75, "sandbox: seat home tampered: auth.json"))

    def test_credential_linked(self):
        self.assertTrue(self.seat().ok)
        link = os.path.join(self.state, "seats", "homes", "astra", "auth.json")
        self.assertEqual(os.readlink(link), os.path.join(self.home, ".codex", "auth.json"))
        self.assertTrue(self.seat().ok)  # the existing link is the expected one

    def test_brief_built_from_worktree(self):  # R18
        sub = os.path.join(self.wt, "sub")
        with mock.patch("seats.brief.build", wraps=brief.build) as b:
            r = self.seat(target=sub, brief=True)
        self.assertTrue(r.ok)
        b.assert_called_once_with(self.state, self.wt, reads=[])
        self.assertEqual((self.fake.cwd, r.dir), (self.wt, self.wt))

    def test_brief_never_on_argv(self):
        self.seat(brief=True, prompt="TASK-MARKER review")
        text = Path(brief.build(self.state, self.wt)).read_text()
        self.assertIn(text, self.fake.stdin)
        self.assertFalse(any(text[:200] in a for a in self.fake.argv))
        self.assertIn(run.READING_RULE, self.fake.stdin)
        self.assertTrue(self.fake.stdin.endswith("TASK-MARKER review"))
        self.assertFalse(any("TASK-MARKER" in a for a in self.fake.argv))

    def test_brief_file(self):
        f = os.path.join(self.tmp.name, "b.md")
        Path(f).write_text("BRIEF-FILE-BODY\n")
        self.seat(brief_file=f)
        self.assertTrue(self.fake.stdin.startswith("BRIEF-FILE-BODY"))
        self.assertIn(run.READING_RULE, self.fake.stdin)

    def test_no_brief_prompt_only(self):
        self.seat(prompt="just this")
        self.assertEqual(self.fake.stdin, "just this")

    def test_deep_cap_and_effort(self):
        self.seat(deep=True)
        self.assertEqual(self.fake.timeout, 30 * 60)
        self.assertIn("model_reasoning_effort=medium", self.fake.argv)  # the example names no deep_effort

    def test_resume_stored_and_missing(self):
        r = self.seat(resume=True)
        self.assertEqual(r.mode, "new")
        self.assertEqual(self.said, [f"bw seat: no session for astra in {self.wt}; starting a new one"])
        sessions.put(self.state, "astra", self.wt, "s1", self.config["seats"]["astra"]["model"], time.time())
        self.fake.queue("codex", "resume")
        r = self.seat(resume=True, brief=True, prompt="again")
        self.assertEqual(r.mode, "resume")
        self.assertIn("resume", self.fake.argv)
        self.assertEqual(self.fake.argv[self.fake.argv.index("s1") + 1], "-")
        self.assertEqual(self.fake.stdin, "again")  # a resume gets the prompt only

    def test_explicit_session(self):
        sessions.put(self.state, "astra", self.wt, "s1", self.config["seats"]["astra"]["model"], time.time())
        r = self.seat(session_id="p1", resume=True)
        self.assertEqual(r.mode, "resume")
        self.assertIn("p1", self.fake.argv); self.assertNotIn("s1", self.fake.argv)

    # ---- caps and stand-ins ----

    def test_usage_limit_arms_cap_and_stands_in(self):
        self.fake.queue("codex", "usage_limit")
        r = run.run_seat(self.config, self.state, "astra", "p", target=self.wt, run=self.fake, say=self.said.append)
        self.assertEqual((r.seat, r.requested, r.stand_in_for), ("gem", "astra", "astra"))
        self.assertIsNotNone(caps.read(self.state, "astra", time.time()))
        self.assertEqual([(u["seat"], u["ran"], u["reason"]) for u in self.usage()][-2:],
                         [("astra", True, "usage cap"), ("gem", True, "ok")])
        self.assertEqual(len(self.usage()), 2)
        self.assertEqual(self.usage()[-1]["stand_in_for"], "astra")
        self.assertEqual(self.fake.calls, ["codex", "agy"])
        self.assertEqual(len(self.said), 1)
        self.assertRegex(self.said[0], r"^bw seat: astra capped \(seat astra capped until \d\d:\d\d\); gem stands in$")
        self.assertNotIn("BW_SEAT_STANDIN", self.fake.env)  # the seat env is an allowlist (R13)

    def test_prompt_echo_does_not_arm(self):
        self.fake.queue("codex", "prompt_echo")
        r = self.seat(prompt='Review the quota module. It prints "You have hit your usage limit." when a plan is capped.')
        self.assertTrue(r.reason.startswith("error:"), r.reason)
        self.assertEqual(r.exit_code, 1)
        self.assertIsNone(caps.read(self.state, "astra", time.time()))
        self.assertEqual(self.fake.calls, ["codex"])

    def test_echoed_error_line_dropped(self):
        line = "ERROR: You have hit your usage limit."
        self.fake.queue("codex", Result(1, "", f"user\n{line}\n", False))
        r = self.seat(prompt=line)  # the line is in input.md: the vendor echoed it
        self.assertFalse(r.reason == "usage cap")
        self.assertIsNone(caps.read(self.state, "astra", time.time()))

    def test_no_fallback(self):
        self.fake.queue("codex", "usage_limit")
        r = self.seat(fallback=False)
        self.assertEqual((r.reason, r.exit_code, r.seat, r.ran), ("usage cap", 1, "astra", True))
        self.assertEqual(self.fake.calls, ["codex"])
        self.assertIsNotNone(caps.read(self.state, "astra", time.time()))

    def test_capped_before_start(self):
        caps.arm(self.state, "astra", time.time(), 5)
        r = self.seat()
        self.assertEqual((r.seat, r.stand_in_for, r.ok), ("gem", "astra", True))
        self.assertEqual([(u["seat"], u["ran"], u["reason"]) for u in self.usage()],
                         [("astra", False, "usage cap"), ("gem", True, "ok")])
        first = self.usage()[0]
        self.assertEqual((first["mode"], first["duration_s"]), (None, 0))
        self.assertEqual(self.fake.calls, ["agy"])

    def test_capped_no_fallback(self):
        caps.arm(self.state, "astra", time.time(), 5)
        r = self.seat(fallback=False)
        self.assertEqual((r.exit_code, r.reason, r.ran), (75, "usage cap", False))
        self.assertEqual([(u["seat"], u["ran"]) for u in self.usage()], [("astra", False)])
        self.assertEqual(self.fake.calls, [])

    def test_standin_env_blocks_standin(self):
        caps.arm(self.state, "astra", time.time(), 5)
        with mock.patch.dict(os.environ, {"BW_SEAT_STANDIN": "x"}):
            r = self.seat()
        self.assertEqual((r.exit_code, r.reason, r.seat), (75, "usage cap", "astra"))

    def test_fallback_cycle_one_hop(self):
        self.config["seats"]["gem"]["fallback"] = "astra"
        caps.arm(self.state, "astra", time.time(), 5)
        caps.arm(self.state, "gem", time.time(), 5)
        r = self.seat()
        self.assertEqual((r.exit_code, r.reason, r.seat, r.requested), (75, "usage cap", "gem", "astra"))
        self.assertEqual([(u["seat"], u["ran"], u["reason"]) for u in self.usage()],
                         [("astra", False, "usage cap"), ("gem", False, "usage cap")])
        self.assertEqual(self.fake.calls, [])

    def test_standin_hits_limit_one_hop(self):
        self.config["seats"]["gem"]["fallback"] = "astra"
        self.fake.queue("codex", "usage_limit")
        self.fake.queue("agy", "usage_limit")
        r = self.seat()
        self.assertEqual((r.seat, r.reason, r.ran), ("gem", "usage cap", True))
        self.assertEqual(self.fake.calls, ["codex", "agy"])

    # ---- refusals ----

    def test_unverified(self):
        os.remove(os.path.join(self.state, "seat-verify.json"))
        r = self.seat()
        self.assertEqual((r.exit_code, r.reason, r.ran), (75, "unverified", False))
        self.assertEqual(self.usage()[-1]["ran"], False)
        self.fake.version_rc = 127
        r = self.seat()
        self.assertEqual((r.exit_code, r.reason), (75, "unverified: codex version unreadable"))
        self.assertIsNone(self.fake.argv)

    def test_attack_token_skips_verification(self):
        os.remove(os.path.join(self.state, "seat-verify.json"))
        self.assertEqual(self.seat(attack=True).reason, "unverified")
        verify.issue_token(self.state, "gem", time.time(), 600)
        self.assertEqual(self.seat(attack=True).reason, "unverified")
        verify.issue_token(self.state, "astra", time.time(), 600)
        self.assertEqual(self.seat().reason, "unverified")  # the token counts only with attack=True
        self.assertTrue(self.seat(attack=True).ok)

    def test_exec_sandboxed_needs_token(self):
        before = self.scratch_dirs()
        self.fake.queue("/bin/echo", Result(0, "hi\n", "", False))
        r = run.exec_sandboxed(self.config, self.state, "astra", self.wt, ["/bin/echo", "hi"], run=self.fake)
        self.assertEqual((r.rc, r.out, r.err), (75, "", "no attack token"))
        self.assertIsNone(self.fake.argv)
        verify.issue_token(self.state, "astra", time.time(), 600)
        r = run.exec_sandboxed(self.config, self.state, "astra", self.wt, ["/bin/echo", "hi"], run=self.fake)
        self.assertEqual((r.rc, r.out), (0, "hi\n"))
        self.assertEqual(self.fake.argv[0], sandbox.backend())  # wrapped by the seat's sandbox
        self.assertEqual(self.fake.argv[-2:], ["/bin/echo", "hi"])
        self.assertEqual(self.fake.cwd, self.wt)
        self.assertEqual(self.fake.env["CODEX_HOME"], os.path.join(self.state, "seats", "homes", "astra"))
        self.assertEqual(self.fake.out_dir, self.fake.env["TMPDIR"])
        self.assertEqual(self.fake.stdin, "")
        self.assertEqual(self.scratch_dirs() - before, set())  # the scratch dir is removed
        self.assertEqual(self.usage(), [])  # a plain process is not a seat run: no usage row

    # ---- the attack run's grants (n8) ----

    def test_attack_run_is_set_only_with_a_live_token_in_an_attack_state(self):
        root = os.path.join(self.tmp.name, "attack-root")
        attack_state = os.path.join(root, "run.ab12", "state")
        os.makedirs(attack_state)
        with mock.patch.object(sandbox, "SEAT_ATTACK_ROOT", root):
            self.assertIsNone(run._attack_run(attack_state, "astra", time.time()))  # no token
            verify.issue_token(attack_state, "astra", time.time(), 600)
            self.assertEqual(run._attack_run(attack_state, "astra", time.time()),
                             os.path.realpath(os.path.join(root, "run.ab12")))
            self.assertIsNone(run._attack_run(attack_state, "astra", time.time() + 601))  # expired
            self.assertIsNone(run._attack_run(attack_state, "opus", time.time()))  # another seat's token
            verify.issue_token(self.state, "astra", time.time(), 600)
            self.assertIsNone(run._attack_run(self.state, "astra", time.time()))  # not under the attack root

    def test_contained_passes_the_attack_run_to_the_grants(self):
        seen = []
        real = grants.seat_grants

        def spy(*a, **kw):
            seen.append(kw.get("attack_run", "missing"))
            return real(*a, **kw)
        with mock.patch.object(grants, "seat_grants", spy), \
                mock.patch.object(run, "_attack_run", return_value=None) as ar:
            r = self.seat("astra")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(seen, [None])
        self.assertEqual(ar.call_args.args[:2], (self.state, "astra"))

    # ---- the kimi seed ----

    def kimi(self):
        """An enabled kimi seat on the fixture source, with a pass on its current key."""
        import test_seat_login as tsl
        self.kimi_cred = tsl.make_login(self.state)
        self.config["seats"]["kimi"].update(enabled=True, model=KIMI_MODEL)
        self.kimi_src = os.path.join(self.state, "seats", "logins", "kimi", "config.toml")
        self.kimi_seed = os.path.join(self.state, "seats", "homes", "kimi", "config.toml")
        return self._pass("kimi")

    def test_kimi_run_writes_the_keyed_text_after_a_source_change(self):
        self.kimi()
        keyed = kimiconf.seat_config(KIMI_SOURCE.read_text(), KIMI_MODEL)
        real_key, real_read = verify.seat_key, kimiconf.read_source
        keys, reads = [], []

        def key_then_edit(*a, **kw):
            k = real_key(*a, **kw)
            keys.append(k)
            Path(self.kimi_src).write_text(KIMI_SOURCE.read_text().replace('model = "fixture-pro"',
                                                                            'model = "fixture-pro-2"'))
            return k

        def counted(path, dir_fd=None):
            if checked:  # the login check reads it once too; the seed read is the one that counts
                reads.append(path)
            return real_read(path, dir_fd=dir_fd)
        checked, real_missing = [], adapters.login_missing

        def check(*a, **kw):
            why = real_missing(*a, **kw)
            checked.append(True)
            return why

        with mock.patch("seats.verify.seat_key", key_then_edit), mock.patch("seats.kimiconf.read_source", counted), \
                mock.patch("seats.adapters.login_missing", check):
            r = self.seat("kimi")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(Path(self.kimi_seed).read_text(), keyed)
        self.assertEqual(keys[0]["seed"]["config.toml"],
                         hashlib.sha256(Path(self.kimi_seed).read_bytes()).hexdigest())
        self.assertEqual(len(reads), 1)  # one read of the login config per run
        st = os.lstat(self.kimi_seed)
        self.assertEqual((stat.S_IMODE(st.st_mode), st.st_nlink), (0o600, 1))

    def test_kimi_config_error_refuses_and_runs_nothing(self):
        self.kimi()
        Path(self.kimi_src).write_text("not a toml line\n")
        r = self.seat("kimi")
        self.assertEqual((r.exit_code, r.reason, r.ran), (75, "sandbox: kimi config: line 1: not a key line", False))
        self.assertIsNone(self.fake.argv)
        self.assertEqual(self.usage()[-1]["ran"], False)
        verify.issue_token(self.state, "kimi", time.time(), 600)  # an attack run refuses too
        r = self.seat("kimi", attack=True)
        self.assertEqual((r.exit_code, r.reason), (75, "sandbox: kimi config: line 1: not a key line"))
        self.assertIsNone(self.fake.argv)

    # ---- the kimi seat login (spec addendum, S8) ----

    def test_kimi_without_a_login_refuses_no_login(self):
        self.kimi()
        import shutil
        shutil.rmtree(os.path.join(self.state, "seats", "logins"))
        r = self.seat("kimi")
        self.assertEqual((r.exit_code, r.reason, r.ran), (75, "no login: run `bw seat login kimi`", False))
        self.assertIsNone(self.fake.argv)

    def test_kimi_old_link_to_the_user_login_refuses_no_login(self):  # migration
        self.kimi()
        user = os.path.join(self.home, ".kimi-code", "credentials")
        os.makedirs(user)
        Path(user, "fixture-login.json").write_text('{"access_token": "USER"}')
        os.unlink(self.kimi_cred)
        os.symlink(os.path.join(user, "fixture-login.json"), self.kimi_cred)
        r = self.seat("kimi")
        self.assertEqual((r.exit_code, r.reason), (75, "no login: run `bw seat login kimi`"))
        self.assertIsNone(self.fake.argv)

    def test_kimi_run_holds_the_login_lock_exclusive(self):
        # n3: one kimi run at a time per seat, from check_run through the CLI's exit: two runs in two
        # worktrees share credentials/, so one could swap the file after the other's check.
        self.kimi()
        from seats import login
        seen = {}
        real = self.fake.__call__

        def look(argv, timeout, **kw):
            if argv[0] not in ("git",) and not (len(argv) == 2 and argv[1] == "--version"):
                with login.lock(self.state, "kimi", exclusive=True, wait=False) as held:
                    seen["attack could start"] = held
                with login.lock(self.state, "kimi", exclusive=False, wait=False) as held:
                    seen["second run could start"] = held
            return real(argv, timeout, **kw)
        r = run.run_seat(self.config, self.state, "kimi", "review x", target=self.wt, run=look, say=self.said.append)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(seen, {"attack could start": False, "second run could start": False})

    def test_kimi_busy_while_the_attack_holds_the_login(self):
        self.kimi()
        from seats import login
        with mock.patch.object(login, "LOCK_WAIT_S", 0.3), login.lock(self.state, "kimi", exclusive=True):
            r = self.seat("kimi")
        self.assertEqual((r.exit_code, r.ran), (75, False))
        self.assertTrue(r.reason.startswith("busy"), r.reason)
        self.assertIsNone(self.fake.argv)

    def test_a_second_kimi_run_waits_for_the_first(self):
        # A run that holds the lock for less than LOCK_WAIT_S: the second one waits, then runs.
        self.kimi()
        from seats import login
        import threading
        done = threading.Event()

        def hold():
            with login.lock(self.state, "kimi", exclusive=True):
                done.wait(0.5)
        t = threading.Thread(target=hold)
        with mock.patch.object(login, "LOCK_WAIT_S", 10):
            t.start()
            time.sleep(0.1)
            r = self.seat("kimi")
        t.join()
        self.assertTrue(r.ok, r.reason)

    def test_kimi_tampered_login_lock_is_a_refusal(self):  # n11: never an uncaught OSError
        self.kimi()
        d = os.path.join(self.state, "seats", "login-locks")
        os.makedirs(d, exist_ok=True)
        os.mkfifo(os.path.join(d, "kimi.lock"))
        r = self.seat("kimi")
        self.assertEqual((r.exit_code, r.ran), (75, False))
        self.assertIn("tampered", r.reason)
        self.assertIsNone(self.fake.argv)

    def test_kimi_run_keeps_other_regular_credential_entries(self):
        # A run never prunes credentials/: kimi's own refresh temp file there is not its to remove.
        self.kimi()
        creds = os.path.dirname(self.kimi_cred)
        Path(creds, "stale.tmp").write_text("x")
        r = self.seat("kimi")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(sorted(os.listdir(creds)), ["fixture-login.json", "stale.tmp"])

    def test_kimi_run_refuses_a_link_beside_the_credential(self):
        self.kimi()
        creds = os.path.dirname(self.kimi_cred)
        os.symlink(self.kimi_cred, os.path.join(creds, "extra.json"))
        r = self.seat("kimi")
        self.assertFalse(r.ok)
        self.assertIn("tampered", r.reason)
        self.assertTrue(os.path.lexists(os.path.join(creds, "extra.json")))

    def test_kimi_refreshed_credential_is_not_tampered(self):
        import test_seat_login as tsl
        self.kimi()
        tmp = self.kimi_cred + ".new"
        Path(tmp).write_bytes(tsl.cred_bytes("2"))  # a refresh: same account, new jti, iat, exp
        os.rename(tmp, self.kimi_cred)
        self.assertTrue(self.seat("kimi").ok)

    def test_kimi_fifo_credential_refused_tampered(self):
        self.kimi()
        os.unlink(self.kimi_cred)
        os.mkfifo(self.kimi_cred)
        r = self.seat("kimi")
        self.assertEqual((r.exit_code, r.reason), (75, "sandbox: seat home tampered: credentials/fixture-login.json"))
        self.assertIsNone(self.fake.argv)

    def test_kimi_run_never_opens_the_user_kimi_home(self):  # S9
        self.kimi()
        import test_seat_login as tsl
        user = os.path.join(self.home, ".kimi-code")
        os.makedirs(os.path.join(user, "credentials"))
        Path(user, "config.toml").write_text(KIMI_SOURCE.read_text())
        os.environ["KIMI_CODE_HOME"] = user
        opened = tsl.forbid_opens(self, user)
        r = self.seat("kimi")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(opened, [])

    def test_kimi_seed_tampered_refuses(self):
        self.kimi()
        os.makedirs(os.path.dirname(self.kimi_seed), exist_ok=True)
        os.mkfifo(self.kimi_seed)
        r = self.seat("kimi")
        self.assertEqual((r.exit_code, r.reason), (75, "sandbox: seat home tampered: config.toml"))
        self.assertIsNone(self.fake.argv)

    def test_kimi_seed_write_error_labelled_seed_not_tampered(self):
        self.kimi()
        for code in (errno.ENOSPC, errno.EXDEV):
            with mock.patch("seats.seed.write_seeds", side_effect=OSError(code, os.strerror(code))):
                r = self.seat("kimi")
            self.assertEqual((r.exit_code, r.reason), (75, f"sandbox: seat seed: {os.strerror(code)}"))
        self.assertIsNone(self.fake.argv)

    def test_exec_sandboxed_writes_no_seed(self):
        self.kimi()
        verify.issue_token(self.state, "kimi", time.time(), 600)
        self.fake.queue("/bin/echo", Result(0, "hi\n", "", False))
        with mock.patch("seats.seed.write_seeds") as w:
            r = run.exec_sandboxed(self.config, self.state, "kimi", self.wt, ["/bin/echo", "hi"], run=self.fake)
        self.assertEqual(r.rc, 0)
        w.assert_not_called()
        self.assertFalse(os.path.lexists(self.kimi_seed))

    def test_non_kimi_seat_writes_no_seed(self):
        self.assertTrue(self.seat().ok)
        self.assertFalse(os.path.lexists(os.path.join(self.state, "seats", "staging")))
        self.assertFalse(os.path.lexists(os.path.join(self.state, "seats", "homes", "astra", "config.toml")))

    def test_exec_control_argv_drops_ignore_flags(self):
        verify.issue_token(self.state, "opus", time.time(), 600)
        argv = run.control_argv(self.config["seats"]["opus"])
        for flag in adapters.CLAUDE_IGNORE:
            self.assertNotIn(flag, argv)
        self.assertEqual(argv[:2], ["claude", "-p"])
        self.assertEqual(run.control_argv(self.config["seats"]["astra"]),
                         adapters.CODEX.argv(self.config["seats"]["astra"], run.INPUT_PLACEHOLDER, False))
        self.fake.queue("claude", Result(0, "ok\n", "", False))
        r = run.exec_sandboxed(self.config, self.state, "opus", self.wt, argv, run=self.fake, input_text="reply ok")
        self.assertEqual(r.rc, 0)
        self.assertEqual(self.fake.stdin, "reply ok")
        self.assertNotIn("--safe-mode", self.fake.argv)

    def test_agy_bin_removed_before_each_run(self):
        # The seat may write gemini/antigravity-cli/bin (agy rewrites agentapi there): nothing it
        # leaves there may run in its next run.
        home = os.path.join(self.state, "seats", "homes", "gem")
        bin_dir = os.path.join(home, "gemini", "antigravity-cli", "bin")
        os.makedirs(os.path.join(bin_dir, "sub"))
        Path(bin_dir, "agentapi").write_text("#!/bin/sh\necho planted\n")
        outside = os.path.join(self.tmp.name, "outside"); os.makedirs(outside)
        Path(outside, "keep").write_text("x")
        os.symlink(outside, os.path.join(bin_dir, "sub", "link"))
        self.assertTrue(self.seat("gem").ok)
        self.assertFalse(os.path.lexists(bin_dir))
        self.assertTrue(Path(outside, "keep").exists())  # a link inside is unlinked, never followed
        verify.issue_token(self.state, "gem", time.time(), 600)
        os.makedirs(bin_dir); Path(bin_dir, "agentapi").write_text("x")
        run.exec_sandboxed(self.config, self.state, "gem", self.wt, ["agy", "--version"], run=self.fake)
        self.assertFalse(os.path.lexists(bin_dir))

    def test_agy_bin_scrub_refuses_a_linked_parent(self):
        from seats import adapters as ad
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as elsewhere:
            os.makedirs(os.path.join(elsewhere, "antigravity-cli", "bin"))
            os.symlink(elsewhere, os.path.join(d, "gemini"))
            with self.assertRaises(OSError):
                ad.scrub_dirs("agy", d)
            self.assertTrue(os.path.isdir(os.path.join(elsewhere, "antigravity-cli", "bin")))

    def test_agy_runs_on_its_own_gemini_dir(self):
        # --gemini_dir moves agy's config and state into the seat home; the keychain login still loads.
        self.assertTrue(self.seat("gem").ok)
        home = os.path.join(self.state, "seats", "homes", "gem")
        i = self.fake.argv.index("agy")
        self.assertEqual(self.fake.argv[i + 1], f"--gemini_dir={home}/gemini")
        argv = run.control_argv(self.config["seats"]["gem"])
        self.assertEqual(argv[:2], ["agy", f"--gemini_dir={run.HOME_PLACEHOLDER}/gemini"])
        verify.issue_token(self.state, "gem", time.time(), 600)
        run.exec_sandboxed(self.config, self.state, "gem", self.wt, argv, run=self.fake, input_text="reply ok")
        self.assertIn(f"--gemini_dir={home}/gemini", self.fake.argv)
        self.assertEqual(run.control_argv(self.config["seats"]["astra"])[:2], ["codex", "exec"])  # no home flag

    def test_dir_outside_its_worktree_refused(self):
        # A planted core.worktree aims git at another tree: the seat would read a dir it was not given.
        other = os.path.join(os.path.dirname(self.wt), "other")
        os.makedirs(other)
        git(self.wt, "config", "core.worktree", other)
        r = self.seat()
        self.assertFalse(r.ran)
        self.assertIn("not inside its git worktree", r.reason)

    def test_deny_read_env_adds_denies(self):
        extra = os.path.join(os.path.dirname(self.wt), "prod-state")
        real = grants.seat_grants
        with mock.patch.dict(os.environ, {run.DENY_READ_ENV: f"{extra}{os.pathsep}relative"}), \
                mock.patch.object(grants, "seat_grants", side_effect=real) as spy:
            self.assertTrue(self.seat().ok)
        self.assertEqual(spy.call_args.kwargs["deny_read"], [extra])
        self.assertNotIn(run.DENY_READ_ENV, self.fake.env)  # bw drops BW_* from the seat env

    def test_seat_reads_the_install_its_adapter_names(self):
        # codex links into PATH from a package dir under the home; under nono the seat must read it.
        real = grants.seat_grants
        with mock.patch.object(grants, "seat_grants", side_effect=real) as spy:
            self.assertTrue(self.seat().ok)
        self.assertEqual(spy.call_args.kwargs["installs"], ["codex"])
        self.assertEqual(adapters.CODEX.installs, ["codex"])
        self.assertEqual({n: a.installs for n, a in adapters.SEAT_ADAPTERS.items() if a.installs},
                         {"codex": ["codex"], "claude-code": ["claude"]})
        self.assertEqual(spy.call_args.kwargs["tool_dirs"], adapters.CODEX.tool_dirs)
        self.assertEqual([n for n, a in adapters.SEAT_ADAPTERS.items() if a.tool_dirs], ["pi"])

    def test_control_argv_trusts_project_files_for_pi(self):
        # pi -p loads no project-local file unless trusted: without the ignore flags alone, the control
        # would load nothing and prove nothing. The control adds --approve; the real argv never has it.
        seat = {"runtime": "pi", "model": "m"}
        argv = run.control_argv(seat)
        for flag in adapters.PI_IGNORE:
            self.assertNotIn(flag, argv)
        self.assertEqual(argv[-1:], ["--approve"])
        self.assertNotIn("--approve", adapters.PI.argv(seat, run.INPUT_PLACEHOLDER, False))
        self.assertEqual(adapters.CODEX.control_flags, [])

    def test_without_removes_flags_at_flag_positions_only(self):  # fix 6
        argv = ["claude", "-p", "--model", "user", "--append-system-prompt", "--safe-mode", "--safe-mode",
                "--setting-sources", "user", "--strict-mcp-config", "--setting-sources", "user,project"]
        self.assertEqual(run._without(argv, adapters.CLAUDE_IGNORE),
                         ["claude", "-p", "--model", "user", "--append-system-prompt", "--safe-mode",
                          "--setting-sources", "user,project"])
        self.assertEqual(run._without(["pi", "-p", "--no-skills", "--no-mcp"], adapters.PI_IGNORE), ["pi", "-p"])

    def test_exec_input_path_replaces_placeholder(self):
        verify.issue_token(self.state, "gem", time.time(), 600)
        argv = run.control_argv(self.config["seats"]["gem"])  # agy: the input comes by a file instruction
        self.fake.queue("agy", Result(0, "ok\n", "", False))
        run.exec_sandboxed(self.config, self.state, "gem", self.wt, argv, run=self.fake, input_text="reply ok")
        text = " ".join(self.fake.argv)
        self.assertNotIn(run.INPUT_PLACEHOLDER, text)
        self.assertIn(os.path.join(self.fake.env["TMPDIR"], "input.md"), text)

    def test_exec_entry(self):
        verify.issue_token(self.state, "astra", time.time(), 600)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(run, "exec_sandboxed", return_value=Result(3, "o\n", "e\n", False)) as m, \
                mock.patch.object(run, "load_config", return_value=self.config):
            code = run.main(["exec", "--seat", "astra", "-d", self.wt, "--", "/bin/sh", "-c", "echo x"], out=out, err=err)
        self.assertEqual((code, out.getvalue(), err.getvalue()), (3, "o\n", "e\n"))
        self.assertEqual(m.call_args.args[2:5], ("astra", self.wt, ["/bin/sh", "-c", "echo x"]))
        self.assertEqual(m.call_args.args[1], self.state)
        with mock.patch.object(run, "exec_sandboxed", return_value=Result(0, "", "", False)) as m, \
                mock.patch.object(run, "load_config", return_value=self.config):
            run.main(["exec", "--seat", "opus", "-d", self.wt, "--control", "reply ok"], out=out, err=err)
        self.assertEqual(m.call_args.args[4], run.control_argv(self.config["seats"]["opus"]))
        self.assertEqual(m.call_args.kwargs["input_text"], "reply ok")
        self.assertEqual(run.main(["exec", "--seat", "astra", "-d", self.wt], out=out, err=err), 2)  # no argv

    def test_disabled_unknown(self):
        self.config["seats"]["astra"]["enabled"] = False
        r = self.seat()
        self.assertEqual((r.exit_code, r.reason, r.ran), (75, "disabled", False))
        with self.assertRaises(KeyError):
            self.seat("nope")

    def test_login_missing(self):
        del os.environ["CLAUDE_CODE_OAUTH_TOKEN"]
        r = self.seat("opus")
        self.assertEqual(r.exit_code, 75)
        self.assertEqual(r.reason, adapters.LOGIN_HINT["claude-code"])

    def test_not_a_worktree(self):
        d = os.path.join(self.tmp.name, "plain")
        os.makedirs(d)
        r = self.seat(target=d)
        self.assertEqual((r.exit_code, r.reason), (75, "refused: not a git worktree"))

    def read_repo(self):
        d = os.path.join(os.path.realpath(self.tmp.name), "code", "other")
        os.makedirs(d)
        for a in (["init", "-q"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "i"]):
            subprocess.run(["git", "-C", d, *a], check=True, capture_output=True)
        return d

    def test_a_read_dir_reaches_the_grant_read_only(self):
        d = self.read_repo()
        seen = []
        real = grants.seat_grants

        def spy(*a, **kw):
            seen.append(kw.get("reads"))
            return real(*a, **kw)
        with mock.patch.object(grants, "seat_grants", spy):
            r = self.seat(reads=[(d, os.path.join(d, ".git"))])
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(seen, [[{"worktree": d, "common_dir": os.path.join(d, ".git")}]])

    def test_a_read_dir_that_changed_is_refused_before_the_run(self):
        d = self.read_repo()
        r = self.seat(reads=[(d, os.path.join(self.tmp.name, "elsewhere"))])
        self.assertEqual(r.exit_code, 75)
        self.assertIn("refused: a read dir changed since it was checked", r.reason)
        self.assertIsNone(self.fake.argv)  # the seat CLI never ran

    def test_timeout(self):
        self.fake.queue("codex", Result(124, "", "", True))
        r = self.seat()
        self.assertEqual((r.exit_code, r.reason, r.ok, r.ran), (124, "timeout", False, True))
        self.assertEqual(self.usage()[-1]["reason"], "timeout")

    def test_hostile_covered_by_ignore_flag_runs(self):  # ruling H-ignore
        Path(self.wt, ".mcp.json").write_text("{}")
        r = self.seat("opus")
        self.assertTrue(r.ok, r.reason)
        self.assertIn("--strict-mcp-config", self.fake.argv)

    def test_hostile_repo_refused(self):  # a file no ignore flag on the argv covers
        os.makedirs(os.path.join(self.wt, ".claude", "commands"))
        r = self.seat("opus")
        self.assertEqual((r.exit_code, r.reason), (75, "hostile: .claude/commands loads code for claude-code"))
        self.assertIsNone(self.fake.argv)

    def test_hostile_refused_without_ignore_flag(self):
        self.config["seats"]["opus"]["args"] = ["--setting-sources", "user,project"]
        self._pass("opus")  # args are in the seat key
        os.makedirs(os.path.join(self.wt, ".claude"))
        Path(self.wt, ".claude", "settings.json").write_text(json.dumps({"hooks": {}}))
        r = self.seat("opus")
        self.assertEqual(r.reason, "hostile: .claude/settings.json loads code for claude-code")

    def test_hostile_codex_always_refused(self):  # codex has no ignore flags
        os.makedirs(os.path.join(self.wt, ".codex"))
        Path(self.wt, ".codex", "config.toml").write_text("x = 1\n")
        self.assertEqual(self.seat().reason, "hostile: .codex/config.toml loads code for codex")

    def test_env_allowlist(self):  # R13
        with mock.patch.dict(os.environ, {"OTHER_API_KEY": "x", "BW_PANEL": "1", "LC_ALL": "C"}):
            self.assertTrue(self.seat("opus").ok)
        env = self.fake.env
        self.assertNotIn("OTHER_API_KEY", env); self.assertNotIn("BW_PANEL", env); self.assertNotIn("BW_STATE_DIR", env)
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "tok-test")
        self.assertEqual(env["LC_ALL"], "C")
        self.seat()
        self.assertEqual(self.fake.env["CODEX_HOME"], os.path.join(self.state, "seats", "homes", "astra"))

    def test_target_overlaps_state(self):
        inner = os.path.join(self.state, "repo")
        make_repo(inner)
        r = self.seat(target=inner)
        self.assertEqual(r.exit_code, 75)
        self.assertTrue(r.reason.startswith("sandbox: refusing: "), r.reason)

    def test_quote_in_path(self):
        q = os.path.join(self.tmp.name, 'we"ird')
        make_repo(q)
        r = self.seat(target=q)
        self.assertEqual(r.exit_code, 75)
        self.assertTrue(r.reason.startswith("sandbox: refusing a sandbox path "), r.reason)

    def test_busy(self):
        with sessions.run_lock(self.state, "astra", self.wt):
            r = self.seat()
        self.assertEqual((r.exit_code, r.reason, r.ran), (75, "busy", False))
        self.assertIsNone(self.fake.argv)

    def test_sandbox_start_failure(self):
        self.fake.queue("codex", Result(71, "", "sandbox-exec: sandbox_apply: Operation not permitted\n", False))
        r = self.seat()
        self.assertEqual((r.exit_code, r.reason, r.ran),
                         (75, "sandbox: sandbox-exec: sandbox_apply: Operation not permitted", False))

    # ---- scratch, output, interrupts ----

    def test_tmpdir_in_scratch_root(self):
        self.seat()
        root = grants.seat_scratch_root()
        for k in ("TMPDIR", "NODE_COMPILE_CACHE", "CLAUDE_CODE_TMPDIR"):
            self.assertTrue(self.fake.env[k].startswith(root + "/astra-"), self.fake.env[k])

    def test_scratch_removed(self):
        before = self.scratch_dirs()
        self.seat()
        self.fake.queue("codex", Result(124, "", "", True)); self.seat()
        self.fake.queue("codex", "error"); self.seat()
        self.assertEqual(self.scratch_dirs(), before)

    def test_interrupted(self):
        before = self.scratch_dirs()
        self.fake.raise_ = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.seat()
        row = self.usage()[-1]
        self.assertEqual((row["reason"], row["ok"], row["ran"]), ("interrupted", False, True))
        self.assertEqual(self.scratch_dirs(), before)
        self.assertTrue(lock_free(self.state, "codex"))
        self.fake.raise_ = SystemExit(143)
        with mock.patch("seats.run._row", wraps=run._row) as row_of, self.assertRaises(SystemExit):
            self.seat()
        self.assertEqual(self.usage()[-1]["reason"], "interrupted")
        result = row_of.call_args[0][0]
        self.assertEqual((result.reason, result.exit_code), ("interrupted", 143))

    def test_out_and_transcript(self):
        out, tr = os.path.join(self.tmp.name, "answer.md"), os.path.join(self.tmp.name, "t.txt")
        self.seat(out=out, transcript=tr)
        self.assertEqual(Path(out).read_text(), "No significant findings.")
        self.assertEqual(stat.S_IMODE(os.stat(out).st_mode), 0o600)
        d = FIX / "codex"
        self.assertEqual(Path(tr).read_text(), (d / "ok.stdout").read_text() + (d / "ok.stderr").read_text())

    def test_transcript_keeps_the_last_event_on_its_own_line(self):
        tr = os.path.join(self.tmp.name, "t.txt")
        self.fake.queue("codex", Result(0, '{"type": "x"}', "warn\n", False))
        self.seat(transcript=tr)
        self.assertEqual(Path(tr).read_text(), '{"type": "x"}\nwarn\n')

    def test_hostile_refusal_before_the_brief(self):  # no git work in a repo bw refuses
        os.makedirs(os.path.join(self.wt, ".claude", "commands"))
        with mock.patch.object(brief, "build", side_effect=AssertionError("brief built")):
            r = self.seat("opus", brief=True)
        self.assertTrue(r.reason.startswith("hostile:"), r.reason)

    def test_sandbox_line_after_a_real_run_is_not_a_refusal(self):
        self.fake.queue("codex", Result(1, '{"type": "turn.failed", "error": {"message": "boom"}}\n',
                                        "nono: note\n", False))
        r = self.seat()
        self.assertTrue(r.ran)
        self.fake.queue("codex", Result(1, "", "nono: could not apply the profile\n", False))
        r = self.seat()
        self.assertFalse(r.ran)
        self.assertTrue(r.reason.startswith("sandbox: nono"), r.reason)

    def test_seat_process_group_reaped(self):
        self.seat()
        self.assertTrue(self.fake.reap)

    def test_error_reason_redacted(self):
        self.fake.queue("codex", Result(1, "", "error: API_KEY=abc123 bad " + "x" * 300 + "\n", False))
        r = self.seat()
        self.assertTrue(r.reason.startswith("error: "), r.reason)
        self.assertIn("[REDACTED]", r.reason); self.assertNotIn("abc123", r.reason)
        self.assertLessEqual(len(r.reason), 200)

    def test_error_fixture(self):
        self.fake.queue("codex", "error")
        r = self.seat()
        self.assertEqual((r.reason, r.exit_code, r.ok), ("error: stream disconnected before completion", 1, False))
        self.assertIsNone(caps.read(self.state, "astra", time.time()))

    # ---- run rows ----

    def test_ok_run_writes_one_start_and_one_end(self):
        r = self.seat()
        s, e = self.runs()
        self.assertEqual((s["phase"], e["phase"], e["run_id"], r.run_id), ("start", "end", s["run_id"], s["run_id"]))
        self.assertTrue(runs.RUN_ID.fullmatch(s["run_id"]))
        self.assertEqual((s["seat"], s["source"], s["pid"], s["host"], s["dir"]),
                         ("astra", "bw", os.getpid(), socket.gethostname(), self.wt))
        self.assertEqual((s["model"], s["label"]), (self.config["seats"]["astra"]["model"], "review x"))
        self.assertEqual((e["ok"], e["reason"], e["seat"], e["dir"]), (True, None, "astra", self.wt))
        self.assertIsInstance(e["duration_s"], float)
        u = self.usage()[-1]
        self.assertEqual((u["type"], u["run_id"]), ("usage", s["run_id"]))  # the usage row, not the end row

    def assert_one_end(self, queued, reason):
        self.fake.queue("codex", queued)
        r = self.seat(fallback=False)
        self.assertEqual([x["phase"] for x in self.runs()], ["start", "end"])
        e = self.runs()[-1]
        self.assertFalse(e["ok"])
        if callable(reason):
            self.assertTrue(reason(e["reason"]), e["reason"])
        else:
            self.assertEqual(e["reason"], reason)
        self.assertEqual(self.usage()[-1]["run_id"], e["run_id"])
        return r

    # One test per path, so a usage-cap case never leaves a cap armed for a later case (each test has a fresh state).
    def test_timeout_ends_once(self):
        self.assert_one_end(Result(124, "", "", True), "timeout")

    def test_usage_cap_ends_once(self):
        self.assert_one_end("usage_limit", "usage cap")

    def test_error_ends_once(self):
        self.assert_one_end("error", lambda r: r.startswith("error: "))

    def test_interrupt_ends_once(self):
        self.fake.raise_ = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.seat()
        self.assertEqual([r["phase"] for r in self.runs()], ["start", "end"])
        self.assertEqual(self.runs()[-1]["reason"], "interrupted")

    def test_exception_ends_once(self):
        self.fake.raise_ = RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            self.seat()
        self.assertEqual([r["phase"] for r in self.runs()], ["start", "end"])
        self.assertEqual((self.runs()[-1]["reason"], self.runs()[-1]["ok"]), ("error", False))

    def test_sandbox_refusal_after_the_run_ends_refused(self):
        self.fake.queue("codex", Result(1, "", "sandbox-exec: denied\n", False))
        r = self.seat()
        self.assertFalse(r.ran)
        self.assertEqual([x["phase"] for x in self.runs()], ["start", "end"])
        self.assertEqual(self.runs()[-1]["reason"], "refused")
        self.assertEqual(self.usage()[-1]["run_id"], self.runs()[-1]["run_id"])

    def test_refusal_before_execute_writes_no_run_row(self):
        os.makedirs(os.path.join(self.wt, ".claude", "commands"))
        self.seat("opus")
        self.assertEqual(self.runs(), [])
        self.assertNotIn("run_id", self.usage()[-1])

    def test_start_append_failure_still_runs(self):
        with mock.patch("lead.runs.store.append", side_effect=[OSError("ro")] + [None] * 5):
            self.assertTrue(self.seat().ok)
        self.assertTrue(any("run start not recorded" in s for s in self.said))

    def test_end_append_failure_keeps_the_result(self):
        with mock.patch("lead.runs.store.append", side_effect=[None, None, OSError("ro")]):
            self.assertTrue(self.seat().ok)
        self.assertTrue(any("run end not recorded" in s for s in self.said))

    def test_stand_in_is_its_own_run_and_keeps_panel_fields(self):  # cap astra -> gem stands in
        caps.arm(self.state, "astra", time.time(), 5)
        self.seat(panel="p0123abc", lead_session="0123456789ab", label="design round 1")
        s = [r for r in self.runs() if r["phase"] == "start"][-1]
        self.assertEqual((s["seat"], s["stand_in_for"], s["panel"], s["session_id"], s["label"]),
                         ("gem", "astra", "p0123abc", "0123456789ab", "design round 1"))

    def test_stand_in_after_a_run_is_a_second_run(self):
        self.fake.queue("codex", "usage_limit")
        r = self.seat()
        starts = [x for x in self.runs() if x["phase"] == "start"]
        self.assertEqual([(x["seat"], x.get("stand_in_for")) for x in starts], [("astra", None), ("gem", "astra")])
        self.assertNotEqual(starts[0]["run_id"], starts[1]["run_id"])
        self.assertEqual(r.run_id, starts[1]["run_id"])
        self.assertEqual([x["phase"] for x in self.runs()], ["start", "end", "start", "end"])

    def test_panel_fields_reach_the_start_row(self):
        self.seat(panel="p0123abc", lead_session="0123456789ab", label="design \x1b[2J round 1",
                  stand_in_label="astra")
        s = self.runs()[0]
        self.assertEqual((s["panel"], s["session_id"], s["stand_in_for"]), ("p0123abc", "0123456789ab", "astra"))
        self.assertNotIn("\x1b", s["label"])
        self.assertTrue(s["label"].startswith("design"))

    def test_ctx_peak_from_live_usage_and_never_raises(self):
        with mock.patch("seats.live.live_usage", return_value={"ctx_peak": 777}) as lu:
            self.seat()
        self.assertEqual(self.runs()[-1]["ctx_peak"], 777)
        self.assertEqual(lu.call_args.args[:4], ("codex", os.path.join(self.state, "seats", "homes", "astra"),
                                                 "sess-0001", self.wt))
        with mock.patch("seats.live.live_usage", side_effect=RuntimeError("x")):
            self.assertTrue(self.seat().ok)
        self.assertIsNone(self.runs()[-1]["ctx_peak"])

    def test_result_json(self):
        r = self.seat()
        j = run.result_json(r)
        self.assertEqual(set(j), {"v", *run.SeatResult._fields} - {"answer"})
        self.assertEqual(j["v"], 1)
        json.dumps(j)


if __name__ == "__main__":
    unittest.main()
