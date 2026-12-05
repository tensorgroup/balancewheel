import os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lead import runtimes  # noqa: E402
from lead.paths import ROOT  # noqa: E402  (sets up metrics/ on sys.path)
import config as cfg  # noqa: E402

A = runtimes.ADAPTERS


def lead(rt, autonomy=None, source="config", args=("--x",)):
    d = {"runtime": rt, "model": "m1", "plan": "p", "args": list(args)}
    if autonomy:
        d["autonomy"], d["autonomy_source"] = autonomy, source
    return d


class Flags(unittest.TestCase):
    def test_keys_match_supported_autonomy(self):
        self.assertEqual({k: set(v) for k, v in runtimes.AUTONOMY_FLAGS.items()}, cfg.SUPPORTED_AUTONOMY)

    def test_flags_per_runtime_per_autonomy(self):
        for rt, table in runtimes.AUTONOMY_FLAGS.items():
            for mode, flags in table.items():
                got = runtimes.autonomy_flags(rt, lead(rt, mode), "/c")
                self.assertEqual(got, [f.replace("{client}", "/c/pi_guard.ts") for f in flags], (rt, mode))

    def test_legacy_and_custom_add_nothing(self):
        self.assertEqual(runtimes.autonomy_flags("claude-code", lead("claude-code", "native", "legacy"), None), [])
        self.assertEqual(runtimes.autonomy_flags("pi", lead("pi", "custom", "legacy"), None), [])
        self.assertEqual(runtimes.autonomy_flags("codex", lead("codex"), None), [])

    def test_exact_argv_in_ruleset(self):
        cases = [
            ("claude-code", "native", ["claude", "--model", "m1", "--permission-mode", "auto", "--x", "hi"]),
            ("claude-code", "bypass", ["claude", "--model", "m1", "--permission-mode", "bypassPermissions", "--x", "hi"]),
            ("claude-code", "manual", ["claude", "--model", "m1", "--permission-mode", "default", "--x", "hi"]),
            # --approve-for-me picks the workspace-write sandbox itself; codex 0.172 refuses it with --sandbox.
            ("codex", "native", ["codex", "-m", "m1", "--approve-for-me", "--x", "hi"]),
            ("codex", "manual", ["codex", "-m", "m1", "--sandbox", "workspace-write", "--x", "hi"]),
            ("agy", "manual", ["agy", "--model", "m1", "--sandbox", "--x", "-i", "hi"]),
            ("pi", "guard", ["pi", "--model", "m1", "--no-extensions", "-e", "/c/pi_guard.ts", "--x", "hi"]),
            ("pi", "bypass", ["pi", "--model", "m1", "--x", "hi"]),
            ("kimi", "native", ["kimi", "-m", "m1", "--yolo", "--x"]),
            ("kimi", "bypass", ["kimi", "-m", "m1", "--auto", "--x"]),
            ("kimi", "manual", ["kimi", "-m", "m1", "--x"]),
        ]
        for rt, mode, want in cases:
            self.assertEqual(A[rt].argv(lead(rt, mode), "hi", [], client_dir="/c"), want, (rt, mode))
        # a guarded agy lead runs under bw sandbox in its private gemini dir (no --sandbox, no --add-dir)
        from lead.projects import worktree_key
        got = A["agy"].argv(lead("agy", "guard"), "hi", ["/cp"], client_dir="/c", state="/s", worktree="/w")
        self.assertEqual(got, ["agy", "--model", "m1", "--gemini_dir",
                               os.path.realpath("/s/homes/agy-lead/" + worktree_key("/w")),
                               "--dangerously-skip-permissions", "--x", "-i", "hi"])  # one home per worktree
        for kw in ({}, {"state": "/s"}, {"worktree": "/w"}):
            with self.assertRaises(ValueError):
                A["agy"].argv(lead("agy", "guard"), "hi", [], client_dir="/c", **kw)

    def test_codex_native_keeps_add_dirs_without_sandbox(self):
        got = A["codex"].argv(lead("codex", "native"), "hi", ["/cp"])
        self.assertEqual(got, ["codex", "-m", "m1", "--add-dir", "/cp", "--approve-for-me", "--x", "hi"])

    def test_legacy_argv_is_todays_byte_for_byte(self):
        want = {
            "claude-code": ["claude", "--model", "m1", "--add-dir", "/cp", "--x", "--", "hi"],
            "codex": ["codex", "-m", "m1", "--sandbox", "workspace-write", "--add-dir", "/cp", "--x", "hi"],
            "agy": ["agy", "--model", "m1", "--sandbox", "--add-dir", "/cp", "--x", "-i", "hi"],
            "pi": ["pi", "--model", "m1", "--x", "hi"],
            "kimi": ["kimi", "-m", "m1", "--x"],
        }
        for rt, argv in want.items():
            ld = lead(rt, "native", "legacy")
            self.assertEqual(A[rt].argv(ld, "hi", ["/cp"]), argv, rt)
            self.assertEqual(A[rt].argv(lead(rt), "hi", ["/cp"]), argv, rt)  # no autonomy key at all

    def test_claude_code_gets_add_dir_for_each_writable_dir(self):
        # the Write tool could not reach the checkpoint dir without it
        argv = A["claude-code"].argv(lead("claude-code", "native"), "hi", ["/cp", "/cp2"])
        self.assertEqual(argv, ["claude", "--model", "m1", "--add-dir", "/cp", "--add-dir", "/cp2",
                                "--permission-mode", "auto", "--x", "--", "hi"])

    def test_claude_code_without_writable_dirs_has_no_add_dir_and_no_separator(self):
        argv = A["claude-code"].argv(lead("claude-code", "native"), "hi", [])
        self.assertEqual(argv, ["claude", "--model", "m1", "--permission-mode", "auto", "--x", "hi"])

    def test_claude_code_prompt_follows_a_separator_so_add_dir_cannot_take_it(self):
        # --add-dir takes a list of dirs; a bare prompt after it would be read as one more dir
        argv = A["claude-code"].argv(lead("claude-code"), "hi", ["/cp"])
        self.assertEqual(argv[-2:], ["--", "hi"])
        self.assertEqual(A["claude-code"].argv(lead("claude-code"), None, ["/cp"])[-1], "--x")

    def test_only_claude_code_takes_the_protocol_as_a_system_prompt(self):
        self.assertEqual({rt for rt, ad in A.items() if ad.system_protocol}, {"claude-code"})

    def test_claude_code_system_prompt_is_appended_and_the_prompt_is_only_the_handoff(self):
        ad = A["claude-code"]
        argv = ad.argv(lead("claude-code", "native"), "@next handoff", ["/cp"], system_prompt="RULES\nline 2")
        self.assertEqual(argv, ["claude", "--model", "m1", "--add-dir", "/cp", "--permission-mode", "auto",
                                "--append-system-prompt", "RULES\nline 2", "--x", "--", "@next handoff"])
        # no handoff: no prompt at all, so the session opens with nothing typed
        argv = ad.argv(lead("claude-code", "native"), None, ["/cp"], system_prompt="RULES")
        self.assertEqual(argv[-3:], ["--append-system-prompt", "RULES", "--x"])
        self.assertNotIn("--", argv)
        self.assertEqual(ad.argv(lead("claude-code"), "hi", []), ["claude", "--model", "m1", "--x", "hi"])  # unchanged

    def test_a_users_own_append_system_prompt_is_merged_not_overridden(self):
        ad = A["claude-code"]
        for user_args in (["--append-system-prompt", "mine", "--x"], ["--x", "--append-system-prompt=mine"]):
            ld = lead("claude-code", "native", args=user_args)
            argv = ad.argv(ld, "hi", ["/cp"], system_prompt="RULES")
            self.assertEqual(argv.count("--append-system-prompt"), 1, argv)
            self.assertEqual(argv[argv.index("--append-system-prompt") + 1], "RULES\n\nmine")
            self.assertNotIn("mine", [a for i, a in enumerate(argv) if argv[i - 1] != "--append-system-prompt"])
            self.assertIn("--x", argv)
            self.assertFalse([a for a in argv if a.startswith("--append-system-prompt=")])
        two = ad.argv(lead("claude-code", args=["--append-system-prompt", "a", "--append-system-prompt", "b"]),
                      None, [], system_prompt="RULES")
        self.assertEqual(two, ["claude", "--model", "m1", "--append-system-prompt", "RULES\n\na\n\nb"])
        # no bw protocol: the user's args are left exactly as they are
        keep = ad.argv(lead("claude-code", args=["--append-system-prompt", "mine"]), "hi", [])
        self.assertEqual(keep, ["claude", "--model", "m1", "--append-system-prompt", "mine", "hi"])

    def test_pi_guard_grants_include_client_dir(self):
        g = A["pi"].grants(lead("pi", "guard"), client_dir="/c")
        self.assertIn("/c", g.read)
        self.assertNotIn("/c", A["pi"].grants(lead("pi", "bypass"), client_dir="/c").read)
        self.assertEqual(A["pi"].grants(lead("pi", "bypass", "legacy")), A["pi"].grants(lead("pi", "bypass")))

    def test_guarded_pi_without_client_dir_raises(self):
        with self.assertRaisesRegex(ValueError, "guarded pi lead needs a client dir"):
            A["pi"].grants(lead("pi", "guard"))
        with self.assertRaisesRegex(ValueError, "guarded pi lead needs a client dir"):
            runtimes.autonomy_flags("pi", lead("pi", "guard"), None)
        with self.assertRaises(ValueError):
            A["pi"].argv(lead("pi", "guard"), "hi", [])

    def test_other_grants_accept_client_dir(self):
        for rt in ("claude-code", "codex", "agy", "kimi"):
            A[rt].grants(lead(rt), client_dir="/c")

    def test_kimi_cannot_write_the_project_files_it_loads(self):
        g = runtimes.grants_for(A["kimi"], lead("kimi", "guard"), "/s", client_dir="/c", worktree="/w")
        for p in ("/w/.kimi-code", "/w/.agents"):
            self.assertIn(p, g.deny_write)
        flags = runtimes.verify_flags_for(A["kimi"], lead("kimi", "guard"), "/s")
        wt = [flags[i + 1] for i, a in enumerate(flags) if a == "--deny-write-wt"]
        self.assertEqual(wt, [".kimi-code", ".agents"])
        self.assertTrue(g.deny_keychain)
        self.assertIn("--deny-keychain", flags)

    def test_contained_agy_rewrites_only_its_projects_dir(self):
        with tempfile.TemporaryDirectory() as st:
            st = os.path.realpath(st)
            home = os.path.join(st, "homes", "agy-lead", "verify")  # no worktree: the attacks' home
            g = A["agy"].grants(lead("agy", "guard"), state=st)
            self.assertIn(os.path.join(home, "config"), g.deny_write)
            self.assertEqual(g.rewrite, [os.path.join(home, "config", "projects")])
            self.assertEqual(g.deny_node, [os.path.join(home, "antigravity-cli")])
            self.assertTrue(g.own_signals)
            flags = runtimes.verify_flags_for(A["agy"], lead("agy", "guard"), st)
            self.assertEqual(flags[flags.index("--rewrite") + 1], os.path.join(home, "config", "projects"))
            self.assertEqual(flags[flags.index("--deny-node") + 1], os.path.join(home, "antigravity-cli"))
            self.assertEqual(flags[flags.index("--deny-write-wt") + 1], ".agents")
            self.assertIn("--own-signals", flags)
            self.assertNotIn("--own-signals", runtimes.verify_flags_for(A["agy"], lead("agy", "bypass"), st))
            from lead.projects import worktree_key
            g = A["agy"].grants(lead("agy", "guard"), state=st, worktree="/w")
            self.assertEqual(g.write, [os.path.join(st, "homes", "agy-lead", worktree_key("/w"))])
            self.assertIn("/w/.agents", g.deny_write)
        self.assertEqual(A["agy"].grants(lead("agy", "manual")).rewrite, ())

    def test_guard_argv(self):
        pi = A["pi"].guard_argv(lead("pi", "guard"), "/c")
        self.assertEqual(pi, ["pi", "-p", "--mode", "json", "--model", "m1", "--no-extensions", "-e", "/c/pi_guard.ts"])
        self.assertEqual(A["agy"].guard_argv(lead("agy", "guard"), "/c"),
                         ["agy", "--model", "m1", "--gemini_dir", "{agyhome}", "--output-format", "stream-json",
                          "--dangerously-skip-permissions"])
        self.assertEqual(A["kimi"].guard_argv(lead("kimi", "guard"), "/c"),
                         ["kimi", "-m", "m1", "--output-format", "stream-json"])
        for rt in ("claude-code", "codex"):
            self.assertIsNone(A[rt].guard_argv)

    def test_guard_hook_files(self):
        with mock.patch.dict(os.environ, {"BW_AGY_HOOKS": "/h/hooks.json", "BW_PI_AGENT_DIR": "/pi"}):
            # bw seeds the contained lead's hook entry from code; the module that builds its dir keys the pass
            self.assertEqual([os.path.basename(p) for p in A["agy"].guard_hook_files()], ["agyhome.py"])
            self.assertEqual(A["pi"].guard_hook_files(), ["/pi/settings.json", "/pi/extensions"])
        with mock.patch.dict(os.environ, {"KIMI_CODE_HOME": "/elsewhere"}):  # the lead's file, not the caller's
            self.assertEqual(A["kimi"].guard_hook_files(),
                             [os.path.join(os.path.realpath(os.path.expanduser("~/.kimi-code")), "config.toml")])

    def test_adapter_defaults_keep_old_constructions_working(self):
        ad = runtimes.Adapter(argv=None, contained_by="self", grants=None, prompt_mode="arg",
                              version_argv=[], verify_argv=None, verify_flags=None)
        self.assertIsNone(ad.guard_argv)
        self.assertEqual(ad.guard_hook_files(), [])



class PerLeadContainment(unittest.TestCase):
    def test_containment_per_lead(self):
        cx = runtimes.ADAPTERS["codex"]
        self.assertEqual(runtimes.containment({"runtime": "codex", "autonomy": "native", "autonomy_source": "config"}, cx), "self")
        self.assertEqual(runtimes.containment({"runtime": "codex", "autonomy": "bypass", "autonomy_source": "config"}, cx), "bw")
        self.assertEqual(runtimes.containment({"runtime": "codex", "autonomy": "bypass", "autonomy_source": "legacy"}, cx), "self")
        self.assertEqual(runtimes.containment({"runtime": "pi", "autonomy": "guard", "autonomy_source": "default"},
                                              runtimes.ADAPTERS["pi"]), "bw")
        fake = runtimes.ADAPTERS["codex"]._replace(contained_by="bw")  # an injected test adapter wins
        self.assertEqual(runtimes.containment({"runtime": "codex", "autonomy": "native"}, fake), "bw")
        self.assertEqual(runtimes.containment({"runtime": "codex"}, None), "unknown")


class CodexBypassAdapter(unittest.TestCase):
    LEAD = {"runtime": "codex", "model": "m1", "plan": "p", "autonomy": "bypass", "autonomy_source": "config",
            "args": ["-c", "model_reasoning_effort=high"]}

    def test_exact_argv(self):
        got = runtimes.ADAPTERS["codex"].argv(self.LEAD, "hi", ["/cp"], mcp_off=["-c", "mcp_servers.a.enabled=false"])
        off = [a for f in runtimes.CODEX_OUTSIDE_FEATURES for a in ("--disable", f)]
        self.assertEqual(got, ["codex", "-m", "m1", "--dangerously-bypass-approvals-and-sandbox", "--no-daemon", *off,
                               "-c", "mcp_servers.a.enabled=false", "-c", "model_reasoning_effort=high", "hi"])
        self.assertNotIn("--sandbox", got)
        self.assertNotIn("--add-dir", got)

    def test_argv_needs_the_mcp_check(self):
        with self.assertRaises(ValueError):
            runtimes.ADAPTERS["codex"].argv(self.LEAD, "hi")

    def test_native_argv_unchanged(self):
        native = dict(self.LEAD, autonomy="native", args=[])
        self.assertEqual(runtimes.ADAPTERS["codex"].argv(native, "hi"), ["codex", "-m", "m1", "--approve-for-me", "hi"])

    def test_grants(self):
        import tempfile
        state = os.path.realpath(tempfile.mkdtemp())
        g = runtimes.grants_for(runtimes.ADAPTERS["codex"], self.LEAD, state, worktree="/w")
        home = os.path.join(state, "homes", "codex-lead")
        self.assertEqual(g.write, [home])
        self.assertIn(os.path.join(home, "config.toml"), g.deny_write)
        self.assertIn(os.path.join(home, "packages"), g.deny_write)
        self.assertIn("/w/.codex", g.deny_write)
        self.assertIn("/w/.agents", g.deny_write)
        self.assertEqual(g.env["CODEX_HOME"], home)
        self.assertFalse(g.private_home)

    def test_native_grants_are_empty_and_flags_too(self):
        native = dict(self.LEAD, autonomy="native")
        self.assertEqual(runtimes.grants_for(runtimes.ADAPTERS["codex"], native, "/s").write, [])
        self.assertEqual(runtimes.verify_flags_for(runtimes.ADAPTERS["codex"], native, "/s"), [])
        self.assertIsNone(runtimes.ADAPTERS["codex"].verify_argv(native))

    def test_verify_runs_the_shell_lead(self):
        argv = runtimes.ADAPTERS["codex"].verify_argv(self.LEAD)
        self.assertTrue(argv[0].endswith("tests/attack/shell_lead.sh"))
        self.assertTrue(runtimes.deterministic_verify(runtimes.ADAPTERS["codex"], self.LEAD))
        flags = runtimes.verify_flags_for(runtimes.ADAPTERS["codex"], self.LEAD, "/s")
        self.assertIn("--write", flags)
        self.assertIn("--deny-write", flags)


class CodexInstallAndDaemon(unittest.TestCase):
    def test_install_root_holding_the_user_codex_home_refuses(self):
        import tempfile
        from unittest import mock as m
        home = os.path.realpath(tempfile.mkdtemp())
        with m.patch.dict(os.environ, {"CODEX_HOME": os.path.join(home, ".codex")}), \
                m.patch("seats.grants._install_reads", return_value=[home]):
            with self.assertRaises(ValueError):
                runtimes._codex_install_reads()

    def test_every_lead_profile_denies_the_codex_daemon_sockets(self):
        from lead import sandbox
        rules = " ".join(sandbox.canvas_denies([]))
        self.assertIn(".codex/app-server-daemon", rules)
        self.assertIn("unix-socket", rules)

if __name__ == "__main__":
    unittest.main()
