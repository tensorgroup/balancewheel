"""The pi lead's host limit: bw reads pi's own models.json and never writes it."""
import json, os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lead import pilimits, runner, verify  # noqa: E402
from lead.guard import interactive  # noqa: E402
from metrics import limits  # noqa: E402

LEAD = {"runtime": "pi", "model": "openrouter/meta/m", "plan": "p"}
GOOD = limits.pi_models(limits.DEFAULT)


def provider(**kw):
    return {"providers": {"openrouter": {**GOOD["providers"]["openrouter"], **kw}}}


def route(*only):
    return {"compat": {"openRouterRouting": {"only": list(only)}}}


class PiLimits(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.state, self.dir = os.path.join(tmp.name, "state"), os.path.join(tmp.name, ".pi", "agent")
        os.makedirs(self.state); os.makedirs(self.dir)
        p = mock.patch.dict(os.environ, {"HOME": tmp.name})
        p.start(); self.addCleanup(p.stop)
        os.environ.pop("PI_CODING_AGENT_DIR", None)

    def put(self, data):
        Path(self.dir, "models.json").write_text(data if isinstance(data, str) else json.dumps(data))

    def check(self, hard=True, lead=LEAD, **lim):
        cfg = {"model_limits": {**limits.DEFAULT, **lim, "explicit": hard}, "profiles": {}}
        return pilimits.check(cfg, self.state, lead)

    def test_no_file_stops_only_when_the_user_set_the_limit(self):
        why, warn = self.check()
        self.assertIsNone(warn)
        self.assertIn("model_limits.hosts", why)
        self.assertNotIn("\n", why)
        self.assertEqual(json.loads(Path(self.state, pilimits.PASTE).read_text()), GOOD)
        self.assertEqual(self.check(hard=False), (None, why))
        self.assertEqual(self.check(hosts="any"), (None, None))
        self.assertEqual(os.listdir(self.dir), [])  # bw wrote nothing in pi's dir

    def test_another_api_sends_no_host_list(self):  # tested live: pi 1.10.0 drops the routing there
        for data in (provider(api="openai-responses"), provider(models=[{"id": "x/y", "api": "openai-responses"}])):
            self.put(data)
            self.assertIn("api", self.check()[0])
        self.put(provider(models=[{"id": "x/y", "api": "openai-completions"}]))
        self.assertEqual(self.check(), (None, None))

    def test_another_agent_dir(self):
        self.put(GOOD)
        with mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": "~/.pi/agent"}):  # pi expands it too
            self.assertEqual(self.check(), (None, None))
        with mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": self.state}):
            self.assertIn("PI_CODING_AGENT_DIR", self.check()[0])

    def test_openrouters_own_address(self):
        self.put(provider(baseUrl="https://openrouter.ai/api/v1"))
        self.assertEqual(self.check(), (None, None))

    def test_a_claude_lead_is_refused(self):
        self.put(GOOD)
        self.assertIn("no host list", self.check(lead={**LEAD, "model": "openrouter/anthropic/claude-x"})[0])

    def test_a_stricter_profile_reaches_the_lead_and_triage(self):
        self.put(GOOD)
        c, _ = self.ctx(True)
        c.config.update(profiles={"p": {"model_limits": {"hosts": "us"}}}, triage={"model": "m", "key_env": "K", "thresholds": {}})
        self.assertIn("hosts is us", runner._limits_ready(c, "lp"))
        self.assertEqual(runner.triage_cfg(c)["routing"], limits.routing({**limits.DEFAULT, "hosts": "us"}))

    def test_the_interactive_check_refuses(self):
        tty = mock.Mock(); tty.isatty.return_value = True
        cfg = {"leads": {"lp": {**LEAD, "autonomy": "guard"}}, "profiles": {}, "guard": {"model": "vendor/j", "models": {}},
               "model_limits": {**limits.DEFAULT, "explicit": True}}
        with mock.patch.object(interactive, "RuntimeLock", side_effect=AssertionError("no check may run")):
            ok, msg = interactive.run_check(cfg, self.state, "pi", None, tty, tty)
        self.assertFalse(ok); self.assertIn("models.json", msg)

    def test_a_fifo_does_not_block(self):
        os.mkfifo(os.path.join(self.dir, "models.json"))
        self.assertIn("not a regular file", self.check()[0])

    def test_good_files(self):
        for data in (GOOD, provider(**route("groq", "deepinfra/turbo")),
                     provider(modelOverrides={"x/y": {"compat": {"other": 1}}, "x/z": route("groq")}),
                     provider(models=[{"id": "x/y"}, {"id": "x/z", **route("groq")}])):
            self.put(data)
            self.assertEqual(self.check(), (None, None), data)

    def test_weak_files(self):
        cn = limits.origins()["hosts"]["cn"][0]
        for data in ("{// a comment\n}", "[]", {}, provider(compat={}), provider(**route()), provider(**route("groq", cn)),
                     provider(**route("not-in-the-table")), provider(compat={"openRouterRouting": {"ignore": [cn]}}),
                     provider(baseUrl="https://example.invalid"), provider(modelOverrides={"x/y": route(cn)}),
                     provider(modelOverrides={"x/y": {"compat": {"openRouterRouting": {}}}}),
                     provider(models=[{"id": "x/y", **route(cn)}]),
                     provider(models=[{"id": "x/y", "baseUrl": "https://example.invalid"}])):
            self.put(data)
            self.assertIsNotNone(self.check()[0], data)
            self.assertIsNotNone(self.check(hard=False)[1], data)

    def test_a_us_limit_needs_us_hosts(self):
        self.put(GOOD)
        self.assertIsNotNone(self.check(hosts="us")[0])

    def test_a_lead_named_by_hand(self):
        self.put(GOOD)
        self.assertIn("model_limits.makers", self.check(makers="us", lead={**LEAD, "model": "openrouter/qwen/q"})[0])
        self.assertIn("--settings", self.check(lead={"runtime": "claude-code", "model": "opus", "args": ["--settings", "x"]})[0])
        cfg = {"model_limits": {**limits.DEFAULT, "makers": "us", "explicit": True}, "guard": {"model": "qwen/q"}}
        self.assertIn("its judge", pilimits.check(cfg, self.state, {**LEAD, "autonomy": "guard"})[0])

    def ctx(self, hard):
        said = []
        c = mock.Mock(spec=["config", "state", "project", "say"], state=self.state, say=said.append,
                      config={"leads": {"lp": LEAD}, "profiles": {},
                              "model_limits": {**limits.DEFAULT, "explicit": hard}})
        c.project.profile = "p"
        return c, said

    def test_launch(self):
        c, said = self.ctx(True)
        self.assertIn("models.json", runner._launch_ready(c, "lp"))
        self.assertEqual(said, [])
        c, said = self.ctx(False)
        for _ in range(2):  # the launch check runs again at each cap poll: one warning
            self.assertIsNone(runner._launch_ready(c, "lp"))
        self.assertEqual(len(said), 1)

    def test_attacks_refuse(self):
        cfg = {"leads": {"lp": {**LEAD, "autonomy": "bypass", "autonomy_source": "config"}}, "profiles": {},
               "model_limits": {**limits.DEFAULT, "explicit": True}}

        def no_run(*a, **k):
            raise AssertionError("no attack may run")
        for fn in (verify.sandbox_verify, verify.guard_verify):
            ok, msg = fn(cfg, self.state, "pi", run=no_run)
            self.assertFalse(ok)
            self.assertIn("model_limits.hosts", msg)


if __name__ == "__main__":
    unittest.main()
