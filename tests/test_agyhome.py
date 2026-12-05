"""lead/agyhome.py: the private gemini dir of a contained agy lead, rebuilt whole at each start."""
import json
import os
import tempfile
import unittest

from lead import agyhome
from lead.guard import install


class Seed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(os.path.realpath(self.tmp.name), "state")
        self.user = os.path.join(os.path.realpath(self.tmp.name), "gemini")
        os.makedirs(self.user)

    def home(self, key="k1"):
        return agyhome.home(self.state, key)

    def test_builds_the_dirs_and_the_hook_entry(self):
        with open(os.path.join(self.user, "GEMINI.md"), "w") as f:
            f.write("rules\n")
        agyhome.seed(self.state, "k1", self.user)
        h = self.home()
        self.assertEqual(os.stat(h).st_mode & 0o777, 0o700)
        for d in ("antigravity-cli", "config/projects"):
            self.assertTrue(os.path.isdir(os.path.join(h, d)) and not os.path.islink(os.path.join(h, d)), d)
        with open(os.path.join(h, "config", "hooks.json")) as f:
            self.assertEqual(json.load(f), {install.ENTRY: install._entry()})
        with open(os.path.join(h, "GEMINI.md")) as f:
            self.assertEqual(f.read(), "rules\n")
        self.assertFalse(os.path.exists(os.path.join(h, "config", "mcp_config.json")))  # no MCP servers

    def test_nothing_a_lead_wrote_survives_the_next_start(self):
        agyhome.seed(self.state, "k1", self.user)
        h = self.home()
        planted = ["antigravity-cli/bin/agentapi", "antigravity-cli/builtin/plugins/p.js", "antigravity-cli/x.json",
                   "settings.json", "config/projects/p.json"]
        for p in planted:
            os.makedirs(os.path.dirname(os.path.join(h, p)), exist_ok=True)
            with open(os.path.join(h, p), "w") as f:
                f.write("planted")
        os.symlink("..", os.path.join(h, "antigravity-cli", "up"))
        agyhome.seed(self.state, "k1", self.user)
        for p in planted + ["antigravity-cli/up"]:
            self.assertFalse(os.path.lexists(os.path.join(h, p)), p)

    def test_a_planted_link_is_replaced_and_never_followed(self):
        victim = os.path.join(os.path.realpath(self.tmp.name), "victim")
        os.makedirs(victim)
        with open(os.path.join(victim, "keep"), "w") as f:
            f.write("keep")
        os.makedirs(os.path.dirname(self.home()))
        os.symlink(victim, self.home())
        agyhome.seed(self.state, "k1", self.user)
        self.assertFalse(os.path.islink(self.home()))
        with open(os.path.join(victim, "keep")) as f:
            self.assertEqual(f.read(), "keep")
        self.assertFalse(os.path.exists(os.path.join(victim, "config")))

    def test_homes_are_per_key(self):
        agyhome.seed(self.state, "k1", self.user)
        with open(os.path.join(self.home("k1"), "antigravity-cli", "mine"), "w") as f:
            f.write("x")
        agyhome.seed(self.state, "k2", self.user)
        self.assertTrue(os.path.exists(os.path.join(self.home("k1"), "antigravity-cli", "mine")))

    def test_interactive_agy_has_its_first_run_done_and_the_worktree_trusted(self):
        os.makedirs(os.path.join(self.user, "antigravity-cli", "cache"))
        with open(os.path.join(self.user, "antigravity-cli", "cache", "onboarding.json"), "w") as f:
            json.dump({"onboardingComplete": True, "consumerOnboardingComplete": True}, f)
        with open(os.path.join(self.user, "antigravity-cli", "settings.json"), "w") as f:
            json.dump({"colorScheme": "dark", "trustedWorkspaces": ["/elsewhere"],
                       "permissions": {"allow": ["command(rm)"]}, "toolPermission": "always-proceed"}, f)
        wt = os.path.realpath(self.tmp.name)
        agyhome.seed(self.state, "k1", self.user, worktree=wt)
        cli = os.path.join(self.home(), "antigravity-cli")
        with open(os.path.join(cli, "settings.json")) as f:
            self.assertEqual(json.load(f), {"colorScheme": "dark", "trustedWorkspaces": [wt]})
        with open(os.path.join(cli, "cache", "onboarding.json")) as f:
            self.assertTrue(json.load(f)["onboardingComplete"])

    def test_no_onboarding_record_writes_none(self):
        agyhome.seed(self.state, "k1", self.user)
        self.assertFalse(os.path.exists(os.path.join(self.home(), "antigravity-cli", "cache", "onboarding.json")))
        with open(os.path.join(self.home(), "antigravity-cli", "settings.json")) as f:
            self.assertEqual(json.load(f), {})

    def test_a_linked_gemini_md_is_not_copied(self):
        target = os.path.join(os.path.realpath(self.tmp.name), "secret")
        with open(target, "w") as f:
            f.write("secret")
        os.symlink(target, os.path.join(self.user, "GEMINI.md"))
        agyhome.seed(self.state, "k1", self.user)
        self.assertFalse(os.path.exists(os.path.join(self.home(), "GEMINI.md")))


if __name__ == "__main__":
    unittest.main()
