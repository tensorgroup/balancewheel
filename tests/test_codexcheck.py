"""lead/codexcheck.py: a Codex bypass lead starts only with every MCP server and outside feature off,
checked under the lead's own sandbox; anything unexpected refuses the start."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lead import codexcheck, codexhome, proc  # noqa: E402
from lead.codepaths import CODEX_OUTSIDE_FEATURES  # noqa: E402
from lead.projects import Project  # noqa: E402

LEAD = {"runtime": "codex", "model": "m", "plan": "p", "autonomy": "bypass", "autonomy_source": "config",
        "args": ["-c", "model_reasoning_effort=high"]}
FEATURES_OFF = "\n".join(f"{f:40} stable false" for f in CODEX_OUTSIDE_FEATURES) + "\nhooks  stable  true\n"


class FakeCodex:
    def __init__(self, servers, keep_on=(), features=FEATURES_OFF, rc=0, timed_out=False, raw=None):
        self.servers, self.keep_on, self.features = servers, set(keep_on), features
        self.rc, self.timed_out, self.raw, self.calls = rc, timed_out, raw, []

    def __call__(self, argv, timeout, cwd=None, env=None, **kw):
        self.calls.append((list(argv), cwd, env))
        if self.rc or self.timed_out:
            return proc.Result(self.rc or 124, "", "", self.timed_out)
        if argv[-3:] == ["mcp", "list", "--json"]:
            if self.raw is not None:
                return proc.Result(0, self.raw, "", False)
            off = {a.split(".")[1] for a in argv if a.startswith("mcp_servers.")}
            return proc.Result(0, json.dumps([{"name": n, "enabled": e and (n not in off or n in self.keep_on)}
                                              for n, e in self.servers.items()]), "", False)
        if argv[-2:] == ["features", "list"]:
            return proc.Result(0, self.features, "", False)
        return proc.Result(1, "", "unexpected", False)


class CodexCheck(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        repo, wt = os.path.join(self.root, "repo"), os.path.join(self.root, "wt")
        g = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
        subprocess.run(["git", "init", "-q", repo], check=True)
        subprocess.run(g + ["-C", repo, "commit", "-q", "--allow-empty", "-m", "i"], check=True)
        subprocess.run(["git", "-C", repo, "worktree", "add", "-q", wt], check=True)
        self.project = Project(wt, "k" * 12, os.path.join(repo, ".git"), repo, "p")
        self.state = os.path.join(self.root, "state")
        self.user = os.path.join(self.root, "user-codex")
        os.makedirs(self.user)

    def login(self):
        codexhome.seed(self.state, self.user, self.project.worktree)
        Path(codexhome.home(self.state), "auth.json").write_text("{}")

    def check(self, run):
        return codexcheck.check({}, self.state, self.project, LEAD, "sandbox-exec", run=run, user_codex_home=self.user)

    def test_no_login_refuses_with_the_command(self):
        with self.assertRaises(codexcheck.NotReady) as e:
            self.check(FakeCodex({}))
        self.assertIn("codex login", str(e.exception))

    def test_enabled_servers_turned_off_and_rechecked(self):
        self.login()
        run = FakeCodex({"computer-use": True, "node_repl": True, "old": False})
        self.assertEqual(self.check(run), ["-c", "mcp_servers.computer-use.enabled=false",
                                           "-c", "mcp_servers.node_repl.enabled=false"])
        argv, cwd, env = run.calls[0]
        self.assertEqual(argv[0], "sandbox-exec")  # under the lead's sandbox
        self.assertEqual(cwd, self.project.worktree)
        self.assertEqual(env["CODEX_HOME"], codexhome.home(self.state))
        self.assertIn("model_reasoning_effort=high", argv)
        self.assertIn("--no-daemon", argv)

    def test_a_server_that_stays_on_refuses(self):
        self.login()
        with self.assertRaises(codexcheck.NotReady) as e:
            self.check(FakeCodex({"stubborn": True}, keep_on=["stubborn"]))
        self.assertIn("stubborn could not be turned off", str(e.exception))

    def test_a_name_that_is_not_a_bare_key_refuses(self):
        self.login()
        for name in ("x.y", 'a"b', "sp ace", "ctl\x01"):
            with self.assertRaises(codexcheck.NotReady):
                self.check(FakeCodex({name: True}))

    def test_failures_and_unknown_shapes_refuse(self):
        self.login()
        for run in (FakeCodex({}, rc=2), FakeCodex({}, timed_out=True), FakeCodex({}, raw="not json"),
                    FakeCodex({}, raw='[{"nom": "x"}]'), FakeCodex({}, raw="{}"),
                    FakeCodex({}, raw='[{"name": "x", "enabled": null}]'), FakeCodex({}, raw='[{"name": 3, "enabled": true}]')):
            with self.assertRaises(codexcheck.NotReady):
                self.check(run)

    def test_an_outside_feature_still_on_refuses(self):
        self.login()
        with self.assertRaises(codexcheck.NotReady) as e:
            self.check(FakeCodex({}, features="computer_use   stable   true\n"))
        self.assertIn("computer_use", str(e.exception))

    def test_a_missing_or_unknown_feature_line_refuses(self):
        self.login()
        lines = FEATURES_OFF.splitlines()
        for features in ("\n".join(lines[1:]), "{}", ""):
            with self.assertRaises(codexcheck.NotReady):
                self.check(FakeCodex({}, features=features))

    def test_nothing_enabled_gives_no_flags(self):
        self.login()
        self.assertEqual(self.check(FakeCodex({"off": False})), [])


if __name__ == "__main__":
    unittest.main()
