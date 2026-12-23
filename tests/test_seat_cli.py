"""`bw seat <id>` and `bw seat list`: flags, output channels, exit statuses, SIGTERM, and the wiring."""
import importlib.machinery
import importlib.util
import io
import json
import os
import signal
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import test_seat_run as tsr  # noqa: E402
from lead import sandbox  # noqa: E402
from lead.proc import Result  # noqa: E402
from seats import caps, cli, run  # noqa: E402

RESULT = run.SeatResult(seat="astra", requested="astra", stand_in_for=None, runtime="codex", model="m", ran=True,
                        ok=True, reason="ok", exit_code=0, session_id="s1", mode="new", dir="/r", duration_s=1.0,
                        tokens_in=1, tokens_out=2, cost_usd=None, rate_limits=None, answer="the answer")


def load_module(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Cli(unittest.TestCase):
    """Reuses the seat-run fixture (verified seats, temp state) without inheriting its tests."""
    setUp = tsr.SeatRun.setUp
    _pass = tsr.SeatRun._pass
    usage = tsr.SeatRun.usage
    scratch_dirs = tsr.SeatRun.scratch_dirs

    def main(self, argv, **kw):
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(argv, self.config, self.state, out=out, err=err, **kw)
        return code, out.getvalue(), err.getvalue()

    def main_err(self, argv):
        """A real run through the fake CLI: (exit code, stderr)."""
        code, _, err = self.main(argv, run=self.fake)
        return code, err

    def help_text(self):
        out = io.StringIO()
        with self.assertRaises(SystemExit), mock.patch("sys.stdout", out):
            cli._parser().parse_args(["-h"])
        return out.getvalue()

    def test_bad_tracking_flags_are_dropped_and_the_seat_runs(self):
        for flag, bad in (("--panel", "x1"), ("--lead-session", "zz"), ("--stand-in-for", "BAD!"), ("--label", " ")):
            rc, err = self.main_err(["astra", flag, bad, "p"])
            self.assertEqual(rc, 0, err)
            self.assertEqual(err.count(f"ignored bad {flag} value"), 1)
        for flag in ("--panel", "--lead-session", "--label", "--stand-in-for"):
            self.assertNotIn(flag, self.help_text())

    def test_tracking_flags_map_to_run_seat(self):
        with mock.patch("seats.run.run_seat", return_value=RESULT) as rs:
            self.main(["astra", "--panel", "p0123abc", "--lead-session", "0123456789ab", "--label", "ask a1",
                       "--stand-in-for", "gem", "p"])
            kw = rs.call_args.kwargs
            self.assertEqual((kw["panel"], kw["lead_session"], kw["label"], kw["stand_in_label"]),
                             ("p0123abc", "0123456789ab", "ask a1", "gem"))
            code, _, err = self.main(["astra", "--panel", "x1", "p"])
        self.assertEqual((code, rs.call_args.kwargs["panel"]), (0, None))
        self.assertEqual(err, "bw seat: ignored bad --panel value\n")

    def test_flags_map_to_run_seat(self):
        with mock.patch("seats.run.run_seat", return_value=RESULT) as rs:
            code = cli.main(["astra", "-b", "-d", "/r", "--deep", "--no-fallback", "--out", "/o", "p"],
                            self.config, self.state, out=io.StringIO(), err=io.StringIO())
        kw = rs.call_args.kwargs
        self.assertEqual((kw["brief"], kw["target"], kw["deep"], kw["fallback"], kw["out"]),
                         (True, "/r", True, False, "/o"))
        self.assertEqual((kw["resume"], kw["session_id"], kw["attack"]), (False, None, False))
        self.assertEqual(rs.call_args.args[2:4], ("astra", "p"))
        self.assertEqual(code, RESULT.exit_code)

    def test_read_expands_a_bare_dir_and_keeps_a_pair(self):  # code panel 2026-12-05
        real = os.path.realpath(self.state)
        link = os.path.join(os.path.dirname(real), "read-link")
        os.symlink(real, link)
        self.addCleanup(os.unlink, link)
        with mock.patch("seats.run.run_seat", return_value=RESULT) as rs, \
                mock.patch.object(os, "getcwd", return_value=os.path.dirname(real)):
            cli.main(["astra", "--read", link, "--read", "/a=/a/.git", "p"], self.config, self.state,
                     out=io.StringIO(), err=io.StringIO())
        self.assertEqual(rs.call_args.kwargs["reads"], [(real, None), ("/a", "/a/.git")])
        code, _, err = self.main(["astra", "--read", "", "p"])
        self.assertEqual((code, err), (2, "bw seat: --read takes a directory\n"))  # one prefix

    def test_resume_and_session_flags(self):
        with mock.patch("seats.run.run_seat", return_value=RESULT) as rs:
            cli.main(["astra", "-r", "p"], self.config, self.state, out=io.StringIO(), err=io.StringIO())
            self.assertTrue(rs.call_args.kwargs["resume"])
            cli.main(["astra", "--session", "abc", "--brief-file", "f", "p"], self.config, self.state,
                     out=io.StringIO(), err=io.StringIO())
        self.assertEqual((rs.call_args.kwargs["session_id"], rs.call_args.kwargs["brief_file"]), ("abc", "f"))

    def test_stdout_is_answer_only(self):
        failed = RESULT._replace(ok=False, reason="timeout", exit_code=124)
        with mock.patch("seats.run.run_seat", return_value=failed):
            code, out, err = self.main(["astra", "p"])
        self.assertEqual((code, out), (124, "the answer"))
        self.assertEqual(err, "bw seat: astra failed: timeout\n")
        with mock.patch("seats.run.run_seat", return_value=RESULT):
            code, out, err = self.main(["astra", "p"])
        self.assertEqual((code, out, err), (0, "the answer", ""))

    def test_exclusive_flags(self):
        for argv in (["astra", "-b", "--brief-file", "f", "p"], ["astra", "-r", "--session", "s", "p"],
                     ["astra", ""], ["astra", "   "], ["astra"]):
            with mock.patch("seats.run.run_seat") as rs:
                code, out, err = self.main(argv)
            self.assertEqual((code, out), (2, ""), argv)
            self.assertTrue(err.startswith("bw seat: usage error"), err)
            rs.assert_not_called()

    def test_unknown_seat(self):
        code, out, err = self.main(["nope", "p"])
        self.assertEqual((code, out), (2, ""))
        self.assertIn("bw seat: unknown seat 'nope'; configured: ", err)
        for name in self.config["seats"]:
            self.assertIn(name, err)

    # ---- bw seat login ----

    def test_login_kimi_runs_the_seat_login(self):
        import test_seat_login as tsl
        self.config["seats"]["kimi"].update(enabled=True, model=tsl.KIMI_MODEL)
        fake = tsl.FakeKimiLogin()
        code, out, err = self.main(["login", "kimi"], login_run=fake)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(fake.argv, ["kimi", "login", "--region", "global"])
        new = fake.env["KIMI_CODE_HOME"]  # a new dir beside the login dir, published after the login (n1)
        self.assertEqual(os.path.dirname(new), os.path.join(self.state, "seats", "logins"))
        self.assertTrue(os.path.basename(new).startswith(".new-kimi-"), new)
        self.assertTrue(os.path.isfile(os.path.join(self.state, "seats", "logins", "kimi", "config.toml")))
        self.assertIn("kimi login", out)
        self.assertTrue(os.path.isfile(os.path.join(self.state, "seats", "homes", "kimi", "credentials",
                                                    tsl.CRED_NAME)))

    def test_login_region(self):
        import test_seat_login as tsl
        self.config["seats"]["kimi"].update(model=tsl.KIMI_MODEL)
        fake = tsl.FakeKimiLogin()
        self.main(["login", "kimi", "--region", "global"], login_run=fake)
        self.assertEqual(fake.argv, ["kimi", "login", "--region", "global"])
        code, out, err = self.main(["login", "kimi", "--region", "mars"], login_run=fake)
        self.assertEqual(code, 2)
        self.assertIn("usage error", err)

    def test_login_other_runtime_uses_its_own_cli_login(self):
        def never(*a, **kw):
            raise AssertionError("ran a login")
        code, out, err = self.main(["login", "astra"], login_run=never)
        self.assertEqual(code, 2)
        self.assertIn("astra", err)
        self.assertIn("own login", err)

    def test_login_unknown_and_missing_id(self):
        code, out, err = self.main(["login", "nope"])
        self.assertEqual(code, 2)
        self.assertIn("unknown seat 'nope'", err)
        code, out, err = self.main(["login"])
        self.assertEqual(code, 2)
        self.assertIn("usage error", err)

    def test_login_is_a_reserved_seat_name(self):
        from metrics import config as mconfig
        self.assertIn("login", mconfig.RESERVED_SEAT_NAMES)

    def test_default_login_runner_passes_the_terminal_through(self):
        with mock.patch("seats.cli.subprocess.run") as sr:
            sr.return_value.returncode = 0
            self.assertEqual(cli._terminal_login(["kimi", "login"], {"A": "1"}, "/d"), 0)
        kw = sr.call_args.kwargs
        self.assertEqual((kw["env"], kw["cwd"]), ({"A": "1"}, "/d"))
        for k in ("stdin", "stdout", "stderr", "capture_output"):
            self.assertNotIn(k, kw)  # inherited: the device code and the prompts reach the user

    def test_result_file(self):
        path = os.path.join(self.home, "result.json")
        with mock.patch("seats.run.run_seat", return_value=RESULT):
            self.main(["astra", "--result", path, "p"])
        data = json.loads(Path(path).read_text())
        self.assertEqual((data["v"], data["reason"], data["ok"]), (1, "ok", True))
        self.assertNotIn("answer", data)

    def test_result_file_on_refusal(self):  # build ruling, 2026-11-23
        path = os.path.join(self.home, "result.json")
        code, out, err = self.main(["astra", "--result", path, "-d", self.wt, "p"], run=self.fake_unverified())
        data = json.loads(Path(path).read_text())
        self.assertEqual((code, data["ok"], data["ran"], data["exit_code"]), (75, False, False, 75))
        self.assertTrue(data["reason"].startswith("unverified"), data["reason"])
        self.assertIn("refused: unverified", err)

    def fake_unverified(self):
        os.remove(os.path.join(self.state, "seat-verify.json"))
        return self.fake

    def test_result_write_failure_keeps_answer_and_exit_code(self):
        bad = os.path.join(self.home, "nodir", "x", "result.json")
        Path(self.home, "nodir").write_text("a file, not a dir")
        with mock.patch("seats.run.run_seat", return_value=RESULT._replace(exit_code=3, ok=False, reason="boom")):
            code, out, err = self.main(["astra", "--result", bad, "p"])
        self.assertEqual((code, out), (3, "the answer"))
        self.assertIn("bw seat: cannot write --result: ", err)

    def test_result_bare_filename(self):
        old = os.getcwd()
        os.chdir(self.home)
        self.addCleanup(os.chdir, old)
        with mock.patch("seats.run.run_seat", return_value=RESULT):
            code, out, err = self.main(["astra", "--result", "out.json", "p"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(Path(self.home, "out.json").read_text())["v"], 1)

    def test_result_symlink_replaced_not_followed(self):
        target = os.path.join(self.home, "target.json")
        Path(target).write_text("keep")
        link = os.path.join(self.home, "result.json")
        os.symlink(target, link)
        with mock.patch("seats.run.run_seat", return_value=RESULT):
            self.main(["astra", "--result", link, "p"])
        self.assertEqual(Path(target).read_text(), "keep")
        self.assertFalse(os.path.islink(link))
        self.assertEqual(json.loads(Path(link).read_text())["v"], 1)

    def test_help_list_flag_abbrev_and_dashdash(self):
        with mock.patch("sys.stdout", io.StringIO()):
            code, out, err = self.main(["-h"])
        self.assertEqual(code, 0)
        self.assertEqual(self.main(["list", "--bogus"])[0], 2)
        with mock.patch("seats.run.run_seat", return_value=RESULT) as rs:
            self.assertEqual(self.main(["astra", "--att", "p"])[0], 2)
            rs.assert_not_called()
            self.main(["astra", "--", "-x"])
        self.assertEqual(rs.call_args.args[3], "-x")

    def test_sigterm_default_handler_restored(self):
        with mock.patch("signal.signal", side_effect=[None, signal.SIG_DFL]) as sg, \
                mock.patch("seats.run.run_seat", return_value=RESULT):
            self.main(["astra", "p"])
        self.assertEqual(sg.call_args_list[1].args[1], signal.SIG_DFL)

    def test_free_form_refusal_reason_printed_as_given(self):
        refused = RESULT._replace(ran=False, ok=False, reason="login needed: run `x login`", exit_code=75)
        with mock.patch("seats.run.run_seat", return_value=refused):
            code, out, err = self.main(["astra", "p"])
        self.assertEqual((code, err), (75, "bw seat: astra refused: login needed: run `x login`\n"))

    def test_attack_flag_hidden(self):
        with mock.patch("seats.run.run_seat", return_value=RESULT) as rs:
            self.main(["astra", "--attack", "p"])
            self.assertTrue(rs.call_args.kwargs["attack"])
            code, _, _ = self.main(["astra", "--attack", "x", "p"])
        self.assertEqual(code, 2)
        out = io.StringIO()
        with self.assertRaises(SystemExit), mock.patch("sys.stdout", out):
            cli._parser().parse_args(["-h"])
        self.assertNotIn("--attack", out.getvalue())
        self.assertIn("--no-fallback", out.getvalue())

    def test_sigterm_cleans_up(self):  # R8
        before = signal.getsignal(signal.SIGTERM)
        started, saw = threading.Event(), []
        inner = self.fake

        def blocking(argv, timeout, **kw):
            if argv[0] == "git" or len(argv) == 2:
                return inner(argv, timeout, **kw)
            started.set()
            try:
                time.sleep(20)
            except SystemExit:
                saw.append("interrupt")  # proc.run's group-kill path runs here
                raise

        def killer():
            started.wait(10)
            os.kill(os.getpid(), signal.SIGTERM)

        t = threading.Thread(target=killer, daemon=True)
        t.start()
        path = os.path.join(self.home, "result.json")
        code, out, err = self.main(["astra", "-d", self.wt, "--result", path, "review x"], run=blocking)
        t.join(5)
        self.assertEqual(code, 143)
        self.assertEqual(saw, ["interrupt"])
        row = self.usage()[-1]
        self.assertEqual((row["reason"], row["ok"], row["ran"]), ("interrupted", False, True))
        self.assertEqual(self.scratch_dirs(), set())
        self.assertIs(signal.getsignal(signal.SIGTERM), before)
        self.assertFalse(os.path.exists(path))  # SIGTERM writes no result file

    def test_list_text_and_json(self):
        caps.arm(self.state, "gem", time.time(), 6)
        code, out, err = self.main(["list", "--json"], run=self.fake)
        self.assertEqual(code, 0)
        rows = json.loads(out)
        keys = "id runtime model plan fallback tier enabled reachable verified failed_probe model_declined capped".split()
        self.assertEqual([list(r) for r in rows], [keys] * len(rows))
        self.assertEqual([r["id"] for r in rows], list(self.config["seats"]))
        by = {r["id"]: r for r in rows}
        self.assertTrue(by["astra"]["verified"])
        self.assertIsNone(by["astra"]["capped"])
        self.assertIn("capped until", by["gem"]["capped"])
        self.assertTrue((Path(self.state) / "seats.json").exists())
        code, text, _ = self.main(["list"], run=self.fake)
        lines = text.splitlines()
        self.assertEqual(len(lines), len(rows))
        astra = next(x for x in lines if x.startswith("astra  "))
        self.assertIn("  verified=yes  capped=no", astra)
        self.assertIn("tier=", astra)
        self.assertIn("capped=seat gem capped until", next(x for x in lines if x.startswith("gem  ")))

    def test_list_unverified_shows_probe(self):
        os.remove(os.path.join(self.state, "seat-verify.json"))
        _, text, _ = self.main(["list"], run=self.fake)
        self.assertIn("verified=no (never verified)", text)

    def test_bw_dispatch(self):
        bw = load_module("bw_seat_cli", ROOT / "bin" / "bw")
        self.assertIn("seat", bw.COMMANDS)
        self.assertIn("  bw seat <id>", bw.USAGE_DOC)
        self.assertIn("  bw seat list", bw.USAGE_DOC)
        self.assertEqual(bw.default_argv(["seat", "x", "p"], "/")[0], ["seat", "x", "p"])
        with mock.patch.object(bw, "load_config", return_value=self.config), \
                mock.patch.object(bw.seat_cli, "main", return_value=7) as m:
            self.assertEqual(bw.main(["seat", "astra", "-b", "p"]), 7)
        self.assertEqual(m.call_args.args[0], ["astra", "-b", "p"])

    def test_usage_map_lists_seat_subcommands(self):  # build ruling, 2026-11-23
        gen = load_module("usage_map_generate", ROOT / "docs" / "usage-map" / "generate.py")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "data.js"
            with mock.patch.object(gen, "OUT", out), mock.patch.object(gen, "rel", str), mock.patch("sys.stdout", io.StringIO()):
                gen.main()
            data = out.read_text()
        for cid in ("cmd:seat", "cmd:seat.list", "cmd:seat.verify"):
            self.assertIn(f'"{cid}"', data)

    def test_usage_map_keeps_every_form_of_a_command(self):  # g19: --interactive and --remark were dropped
        gen = load_module("usage_map_generate", ROOT / "docs" / "usage-map" / "generate.py")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "data.js"
            with mock.patch.object(gen, "OUT", out), mock.patch.object(gen, "rel", str), mock.patch("sys.stdout", io.StringIO()):
                gen.main()
            data = out.read_text()
        for flag in ('"--interactive"', '"--remark"'):
            self.assertIn(flag, data)
        self.assertEqual(data.count('"id": "cmd:guard.verify"'), 1)

    def test_cli_verify_all(self):
        from seats import verify
        results = {"astra": (True, "out\nbw: recorded a seat pass for codex on seat astra"),
                   "opus": (False, "FAIL: x — evidence in /e\nbw: not recorded — the seat attack failed")}
        called = []

        def fake_verify(config, state, seat, run=None):
            called.append(seat)
            return results.get(seat, (True, "bw: recorded"))

        with mock.patch.object(verify, "verify_seat", side_effect=fake_verify):
            code, out, err = self.main(["verify"], run=self.fake)
            self.assertEqual(called, verify.seat_items(self.config))
            self.assertEqual(code, 1)
            self.assertIn("bw: recorded a seat pass for codex on seat astra", out)
            self.assertIn("bw: not recorded — the seat attack failed", out)
            called.clear()
            self.assertEqual(self.main(["verify", "--all"], run=self.fake)[0], 1)
            self.assertEqual(called, verify.seat_items(self.config))
            called.clear()
            self.assertEqual(self.main(["verify", "astra"], run=self.fake)[0], 0)
            self.assertEqual(called, ["astra"])
            code, _, err = self.main(["verify", "nope"], run=self.fake)
            self.assertEqual(code, 2)
            self.assertIn("unknown seat 'nope'", err)
            self.assertEqual(self.main(["verify", "astra", "--all"], run=self.fake)[0], 2)

    def test_cli_verify_capped_seat_is_pending(self):
        # An explicit id keeps the pending rules: a capped seat would record a refusal as a failure.
        from seats import caps, verify
        caps.arm(self.state, "astra", time.time(), 5)
        with mock.patch.object(verify, "verify_seat") as vs:
            code, out, _ = self.main(["verify", "astra"], run=self.fake)
        vs.assert_not_called()
        self.assertEqual(code, 0)
        self.assertIn("seat astra: pending — ", out)

    def tamper_home(self, seat):
        """The seat home is a link: every seat key for it raises Tampered."""
        import shutil
        home = os.path.join(self.state, "seats", "homes", seat)
        shutil.rmtree(home, ignore_errors=True)
        os.makedirs(os.path.dirname(home), exist_ok=True)
        os.symlink(self.tmp.name if hasattr(self, "tmp") else "/", home)

    def test_cli_verify_all_tampered_home_is_one_line_and_the_rest_run(self):  # n11
        from seats import verify
        called = []
        self.tamper_home("astra")
        with mock.patch.object(verify, "verify_seat", side_effect=lambda c, s, seat, run=None: (
                called.append(seat) or (True, "bw: recorded"))):
            code, out, err = self.main(["verify", "--all"], run=self.fake)
        self.assertEqual(code, 1)
        self.assertIn("seat astra: not recorded — seat home tampered", out)
        self.assertNotIn("astra", called)
        self.assertEqual(called, [n for n in verify.seat_items(self.config) if n != "astra"])

    def test_cli_verify_a_raising_attack_is_one_line(self):  # n11: a rare OSError never stops the loop
        from seats import verify
        called = []

        def fake_verify(config, state, seat, run=None):
            called.append(seat)
            if seat == "astra":
                raise verify.Tampered("login-locks/astra.lock")
            return True, "bw: recorded"
        with mock.patch.object(verify, "verify_seat", side_effect=fake_verify):
            code, out, _ = self.main(["verify", "--all"], run=self.fake)
        self.assertEqual(code, 1)
        self.assertIn("seat astra: not recorded — seat home tampered: login-locks/astra.lock", out)
        self.assertEqual(called, verify.seat_items(self.config))

    def test_cli_verify_changed_tampered_home_is_one_line(self):  # n11
        from seats import verify
        self.tamper_home("astra")
        with mock.patch.object(verify, "verify_seat", return_value=(True, "bw: recorded")):
            code, out, err = self.main(["verify", "--changed"], run=self.fake)
        self.assertIn("seat astra: pending — seat home tampered", out)

    def test_bw_doc_lists_verify(self):
        bw = load_module("bw_seat_cli_verify", ROOT / "bin" / "bw")
        self.assertIn("  bw seat verify [<id>...] [--all]", bw.USAGE_DOC)


if __name__ == "__main__":
    unittest.main()
