import contextlib, io, json, os, pty, select, shutil, signal, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "metrics"))
import store  # noqa: E402
from metrics import limits  # noqa: E402
from lead import proc, quota, runner  # noqa: E402
from lead.guard import AGY_AWAITS  # noqa: E402

DRIVER = str(HERE / "fixtures" / "run_runner.py")
BW = str(ROOT / "bin" / "bw")
GITENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def wait_for(pred, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


class RunnerCase(unittest.TestCase):
    def make_tmp(self):
        return tempfile.TemporaryDirectory()

    def config(self, root):
        return {"schema_version": 2,
                "plans": {"pa": {"billing": "plan", "quota": "statusline"}, "pb": {"billing": "plan", "quota": "probe"}},
                "leads": {"la": {"runtime": "codex", "model": "a", "plan": "pa"},
                          "lb": {"runtime": "pi", "model": "b", "plan": "pb"}},
                "seats": {"s1": {"runtime": "codex", "model": "x", "roles": ["review"]}},
                "profiles": {"p": {"lead_order": ["la", "lb"]}}, "default_profile": "p",
                "state_dir": str(root / "state"), "metrics_log": str(root / "metrics.jsonl")}

    def setUp(self):
        self.tmp = self.make_tmp()
        root = Path(os.path.realpath(self.tmp.name))
        self.repo = root / "app"; self.repo.mkdir()
        for a in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "init"]):
            subprocess.run(["git", "-C", str(self.repo), *a], check=True, env=GITENV)
        self.state = root / "state"; self.out = root / "out"; self.out.mkdir()
        self.log = root / "metrics.jsonl"
        cfg = self.config(root)
        self.cfg = root / "config.json"; self.cfg.write_text(json.dumps(cfg))
        self.env = {**os.environ, "FAKE_OUT": str(self.out), "BW_PROBE_SECONDS": "0.3", "BW_STOP_GRACE": "0.5",
                    "BALANCEWHEEL_CONFIG": str(self.cfg),
                    "BW_ORCA_SUPPORT": str(root / "no-orca"), "BW_CCSWITCH_DIR": str(root / "no-cc-switch"),
                    # never the real claude: the live pane check at a claude-code launch calls the fake
                    "BW_CLAUDE_CMD": json.dumps([sys.executable, str(HERE / "fixtures" / "fake_claude.py")]),
                    "FAKE_CLAUDE_LOG": str(self.out / "claude-calls.jsonl")}
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()
            if p.stdout:
                p.stdout.close()
        for f in self.out.glob("*.json"):
            try:
                os.killpg(json.loads(f.read_text())["pgid"], signal.SIGKILL)
            except (ProcessLookupError, PermissionError, ValueError, KeyError, TypeError):
                pass
        self.tmp.cleanup()

    def start(self, *extra, env=None):
        p = subprocess.Popen([sys.executable, DRIVER, str(self.cfg), str(self.repo), *extra], env={**self.env, **(env or {})},
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, stdin=subprocess.DEVNULL)
        self.procs.append(p)
        return p

    def fake(self, name):
        f = self.out / f"{name}.json"
        return json.loads(f.read_text()) if f.exists() else None

    def events(self, kind):
        return store.load(str(self.log))[kind] if self.log.exists() else []


class CodexBypassStart(RunnerCase):
    def config(self, root):
        c = super().config(root)
        c["schema_version"] = 3
        c["leads"]["la"]["autonomy"] = "bypass"
        c["leads"]["lb"]["autonomy"] = "bypass"
        return c

    def test_launch_carries_the_mcp_flags(self):
        p = self.start("--verified", "--contained-by-bw", "codex", "--codex-check", "-c,mcp_servers.x.enabled=false",
                       env={"FAKE_MODE_a": "exit"})
        p.communicate(timeout=60)
        argv = self.fake("a")["argv"]
        self.assertEqual(argv[argv.index("--mcp-off") + 1:argv.index("--mcp-off") + 3], ["-c", "mcp_servers.x.enabled=false"])

    def test_a_failed_check_refuses_before_launch(self):
        p = self.start("--verified", "--codex-check", "FAIL:stub reason")
        out = p.communicate(timeout=60)[0]
        self.assertIn("bw: la cannot start: stub reason", out)
        self.assertIsNone(self.fake("a"))

    def test_no_login_refuses_before_launch(self):
        p = self.start("--verified")
        out = p.communicate(timeout=60)[0]
        self.assertIn("bw: la cannot start: a Codex bypass lead has its own login", out)
        self.assertIn("codex login", out)
        self.assertIsNone(self.fake("a"))


class Runner(RunnerCase):
    def test_second_runner_refused_while_first_holds_lock(self):
        self.start()
        self.assertTrue(wait_for(lambda: self.fake("a")))
        second = self.start()
        self.assertEqual(second.wait(10), 3)
        self.assertIn("already has a lead: la", second.stdout.read())

    def test_lock_held_after_runner_sigkill_while_child_lives(self):
        first = self.start()
        self.assertTrue(wait_for(lambda: self.fake("a")))
        first.kill(); first.wait()
        child = self.fake("a")["pid"]
        second = self.start()
        self.assertEqual(second.wait(10), 3, "lock released while the lead still runs")
        os.killpg(self.fake("a")["pgid"], signal.SIGKILL)
        self.assertTrue(wait_for(lambda: not _alive(child)))
        (self.out / "a.json").unlink()
        third = self.start(env={"FAKE_MODE_a": "exit"})
        self.assertEqual(third.wait(15), 0, third.stdout.read())
        lost = [s for s in self.events("sessions") if s["end_reason"] == "lost"]
        self.assertEqual(len(lost), 1)

    def test_cap_switches_after_group_confirmed_gone(self):
        p = self.start(env={"FAKE_MODE_a": "ignore_term", "FAKE_MODE_b": "exit"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        self.assertEqual(p.wait(20), 0, p.stdout.read())
        b = self.fake("b")
        self.assertIsNotNone(b, "the next lead never started")
        self.assertEqual(b["earlier_alive"], [], "next lead started while the capped one was alive")
        self.assertIn("@next handoff", " ".join(b["argv"]))
        self.assertEqual([e["reason"] for e in self.events("leads")], ["capped"])
        self.assertEqual(sorted(self.events("leads")[0]["quota"]), ["pa", "pb"])
        for plan, q in self.events("leads")[0]["quota"].items():
            self.assertNotIn("cross_check", q, plan)  # Orca's numbers on a statusline plan are display only
        reasons = sorted(s["end_reason"] for s in self.events("sessions"))
        self.assertEqual(reasons, ["exit", "switch"])

    def test_cap_signal_from_inside_the_sandbox_switches(self):
        p = self.start(env={"FAKE_MODE_a": "sleep", "FAKE_MODE_b": "exit"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        import hashlib
        key = hashlib.sha1(os.path.realpath(str(self.repo)).encode()).hexdigest()[:12]
        (self.state / "handoffs" / key / "cap-signal").write_text("")
        self.assertEqual(p.wait(20), 0, p.stdout.read())
        self.assertEqual([e["reason"] for e in self.events("leads")], ["capped"])

    def test_cap_signal_directory_does_not_kill_the_session(self):
        import hashlib
        key = hashlib.sha1(os.path.realpath(str(self.repo)).encode()).hexdigest()[:12]
        p = self.start(env={"FAKE_MODE_a": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        sig = self.state / "handoffs" / key / "cap-signal"
        sig.mkdir()
        (sig / "x").write_text("")  # not empty: rmdir cannot clear it either
        time.sleep(1.5)  # several polls
        self.assertIsNone(p.poll(), "bw died on a cap-signal directory")
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        out = p.communicate(timeout=15)[0]
        self.assertEqual(p.returncode, 0, out)
        self.assertNotIn("Traceback", out)
        self.assertEqual(out.count("cap-signal could not be removed"), 1, out)
        self.assertEqual(self.events("leads"), [])  # no cap recorded from it

    def test_all_capped_keeps_session(self):
        p = self.start(env={"FAKE_MODE_a": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        # The spare plan first: between the two writes bw must not see a free lead, or it switches to it.
        for plan in ("pb", "pa"):
            quota.record_cap(str(self.state), plan, time.time(), resets_at=time.time() + 3600)
        time.sleep(1.2)
        self.assertIsNone(p.poll())
        self.assertTrue(_alive(self.fake("a")["pid"]))
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        self.assertEqual(p.wait(10), 0)
        self.assertEqual(self.events("leads"), [])

    def test_all_capped_at_start_refuses_to_launch(self):
        for plan in ("pa", "pb"):
            quota.record_cap(str(self.state), plan, time.time(), resets_at=time.time() + 3600)
        p = self.start()
        self.assertEqual(p.wait(10), 6)
        self.assertIn("all leads capped", p.stdout.read())
        self.assertIsNone(self.fake("a"))

    def test_leftover_descendant_stopped_at_exit(self):
        p = self.start(env={"FAKE_MODE_a": "exit", "FAKE_SPAWN_a": "1"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        child = json.loads((self.out / "a-child.json").read_text())["pid"]
        self.assertTrue(wait_for(lambda: not _alive(child), 5), "a descendant in the lead's group outlived the session")

    def test_lost_session_logged_once_even_on_early_exit(self):
        from lead.runner import Lock
        import hashlib
        key = hashlib.sha1(os.path.realpath(str(self.repo)).encode()).hexdigest()[:12]
        lk = Lock(str(self.state), key); lk.write({"session_id": "dead1", "lead": "la"}); os.close(lk.fd)
        for plan in ("pa", "pb"):
            quota.record_cap(str(self.state), plan, time.time(), resets_at=time.time() + 3600)
        self.assertEqual(self.start().wait(10), 6)
        self.assertEqual(self.start().wait(10), 6)
        lost = [s for s in self.events("sessions") if s["end_reason"] == "lost"]
        self.assertEqual(len(lost), 1)

    def test_return_logged_at_boundary(self):
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        p = self.start(env={"FAKE_MODE_b": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("b")))
        # pa's cap passes while b leads. A short cap from the start could pass before bw starts on a busy machine.
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 0.2)
        time.sleep(0.5)
        os.killpg(self.fake("b")["pgid"], signal.SIGTERM)
        self.assertEqual(p.wait(10), 0)
        out = p.stdout.read()
        self.assertIn("la is available again", out)
        self.assertEqual([e["reason"] for e in self.events("leads")], ["returned"])

    def test_pin_and_auto(self):
        p = self.start("--use", "lb", env={"FAKE_MODE_b": "exit"})
        self.assertEqual(p.wait(10), 0)
        self.assertIsNotNone(self.fake("b"))
        pins = json.loads((self.state / "leads.json").read_text())
        self.assertIn("lb", pins.values())
        (self.out / "b.json").unlink()
        p = self.start("--auto", env={"FAKE_MODE_a": "exit"})
        self.assertEqual(p.wait(10), 0)
        self.assertIsNotNone(self.fake("a"))
        self.assertEqual(json.loads((self.state / "leads.json").read_text()), {})

    def test_use_once_leads_without_a_pin(self):
        p = self.start("--use", "lb", "--once", env={"FAKE_MODE_b": "exit"})
        self.assertEqual(p.wait(10), 0)
        self.assertIsNotNone(self.fake("b"))
        pins = self.state / "leads.json"
        self.assertEqual(json.loads(pins.read_text()) if pins.exists() else {}, {})
        self.assertEqual([e["reason"] for e in self.events("leads") if e.get("reason") == "override"], ["override"])

    def test_use_once_refuses_a_capped_lead(self):
        from lead import quota
        quota.record_cap(str(self.state), "pb", time.time(), resets_at=time.time() + 3600)
        p = self.start("--use", "lb", "--once", env={"FAKE_MODE_a": "exit", "FAKE_MODE_b": "exit"})
        self.assertNotEqual(p.wait(10), 0)
        self.assertIn("lb cannot start now", p.stdout.read())
        self.assertIsNone(self.fake("a"))

    def test_unverified_runtime_refused_with_verify_hint(self):
        p = self.start("--contained-by-bw", "codex")
        self.assertEqual(p.wait(10), 4)
        self.assertIn("bw sandbox verify codex", p.stdout.read())
        self.assertIsNone(self.fake("a"))

    def test_scratch_removed_after_bw_error_post_exit(self):
        tmpdir = self.out.parent / "tmpdir"; tmpdir.mkdir()
        p = self.start("--contained-by-bw", "codex", "--verified", "--fail-in-caps",
                       env={"TMPDIR": str(tmpdir), "BW_PROBE_SECONDS": "0", "FAKE_MODE_a": "exit"})
        out = p.communicate(timeout=30)[0]
        self.assertNotEqual(p.returncode, 0, out)
        self.assertIn("injected failure after the lead exited", out)
        self.assertIsNotNone(self.fake("a"), out)
        scratch = [l.split(" ", 1)[1] for l in out.splitlines() if l.startswith("SCRATCH ")]
        self.assertEqual(len(scratch), 1, out)
        self.assertEqual(os.path.dirname(os.path.realpath(scratch[0])), os.path.realpath(tmpdir))
        self.assertEqual([n for n in os.listdir(tmpdir) if n.startswith("bw-lead-")], [])

    def test_child_gets_foreground_and_runner_survives_ctrl_c(self):
        self.foreground_then_ctrl_c()

    def test_lead_has_the_terminal_from_its_first_instruction(self):
        # A busy machine can stop bw right after it starts the lead. A lead without the terminal stops
        # itself (SIGTTOU) as soon as it changes the terminal's settings.
        self.foreground_then_ctrl_c("--late-terminal")

    def test_bw_has_the_terminal_back_when_the_lead_cannot_start(self):
        pid, fd = pty.fork()
        if pid == 0:  # a shell stand-in: it runs bw in this session, then says who owns the terminal
            os.environ.update(self.env)
            os.execv(sys.executable, [sys.executable, "-c",
                                      "import os, runpy, sys\n"
                                      "sys.argv = sys.argv[1:]\n"
                                      "try: runpy.run_path(sys.argv[0], run_name='__main__')\n"
                                      "except SystemExit: pass\n"
                                      "print('OWNER', os.tcgetpgrp(0) == os.getpgrp(), flush=True)",
                                      DRIVER, str(self.cfg), str(self.repo), "--missing-binary", "codex"])
        buf, end = b"", time.time() + 30
        while b"OWNER" not in buf and time.time() < end:
            if select.select([fd], [], [], 0.2)[0]:
                try:
                    buf += os.read(fd, 1024)
                except OSError:
                    break
        time.sleep(0.2)
        with contextlib.suppress(OSError):
            if select.select([fd], [], [], 0)[0]:
                buf += os.read(fd, 1024)
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        os.close(fd)
        out = buf.decode(errors="replace")
        self.assertIn("could not start (FileNotFoundError", out)
        self.assertIn("OWNER True", out)

    def foreground_then_ctrl_c(self, *flags):
        pid, fd = pty.fork()
        if pid == 0:
            os.environ.update(self.env)
            os.execv(sys.executable, [sys.executable, DRIVER, str(self.cfg), str(self.repo), *flags])
        # A lead that never gets the terminal would block the reads below: the end of bw ends them.
        stuck = threading.Timer(60, os.kill, (pid, signal.SIGKILL))
        stuck.start()
        self.addCleanup(stuck.cancel)
        buf = b""
        end = time.time() + 15
        while b"FAKE a started" not in buf and time.time() < end:
            try:
                buf += os.read(fd, 1024)
            except OSError:
                break
        self.assertTrue(wait_for(lambda: self.fake("a")))
        self.assertTrue(self.fake("a")["foreground"], "lead did not get the terminal")
        os.write(fd, b"\x03")  # Ctrl-C goes to the foreground group: the lead, not bw
        while time.time() < end:
            try:
                chunk = os.read(fd, 1024)
                if not chunk:
                    break
                buf += chunk
            except OSError:
                break
        _, status = os.waitpid(pid, 0)
        stuck.cancel()
        self.assertEqual(os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else status >> 8, 0, buf.decode(errors="replace"))
        self.assertEqual([s["end_reason"] for s in self.events("sessions")], ["exit"])

    def test_status_shows_unknown_and_v0_scope_note(self):
        r = subprocess.run([sys.executable, BW, "status"], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("pa (plan): quota unknown", r.stdout)
        self.assertIn("bw cap <plan>", r.stdout)

    def test_config_warnings_printed_once_on_stderr(self):
        obj = json.loads(self.cfg.read_text())
        obj["tools"] = {"x": {"update": ["x", "up"], "runtime": "pi", "foo": 1}}
        self.cfg.write_text(json.dumps(obj))
        r = subprocess.run([sys.executable, BW, "status"], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr.count("bw: config warning: tools.x.foo: unknown key (ignored)"), 1, r.stderr)
        self.assertNotIn("config warning", r.stdout)

    def test_bw_cap_records_cap(self):
        r = subprocess.run([sys.executable, BW, "cap", "pb"], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("pb", quota.read_caps(str(self.state), time.time(), 5))

class RuntimeLocks(RunnerCase):
    def exclusive(self, runtime):
        from lead.locks import RuntimeLock
        lk = RuntimeLock(str(self.state), runtime)
        try:
            return lk.try_exclusive()
        finally:
            lk.release()

    def verify_probes(self):
        f = self.out / "verify-lock.jsonl"
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []

    def test_runtime_lock_held_before_verification_check(self):
        p = self.start("--probe-lock-in-verify", env={"FAKE_MODE_a": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        self.assertEqual(self.verify_probes(), [{"runtime": "codex", "exclusive": "False"}])
        self.assertTrue(self.exclusive("codex"), "the runtime lock outlived the session")

    def test_lead_child_keeps_runtime_lock_after_runner_sigkill(self):
        first = self.start()
        self.assertTrue(wait_for(lambda: self.fake("a")))
        self.assertFalse(self.exclusive("codex"))
        first.kill(); first.wait()
        child = self.fake("a")["pid"]
        self.assertFalse(self.exclusive("codex"), "runtime lock released while the lead still runs")
        os.killpg(self.fake("a")["pgid"], signal.SIGKILL)
        self.assertTrue(wait_for(lambda: not _alive(child)))
        self.assertTrue(wait_for(lambda: self.exclusive("codex"), 5))

    def test_switch_takes_new_runtime_lock(self):
        p = self.start("--probe-lock-in-verify", env={"FAKE_MODE_a": "sleep", "FAKE_MODE_b": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        self.assertTrue(wait_for(lambda: self.fake("b")), "the next lead never started")
        self.assertEqual(self.verify_probes(), [{"runtime": "codex", "exclusive": "False"},
                                                {"runtime": "pi", "exclusive": "False"}])
        self.assertFalse(self.exclusive("pi"), "the new lead runs without its runtime lock")
        self.assertTrue(self.exclusive("codex"), "the old runtime lock outlived its lead")
        os.killpg(self.fake("b")["pgid"], signal.SIGTERM)
        self.assertEqual(p.wait(10), 0, p.stdout.read())
        self.assertTrue(self.exclusive("pi"))

    def hold_exclusive(self, runtime):
        from lead.locks import RuntimeLock
        lk = RuntimeLock(str(self.state), runtime)
        self.assertTrue(lk.try_exclusive())
        self.addCleanup(lk.release)
        return lk

    def lines(self, p):
        got = []

        fd = os.dup(p.stdout.fileno())  # our own copy: tearDown's close of p.stdout cannot wait on this reader

        def pump():
            buf = b""
            try:
                while True:
                    chunk = os.read(fd, 4096)
                    if not chunk:
                        break
                    buf += chunk
                    *done, buf = buf.split(b"\n")
                    got.extend(l.decode(errors="replace") + "\n" for l in done)
            finally:
                os.close(fd)
        threading.Thread(target=pump, daemon=True).start()
        return got

    def test_start_waits_for_an_update_and_says_so_once(self):
        held = self.hold_exclusive("codex")
        p = self.start(env={"FAKE_MODE_a": "exit"})
        out = self.lines(p)
        self.assertTrue(wait_for(lambda: any("waiting for the codex update to finish" in l for l in out), 5), out)
        time.sleep(0.5)
        self.assertIsNone(self.fake("a"), "the lead started while its runtime was being updated")
        held.release()
        self.assertEqual(p.wait(15), 0, "".join(out))
        self.assertIsNotNone(self.fake("a"))
        self.assertEqual(sum("waiting for the codex update" in l for l in out), 1, out)

    def test_switch_check_does_not_block_on_an_update(self):
        p = self.start(env={"FAKE_MODE_a": "sleep", "FAKE_MODE_b": "sleep"})
        out = self.lines(p)
        self.assertTrue(wait_for(lambda: self.fake("a")))
        held = self.hold_exclusive("pi")
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        self.assertTrue(wait_for(lambda: any("staying on la: pi is being updated" in l for l in out), 5), out)
        time.sleep(1.0)  # several polls (0.3 s) pass with the lock still held: no switch, no hang
        self.assertIsNone(self.fake("b"), "switched to a runtime that is being updated")
        self.assertIsNone(p.poll())
        held.release()
        self.assertTrue(wait_for(lambda: self.fake("b"), 5), "".join(out))  # retried at a later poll
        os.killpg(self.fake("b")["pgid"], signal.SIGTERM)
        self.assertEqual(p.wait(10), 0, "".join(out))
        self.assertEqual(sum("is being updated" in l for l in out), 1, out)

    def test_inherited_runtime_lock_fd_is_read_only(self):
        p = self.start(env={"FAKE_MODE_a": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        ino = os.stat(self.state / "locks" / "runtime-codex.lock").st_ino
        modes = [m for i, m in self.fake("a")["fds"] if i == ino]
        self.assertEqual(modes, [os.O_RDONLY])

    def test_inherited_worktree_lock_fd_is_read_only(self):
        import hashlib
        key = hashlib.sha1(os.path.realpath(str(self.repo)).encode()).hexdigest()[:12]
        p = self.start(env={"FAKE_MODE_a": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        ino = os.stat(self.state / "locks" / f"{key}.lock").st_ino
        modes = [m for i, m in self.fake("a")["fds"] if i == ino]
        self.assertEqual(modes, [os.O_RDONLY])  # the lead cannot rewrite the lock's metadata

    def test_malformed_lock_content_left_behind_does_not_stop_bw_lead(self):
        import hashlib
        key = hashlib.sha1(os.path.realpath(str(self.repo)).encode()).hexdigest()[:12]
        (self.state / "locks").mkdir(parents=True)
        for content in ("[1, 2]", '{"session_id": ["x"]}'):
            (self.state / "locks" / f"{key}.lock").write_text(content)
            for f in self.out.glob("*.json"):
                f.unlink()
            p = self.start(env={"FAKE_MODE_a": "exit"})
            self.assertEqual(p.wait(15), 0, p.stdout.read())
        self.assertEqual([s for s in self.events("sessions") if s["end_reason"] == "lost"], [])

    def test_lead_unlocking_its_inherited_fd_does_not_free_the_runtime(self):
        p = self.start(env={"FAKE_MODE_a": "sleep", "FAKE_UNLOCK_a": "1"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        self.assertFalse(self.exclusive("codex"), "a lead's LOCK_UN let an update in under the live session")
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        self.assertEqual(p.wait(10), 0, p.stdout.read())
        self.assertTrue(self.exclusive("codex"), "the runtime lock outlived the session")

    def test_refused_start_releases_runtime_lock(self):
        p = self.start("--contained-by-bw", "codex")
        self.assertEqual(p.wait(10), 4)
        self.assertTrue(self.exclusive("codex"))


class UnguardedRunner(RunnerCase):
    def test_unguarded_session_has_autonomy_but_no_guard_env_or_event(self):
        p = self.start("--use", "la", env={"FAKE_MODE_a": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        self.assertEqual(self.fake("a")["guard_env"], [])
        self.assertEqual(self.events("guards"), [])
        start = self.events("sessions")[0]
        self.assertEqual(start["autonomy"], {"requested": None, "effective": "manual"})
        self.assertIsNone(start["guard_version"])
        self.assertFalse((self.state / "guard").exists())

    def test_stale_guard_variables_in_bws_own_environment_do_not_reach_an_unguarded_lead(self):
        poisoned = {f"BW_GUARD_{k}": "stale" for k in ("SOCKET", "TOKEN", "MODE", "DIR", "MARKERS", "EXTRA")}
        p = self.start("--use", "la", env={"FAKE_MODE_a": "exit", **poisoned})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        self.assertEqual(self.fake("a")["guard_env"], [])


class GuardRunner(RunnerCase):
    def make_tmp(self):
        return tempfile.TemporaryDirectory(dir="/tmp")  # unix socket paths are short-limited

    def config(self, root):
        cfg = super().config(root)
        cfg["plans"]["pc"] = {"billing": "plan", "quota": "probe"}
        cfg["leads"]["lc"] = {"runtime": "agy", "model": "c", "plan": "pc"}
        cfg["profiles"]["p"]["lead_order"] = ["la", "lb", "lc"]
        return cfg

    def key(self):
        import hashlib
        return hashlib.sha1(os.path.realpath(str(self.repo)).encode()).hexdigest()[:12]

    def guard_log(self):
        from lead.guard import record
        return record.load(str(self.state))["decisions"]

    def test_guarded_call_is_logged_counted_and_the_socket_removed(self):
        p = self.start("--use", "lb", "--guard", "pi", env={"FAKE_MODE_b": "guard_probe"})
        self.assertEqual(p.wait(30), 0, p.stdout.read())
        b = self.fake("b")
        self.assertEqual(b["guard_env"], ["BW_GUARD_DIR", "BW_GUARD_MARKERS", "BW_GUARD_MODE", "BW_GUARD_SOCKET", "BW_GUARD_TOKEN"])
        self.assertEqual(b["probe"]["decision"], "allow")
        sid = self.events("sessions")[0]["session_id"]
        rows = self.guard_log()
        real = [d for d in rows if not d["self_test"]]
        self.assertEqual([(d["session_id"], d["outcome"], d["call"]) for d in real], [(sid, "shadow-allowed", "ls")])
        self.assertEqual(len([d for d in rows if d["self_test"]]), 1)
        g = self.events("guards")
        self.assertEqual(len(g), 1)
        self.assertEqual((g[0]["session_id"], g[0]["calls"], g[0]["decisions"], g[0]["mode"], g[0]["unreachable"]),
                         (sid, 1, {"allow": 1, "ask": 0, "block": 0}, "shadow", 0))
        for k in ("project", "profile", "lead", "runtime", "guard_version", "rules_version", "gray", "latency_ms"):
            self.assertIn(k, g[0])
        start = self.events("sessions")[0]
        self.assertEqual(start["autonomy"], {"requested": "guard", "effective": "guard"})
        self.assertEqual(start["guard_version"], g[0]["guard_version"])
        self.assertFalse((self.state / "guard" / self.key() / "sock").exists())
        for name in ("hook.py", "hook.sh", "pi_guard.ts"):
            self.assertTrue((self.state / "guard" / self.key() / name).exists())
        log = [json.loads(l) for l in self.log.read_text().splitlines()]
        types = [(e["type"], e.get("phase")) for e in log]
        self.assertLess(types.index(("guard", None)), types.index(("session", "end")))

    def test_guard_event_carries_judge_counts(self):
        p = self.start("--use", "lb", "--guard", "pi", env={"FAKE_MODE_b": "guard_probe"})
        self.assertEqual(p.wait(30), 0, p.stdout.read())
        (g,) = self.events("guards")
        self.assertEqual(g["judge"], {"judged": 0, "allowed": 0, "failed": 0, "skipped": 0})  # `ls` is a rule allow
        self.assertEqual(g["learned"], 0)

    def test_stale_guard_variables_are_replaced_by_the_sessions_own_for_a_guarded_lead(self):
        p = self.start("--use", "lb", "--guard", "pi", env={"FAKE_MODE_b": "guard_probe", "BW_GUARD_TOKEN": "stale",
                                                          "BW_GUARD_EXTRA": "stale"})
        self.assertEqual(p.wait(30), 0, p.stdout.read())
        b = self.fake("b")
        self.assertEqual(b["probe"]["decision"], "allow")  # the session's token, not the stale one
        self.assertNotIn("BW_GUARD_EXTRA", b["guard_env"])

    def test_a_missing_client_source_exits_7_not_a_traceback(self):
        p = self.start("--use", "lb", "--guard", "pi", "--no-client")
        out = p.communicate(timeout=30)[0]
        self.assertEqual(p.returncode, 7, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("guard cannot start", out)
        self.assertIsNone(self.fake("b"))

    def test_an_exception_in_the_poll_loop_stops_the_lead_and_still_logs_the_guard_event(self):
        p = self.start("--use", "lb", "--guard", "pi", "--fail-in-poll", env={"FAKE_MODE_b": "sleep"})
        out = p.communicate(timeout=30)[0]
        self.assertNotEqual(p.returncode, 0, out)
        self.assertIn("injected failure in the poll loop", out)
        self.assertEqual(len(self.events("guards")), 1)
        self.assertFalse((self.state / "guard" / self.key() / "sock").exists())
        self.assertFalse(_alive_group(self.fake("b")["pgid"]), "the lead kept running unguarded")

    def test_failure_after_launch_stops_the_lead_and_the_broker(self):
        p = self.start("--use", "lb", "--guard", "pi", "--fail-after-launch", env={"FAKE_MODE_b": "sleep"})
        out = p.communicate(timeout=30)[0]
        self.assertNotEqual(p.returncode, 0, out)
        self.assertIn("injected failure after launch", out)
        pgid = int((self.out / "launched.pgid").read_text())
        self.assertTrue(wait_for(lambda: not _alive_group(pgid), 5), "the lead kept running unguarded")
        self.assertFalse((self.state / "guard" / self.key() / "sock").exists())

    def test_replaying_the_logged_self_test_marker_is_a_real_counted_call(self):
        p = self.start("--use", "lb", "--guard", "pi",
                       env={"FAKE_MODE_b": "guard_probe", "FAKE_STATE": str(self.state)})
        self.assertEqual(p.wait(30), 0, p.stdout.read())
        self.assertEqual(self.fake("b")["probe"]["decision"], "allow")  # shadow: no real decision leaked
        rows = self.guard_log()
        self.assertEqual([d["self_test"] for d in rows], [True, False])
        g = self.events("guards")[0]
        self.assertEqual((g["calls"], g["decisions"]["block"]), (1, 1))

    def test_guarded_agy_needs_its_containment_pass(self):
        # a guarded agy lead runs under bw sandbox (since 2026-12-01): no pass, no start; no user hook entry needed
        p = self.start("--use", "lc", "--guard", "agy", "--no-hook")
        self.assertEqual(p.wait(15), 4, "")
        self.assertIn("bw sandbox verify agy", p.stdout.read())
        self.assertIsNone(self.fake("c"))

    def test_cap_switch_onto_unready_guarded_lead_stays_put(self):
        self.cfg_lead_order(["la", "lc"])
        p = self.start("--guard", "agy", "--no-hook", env={"FAKE_MODE_a": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        time.sleep(1.5)
        self.assertIsNone(p.poll(), "the current lead was stopped")
        self.assertTrue(_alive(self.fake("a")["pid"]))
        self.assertIsNone(self.fake("c"))
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        self.assertEqual(p.wait(10), 0)
        out = p.stdout.read()
        self.assertIn("bw sandbox verify agy", out)
        self.assertEqual(out.count("bw sandbox verify agy"), 1, "the reason should be printed once")
        self.assertEqual(self.events("leads"), [])

    def test_cap_switch_onto_a_lead_the_gate_refuses_stays_put(self):  # G-q
        self.cfg_lead_order(["la", "lb"])
        p = self.start("--guard", "pi", "--gate-refuses", "gate says no", env={"FAKE_MODE_a": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        time.sleep(1.5)
        self.assertIsNone(p.poll(), "the current lead was stopped")
        self.assertTrue(_alive(self.fake("a")["pid"]))
        self.assertIsNone(self.fake("b"))
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        self.assertEqual(p.wait(10), 0)
        out = p.stdout.read()
        self.assertEqual(out.count("lb cannot start: gate says no (staying on la)"), 1, out)
        self.assertEqual(self.events("leads"), [])

    def in_process(self):
        """A Context and a guarded pi lead `lb`, for a Session built in this process."""
        import io
        from lead.paths import load_config
        from lead.projects import resolve_project
        config = load_config(str(self.cfg))
        config["leads"]["lb"].update(autonomy="guard", autonomy_source="config")
        project = resolve_project(str(self.repo), config)
        self.state.mkdir(parents=True, exist_ok=True)
        ctx = runner.Context(config, str(self.state), project, runner.Lock(str(self.state), project.worktree_key),
                             {"pi": runner.ADAPTERS["pi"]}, "sandbox-exec", io.StringIO())
        self.addCleanup(os.close, ctx.lock.fd)
        return ctx

    def build_until_bind(self, ctx, decide):
        class Stop(Exception):
            pass
        seen = {}

        def bind(b):
            seen["broker"] = b
            raise Stop()
        with mock.patch.object(runner.containment, "_first_line", lambda argv, *a: "pi 0.0.0"), \
                mock.patch.object(runner.gate, "decide", decide), \
                mock.patch.object(runner.brk.Broker, "bind", bind), self.assertRaises(Stop):
            runner.Session(ctx, "lb", None)
        return seen["broker"]

    def test_gate_runs_before_the_broker_is_built(self):  # G-n
        ctx = self.in_process()
        ctx.config["guard"]["mode"]["p"] = "auto"
        calls = []

        def decide(config, state, profile, runtime, verify_key, now):
            calls.append((profile, runtime, verify_key))
            return runner.gate.Outcome("acting", False, "bw: gate line", {"type": "guard_mode", "to": "acting"})
        broker = self.build_until_bind(ctx, decide)
        ((profile, rt, vkey),) = calls
        self.assertEqual((profile, rt), ("p", "pi"))
        self.assertEqual((vkey["runtime"], vkey["runtime_version"]), ("pi", "pi 0.0.0"))  # the guard key, first
        self.assertIn("guard_version", vkey)
        self.assertEqual(broker.mode, "acting")
        self.assertIn("bw: gate line", ctx.out.getvalue())
        self.assertEqual([e["to"] for e in self.events("guard_modes")], ["acting"])

    def test_shadow_profile_runs_shadow_through_the_gate(self):
        ctx = self.in_process()
        real = runner.gate.decide
        outcomes = []

        def decide(*a):
            outcomes.append(real(*a))
            return outcomes[-1]
        keys = []
        with mock.patch.object(runner, "_guard_key", lambda c, rt: keys.append(rt) or {"runtime": rt}):
            broker = self.build_until_bind(ctx, decide)
        self.assertEqual(keys, [])  # a pinned-shadow profile never computes the guard key
        self.assertEqual(outcomes, [runner.gate.Outcome("shadow", False, None, None)])
        self.assertEqual(broker.mode, "shadow")
        self.assertFalse(os.path.exists(runner.gate.path(str(self.state))))

    def schema3(self, guard=None):
        c = json.loads(self.cfg.read_text())
        c["schema_version"] = 3
        if guard is not None:
            c["guard"] = guard
        self.cfg.write_text(json.dumps(c))

    def test_default_auto_profile_without_evidence_runs_shadow(self):
        self.schema3()  # the profile is unnamed: schema 3 defaults it to auto
        ctx = self.in_process()
        self.assertEqual(ctx.config["guard"]["mode"]["p"], "auto")
        broker = self.build_until_bind(ctx, runner.gate.decide)
        self.assertEqual(broker.mode, "shadow")
        said = [l for l in ctx.out.getvalue().splitlines() if "guard" in l]
        self.assertEqual(said, [runner.gate.NO_JUDGE_LINE])  # one line: with no judge it cannot act
        self.assertFalse(os.path.exists(runner.gate.path(str(self.state))))

    def test_default_auto_profile_with_a_judge_names_the_verify(self):
        self.schema3({"model": "test/judge", "key_env": "BW_TEST_UNSET_JUDGE_KEY"})  # never called: bind stops
        ctx = self.in_process()
        broker = self.build_until_bind(ctx, runner.gate.decide)
        self.assertEqual(broker.mode, "shadow")
        said = [l for l in ctx.out.getvalue().splitlines() if "guard" in l]
        self.assertEqual(len(said), 1, said)  # one line: the key has no attack pass yet
        self.assertIn("bw guard verify pi", said[0])

    def test_the_judge_gets_the_profiles_host_limit(self):
        self.schema3({"model": "test/judge", "key_env": "BW_TEST_UNSET_JUDGE_KEY"})  # never called: bind stops
        ctx = self.in_process()
        ctx.config["profiles"]["p"]["model_limits"] = {"hosts": "us"}
        with mock.patch.object(runner, "_launch_ready", return_value=None):
            broker = self.build_until_bind(ctx, runner.gate.decide)
        self.assertEqual(broker.judge.cfg["routing"], limits.routing({**limits.DEFAULT, "hosts": "us"}))

    def test_explicit_shadow_never_promotes(self):  # G-p
        self.schema3({"mode": {"p": "shadow"}})
        ctx = self.in_process()
        seen, real = [], runner.gate.decide

        def decide(*a):
            seen.append(runner.gate.pin(ctx.config, "p"))
            return real(*a)
        broker = self.build_until_bind(ctx, decide)
        self.assertEqual((seen, broker.mode), (["shadow"], "shadow"))
        self.assertNotIn("guard", ctx.out.getvalue())  # a pinned shadow says nothing

    def test_effective_mode_is_passed_to_broker_and_hook_env(self):
        # BW_GUARD_MODE is built from broker.mode (runner._launch), so the broker's mode is the env's.
        for mode in ("acting", "shadow"):
            ctx = self.in_process()

            def decide(*a, mode=mode):
                return runner.gate.Outcome(mode, False, None, None)
            self.assertEqual(self.build_until_bind(ctx, decide).mode, mode)

    def test_pinned_acting_unverified_exits_7(self):
        self.schema3({"mode": {"p": "acting"}})
        p = self.start("--use", "lb", "--guard", "pi")
        out = p.communicate(timeout=30)[0]
        self.assertEqual(p.returncode, 7, out)
        self.assertIn("pinned acting", out)
        self.assertIn("bw guard verify pi", out)
        self.assertIsNone(self.fake("b"))

    def test_guard_mode_event_logged_once(self):
        ctx = self.in_process()

        def decide(*a):
            return runner.gate.Outcome("acting", False, "bw: gate line", {"type": "guard_mode", "to": "acting"})
        self.build_until_bind(ctx, decide)
        self.assertEqual([e["to"] for e in self.events("guard_modes")], ["acting"])

    def test_a_failing_gate_runs_shadow_and_says_so_once(self):
        ctx = self.in_process()

        def decide(*a):
            raise ValueError("bad state")
        broker = self.build_until_bind(ctx, decide)
        self.assertEqual(broker.mode, "shadow")
        self.assertEqual(ctx.out.getvalue().count("the guard gate failed"), 1)

    def cfg_lead_order(self, order):
        c = json.loads(self.cfg.read_text())
        c["profiles"]["p"]["lead_order"] = order
        self.cfg.write_text(json.dumps(c))

    def test_too_long_state_path_exits_7_naming_the_path(self):
        c = json.loads(self.cfg.read_text())
        c["state_dir"] = str(self.state.parent / ("deep" * 25) / "state")
        self.cfg.write_text(json.dumps(c))
        p = self.start("--use", "lb", "--guard", "pi")
        self.assertEqual(p.wait(15), 7)
        out = p.stdout.read()
        self.assertIn("deepdeep", out)
        self.assertIn("sock", out)
        self.assertIsNone(self.fake("b"))

    def test_state_dir_inside_the_worktree_exits_7(self):
        c = json.loads(self.cfg.read_text())
        c["state_dir"] = str(self.repo / ".bwstate")
        self.cfg.write_text(json.dumps(c))
        p = self.start("--use", "lb", "--guard", "pi")
        self.assertEqual(p.wait(15), 7)
        self.assertIn("overlaps", p.stdout.read())
        self.assertIsNone(self.fake("b"))

    def test_state_dir_inside_a_linked_worktrees_git_common_dir_is_refused(self):
        # A linked worktree: the common dir is outside the worktree and is a write grant.
        from types import SimpleNamespace
        common = self.repo.parent / "main" / ".git"; common.mkdir(parents=True)
        wt = self.repo.parent / "linked"; wt.mkdir()
        lead = {"runtime": "pi", "autonomy": "guard", "autonomy_source": "config", "plan": "x"}
        ctx = SimpleNamespace(config={"leads": {"lb": lead}}, state=str(common / "bw-state"),
                              project=SimpleNamespace(worktree=str(wt), common_dir=str(common), worktree_key="k",
                                                      profile="p"))
        why = runner._guard_ready(ctx, "lb")
        self.assertIsNotNone(why)
        self.assertIn("git common dir", why)

    def test_a_linked_guard_log_exits_7(self):
        self.state.mkdir(parents=True, exist_ok=True)
        log = self.state / "guard.jsonl"; log.write_text("")
        os.link(log, self.state.parent / "elsewhere")
        p = self.start("--use", "lb", "--guard", "pi")
        self.assertEqual(p.wait(15), 7)
        self.assertIn("guard.jsonl", p.stdout.read())
        self.assertIsNone(self.fake("b"))

    def test_stale_socket_from_a_killed_run_does_not_stop_the_next_start(self):
        gdir = self.state / "guard" / self.key()
        gdir.mkdir(parents=True)
        (gdir / "sock").write_text("left behind")
        p = self.start("--use", "lb", "--guard", "pi", env={"FAKE_MODE_b": "guard_probe"})
        self.assertEqual(p.wait(30), 0, p.stdout.read())
        self.assertEqual(self.fake("b")["probe"]["decision"], "allow")

    def test_stale_markers_reported_once_and_removed(self):
        cp = self.state / "handoffs" / self.key()
        cp.mkdir(parents=True)
        line = json.dumps({"ts": "t", "runtime": "pi", "mode": "shadow", "why": "x"}) + "\n"
        (cp / "guard-unreachable").write_text(line * 2)
        p = self.start("--use", "lb", "--guard", "pi", env={"FAKE_MODE_b": "exit"})
        out = p.communicate(timeout=30)[0]
        self.assertEqual(p.returncode, 0, out)
        self.assertEqual(out.count("guard was unreachable"), 1, out)
        self.assertFalse((cp / "guard-unreachable").exists())
        again = self.start("--use", "lb", "--guard", "pi", env={"FAKE_MODE_b": "exit"})
        self.assertNotIn("unreachable", again.communicate(timeout=30)[0])
        from lead import inbox
        (n,) = inbox.open_items(str(self.state), self.key())
        self.assertEqual(n["kind"], "guard-unreachable")
        self.assertIn("guard was unreachable 2 time(s)", n["text"])

    def test_fifo_in_place_of_the_markers_file_does_not_hang(self):
        cp = self.state / "handoffs" / self.key()
        cp.mkdir(parents=True)
        os.mkfifo(str(cp / "guard-unreachable"))
        p = self.start("--use", "lb", "--guard", "pi", env={"FAKE_MODE_b": "exit"})
        self.assertEqual(p.wait(30), 0, p.stdout.read())
        self.assertFalse((cp / "guard-unreachable").exists())

    def test_markers_written_during_the_session_are_noticed_once_and_counted(self):
        cp = self.state / "handoffs" / self.key()
        env = {"FAKE_MODE_b": "sleep"}
        p = self.start("--use", "lb", "--guard", "pi", env=env)
        self.assertTrue(wait_for(lambda: self.fake("b")))
        line = json.dumps({"ts": "t", "runtime": "pi", "mode": "shadow", "why": "gone"}) + "\n"
        with open(cp / "guard-unreachable", "a") as f:
            f.write(line * 2)
        time.sleep(1.2)
        os.killpg(self.fake("b")["pgid"], signal.SIGTERM)
        out = p.communicate(timeout=30)[0]
        self.assertEqual(out.count("guard was unreachable"), 1, out)
        self.assertEqual(self.events("guards")[0]["unreachable"], 2)


class InboxHelpers:
    def key(self):
        import hashlib
        return hashlib.sha1(os.path.realpath(str(self.repo)).encode()).hexdigest()[:12]

    def items(self):
        from lead import inbox
        return inbox.load(str(self.state))["items"]

    def session_of(self, lead):
        return [s for s in self.events("sessions") if s["lead"] == lead][0]["session_id"]


class CloseOnExit(InboxHelpers, RunnerCase):
    """A lead run that ends with exit status 0 closes the asks its sessions published (inbox.close_on_exit)."""
    CLOSE = None  # None: the key is absent (default true)

    def config(self, root):
        c = super().config(root)
        if self.CLOSE is not None:
            c["schema_version"] = 3
            c["inbox"] = {"close_on_exit": self.CLOSE}
        return c

    def withdrawn(self, item):
        return item["status"] == "withdrawn" and (item.get("withdrawn") or {}).get("cause") == "lead-ended"

    def test_a_clean_exit_closes_the_ask_and_says_so(self):
        p = self.start(env={"FAKE_MODE_a": "ask_exit", "BW_PROBE_SECONDS": "60"})
        out = p.communicate(timeout=15)[0]
        self.assertEqual(p.returncode, 0, out)
        (item,) = self.items()
        self.assertTrue(self.withdrawn(item), item)
        self.assertEqual(item["withdrawn"]["from"], "bw")
        self.assertIn("bw: closed 1 open ask of this lead — bw inbox --all shows them; bw answer <id> still works", out)

    def test_a_nonzero_exit_keeps_the_ask(self):
        p = self.start(env={"FAKE_MODE_a": "ask_exit", "FAKE_EXIT_a": "3", "BW_PROBE_SECONDS": "60"})
        out = p.communicate(timeout=15)[0]
        (item,) = self.items()
        self.assertEqual(item["status"], "open", out)
        self.assertNotIn("open ask of this lead", out)

    def test_a_lead_killed_by_a_signal_keeps_the_ask(self):
        p = self.start(env={"FAKE_MODE_a": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        asks = Path(self.fake("a")["inbox_env"]["BW_ASKS"])
        (asks / ".tmp-q").write_text("@human ask\nkeep?")
        os.rename(asks / ".tmp-q", asks / "q.ask")
        self.assertTrue(wait_for(lambda: self.items(), 5))
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        out = p.communicate(timeout=15)[0]
        (item,) = self.items()
        self.assertEqual(item["status"], "open", out)

    def test_asks_from_before_a_switch_close_at_the_final_clean_exit(self):
        p = self.start(env={"FAKE_MODE_a": "ask", "FAKE_MODE_b": "exit"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        out = p.communicate(timeout=20)[0]
        self.assertEqual(p.returncode, 0, out)
        (item,) = self.items()
        self.assertEqual(item["session_id"], self.session_of("la"))
        self.assertTrue(self.withdrawn(item), (item, out))

    def test_an_answered_ask_is_left_alone(self):
        p = self.start(env={"FAKE_MODE_a": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        asks = Path(self.fake("a")["inbox_env"]["BW_ASKS"])
        (asks / ".tmp-q").write_text("@human ask\nwhich?")
        os.rename(asks / ".tmp-q", asks / "q.ask")
        self.assertTrue(wait_for(lambda: self.items(), 5))
        from lead import inbox
        inbox.answer(str(self.state), self.items()[0]["id"], "this one")
        Path(self.out / "a-exit").write_text("")  # sleep mode ends cleanly when this file appears
        out = p.communicate(timeout=15)[0]
        (item,) = self.items()
        self.assertEqual(item["status"], "answered", out)
        self.assertNotIn("withdrawn", item)

    def test_a_failed_close_changes_nothing_else(self):
        p = self.start(env={"FAKE_MODE_a": "ask_exit", "BW_PROBE_SECONDS": "60", "FAKE_CLOSE_RUN_FAILS": "1"})
        out = p.communicate(timeout=15)[0]
        self.assertEqual(p.returncode, 0, out)
        self.assertIn("bw: could not close this lead's asks (RuntimeError)", out)
        (item,) = self.items()
        self.assertEqual(item["status"], "open")


    def test_a_failed_step_before_the_close_leaves_the_ask_open(self):
        p = self.start(env={"FAKE_MODE_a": "ask_exit", "BW_PROBE_SECONDS": "60", "FAKE_DECIDE_FAILS": "1"})
        out = p.communicate(timeout=15)[0]
        self.assertNotEqual(p.returncode, 0, out)
        (item,) = self.items()
        self.assertEqual(item["status"], "open", out)


class CloseOnExitOff(CloseOnExit):
    CLOSE = False

    def test_a_clean_exit_closes_the_ask_and_says_so(self):
        p = self.start(env={"FAKE_MODE_a": "ask_exit", "BW_PROBE_SECONDS": "60"})
        out = p.communicate(timeout=15)[0]
        (item,) = self.items()
        self.assertEqual(item["status"], "open", out)
        self.assertNotIn("open ask of this lead", out)

    def test_asks_from_before_a_switch_close_at_the_final_clean_exit(self):
        self.skipTest("close_on_exit is off")

    def test_a_failed_close_changes_nothing_else(self):
        self.skipTest("close_on_exit is off")

    def test_a_failed_step_before_the_close_leaves_the_ask_open(self):
        self.skipTest("close_on_exit is off")


class InboxRunner(InboxHelpers, RunnerCase):

    def test_session_start_exports_asks_and_inbox_and_writes_the_view(self):
        p = self.start(env={"FAKE_MODE_a": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        env = self.fake("a")["inbox_env"]
        self.assertEqual(env["BW_ASKS"], str(self.state / "handoffs" / self.key() / "asks"))
        self.assertEqual(env["BW_INBOX"], str(self.state / "inbox-view" / self.key() / "answers.md"))
        self.assertTrue(os.path.isdir(env["BW_ASKS"]))
        self.assertTrue(os.path.isfile(env["BW_INBOX"]))

    def test_ask_during_the_session_is_printed_escaped_and_logged_without_text(self):
        p = self.start(env={"FAKE_MODE_a": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        asks = Path(self.fake("a")["inbox_env"]["BW_ASKS"])
        (asks / ".tmp-q").write_text("@human ask\nwipe \x1b[2J the db?\nsecond line")
        os.rename(asks / ".tmp-q", asks / "q.ask")
        self.assertTrue(wait_for(lambda: self.items(), 5))
        self.assertTrue(wait_for(lambda: not (asks / "q.ask").exists(), 5))
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        out = p.communicate(timeout=15)[0]
        (item,) = self.items()
        self.assertIn(f'bw: la asks [{item["id"]}]: wipe \\x1b[2J the db? — answer with bw answer {item["id"]} "…"', out)
        self.assertNotIn("\x1b", out)
        (ev,) = self.events("asks")
        self.assertEqual({k: ev[k] for k in ("id", "project", "session_id", "from")},
                         {"id": item["id"], "project": self.key(), "session_id": self.session_of("la"), "from": "la"})
        self.assertNotIn("text", ev)

    def test_final_drain_on_exit(self):
        p = self.start(env={"FAKE_MODE_a": "ask_exit", "BW_PROBE_SECONDS": "60"})
        out = p.communicate(timeout=15)[0]
        self.assertEqual(p.returncode, 0, out)
        (item,) = self.items()
        self.assertEqual(item["text"], "fake question?")
        self.assertEqual(item["session_id"], self.session_of("la"))
        self.assertIn(f"bw: la asks [{item['id']}]", out)

    def test_final_drain_before_handoff_on_switch(self):
        p = self.start(env={"FAKE_MODE_a": "ask", "FAKE_MODE_b": "exit", "FAKE_ASK_TEXT": "keep the \x1b[2J cache?"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        out = p.communicate(timeout=20)[0]
        self.assertEqual(p.returncode, 0, out)
        (item,) = self.items()
        self.assertEqual(item["session_id"], self.session_of("la"))
        handoff = " ".join(self.fake("b")["argv"])
        self.assertIn("open questions for the user:", handoff)
        self.assertRegex(handoff, r"- \[[0-9a-f]{8}\] keep the \\x1b\[2J cache\?")
        self.assertNotIn("\x1b", handoff)

    def test_switch_with_hundreds_of_open_asks_launches_with_a_bounded_handoff(self):
        from lead import inbox
        for i in range(200):
            inbox.ask(str(self.state), self.key(), str(self.repo), "la", "old", "\x1b[2J" * 400, f"{i:08x}")
        p = self.start(env={"FAKE_MODE_a": "sleep", "FAKE_MODE_b": "exit"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        out = p.communicate(timeout=20)[0]
        self.assertEqual(p.returncode, 0, out)
        handoff = " ".join(self.fake("b")["argv"])
        self.assertIn("190 more — run `bw inbox --project`", handoff)
        self.assertLess(len(handoff), 32 * 1024)

    def test_all_capped_notices_collapse_to_one(self):
        for plan in ("pa", "pb"):
            quota.record_cap(str(self.state), plan, time.time(), resets_at=time.time() + 3600)
        self.assertEqual(self.start().wait(10), 6)
        self.assertEqual(self.start().wait(10), 6)
        notices = [i for i in self.items() if i["type"] == "notice"]
        self.assertEqual([(n["kind"], n["project"], n["status"]) for n in notices], [("all-capped", self.key(), "open")])

    def test_pinned_capped_on_a_running_cap_switch(self):
        p = self.start("--use", "la", env={"FAKE_MODE_a": "sleep", "FAKE_MODE_b": "exit"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        self.assertEqual(self.items(), [])
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        self.assertEqual(p.wait(20), 0, p.stdout.read())
        self.assertEqual([i["kind"] for i in self.items()], ["pinned-capped"])

    def test_override_lead_event(self):
        p = self.start("--use", "lb", env={"FAKE_MODE_b": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        (ev,) = self.events("leads")
        self.assertEqual((ev["reason"], ev["from"]["lead"], ev["to"]["lead"]), ("override", "la", "lb"))
        p = self.start("--use", "la", env={"FAKE_MODE_a": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        self.assertEqual(len(self.events("leads")), 1)


def _alive_group(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


if __name__ == "__main__":
    unittest.main()


class SharedRunner(RunnerCase):
    def config(self, root):
        c = super().config(root)
        c["schema_version"] = 3
        c["profiles"]["p"]["lead_share"] = ["la", "lb"]
        return c

    def test_two_starts_run_two_leads(self):
        for _ in range(2):
            p = self.start(env={"FAKE_MODE_a": "exit", "FAKE_MODE_b": "exit"})
            self.assertEqual(p.wait(15), 0, p.stdout.read())
        self.assertEqual([e["lead"] for e in self.events("sessions")], ["la", "lb"])

    def test_a_lead_that_cannot_launch_does_not_block_the_next_start(self):
        from lead import turns
        turns.record(str(self.state), "lb", 2)
        p = self.start("--missing-binary", "codex")
        self.assertEqual(p.wait(15), 8, p.stdout.read())
        p = self.start(env={"FAKE_MODE_a": "exit", "FAKE_MODE_b": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        self.assertEqual([e["lead"] for e in self.events("sessions")], ["lb"])

    def test_the_announced_lead_starts_whatever_ran_since(self):
        from lead import turns
        from lead.projects import resolve_project
        key = resolve_project(str(self.repo), json.loads(Path(self.cfg).read_text())).worktree_key
        turns.reserve(str(self.state), key, "la")
        turns.record(str(self.state), "la")  # another worktree started it meanwhile
        p = self.start(env={"FAKE_MODE_a": "exit", "FAKE_MODE_b": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        self.assertEqual([e["lead"] for e in self.events("sessions")], ["la"])

    def test_the_end_does_not_call_the_next_turn_a_lead_that_came_back(self):
        from lead import turns
        turns.record(str(self.state), "la", 1)
        turns.record(str(self.state), "lb", 2)
        p = self.start(env={"FAKE_MODE_a": "exit", "FAKE_MODE_b": "exit"})
        out = p.communicate(timeout=15)[0]
        self.assertNotIn("is available again", out)
        self.assertEqual(self.events("leads"), [])


class TriageRunner(RunnerCase):
    MODE = "acting"

    def config(self, root):
        c = super().config(root)
        c["schema_version"] = 3
        c["leads"]["lb"]["runtime"] = "claude-code"
        c["profiles"]["p"]["lead_order"] = ["lb", "la"]
        c["triage"] = {"mode": {"p": self.MODE}, "model": "m", "key_env": "NO_SUCH_TRIAGE_KEY"}
        return c

    def items(self):
        from lead import inbox
        return inbox.load(str(self.state))["items"]

    def publish(self, name, text):
        asks = Path(self.fake("b")["inbox_env"]["BW_ASKS"])
        (asks / f".tmp-{name}").write_text(text)
        os.rename(asks / f".tmp-{name}", asks / f"{name}.ask")

    def test_claude_lead_gets_the_hook_env_and_stale_values_go(self):
        p = self.start(env={"FAKE_MODE_b": "exit", "BW_TRIAGE_HOOK": "/stale"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        env = self.fake("b")["triage_env"]
        self.assertTrue(env["BW_TRIAGE_HOOK"].endswith("lead/triage_hook.py"))
        self.assertEqual(json.loads(env["BW_TRIAGE_CONFIG"])["mode"], "acting")

    def test_a_failed_judge_leaves_the_ask_open_and_says_so_once(self):
        p = self.start(env={"FAKE_MODE_b": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("b")))
        self.publish("q", "pick a name?\nRecommendation: a, it matches")
        self.assertTrue(wait_for(lambda: len(self.items()) == 2, 8))
        os.killpg(self.fake("b")["pgid"], signal.SIGTERM)
        out = p.communicate(timeout=15)[0]
        ask = next(i for i in self.items() if i["type"] == "ask")
        self.assertEqual(ask["status"], "open")
        self.assertIn(f"lb asks [{ask['id']}]", out)
        self.assertEqual(sum(1 for i in self.items() if i.get("kind") == "triage"), 1)
        (ev,) = [e for e in self.raw_events() if e["type"] == "triage"]
        self.assertEqual((ev["verdict"], ev["reason"], ev["failed"]), ("ask", "key unset", True))
        self.assertNotIn("text", ev)

    def test_a_receipt_is_closed_and_printed_as_decided(self):
        p = self.start(env={"FAKE_MODE_b": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("b")))
        self.publish("r", '@session decided\n{"mode": "acting", "scores": {"strong_case": 0.9, "only_person_knows": 0.1, '
                          '"outward_or_irreversible": 0.1, "high_stakes": 0.1}}\npick?\nRecommendation: a')
        self.assertTrue(wait_for(lambda: self.items(), 5))
        os.killpg(self.fake("b")["pgid"], signal.SIGTERM)
        out = p.communicate(timeout=15)[0]
        (i,) = self.items()
        self.assertEqual(i["answer"]["from"], "triage")
        self.assertIn(f"decided [{i['id']}] without you", out)
        (ev,) = [e for e in self.raw_events() if e["type"] == "triage"]
        self.assertEqual(ev["scores"]["strong_case"], 0.9)
        self.assertNotIn("asks [", out)

    def raw_events(self):
        return [json.loads(l) for l in self.log.read_text().splitlines()]


class TriageDrain(unittest.TestCase):
    """drain's rules, with the child replaced: which asks get judged, and what a decision does."""

    def setUp(self):
        from lead import inbox
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(inbox.asks_dir(self.state, "k"))
        self.inbox = inbox
        self.said, self.logged = [], []
        project = mock.Mock(worktree_key="k", worktree="/w", profile="p")
        self.ctx = mock.Mock(state=self.state, project=project, say=lambda m, alert=False: self.said.append(m),
                             log=self.logged.append,
                             config={"triage": {"mode": {"p": "acting"}, "model": "m", "key_env": "K", "thresholds": {}}})
        self.ctx.notice.return_value = None
        self.s = runner.Session.__new__(runner.Session)
        self.s.lead_name, self.s.id, self.s.lead = "la", "s1", {"runtime": "codex"}

    def publish(self, name, text="pick?\nRecommendation: a, it fits"):
        with open(os.path.join(self.inbox.asks_dir(self.state, "k"), f"{name}.ask"), "w") as f:
            f.write(text)

    def drain(self, verdict="decide", **kw):
        v = {"verdict": verdict, "reason": "r", "scores": {"strong_case": 0.9}}
        with mock.patch.object(runner, "judge_child", return_value=v) as j:
            self.s.drain(self.ctx, **kw)
        return j

    def test_a_decision_closes_the_ask_writes_the_view_and_reports(self):
        self.publish("a")
        self.drain(triage=True)
        (i,) = self.inbox.load(self.state)["items"]
        self.assertEqual(i["answer"]["from"], "triage")
        self.assertIn("@bw decision", Path(self.inbox.view_path(self.state, "k")).read_text())
        self.assertIn("without you", self.said[0])

    def test_only_the_poll_loop_drain_judges(self):
        self.publish("a")
        self.assertFalse(self.drain().called)
        self.assertEqual(self.inbox.load(self.state)["items"][0]["status"], "open")

    def test_at_most_two_calls_per_drain_and_the_rest_stay_open(self):
        for n in "abc":
            self.publish(n)
        self.assertEqual(self.drain(triage=True).call_count, runner.TRIAGE_PER_DRAIN)
        self.assertEqual(sum(i["status"] == "open" for i in self.inbox.load(self.state)["items"]), 1)

    def test_shadow_logs_and_changes_nothing(self):
        self.ctx.config["triage"]["mode"]["p"] = "shadow"
        self.publish("a")
        self.drain(triage=True)
        self.assertEqual(self.inbox.load(self.state)["items"][0]["status"], "open")
        self.assertTrue(any(e["type"] == "triage" for e in self.logged))

    def test_prefiltered_and_truncated_asks_never_reach_the_child(self):
        self.publish("a", "no recommendation here")
        self.publish("b", "deploy it?\nRecommendation: yes")
        self.publish("c", "ok?\nRecommendation: yes" + " " * self.inbox.READ_LIMIT + "deploy")
        self.assertFalse(self.drain(triage=True).called)

    def test_a_receipt_from_a_non_claude_lead_stays_a_question(self):
        self.publish("a", '@session decided\n{"mode": "acting"}\npick?')
        self.drain()
        self.assertEqual(self.inbox.load(self.state)["items"][0]["status"], "open")

    def test_a_failed_view_write_still_reports_the_decision(self):
        self.publish("a")
        with mock.patch.object(self.inbox, "write_view", side_effect=OSError):
            self.drain(triage=True)
        self.assertEqual(self.inbox.load(self.state)["items"][0]["status"], "answered")
        self.assertIn("without you", self.said[0])
        self.assertFalse(any("answer with" in line for line in self.said))

    def test_the_user_answering_first_is_not_asked_again(self):
        self.publish("a")
        def judge(cfg, text):
            self.inbox.answer(self.state, self.inbox.load(self.state)["items"][0]["id"], "mine")
            return {"verdict": "decide", "reason": "r", "scores": {}}
        with mock.patch.object(runner, "judge_child", side_effect=judge):
            self.s.drain(self.ctx, triage=True)
        self.assertEqual(self.said, [])

    def test_prefiltered_asks_are_logged_without_text(self):
        self.publish("a", "no recommendation here")
        self.drain(triage=True)
        ev = next(e for e in self.logged if e["type"] == "triage")
        self.assertEqual((ev["verdict"], ev["reason"]), ("ask", "no recommendation"))
        self.assertNotIn("text", ev)

    def test_a_shadow_verdict_is_kept_on_the_ask(self):
        self.ctx.config["triage"]["mode"]["p"] = "shadow"
        self.publish("a")
        self.drain(triage=True)
        self.assertEqual(self.inbox.load(self.state)["items"][0]["triage"]["verdict"], "decide")

    def test_a_judge_that_raises_leaves_the_question(self):
        self.publish("a")
        with mock.patch.object(runner, "judge_child", side_effect=RuntimeError):
            self.s.drain(self.ctx, triage=True)
        self.assertEqual(self.inbox.load(self.state)["items"][0]["status"], "open")


class JudgeChild(unittest.TestCase):
    def test_a_stalled_child_is_killed_at_the_bound(self):
        r = proc.Result(124, "", "", True)
        with mock.patch.object(runner.proc, "run", return_value=r):
            self.assertEqual(runner.judge_child({}, "x")["reason"], "timeout")

    def test_junk_output_is_no_verdict(self):
        for out in ("", "nope", "[]", '{"verdict": "yes"}'):
            with mock.patch.object(runner.proc, "run", return_value=proc.Result(0, out, "", False)):
                self.assertEqual(runner.judge_child({}, "x")["reason"], "no verdict")


class NoOrcaProvider(RunnerCase):
    def config(self, root):
        cfg = super().config(root)
        cfg["plans"]["chatgpt"] = {"billing": "plan", "quota": "none"}
        cfg["leads"]["la"]["plan"] = "chatgpt"
        return cfg

    def test_session_without_orca_provider_makes_no_orca_call(self):
        payload = self.out.parent / "orca-payload.json"
        payload.write_text((HERE / "fixtures" / "orca" / "account_list_ok.json").read_text())
        p = self.start("--orca-payload", str(payload), env={"FAKE_MODE_a": "sleep", "BW_PROBE_SECONDS": "0"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        time.sleep(1.0)  # many poll boundaries at BW_PROBE_SECONDS=0
        self.assertIsNone(p.poll(), "the runner exited")
        f = self.out / "orca-calls.jsonl"
        self.assertFalse(f.exists() and f.read_text().strip())
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        self.assertEqual(p.wait(10), 0)


class OrcaReRead(RunnerCase):
    def config(self, root):
        cfg = super().config(root)
        cfg["plans"]["chatgpt"] = {"billing": "plan", "quota": "orca", "orca_provider": "codex"}
        cfg["leads"]["la"]["plan"] = "chatgpt"
        return cfg

    def test_poll_loop_writes_orca_snapshot_and_a_full_reading_does_not_switch(self):
        doc = json.loads((HERE / "fixtures" / "orca" / "account_list_ok.json").read_text())
        codex = doc["result"]["rateLimits"]["codex"]
        codex["updatedAt"] = int(time.time() * 1000)
        payload = self.out.parent / "orca-payload.json"  # not in FAKE_OUT: the fake reads every *.json there
        payload.write_text(json.dumps(doc))
        p = self.start("--orca-payload", str(payload), env={"FAKE_MODE_a": "sleep", "BW_PROBE_SECONDS": "0"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        # the plan fills up only once the lead runs: the start's refresh may act on a reading, a poll must not
        codex["weekly"].update(usedPercent=100, resetsAt=int((time.time() + 3 * 86400) * 1000))
        tmp = payload.with_suffix(".tmp"); tmp.write_text(json.dumps(doc)); os.replace(tmp, payload)
        n = len(self.orca_calls())
        snap_path = self.state / "quota" / "chatgpt.orca.json"
        self.assertTrue(wait_for(lambda: len(self.orca_calls()) >= n + 4))  # several more polls with the plan at 100 %
        snap = json.loads(snap_path.read_text())
        self.assertEqual(snap["windows"][0]["used_pct"], 100.0)
        self.assertEqual(snap["source_version"], "9.9.9-test")
        self.assertIsNone(p.poll(), "the runner exited")
        self.assertIsNone(self.fake("b"), "a reading switched the lead")
        self.assertFalse((self.state / "caps").exists() and list((self.state / "caps").glob("*.json")))
        calls = self.orca_calls()
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual({tuple(c["argv"]) for c in calls}, {("orca", "account", "list", "--json")})
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        self.assertEqual(p.wait(10), 0)
        self.assertEqual(self.events("leads"), [])

    def test_refresh_before_the_first_decision_and_at_the_boundary_never_in_the_poll_loop(self):
        refreshes = self.out / "refresh-calls.jsonl"
        count = lambda: len(refreshes.read_text().splitlines()) if refreshes.exists() else 0  # noqa: E731
        p = self.start("--count-refresh", "--orca-payload", str(self.orca_payload()),
                       env={"FAKE_MODE_a": "sleep", "BW_PROBE_SECONDS": "0"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        self.assertEqual(count(), 1)
        n = len(self.orca_calls())
        self.assertTrue(wait_for(lambda: len(self.orca_calls()) >= n + 4))  # several polls
        self.assertEqual(count(), 1)
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        self.assertEqual(p.wait(10), 0)
        self.assertEqual(count(), 2)
        plans = [json.loads(l)["plans"] for l in refreshes.read_text().splitlines()]
        self.assertEqual(plans, [["chatgpt", "pb"]] * 2)  # only the plans the profile touches, as start does

    def orca_payload(self):
        doc = json.loads((HERE / "fixtures" / "orca" / "account_list_ok.json").read_text())
        doc["result"]["rateLimits"]["codex"]["updatedAt"] = int(time.time() * 1000)
        payload = self.out.parent / "orca-payload.json"
        payload.write_text(json.dumps(doc))
        return payload

    def orca_calls(self):
        f = self.out / "orca-calls.jsonl"
        return [json.loads(c) for c in f.read_text().splitlines()] if f.exists() else []

    def test_an_orca_read_that_raises_is_one_notice_and_the_lead_keeps_running(self):
        p = self.start("--orca-raise", env={"FAKE_MODE_a": "sleep", "BW_PROBE_SECONDS": "0"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        self.assertTrue(wait_for(lambda: len(self.orca_calls()) >= 4))
        self.assertIsNone(p.poll(), "the runner exited")
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        self.assertEqual(p.wait(10), 0)
        out = p.stdout.read()
        self.assertEqual(out.count("orca re-read failed"), 1, out)
        self.assertIn("bw: orca re-read failed (OSError)", out)
        self.assertNotIn("injected failure", out)


class HolderLine(unittest.TestCase):
    def test_malformed_lock_content_says_only_that_it_is_held(self):
        from lead import runner
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "k.lock")
            for content in ("[1, 2]", '{"started": "soon"}', '{"started": 1e300}', "not json", '"text"'):
                with open(p, "w") as f:
                    f.write(content)
                self.assertEqual(runner.holder_line("/w", p), "/w is held by another bw lead", content)
            with open(p, "w") as f:
                json.dump({"lead": "l\x1b[2Jx", "pid": 1, "child": 2, "started": 1000}, f)
            self.assertEqual(runner.holder_line("/w", p),
                             f"/w already has a lead: l\\x1b[2Jx (bw pid 1, lead pid 2, since {time.ctime(1000)})")
            with open(p, "w") as f:
                json.dump({"lead": "lx", "pid": 1, "child": 2, "started": 1000}, f)
            self.assertEqual(runner.holder_line("/w", p),
                             f"/w already has a lead: lx (bw pid 1, lead pid 2, since {time.ctime(1000)})")


class InsideRefusal(RunnerCase):
    def test_bw_lead_refuses_a_config_inside_the_worktree(self):
        inside = self.repo / "bw.json"
        inside.write_text(self.cfg.read_text())
        self.cfg = inside  # the driver loads the config from this path
        p = self.start(env={"BALANCEWHEEL_CONFIG": str(inside), "FAKE_MODE_a": "exit"})
        out = p.communicate(timeout=15)[0]
        self.assertEqual(p.returncode, 2, out)
        self.assertIn(f"refusing: the config ({inside}) lies inside {self.repo}", out)
        self.assertIsNone(self.fake("a"), "a lead started")

    def test_bw_lead_refuses_bw_inside_the_worktree(self):
        import io
        from lead import runner
        from lead.paths import load_config
        out = io.StringIO()
        bw = str(self.repo / ".git" / "x" / "bin" / "bw")
        code = runner.run(load_config(str(self.cfg)), str(self.state), str(self.repo), out=out,
                          bw_path=bw)
        self.assertEqual(code, 2, out.getvalue())
        self.assertIn(f"refusing: bw ({bw}) lies inside", out.getvalue())
        self.assertFalse((self.state / "locks").exists())


class PromptFile(RunnerCase):
    def key(self):
        import hashlib
        return hashlib.sha1(os.path.realpath(str(self.repo)).encode()).hexdigest()[:12]

    def test_first_prompt_never_follows_a_link_planted_in_the_checkpoint_dir(self):
        import re
        cp = self.state / "handoffs" / self.key()
        cp.mkdir(parents=True)
        canary = Path(os.path.realpath(self.tmp.name)) / "canary.rc"
        canary.write_text("untouched")
        (cp / "first-prompt.md").symlink_to(canary)
        p = self.start("--prompt-file", env={"FAKE_MODE_a": "exit"})
        out = p.communicate(timeout=15)[0]
        self.assertEqual(p.returncode, 0, out)
        self.assertEqual(canary.read_text(), "untouched")
        path = re.search(r"paste the first prompt from (\S+) into the lead", out).group(1)
        self.assertEqual(path, str(self.state / "prompts" / self.key() / "first-prompt.md"))
        self.assertFalse(os.path.islink(path))
        self.assertIn("checkpoint", Path(path).read_text().lower())

    def test_first_prompt_replaces_a_link_at_its_own_path(self):
        canary = Path(os.path.realpath(self.tmp.name)) / "canary.rc"
        canary.write_text("untouched")
        d = self.state / "prompts" / self.key()
        d.mkdir(parents=True)
        (d / "first-prompt.md").symlink_to(canary)
        p = self.start("--prompt-file", env={"FAKE_MODE_a": "exit"})
        out = p.communicate(timeout=15)[0]
        self.assertEqual(p.returncode, 0, out)
        self.assertEqual(canary.read_text(), "untouched")
        self.assertFalse(os.path.islink(d / "first-prompt.md"))


class SystemProtocol(RunnerCase):
    """A runtime that takes the protocol as a system prompt: the first prompt is only the handoff."""

    def run_lead(self, **kw):
        p = self.start("--system-protocol", "codex", env={"FAKE_MODE_a": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        return self.fake("a")["argv"]

    def test_the_protocol_is_the_system_prompt_and_a_fresh_lead_gets_no_first_prompt(self):
        argv = self.run_lead()
        self.assertEqual(argv[2], "--system")
        self.assertEqual(len(argv), 4, argv)  # no first prompt: nothing between the model and --system
        self.assertIn("You are the lead for this worktree", argv[3])
        self.assertIn("If the first message starts with `@next handoff`", argv[3])
        self.assertNotIn("follows this message", argv[3])

    def test_a_fresh_bw_start_summary_is_the_first_message_once(self):
        from lead import startview
        from lead.projects import worktree_key
        startview.write_summary(str(self.state), worktree_key(str(self.repo)), ["Lead: a (first in the order)", "Quota p: 63% left"])
        argv = self.run_lead()
        self.assertEqual(len(argv), 5, argv)
        first = argv[2]  # the fake codex: model, then the first message, then --system
        self.assertTrue(first.startswith("@bw start\n"), first)
        self.assertIn("do not repeat the summary", first)
        self.assertIn("Take no action on it", first)
        self.assertIn("Quota p: 63% left", first)
        self.assertEqual(len(self.run_lead()), 4)  # read once: the next lead gets no summary

    def test_another_runtime_still_gets_the_protocol_as_its_first_prompt(self):
        p = self.start("--system-protocol", "pi", env={"FAKE_MODE_a": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        argv = self.fake("a")["argv"]
        self.assertNotIn("--system", argv)
        self.assertIn("You are the lead for this worktree", argv[2])
        self.assertIn("If a handoff follows this message", argv[2])

    def test_a_handoff_is_the_only_first_prompt(self):
        p = self.start("--system-protocol", "pi", env={"FAKE_MODE_a": "ignore_term", "FAKE_MODE_b": "exit"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        self.assertEqual(p.wait(20), 0, p.stdout.read())
        argv = self.fake("b")["argv"]  # lead b is pi: it takes the protocol as a system prompt
        self.assertEqual(argv[2][:13], "@next handoff", argv)
        self.assertEqual(argv[3], "--system")
        self.assertIn("You are the lead for this worktree", argv[4])
        self.assertNotIn("You are the lead", argv[2])


    def test_the_start_summary_goes_to_the_first_lead_only_never_into_a_cap_handover(self):
        from lead import startview
        from lead.projects import worktree_key
        startview.write_summary(str(self.state), worktree_key(str(self.repo)), ["Lead: a (first in the order)"])
        p = self.start("--system-protocol", "pi", env={"FAKE_MODE_a": "ignore_term", "FAKE_MODE_b": "exit"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        self.assertTrue(any("\n\n@bw start\n" in str(a) for a in self.fake("a")["argv"]), self.fake("a")["argv"])
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        self.assertEqual(p.wait(20), 0, p.stdout.read())
        argv = self.fake("b")["argv"]
        self.assertEqual(argv[2][:13], "@next handoff", argv)
        self.assertNotIn("@bw start", argv[2])

class RealClaudeAdapter(RunnerCase):
    """The real claude-code adapter through Session._launch, with Popen stopped before it starts anything."""

    def config(self, root):
        c = super().config(root)
        c["leads"]["la"] = {"runtime": "claude-code", "model": "opus", "plan": "pa",
                            "args": ["--append-system-prompt", "my own rule"]}
        return c

    def launched_argv(self, handoff):
        import io
        from lead.paths import load_config
        from lead.projects import resolve_project
        config = load_config(str(self.cfg))
        project = resolve_project(str(self.repo), config)
        ctx = runner.Context(config, str(self.state), project, runner.Lock(str(self.state), project.worktree_key),
                             {"claude-code": runner.ADAPTERS["claude-code"]}, "sandbox-exec", io.StringIO())
        got = {}

        class Stop(Exception):
            pass

        real = subprocess.Popen

        def popen(argv, *a, **kw):
            if argv[0] != "claude":  # git, and anything else bw runs, is real
                return real(argv, *a, **kw)
            got["argv"] = argv
            raise Stop

        with mock.patch.object(runner.subprocess, "Popen", popen), self.assertRaises(Stop):
            runner.Session(ctx, "la", handoff)
        os.close(ctx.lock.fd)
        return got["argv"]

    def test_the_protocol_rides_in_one_append_system_prompt_with_the_users_text_after_it(self):
        argv = self.launched_argv("@next handoff\nbranch: x")
        self.assertEqual(argv.count("--append-system-prompt"), 1, argv)
        system = argv[argv.index("--append-system-prompt") + 1]
        self.assertTrue(system.startswith("You are the lead for this worktree"), system[:80])
        self.assertTrue(system.endswith("\n\nmy own rule"))
        self.assertEqual(argv[-2:], ["--", "@next handoff\nbranch: x"])  # the handoff alone is the first prompt
        self.assertIn("--add-dir", argv)

    def test_a_fresh_lead_has_no_first_prompt_at_all(self):
        argv = self.launched_argv(None)
        self.assertNotIn("--", argv)
        self.assertEqual(argv[argv.index("--append-system-prompt") + 2:], [])  # nothing after the flag's value
        self.assertTrue(argv[-1].endswith("my own rule"))


class PinnedPlanRefresh(RunnerCase):
    def config(self, root):
        cfg = super().config(root)
        cfg["plans"]["pc"] = {"billing": "plan", "quota": "probe"}
        cfg["leads"]["lc"] = {"runtime": "codex", "model": "c", "plan": "pc"}  # not in the lead order
        return cfg

    def test_a_pinned_lead_outside_the_order_gets_its_plan_refreshed(self):
        p = self.start("--use", "lc", "--count-refresh", env={"FAKE_MODE_c": "exit"})
        out = p.communicate(timeout=15)[0]
        self.assertEqual(p.returncode, 0, out)
        self.assertIsNotNone(self.fake("c"), out)
        plans = [json.loads(l)["plans"] for l in (self.out / "refresh-calls.jsonl").read_text().splitlines()]
        self.assertEqual(plans, [["pa", "pb", "pc"]] * 2)


class StartFailure(RunnerCase):
    def lock_file(self):
        import hashlib
        key = hashlib.sha1(os.path.realpath(str(self.repo)).encode()).hexdigest()[:12]
        return self.state / "locks" / f"{key}.lock"

    def test_a_switch_to_a_lead_whose_binary_is_missing_ends_cleanly(self):
        p = self.start("--missing-binary", "pi", env={"FAKE_MODE_a": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        out = p.communicate(timeout=20)[0]
        self.assertNotIn("Traceback", out)
        self.assertEqual(p.returncode, 8, out)
        self.assertEqual(out.count("bw: lb could not start (FileNotFoundError"), 1, out)
        self.assertEqual(json.loads(self.lock_file().read_text()), {})  # no stale session to log as lost
        self.assertEqual([s["end_reason"] for s in self.events("sessions")], ["switch"])

    def test_a_first_lead_whose_binary_is_missing_ends_cleanly(self):
        p = self.start("--missing-binary", "codex")
        out = p.communicate(timeout=15)[0]
        self.assertNotIn("Traceback", out)
        self.assertEqual(p.returncode, 8, out)
        self.assertIn("bw: la could not start (FileNotFoundError", out)
        self.assertEqual(json.loads(self.lock_file().read_text()), {})


class TryRuntimeLock(unittest.TestCase):
    """A brief exclusive take (the registry probing whether a runtime is in use) must not read as
    "being updated" for a whole poll."""

    def setUp(self):
        from lead import runner
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.realpath(self.tmp.name)
        cfg = {"leads": {"la": {"runtime": "codex"}}}
        self.ctx = runner.Context(cfg, self.state, None, None, {}, "sandbox-exec", None)

    def tearDown(self):
        self.tmp.cleanup()

    def hold(self, seconds):
        from lead.locks import RuntimeLock
        lk = RuntimeLock(self.state, "codex")
        self.assertTrue(lk.try_exclusive())
        t = threading.Timer(seconds, lk.release)
        t.start()
        return t

    def test_a_brief_exclusive_take_is_waited_out(self):
        t = self.hold(0.3)
        got = self.ctx.try_runtime_lock("la")
        t.join()
        self.assertIsNotNone(got)
        got.release()

    def test_a_long_hold_still_reads_as_held_without_blocking_long(self):
        t = self.hold(3)
        t0 = time.monotonic()
        got = self.ctx.try_runtime_lock("la")
        elapsed = time.monotonic() - t0
        t.join()
        self.assertIsNone(got)
        self.assertLess(elapsed, 2)


FAKE_SEAT = HERE / "fixtures" / "panel" / "fake_seat.py"


class OpenLines(unittest.TestCase):
    def test_a_read_failure_is_one_panel_notice_and_no_lines(self):
        from lead import inbox
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        ctx = mock.Mock(state=tmp.name, project=mock.Mock(worktree_key="k"))
        with mock.patch.object(runner.panelsvc, "open_lines", side_effect=RuntimeError("boom")):
            self.assertEqual(runner._open_lines(ctx), [])
            self.assertEqual(runner._open_lines(ctx), [])  # still one open notice
        (n,) = [i for i in inbox.open_items(tmp.name, "k") if i.get("kind") == "panel"]
        self.assertEqual(n["key"], "open-lines")
        self.assertIn("RuntimeError", n["text"])
        ctx.say.assert_not_called()


class GuardNotice(unittest.TestCase):
    def test_judge_notice_goes_straight_to_the_inbox(self):
        from lead import inbox
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        ctx = mock.Mock(state=tmp.name, project=mock.Mock(worktree_key="k"))
        notice = runner._guard_notice(ctx)
        with mock.patch("sys.stdout") as out, mock.patch("sys.stderr") as err:
            notice("guard-judge-down", "the guard judge failed 3 times")
        (n,) = [i for i in inbox.open_items(tmp.name, "k") if i.get("kind") == "guard-judge-down"]
        self.assertIn("failed 3 times", n["text"])
        ctx.say.assert_not_called()
        ctx.notice.assert_not_called()
        self.assertEqual((out.write.call_count, err.write.call_count), (0, 0))

    def test_judge_notice_failure_raises_to_the_broker(self):
        ctx = mock.Mock(state=os.devnull, project=mock.Mock(worktree_key="k"))  # not a dir: the write fails
        with self.assertRaises(OSError):
            runner._guard_notice(ctx)("guard-judge-down", "x")  # Broker._notice turns it into an error record
        ctx.say.assert_not_called()


class PanelRunner(RunnerCase):
    """`bw lead` with a profile that convenes panels: the fake lead writes requests from the literal
    paths in its first prompt, and the fake seat stands in for `bw seat`."""

    def config(self, root):
        cfg = super().config(root)
        cfg["schema_version"] = 3
        cfg["seats"] = {"a": {"runtime": "codex", "model": "model-a", "roles": ["design", "review"], "fallback": "g"},
                        "o": {"runtime": "claude-code", "model": "model-o", "roles": ["design", "review"]},
                        "g": {"runtime": "pi", "model": "openrouter/model-g", "roles": ["design", "review"]}}
        cfg["profiles"]["p"]["checkpoints"] = {"design": {"seats": ["a", "o", "g"], "required": ["a"]}}
        cfg["panel"] = {"cap_min": 1}
        return cfg

    def setUp(self):
        super().setUp()
        self.env.update(BW_PANEL_SEAT_CMD=json.dumps([sys.executable, str(FAKE_SEAT)]), BW_STATE_DIR=str(self.state))
        import hashlib
        self.key = hashlib.sha1(os.path.realpath(str(self.repo)).encode()).hexdigest()[:12]

    def tearDown(self):
        pids = []  # no survivors: every panel worker, fake seat, and fake seat child
        for f in self.state.glob(f"panels/{self.key}/p*/panel.json"):
            try:
                pids.append((json.loads(f.read_text()).get("job") or {}).get("pid"))
            except ValueError:
                pass
        for f in self.out.glob("meta-*.json"):
            try:
                m = json.loads(f.read_text())
            except ValueError:
                continue
            pids += [m.get("pid"), m.get("child")]
        for pid in (p for p in pids if isinstance(p, int)):
            for kill in (os.killpg, os.kill):
                try:
                    kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        super().tearDown()

    def view(self):
        return self.state / "inbox-view" / self.key / "panels"

    def prompt(self, name="a"):
        argv = self.fake(name)["argv"]
        return argv[2] if len(argv) > 2 else ""

    def panel_result(self, name="a"):
        f = self.out / f"{name}-panel.json"
        return json.loads(f.read_text()) if f.exists() else None

    def panel_notices(self):
        from lead import inbox
        return [i for i in inbox.open_items(str(self.state), self.key) if i.get("kind") == "panel"]

    def run_panel(self, env=None, mode="panel"):
        p = self.start(env={f"FAKE_MODE_a": mode, "BW_PROBE_SECONDS": "60", **(env or {})})
        out, _ = p.communicate(timeout=60)  # read stdout once (P6-14)
        self.assertEqual(p.returncode, 0, out)
        result = self.panel_result()
        self.assertNotIn("error", result or {}, result)
        return out, result

    def findings_doc(self, pid):
        return json.loads((self.state / "panels" / self.key / pid / "findings.json").read_text())

    def test_env_dirs_and_wait_helper(self):
        p = self.start(env={"FAKE_MODE_a": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        env = self.fake("a")["panel_env"]
        self.assertEqual(env["BW_PANEL"], str(self.state / "handoffs" / self.key / "panel"))
        self.assertEqual(env["BW_PANEL_VIEW"], str(self.view()))
        self.assertTrue(os.path.isdir(env["BW_PANEL"]))
        helper = Path(env["BW_PANEL_VIEW"], "bw-panel-wait")
        self.assertFalse(helper.is_symlink())
        self.assertEqual(os.stat(helper).st_mode & 0o777, 0o444)
        # The installed copy finds a panel dir beside it (a link would look in the checkout instead).
        pdir = self.view() / "p1234567"
        pdir.mkdir()
        (pdir / "status.json").write_text(json.dumps({"state": "ready", "busy": False}))
        r = subprocess.run([sys.executable, str(helper), "--max", "1"], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("p1234567 ready — follow", r.stdout)

    def test_first_prompt_has_panel_protocol(self):
        p = self.start(env={"FAKE_MODE_a": "exit"})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        text = self.prompt()
        self.assertIn("Review panels.", text)
        self.assertIn("- design: a, o, g (required: a; at least 2)", text)
        req = self.state / "handoffs" / self.key / "panel"
        self.assertIn(f"mv {req}/.tmp-<id> {req}/<id>.request", text)
        self.assertNotIn("$BW_PANEL", text)

    def test_wait_command_uses_session_wait_path(self):
        real = self.state.parent / "real-state"
        real.mkdir()
        link = self.state.parent / "link-state"
        link.symlink_to(real)  # as macOS /var -> /private/var
        cfg = json.loads(self.cfg.read_text())
        cfg["state_dir"] = str(link)
        self.cfg.write_text(json.dumps(cfg))
        p = self.start(env={"FAKE_MODE_a": "exit", "BW_STATE_DIR": str(link)})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        unresolved = os.path.join(str(link), "inbox-view", self.key, "panels", "bw-panel-wait")
        expected = os.path.realpath(unresolved)
        self.assertNotEqual(expected, unresolved)
        self.assertIn(f"\n`python3 {expected}`\n", self.prompt())
        # In process: wait_path and lead_env exist before _guard_start runs (Plan 8 passes them on).
        import io
        from lead.paths import load_config
        from lead.projects import resolve_project
        config = load_config(str(self.cfg))
        config["leads"]["la"].update(autonomy="guard", autonomy_source="config")
        project = resolve_project(str(self.repo), config)
        ctx = runner.Context(config, str(link), project, runner.Lock(str(link), project.worktree_key),
                             {"codex": object()}, "sandbox-exec", io.StringIO())
        seen = {}

        def guard_start(s, c):
            seen["guard"] = (s.wait_path, dict(s.lead_env))

        with mock.patch.object(runner.Session, "_guard_start", guard_start), \
                mock.patch.object(runner.Session, "_launch", lambda s, *a: None):
            runner.Session(ctx, "la", None)
        os.close(ctx.lock.fd)
        wait_path, lead_env = seen["guard"]
        self.assertEqual(wait_path, expected)
        self.assertEqual(sorted(lead_env), ["BW_ASKS", "BW_CHECKPOINT", "BW_INBOX", "BW_PANEL", "BW_START"])
        self.assertEqual(lead_env["BW_PANEL"], os.path.join(str(link), "handoffs", self.key, "panel"))
        # test_wait_command_matches_guard_path (Plan 8 G1): a guarded pi lead, the real rule_context
        # call and the real Broker; the broker's rule context names the same wait path and BW_* values.
        config["leads"]["lb"].update(autonomy="guard", autonomy_source="config")
        ctx = runner.Context(config, str(link), project, runner.Lock(str(link), project.worktree_key),
                             {"pi": runner.ADAPTERS["pi"]}, "sandbox-exec", io.StringIO())

        class Stop(Exception):
            pass

        def bind(b):
            seen["broker"] = b
            raise Stop()

        with mock.patch.object(runner.containment, "_first_line", lambda argv, *a: "pi 0.0.0"), \
                mock.patch.object(runner.brk.Broker, "bind", bind), self.assertRaises(Stop):
            runner.Session(ctx, "lb", None)
        os.close(ctx.lock.fd)
        rules_ctx = seen["broker"].ctx
        self.assertEqual(rules_ctx.panel_wait, expected)
        self.assertEqual(sorted(rules_ctx.lead_env), ["BW_ASKS", "BW_CHECKPOINT", "BW_INBOX", "BW_PANEL", "BW_START"])
        self.assertEqual(rules_ctx.lead_env["BW_PANEL"], lead_env["BW_PANEL"])
        self.assertEqual(rules_ctx.checkpoint_dir, os.path.join(str(link), "handoffs", self.key))

    def test_request_dir_symlink_is_a_notice_not_a_crash(self):
        elsewhere = self.state.parent / "elsewhere"
        elsewhere.mkdir()
        cp = self.state / "handoffs" / self.key
        cp.mkdir(parents=True)
        (cp / "panel").symlink_to(elsewhere)
        p = self.start(env={"FAKE_MODE_a": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        time.sleep(2.5)  # a few drains
        self.assertIsNone(p.poll(), "bw lead stopped on a planted request dir")
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        out, _ = p.communicate(timeout=15)
        self.assertEqual(p.returncode, 0, out)
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertEqual(len(self.panel_notices()), 1, self.panel_notices())
        self.assertNotIn("panel", out.lower())

    def test_drain_notice_never_prints(self):
        cp = self.state / "handoffs" / self.key
        cp.mkdir(parents=True)
        (cp / "panel").symlink_to(self.state.parent)  # every drain has a panel problem to report
        p = self.start("--panel-notice-raises", env={"FAKE_MODE_a": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        time.sleep(2.5)
        self.assertIsNone(p.poll(), "bw lead stopped when the inbox could not take a panel notice")
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        out, _ = p.communicate(timeout=15)
        self.assertEqual(p.returncode, 0, out)
        self.assertNotIn("panel", out.lower())
        self.assertNotIn("inbox could not be written", out)

    def test_request_to_logged_record(self):
        out, result = self.run_panel()
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["summary"].startswith("Design panel"), result)
        (rec,) = self.events("panels")
        self.assertEqual(rec["kind"], "design")
        self.assertEqual(rec["id"], result["panel"])
        self.assertEqual(rec["moderator"]["lead"], "la")
        self.assertTrue(rec["findings_detail"])
        self.assertTrue(all(f["verdict"] == "confirmed" for f in rec["findings_detail"]))
        self.assertEqual(len(self.events("panel_runs")), 1)
        self.assertNotIn("panel", out.lower())  # bw prints nothing about panels while the lead runs

    def test_restart_then_log(self):
        out, first = self.run_panel(mode="panel_nolog")
        self.assertEqual(first["state"], "ready")
        self.assertEqual(self.events("panels"), [])
        (self.out / "a-panel.json").unlink()
        out, result = self.run_panel(mode="log_open")
        self.assertIn(f"open panels (finish and log them):\n- {first['panel']} design: ready", self.prompt())
        self.assertEqual([r["id"] for r in self.events("panels")], [first["panel"]])

    def test_failed_panel_reaches_new_lead(self):
        from lead.paths import load_config
        from lead.projects import resolve_project
        from panel import service
        with mock.patch.dict(os.environ, {"BW_STATE_DIR": str(self.state)}):
            config = load_config(str(self.cfg))
        project = resolve_project(str(self.repo), config)
        from panel import state as pstate
        pid = service.open_panel(config, str(self.state), project, {"checkpoint": "design", "target": "the widget"},
                                 from_lead=False)["id"]
        # Failed mid-round, as the watchdog fails it: the seats were running.
        pstate.update(str(self.state), self.key, pid, lambda p: p.update(
            state="running", seats={s: {"status": "running"} for s in ("a", "o", "g")}))
        service.fail(config, str(self.state), self.key, pid, "stopped after 37 min")
        out, result = self.run_panel(mode="log_open")
        self.assertIn(f"- {pid} design: failed (stopped after 37 min) — follow", self.prompt())
        (rec,) = self.events("panels")
        self.assertEqual(rec["id"], pid)
        self.assertIn("failed", result["summary"])

    def test_one_seat_times_out(self):
        out, result = self.run_panel(env={"FAKE_SEAT_o": "timeout"})
        (rec,) = self.events("panels")
        self.assertEqual(rec["absent"], {"o": "timeout"})

    def test_one_seat_capped(self):
        out, result = self.run_panel(env={"FAKE_SEAT_a": "cap"})
        (rec,) = self.events("panels")
        self.assertEqual(rec["absent"], {"a": "usage cap"})
        doc = self.findings_doc(result["panel"])
        self.assertEqual(doc["seats"]["g"]["stand_in_for"], "a")
        self.assertTrue(doc["short"])
        self.assertIn("short", result["summary"])

    def test_worker_survives_lead_exit(self):
        from panel import state as pstate
        seats = {"FAKE_SEAT_a": "sleep", "FAKE_SEAT_o": "sleep", "FAKE_SEAT_g": "sleep"}
        out, result = self.run_panel(env=seats, mode="panel_exit")
        pid = result["panel"]
        self.assertTrue(wait_for(lambda: (pstate.load(str(self.state), self.key, pid) or {}).get("state") == "running"))
        worker = pstate.load(str(self.state), self.key, pid)["job"]["pid"]
        self.assertTrue(_alive(worker), "the panel worker stopped with bw lead")
        # Past its deadline, a new bw lead's scheduler stops it and fails the panel.
        pstate.update(str(self.state), self.key, pid, lambda p: p["job"].update(deadline=time.time() - 1))
        (self.out / "a.json").unlink()  # the first lead's record: the wait below must see the new lead's
        p = self.start(env={"FAKE_MODE_a": "sleep", **seats})
        self.assertTrue(wait_for(lambda: (pstate.load(str(self.state), self.key, pid) or {}).get("state") == "failed", 40))
        self.assertTrue(wait_for(lambda: not _alive(worker)))
        self.assertIn("stopped after", pstate.load(str(self.state), self.key, pid).get("error") or "")
        self.assertTrue(wait_for(lambda: self.fake("a")))
        os.killpg(self.fake("a")["pgid"], signal.SIGTERM)
        out, _ = p.communicate(timeout=15)
        self.assertEqual(p.returncode, 0, out)

    def test_switch_handoff_lists_open_panel(self):
        p = self.start(env={"FAKE_MODE_a": "panel_nolog", "FAKE_PANEL_STAY_a": "1", "FAKE_MODE_b": "exit"})
        self.assertTrue(wait_for(lambda: self.panel_result(), 40))
        pid = self.panel_result()["panel"]
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        out, _ = p.communicate(timeout=30)
        self.assertEqual(p.returncode, 0, out)
        b = self.prompt("b")
        self.assertIn("@next handoff", b)
        self.assertIn(f"open panels (finish and log them):\n- {pid} design: ready", b)


class LivePaneRunner(RunnerCase):
    """The live pane check at a Claude Code launch (lead/claude_pane.ensure), against the fake claude."""

    def config(self, root):
        c = super().config(root)
        c["leads"]["la"]["runtime"] = "claude-code"
        return c

    def claude_calls(self):
        f = self.out / "claude-calls.jsonl"
        return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []

    def fake_state(self, **state):
        f = self.out / "claude-state.json"
        f.write_text(json.dumps({"version": "2.1.332 (Claude Code)", "plugins": [], "markets": [], **state}))
        return {"FAKE_CLAUDE_STATE": str(f)}

    def test_claude_code_lead_ensures_the_live_pane(self):
        p = self.start(env={"FAKE_MODE_a": "exit"})  # the fake's default: installed, current, enabled
        out = p.stdout.read()
        self.assertEqual(p.wait(15), 0, out)
        calls = self.claude_calls()
        self.assertIn(["plugin", "list", "--json"], [c[-3:] for c in calls])
        self.assertFalse([c for c in calls if "install" in c or "update" in c], calls)
        self.assertNotIn("live pane", out)  # nothing to do: no line
        self.assertIsNotNone(self.fake("a"), "the lead never started")

    def test_a_missing_plugin_is_installed_before_the_lead_starts(self):
        p = self.start(env={"FAKE_MODE_a": "exit", **self.fake_state()})
        out = p.stdout.read()
        self.assertEqual(p.wait(15), 0, out)
        calls = self.claude_calls()
        from lead import claude_pane
        self.assertIn(["plugin", "marketplace", "add", claude_pane.ROOT], calls)
        self.assertIn(claude_pane.INSTALL, calls)
        self.assertEqual(len([ln for ln in out.splitlines() if "live pane" in ln]), 1, out)

    def test_the_pane_line_prints_before_the_lead_owns_the_terminal(self):
        # On a terminal, a line said while the lead owns it is held until the lead ends ("while the lead
        # ran:"); the pane check runs before the lead starts, so its line prints at once, before the lead.
        pid, fd = pty.fork()
        if pid == 0:
            os.environ.update(self.env, FAKE_MODE_a="exit", **self.fake_state())
            os.execv(sys.executable, [sys.executable, DRIVER, str(self.cfg), str(self.repo)])
        buf = b""
        end = time.time() + 30
        while time.time() < end:
            try:
                chunk = os.read(fd, 1024)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
        _, status = os.waitpid(pid, 0)
        out = buf.decode(errors="replace").replace("\r\n", "\n")
        self.assertEqual(os.waitstatus_to_exitcode(status), 0, out)
        self.assertTrue(self.fake("a")["foreground"], "lead did not get the terminal")
        lines = out.splitlines()
        (pane,) = [i for i, ln in enumerate(lines) if "live pane" in ln]
        self.assertTrue(lines[pane].startswith("bw: "), out)  # not indented: not a held line
        self.assertLess(pane, lines.index("FAKE a started"), out)
        held = [i for i, ln in enumerate(lines) if ln == "bw: while the lead ran:"]
        self.assertTrue(all(pane < i for i in held), out)

    def test_claude_pane_false_calls_nothing(self):
        cfg = json.loads(self.cfg.read_text())
        cfg["schema_version"] = 3
        cfg["claude_pane"] = False
        self.cfg.write_text(json.dumps(cfg))
        p = self.start(env={"FAKE_MODE_a": "exit", **self.fake_state()})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        self.assertEqual(self.claude_calls(), [])

    def test_an_unsafe_checkout_loses_the_pane_before_any_lead(self):
        # Claude Code reads the pane in place from bw's checkout: when the config makes the checkout a lead
        # target, a codex lead launch uninstalls the pane too, with one line, and the lead still starts
        from lead import claude_pane
        cfg = json.loads(self.cfg.read_text())
        cfg["leads"]["la"]["runtime"] = "codex"
        cfg["projects"] = {claude_pane.ROOT: "p"}
        self.cfg.write_text(json.dumps(cfg))
        p = self.start(env={"FAKE_MODE_a": "exit"})  # the fake's default: installed from this checkout
        out = p.stdout.read()
        self.assertEqual(p.wait(15), 0, out)
        self.assertIsNotNone(self.fake("a"))
        self.assertIn(["plugin", "uninstall", claude_pane.PLUGIN_ID], self.claude_calls())
        self.assertFalse([c for c in self.claude_calls() if "install" in c or "update" in c])
        lines = [ln for ln in out.splitlines() if "live pane" in ln]
        self.assertEqual(len(lines), 1, out)
        self.assertIn(f"uninstalling {claude_pane.PLUGIN_ID} (refusing: bw's checkout", lines[0])

    def test_other_runtimes_never_call_claude(self):
        cfg = json.loads(self.cfg.read_text())
        cfg["leads"]["la"]["runtime"] = "codex"
        self.cfg.write_text(json.dumps(cfg))
        p = self.start(env={"FAKE_MODE_a": "exit", **self.fake_state()})
        self.assertEqual(p.wait(15), 0, p.stdout.read())
        self.assertIsNotNone(self.fake("a"))
        self.assertEqual(self.claude_calls(), [])


class HeldOutput(unittest.TestCase):
    """bw lead prints nothing into a terminal a lead owns: a full-screen lead draws over the line and
    the user's typing lands on top of it. Lines wait, and print when bw has the terminal back."""

    def setUp(self):
        from lead import runner
        self.out = io.StringIO()
        self.ctx = runner.Context({"leads": {}}, "/nonexistent", None, None, {}, "sandbox-exec", self.out)
        self.ctx.tty = 99  # a terminal; tcsetpgrp is patched
        self.sent = []
        self.ctx.notify = lambda title, text: self.sent.append((title, text))  # returns None: nothing to reap
        p = mock.patch("lead.runner.os.tcsetpgrp")
        p.start()
        self.addCleanup(p.stop)

    def test_lines_wait_while_the_lead_owns_the_terminal_and_print_after(self):
        self.ctx.say("bw: before")
        self.ctx.give_terminal(1234)
        self.ctx.say("bw: during")
        self.assertEqual(self.out.getvalue(), "bw: before\n")
        self.ctx.take_terminal()
        self.assertEqual(self.out.getvalue(), "bw: before\nbw: while the lead ran:\n  bw: during\n")
        self.ctx.say("bw: after")
        self.assertTrue(self.out.getvalue().endswith("bw: after\n"))

    def test_a_question_sends_a_desktop_notification_while_held(self):
        self.ctx.give_terminal(1234)
        self.ctx.say('bw: lead asks [a1]: When? — answer with bw answer a1 "…"', alert=True)
        self.assertEqual(self.sent, [("bw", 'lead asks [a1]: When? — answer with bw answer a1 "…"')])
        self.ctx.take_terminal()
        self.ctx.say("bw: lead asks again", alert=True)  # bw owns the terminal: printed, no notification
        self.assertEqual(len(self.sent), 1)

    def test_no_terminal_prints_at_once(self):
        self.ctx.tty = None
        self.ctx.give_terminal(1234)
        self.ctx.say("bw: piped")
        self.assertEqual(self.out.getvalue(), "bw: piped\n")

    def test_held_lines_are_bounded(self):
        from lead import runner
        self.ctx.give_terminal(1234)
        for i in range(runner.HELD_MAX + 50):
            self.ctx.say(f"bw: {i}")
        self.ctx.take_terminal()
        lines = self.out.getvalue().splitlines()
        self.assertEqual(len(lines), 1 + runner.HELD_MAX + 1)
        self.assertIn("more lines were dropped", lines[-1])


def tgit(cwd, *args):
    """git in a test repo, with no user or system config (synthetic identity, no signing)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    r = subprocess.run(["git", "-C", str(cwd), "-c", "commit.gpgsign=false", *args], check=True,
                       capture_output=True, text=True, env=env)
    return r.stdout.strip()


class TaskWorktreeExit(RunnerCase):
    """`bw lead` in a task worktree: at a normal exit bw removes it when it is merged (spec §4). The main
    worktree `app` pushes `main` to a bare origin with origin/HEAD set; `self.repo` is the task worktree."""

    def setUp(self):
        super().setUp()
        from lead import taskworktree as tw
        from lead.projects import resolve_project
        self.tw = tw
        self.main = self.repo
        origin = self.main.parent / "origin.git"
        tgit(self.main.parent, "init", "-q", "--bare", "-b", "main", str(origin))
        tgit(self.main, "branch", "-M", "main")
        tgit(self.main, "remote", "add", "origin", str(origin))
        tgit(self.main, "push", "-q", "origin", "main")
        tgit(self.main, "remote", "set-head", "origin", "-a")
        self.twconfig = {"metrics_log": str(self.log)}
        self.main_project = resolve_project(str(self.main), {"projects": {}, "default_profile": "p"}, proc.run)
        self.entry = tw.make(str(self.state), self.main_project, proc.run, time.time(), self.twconfig)
        self.repo = Path(self.entry["path"])  # the driver runs `bw lead` here

    def merge(self):
        """A commit on the task branch, pushed to origin main and fetched: merged by ancestry."""
        (self.repo / "t").write_text("t\n")
        tgit(self.repo, "add", "t")
        tgit(self.repo, "commit", "-qm", "t")
        tgit(self.repo, "push", "-q", "origin", "HEAD:main")
        tgit(self.main, "fetch", "-q")

    def removed_line(self):
        return f"bw: task worktree removed ({self.entry['branch']} merged)"

    def entries(self):
        return self.tw.read_entries(str(self.state), str(self.main / ".git"))

    def branch_exists(self):
        r = subprocess.run(["git", "-C", str(self.main), "rev-parse", "-q", "--verify",
                            "refs/heads/" + self.entry["branch"]], capture_output=True, text=True)
        return r.returncode == 0

    def test_exit_removes_merged_task_worktree(self):
        self.merge()
        p = self.start(env={"FAKE_MODE_a": "exit"})
        self.assertEqual(p.wait(20), 0)
        out = p.stdout.read()
        self.assertIn(self.removed_line(), out)
        self.assertFalse(self.repo.exists())
        self.assertFalse(self.branch_exists())
        self.assertEqual(self.entries(), [])

    def test_exit_keeps_when_child_holds_inherited_lock(self):
        self.merge()  # merged by ancestry: only the leftover child's lock can keep it
        p = self.start(env={"FAKE_MODE_a": "exit", "FAKE_ESCAPE_a": "1"})
        self.assertEqual(p.wait(20), 0)
        out = p.stdout.read()
        self.assertTrue(wait_for(lambda: (self.out / "a-escaped.json").exists()))
        child = json.loads((self.out / "a-escaped.json").read_text())["pid"]
        self.assertTrue(_alive(child))
        self.assertNotIn("task worktree removed", out)
        self.assertTrue(self.repo.is_dir())
        self.assertEqual([e["id"] for e in self.entries()], [self.entry["id"]])
        self.assertFalse(self.tw.lock_free(str(self.state), self.tw.worktree_key(str(self.repo))))
        os.kill(child, signal.SIGKILL)
        self.assertTrue(wait_for(lambda: not _alive(child)))
        said = []  # the same check, once the child is gone: now it removes the worktree
        from lead.projects import Project
        project = Project(str(self.repo), self.tw.worktree_key(str(self.repo)), str(self.main / ".git"), str(self.main), "p")
        self.tw.on_exit(str(self.state), project, proc.run, self.twconfig, said.append)
        self.assertEqual(len(said), 1, said)
        self.assertFalse(self.repo.exists())

    def test_switch_does_not_remove(self):
        self.merge()
        p = self.start("--count-exit", env={"FAKE_MODE_b": "sleep"})
        self.assertTrue(wait_for(lambda: self.fake("a")))
        quota.record_cap(str(self.state), "pa", time.time(), resets_at=time.time() + 3600)
        self.assertTrue(wait_for(lambda: self.fake("b")), "the next lead never started")
        calls = self.out / "on-exit.jsonl"
        self.assertFalse(calls.exists(), "the exit check ran on a mid-session switch")
        self.assertTrue(self.repo.is_dir(), "a mid-session switch removed the task worktree")
        self.assertTrue(self.branch_exists())
        self.assertEqual([e["id"] for e in self.entries()], [self.entry["id"]])
        os.killpg(self.fake("b")["pgid"], signal.SIGTERM)
        self.assertEqual(p.wait(20), 0)
        self.assertIn(self.removed_line(), p.stdout.read())  # the normal exit after the switch does
        self.assertFalse(self.repo.exists())
        self.assertEqual(len(calls.read_text().splitlines()), 1)


class LearnedSnapshot(unittest.TestCase):
    """runner.learned_snapshot (guard learned rules, part 2)."""

    def setUp(self):
        from types import SimpleNamespace
        from lead.guard import gate
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.said = []
        cfg = {"profiles": {"p": {"protected_branches": ["main"], "deploy_commands": []}}, "guard": {"model": "test/judge"}}
        self.ctx = SimpleNamespace(state=self.dir, config=cfg, say=self.said.append,
                                   project=SimpleNamespace(worktree_key="wk", worktree=os.path.join(self.dir, "wt")))
        self.key = gate.current_key(cfg, "p", "pi")

    def accept(self, rid="0123456789ab", argv=("swiftlint", "lint")):
        from lead.guard import record
        record.append(self.dir, {"type": "rule", "v": 1, "id": rid, "action": "accept", "argv": list(argv),
                                 "project": "wk", "cwd_rel": ".", "key": ["p", "pi"], "evidence": [], "ts": 1})

    def own(self, i, session, rid="0123456789ab"):
        from lead.guard import learn, record
        record.append(self.dir, {"type": "decision", "id": i, **dict(zip(record.EVIDENCE_KEY, self.key)),
                                 "session_id": session, "project": "wk", "cwd_rel": ".", "call": "swiftlint lint",
                                 "argv_digest": learn.argv_digest("swiftlint lint"), "source": "judge",
                                 "decision": "allow", "judge_attempts": 1, "learned_shadow": rid, "mode": "acting"})
        record.append(self.dir, {"type": "mark", "decision_id": i, "verdict": "right", "sampled": True, "pool": "shadow"})

    def snap(self):
        return runner.learned_snapshot(self.ctx, "p", "pi")

    def test_no_log_and_no_rules(self):
        from lead.guard import learn
        self.assertEqual(self.snap(), learn.Snapshot({}, {}, 0))

    def test_an_acting_rule_and_the_offset(self):
        from lead.guard import record
        self.accept()
        for i, s in (("a", "s1"), ("b", "s2"), ("c", "s2")):
            self.own(i, s)
        snap = self.snap()
        self.assertEqual(snap.acting, {("wk", ".", ("swiftlint", "lint")): "0123456789ab"})
        self.assertEqual(snap.offset, os.path.getsize(record.path(self.dir)))

    def test_a_forget_gives_none(self):
        from lead.guard import record
        self.accept()
        record.append(self.dir, {"type": "rule", "v": 1, "id": "0123456789ab", "action": "forget",
                                 "argv": ["swiftlint", "lint"], "project": "wk", "cwd_rel": ".", "key": ["p", "pi"],
                                 "evidence": [], "ts": 2})
        snap = self.snap()
        self.assertEqual((snap.acting, snap.shadow), ({}, {}))

    def test_a_skipped_line_gives_no_rules(self):  # code panel: it may be the stop that revoked a rule
        from lead.guard import learn, record
        self.accept()
        with open(record.path(self.dir), "a") as f:
            f.write('{"type": "decision", "cut\n')
        self.assertEqual(self.snap(), learn.EMPTY)
        self.assertIn("skipped", self.said[-1])

    def test_any_failure_gives_no_rules(self):
        from lead.guard import learn
        self.accept()
        with mock.patch.object(learn, "snapshot", side_effect=TypeError("unhashable \x1b[31m")):
            self.assertEqual(self.snap(), learn.EMPTY)
        self.assertIn("learned rules are off", self.said[-1])
        self.assertNotIn("\x1b", self.said[-1])

    def test_a_cut_last_line_gives_no_rules(self):
        from lead.guard import learn, record
        self.accept()
        with open(record.path(self.dir), "a") as f:
            f.write('{"type": "decision"')
        self.assertEqual(self.snap(), learn.EMPTY)
        self.assertIn("cut line", self.said[-1])
