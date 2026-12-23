import json, os, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "metrics"))
sys.path.insert(0, str(HERE))
import config as cfg  # noqa: E402
from test_config_v2 import load_obj  # noqa: E402

V2 = HERE / "fixtures" / "config_v2.json"
V3 = HERE / "fixtures" / "config_v3.json"


def v3():
    return json.loads(V3.read_text())


def v2():
    return json.loads(V2.read_text())


class SchemaV3(unittest.TestCase):
    def rejects(self, obj, *needles):
        with self.assertRaises(cfg.ConfigError) as e:
            load_obj(obj)
        for n in needles:
            self.assertIn(n, str(e.exception))

    def test_deep_effort(self):
        self.assertIsNone(load_obj(v3())["seats"]["alpha"]["deep_effort"])
        o = v3(); o["seats"]["alpha"]["deep_effort"] = "max"  # codex
        self.assertEqual(load_obj(o)["seats"]["alpha"]["deep_effort"], "max")
        o["seats"]["alpha"]["deep_effort"] = "ultra"
        self.rejects(o, "seats.alpha.deep_effort", "not valid for codex")

    def test_a_removed_runtime_stops_with_the_key_to_delete(self):
        # One line, not "must be one of": the user's file was right for an older bw.
        gone = "bw no longer supports Kimi Code (runtime kimi); delete "
        old = {"runtime": "kimi", "model": "vendor/model-e"}

        def stops(change, line):
            o = v3(); change(o)
            with self.assertRaises(cfg.ConfigError) as e:
                load_obj(o)
            self.assertTrue(str(e.exception).endswith(line), str(e.exception))
            self.assertNotIn("\n", str(e.exception))
            self.assertNotIn("must be one of", str(e.exception))
        stops(lambda o: o["seats"].update(k3=dict(old, roles=["review"], plan="plan-c")),
              f"seats.k3.runtime: {gone}seats.k3, and its name in each profile and fallback")
        stops(lambda o: o["seats"].update(k3=dict(old, roles=["review"], plan="plan-c", enabled=False)),
              f"seats.k3.runtime: {gone}seats.k3, and its name in each profile and fallback")
        stops(lambda o: o["leads"].update(k3=dict(old, plan="plan-c")),
              f"leads.k3.runtime: {gone}leads.k3, and its name in each profile")
        stops(lambda o: o.update(tools={"k": {"update": ["x"], "runtime": "kimi"}}), f"tools.k.runtime: {gone}tools.k")
        stops(lambda o: o.update(instructions={"targets": {"kimi": "/x/AGENTS.md"}}),
              f"instructions.targets.kimi: {gone}instructions.targets.kimi")
        stops(lambda o: o.update(local={"seats": [{"name": "mine", "match": "x", "runtime": "kimi"}]}),
              f"local.seats[0].runtime: {gone}local.seats[0].runtime")
        stops(lambda o: o["guard"].update(models={"kimi": "vendor/j"}), f"guard.models.kimi: {gone}guard.models.kimi")
        o = v3(); o["tools"] = {"kimi": {"update": ["x"]}}  # a tool to update, with no runtime: still fine
        self.assertIn("kimi", load_obj(o)["tools"])
        o = v3(); o["seats"]["alpha"]["runtime"] = "mystery"  # any other name keeps the list
        self.rejects(o, "seats.alpha.runtime: must be one of")

    def test_lead_share(self):
        self.assertEqual(load_obj(v3())["profiles"]["careful"]["lead_share"], [])
        o = v3(); p = o["profiles"]["careful"]
        p["lead_share"] = ["lead-cc", "lead-cx"]
        self.assertEqual(load_obj(o)["profiles"]["careful"]["lead_share"], ["lead-cc", "lead-cx"])
        for bad, words in (("lead-cc", "must be a list"), (["lead-cc", "lead-pi"], "not in this profile's lead_order"),
                           (["lead-cc", ["x"]], "not in this profile's lead_order"),
                           (["lead-cc", "lead-cc"], "listed twice"), (["lead-cc"], "two or more")):
            p["lead_share"] = bad
            self.rejects(o, "profiles.careful.lead_share", words)
        o = v2(); next(iter(o["profiles"].values()))["lead_share"] = []
        self.rejects(o, "lead_share", "needs schema_version 3")

    def test_cli_fresh_min_default_and_minimum(self):
        self.assertEqual(load_obj(v3())["rotation"]["cli_fresh_min"], 120)
        o = v3(); o["rotation"] = {"cli_fresh_min": 0}
        self.rejects(o, "rotation.cli_fresh_min: must be at least 1")

    def test_defaults_per_runtime_and_source(self):
        c = cfg.load_config(str(V3))
        self.assertEqual(c["schema_version"], 3)
        want = {"lead-cc": "native", "lead-cx": "native", "lead-agy": "guard", "lead-pi": "guard"}
        for name, autonomy in want.items():
            self.assertEqual(c["leads"][name]["autonomy"], autonomy, name)
            self.assertEqual(c["leads"][name]["autonomy_source"], "default", name)

    def test_explicit_autonomy_has_config_source(self):
        c = cfg.load_config(str(V3))
        self.assertEqual(c["leads"]["lead-bypass"]["autonomy"], "bypass")
        self.assertEqual(c["leads"]["lead-bypass"]["autonomy_source"], "config")

    def test_v2_fixture_gets_legacy_autonomy(self):
        c = cfg.load_config(str(V2))
        want = {"lead-a": "native", "lead-b": "manual", "lead-c": "bypass"}
        for name, autonomy in want.items():
            self.assertEqual(c["leads"][name]["autonomy"], autonomy, name)
            self.assertEqual(c["leads"][name]["autonomy_source"], "legacy", name)

    def test_legacy_permission_arg_is_custom(self):
        o = v2(); o["leads"]["lead-a"]["args"] = ["--dangerously-skip-permissions"]
        self.assertEqual(load_obj(o)["leads"]["lead-a"]["autonomy"], "custom")

    def test_legacy_permission_arg_with_equals_is_custom(self):
        o = v2(); o["leads"]["lead-a"]["args"] = ["--permission-mode=plan"]
        c = load_obj(o)
        self.assertEqual(c["leads"]["lead-a"]["autonomy"], "custom")
        self.assertEqual(c["leads"]["lead-a"]["args"], ["--permission-mode=plan"])

    def test_pi_native_rejected(self):
        o = v3(); o["leads"]["lead-pi"]["autonomy"] = "native"
        self.rejects(o, "leads.lead-pi.autonomy: native is not supported for pi; valid: ['bypass', 'guard']")

    def test_codex_bypass_accepted_with_allowed_args(self):
        o = v3(); o["leads"]["lead-cx"]["autonomy"] = "bypass"
        o["leads"]["lead-cx"]["args"] = ["-c", "model_reasoning_effort=high", "--search"]
        self.assertEqual(load_obj(o)["leads"]["lead-cx"]["autonomy"], "bypass")

    def test_codex_bypass_refuses_other_args(self):
        for args in (["--enable", "computer_use"], ["--remote", "ws://x"], ["-cmcp_servers.x.enabled=true"],
                     ["--config=features.computer_use=true"], ["-c", "mcp_servers.x.enabled=true"], ["-C", "/tmp"],
                     ["-p", "other"], ["--profile", "x"], ["--dangerously-bypass-hook-trust"], ["--worktree"],
                     ["-i", "a.png"]):
            o = v3(); o["leads"]["lead-cx"]["autonomy"] = "bypass"; o["leads"]["lead-cx"]["args"] = args
            with self.assertRaises(cfg.ConfigError, msg=args) as e:
                load_obj(o)
            self.assertIn("leads.lead-cx.args", str(e.exception))

    def test_contained_agy_takes_no_args(self):
        name = next(n for n, l in v3()["leads"].items() if l["runtime"] == "agy")
        for autonomy in ("guard", "bypass"):
            for args in (["--gemini_dir", "/x"], ["-gemini_dir=/x"], ["--app_data_dir", "x"], ["--effort", "high"]):
                o = v3(); o["leads"][name]["autonomy"] = autonomy; o["leads"][name]["args"] = args
                self.rejects(o, f"leads.{name}.args", "takes no args")
            o = v3(); o["leads"][name]["autonomy"] = autonomy; o["leads"][name]["args"] = []
            self.assertEqual(load_obj(o)["leads"][name]["autonomy"], autonomy)
        o = v3(); o["leads"][name]["autonomy"] = "manual"; o["leads"][name]["args"] = ["--gemini_dir", "/x"]
        self.assertEqual(load_obj(o)["leads"][name]["args"], ["--gemini_dir", "/x"])

    def test_native_codex_args_unchanged(self):
        o = v3(); o["leads"]["lead-cx"]["autonomy"] = "native"; o["leads"]["lead-cx"]["args"] = ["--enable", "x"]
        self.assertEqual(load_obj(o)["leads"]["lead-cx"]["args"], ["--enable", "x"])

    def test_unknown_autonomy_value_rejected(self):
        o = v3(); o["leads"]["lead-cc"]["autonomy"] = "custom"
        self.rejects(o, "leads.lead-cc.autonomy")

    def test_v3_permission_args_rejected(self):
        o = v3(); o["leads"]["lead-cc"]["args"] = ["--permission-mode=plan"]
        self.rejects(o, "leads.lead-cc.args")
        o = v3(); o["leads"]["lead-cx"]["args"] = ["-a", "never"]
        self.rejects(o, "leads.lead-cx.args")

    def test_v3_unrelated_args_load(self):
        o = v3(); o["leads"]["lead-cc"]["args"] = ["--verbose"]
        self.assertEqual(load_obj(o)["leads"]["lead-cc"]["args"], ["--verbose"])

    def test_autonomy_in_v2_rejected(self):
        o = v2(); o["leads"]["lead-a"]["autonomy"] = "native"
        self.rejects(o, "leads.lead-a.autonomy", "needs schema_version 3")

    def test_guard_and_profile_keys_in_v2_rejected(self):
        o = v2(); o["guard"] = {}
        self.rejects(o, "guard", "needs schema_version 3")
        o = v2(); o["profiles"]["careful"]["protected_branches"] = ["main"]
        self.rejects(o, "profiles.careful.protected_branches", "needs schema_version 3")
        o = v2(); o["profiles"]["careful"]["deploy_commands"] = []
        self.rejects(o, "profiles.careful.deploy_commands", "needs schema_version 3")

    def test_schema_4_rejected_naming_supported(self):
        o = v3(); o["schema_version"] = 4
        self.rejects(o, "1", "2", "3")

    def test_supported_autonomy_covers_exactly_runtimes(self):
        self.assertEqual(set(cfg.SUPPORTED_AUTONOMY), cfg.RUNTIMES)
        self.assertEqual(set(cfg.PERMISSION_ARGS), cfg.RUNTIMES)
        self.assertEqual(set(cfg.DEFAULT_AUTONOMY), cfg.RUNTIMES)
        self.assertEqual(set(cfg.LEGACY_AUTONOMY), cfg.RUNTIMES)
        for rt, d in cfg.DEFAULT_AUTONOMY.items():
            self.assertIn(d, cfg.SUPPORTED_AUTONOMY[rt])

    def test_profile_lists_default_and_explicit(self):
        c = cfg.load_config(str(V3))
        self.assertEqual(c["profiles"]["careful"]["protected_branches"], ["main", "release"])
        self.assertEqual(c["profiles"]["careful"]["deploy_commands"], ["make deploy", "./scripts/ship"])
        self.assertEqual(c["profiles"]["quick"]["protected_branches"], ["main", "master"])
        self.assertEqual(c["profiles"]["quick"]["deploy_commands"], [])
        self.assertEqual(cfg.load_config(str(V2))["profiles"]["careful"]["protected_branches"], ["main", "master"])

    def test_profile_lists_must_be_string_lists(self):
        o = v3(); o["profiles"]["careful"]["protected_branches"] = "main"
        self.rejects(o, "profiles.careful.protected_branches")
        o = v3(); o["profiles"]["careful"]["deploy_commands"] = [1]
        self.rejects(o, "profiles.careful.deploy_commands")

    def test_guard_resolved(self):
        g = cfg.load_config(str(V3))["guard"]
        self.assertEqual(g, {"mode": {"careful": "auto", "quick": "auto"}, "model": "vendor/judge-model", "models": {},
                             "key_env": "OPENROUTER_API_KEY", "on_judge_failure": "allow", "reasoning": "off", "reasonings": {}, "rules_on_native": False})

    def test_guard_defaults_when_absent(self):
        for path in (V2,):
            g = cfg.load_config(str(path))["guard"]
            self.assertEqual(set(g["mode"].values()), {"shadow"})
            self.assertIsNone(g["model"])
            self.assertEqual(g["on_judge_failure"], "allow")
            self.assertFalse(g["rules_on_native"])
        o = v3(); del o["guard"]
        self.assertIsNone(load_obj(o)["guard"]["model"])

    def test_guard_mode_accepts_auto_and_acting(self):
        o = v3(); o["guard"]["mode"] = {"careful": "acting", "quick": "auto"}
        self.assertEqual(load_obj(o)["guard"]["mode"], {"careful": "acting", "quick": "auto"})

    def test_unnamed_profile_defaults_to_auto_in_schema_3(self):
        o = v3(); o["guard"]["mode"] = {"careful": "shadow"}
        self.assertEqual(load_obj(o)["guard"]["mode"], {"careful": "shadow", "quick": "auto"})

    def test_schema_2_default_stays_shadow(self):  # B12
        self.assertEqual(set(cfg.load_config(str(V2))["guard"]["mode"].values()), {"shadow"})

    def test_auto_without_model_is_allowed(self):
        for mode in ("auto", "acting"):
            o = v3(); o["guard"]["mode"] = {"careful": mode}; o["guard"]["model"] = None
            self.assertEqual(load_obj(o)["guard"]["mode"]["careful"], mode)

    def test_example_has_no_judge_model(self):  # G-l
        g = cfg.load_config(str(HERE.parent / "balancewheel.example.json"))["guard"]
        self.assertIsNone(g["model"])
        self.assertEqual(set(g["mode"].values()), {"auto"})

    def test_on_judge_failure_still_accepted(self):  # G-f: deprecated and inert, not refused
        for v in ("allow", "ask"):
            o = v3(); o["guard"]["on_judge_failure"] = v
            self.assertEqual(load_obj(o)["guard"]["on_judge_failure"], v)

    def test_guard_rules_on_native_true_rejected(self):
        o = v3(); o["guard"]["rules_on_native"] = True
        self.rejects(o, "guard.rules_on_native: not built yet")

    def test_guard_mode_unknown_profile_rejected(self):
        o = v3(); o["guard"]["mode"] = {"ghost": "shadow"}
        self.rejects(o, "guard.mode.ghost")

    def test_guard_mode_bad_value_rejected(self):
        o = v3(); o["guard"]["mode"] = {"careful": "loud"}
        self.rejects(o, "guard.mode.careful")

    def test_guard_key_env_default_and_validation(self):
        self.assertEqual(load_obj(v3())["guard"]["key_env"], "OPENROUTER_API_KEY")
        o = v3(); o["guard"]["key_env"] = "BW_JUDGE_KEY"
        self.assertEqual(load_obj(o)["guard"]["key_env"], "BW_JUDGE_KEY")
        for bad in ("", "  ", 5, None):
            o = v3(); o["guard"]["key_env"] = bad
            self.rejects(o, "guard.key_env: must be a non-empty string")

    def test_guard_on_judge_failure_rejected(self):
        o = v3(); o["guard"]["on_judge_failure"] = "deny"
        self.rejects(o, "guard.on_judge_failure")

    def test_guard_unknown_key_rejected(self):
        o = v3(); o["guard"]["extra"] = 1
        self.rejects(o, "guard.extra: unknown key")

    def test_guard_model_equal_to_guarded_lead_rejected(self):
        o = v3(); o["guard"]["model"] = "vendor/model-d"  # lead-agy runs guard
        self.rejects(o, "guard.model", "must differ from the lead's own model")

    def test_guard_model_may_equal_unguarded_lead(self):
        o = v3(); o["guard"]["model"] = "vendor/model-a"  # lead-cc is native
        self.assertEqual(load_obj(o)["guard"]["model"], "vendor/model-a")

    def test_guard_model_same_model_with_openrouter_prefix_rejected(self):
        o = v3(); o["leads"]["lead-pi"]["model"] = "openrouter/vendor/judge-model:high"  # pi runs guard by default
        self.rejects(o, "guard.model", "must differ from the lead's own model", "lead-pi")

    def test_same_model_spellings(self):
        self.assertTrue(cfg.same_model("pi", "openrouter/vendor/m:high", "vendor/m"))
        self.assertTrue(cfg.same_model("pi", "openrouter/vendor/m", "vendor/m:free"))
        self.assertTrue(cfg.same_model("pi", "openrouter/openrouter/auto", "openrouter/auto"))
        self.assertFalse(cfg.same_model("pi", "openrouter/openrouter/auto", "auto"))
        self.assertFalse(cfg.same_model("agy", "openrouter/vendor/m", "vendor/m"))  # only pi has the prefix form
        self.assertFalse(cfg.same_model("pi", "openrouter/vendor/m", "vendor/other"))

    def test_guarded_lead_args_may_not_set_the_model(self):
        for args in (["--model", "vendor/judge-model"], ["--model=x"], ["-m", "x"]):
            o = v3(); o["leads"]["lead-pi"]["args"] = args
            self.rejects(o, "leads.lead-pi.args", "sets the model")

    def test_guard_models_per_runtime(self):
        o = v3(); o["guard"]["model"] = "vendor/model-d"; o["guard"]["models"] = {"agy": "vendor/other"}
        g = load_obj(o)["guard"]
        self.assertEqual((g["model"], g["models"]), ("vendor/model-d", {"agy": "vendor/other"}))

    def test_a_judge_with_no_guarded_lead_is_checked(self):  # `bw guard eval` can still run it
        for key, change in (("guard.model", {"model": "vendor/j"}), ("guard.models.pi", {"models": {"pi": "vendor/j"}})):
            o = v3(); o["guard"].update(change); o["model_limits"] = {"deny": ["vendor/j"]}
            self.rejects(o, key, "model_limits.deny")

    def test_claude_on_a_pi_seat(self):  # pi sends no host list with it
        o = v3(); name = next(n for n, s in o["seats"].items() if s["runtime"] == "pi")
        o["seats"][name]["model"] = "openrouter/anthropic/claude-x"; o.pop("model_limits", None)
        self.assertTrue(any("no host list" in w for w in load_obj(o)["warnings"]))
        o["model_limits"] = {"hosts": "us"}
        self.rejects(o, f"seats.{name}.model", "no host list")

    def test_vendor_cli(self):
        on = {"vendor_cli": True, "allow": ["vendor/model-c", "vendor/judge-model"]}  # the fixture has made-up makers
        o = v3(); name = next(n for n, s in o["seats"].items() if s["runtime"] == "pi")
        o["seats"][name]["model"] = "openrouter/openai/gpt-x"; load_obj(o)
        o["model_limits"] = {"vendor_cli": "yes"}
        self.rejects(o, "model_limits.vendor_cli", "true or false")
        o["model_limits"] = {"vendor_cli": True}
        self.rejects(o, f"seats.{name}.model", "codex only")
        o = v3(); o["model_limits"] = {**on}; o["guard"].update(model="google/gemini-x")
        self.rejects(o, "guard.model", "agy only")
        o = v3(); o["model_limits"] = {**on}; o["guard"].update(models={"pi": "openai/gpt-x"})
        self.rejects(o, "guard.models.pi", "codex only")
        o = v3(); o["model_limits"] = {**on}; o["triage"] = {**o.get("triage", {}), "model": "anthropic/claude-x"}
        prof = next(iter(o["profiles"])); o["triage"]["mode"] = {prof: "acting"}
        self.rejects(o, "triage.model", "claude-code only")
        o = v3(); lead = next(iter(o["leads"])); o["leads"][lead].update(runtime="agy", model="claude-x-medium", args=[])
        o["model_limits"] = {**on}
        self.rejects(o, f"leads.{lead}.model", "claude-code only")
        o = v3(); prof = next(iter(o["profiles"])); o["model_limits"] = {**on}
        o["profiles"][prof]["model_limits"] = {"vendor_cli": False}
        self.rejects(o, f"profiles.{prof}.model_limits.vendor_cli", "stricter")

    def test_guard_reasonings_need_schema_3(self):
        with self.assertRaisesRegex(cfg.ConfigError, "guard.reasonings: needs schema_version 3"):
            cfg._validate_guard({"guard": {"reasonings": {}}}, {}, {}, 2)

    def test_guard_reasonings(self):
        o = v3(); o["guard"]["reasonings"] = {"pi": "minimal"}
        self.assertEqual(load_obj(o)["guard"]["reasonings"], {"pi": "minimal"})
        for bad, needle in (({"nope": "off"}, "guard.reasonings.nope"), ({"pi": "high"}, "guard.reasonings.pi"), ([], "guard.reasonings")):
            o["guard"]["reasonings"] = bad
            self.rejects(o, needle)

    def test_guard_models_default_empty(self):
        self.assertEqual(load_obj(v3())["guard"]["models"], {})

    def test_guard_models_checked_against_the_lead(self):
        o = v3(); o["guard"]["models"] = {"agy": "vendor/model-d"}
        self.rejects(o, "guard.models.agy", "must differ from the lead's own model", "lead-agy")

    def test_guard_models_bad_shapes_rejected(self):
        for models, needle in (({"nope": "a/b"}, "guard.models.nope"), ({"pi": ""}, "guard.models.pi"),
                               ({"codex": "a/b"}, "guard.models.codex"),
                               (["a"], "guard.models")):
            o = v3(); o["guard"]["models"] = models
            self.rejects(o, needle)

    def test_guard_models_needs_schema_3(self):
        o = v2(); o.setdefault("guard", {})["models"] = {"pi": "a/b"}
        self.rejects(o, "needs schema_version 3")

    def test_example_config_is_schema_3(self):
        c = cfg.load_config(str(HERE.parent / "balancewheel.example.json"))
        self.assertEqual(c["schema_version"], 3)
        self.assertEqual(c["leads"]["agy-claude"]["autonomy"], "manual")
        self.assertEqual(c["leads"]["agy-claude"]["autonomy_source"], "config")
        self.assertEqual(c["leads"]["astra"]["autonomy_source"], "default")


class PlanOrcaAndProbeKeys(unittest.TestCase):
    def rejects(self, obj, *needles):
        with self.assertRaises(cfg.ConfigError) as e:
            load_obj(obj)
        for n in needles:
            self.assertIn(n, str(e.exception))

    def plan(self, **kw):
        o = v3()
        o["plans"]["plan-b"].update(kw)
        return o

    def test_cli_quota_source_accepted(self):
        self.assertEqual(load_obj(self.plan(quota="cli"))["plans"]["plan-b"]["quota"], "cli")

    def test_cli_quota_warns_that_no_cli_feeds_it(self):
        c = load_obj(self.plan(quota="cli"))
        self.assertEqual(len(c["warnings"]), 1)
        self.assertIn("plans.plan-b.quota", c["warnings"][0])
        self.assertIn("no feeding CLI", c["warnings"][0])

    def test_defaults(self):
        p = cfg.load_config(str(V3))["plans"]["plan-a"]
        self.assertEqual((p["orca_provider"], p["orca_windows"], p["probe"], p["key_env"]),
                         (None, {}, None, "OPENROUTER_API_KEY"))

    def test_orca_quota_requires_provider(self):
        self.rejects(self.plan(quota="orca"), "plans.plan-b.orca_provider")
        c = load_obj(self.plan(quota="orca", orca_provider="codex"))
        self.assertEqual(c["plans"]["plan-b"]["orca_provider"], "codex")
        self.assertEqual(c["plans"]["plan-b"]["quota"], "orca")

    def test_orca_provider_shape_and_none(self):
        for bad in ("", "1x", "a-b", "a b", 3):
            self.rejects(self.plan(orca_provider=bad), "plans.plan-b.orca_provider")
        self.assertEqual(load_obj(self.plan(orca_provider="opencodeGo"))["plans"]["plan-b"]["orca_provider"], "opencodeGo")
        self.rejects(self.plan(quota="none", orca_provider="codex"), "plans.plan-b.orca_provider")

    def test_orca_windows(self):
        o = self.plan(orca_provider="claude", orca_windows={"fableWeekly": ["alpha"], "bucket:Opus 5.5": ["lead-cc", "beta"]})
        w = load_obj(o)["plans"]["plan-b"]["orca_windows"]
        self.assertEqual(w, {"fableWeekly": ["alpha"], "bucket:Opus 5.5": ["lead-cc", "beta"]})
        self.rejects(self.plan(orca_windows={"fableWeekly": ["alpha"]}), "plans.plan-b.orca_windows")
        for bad in ("weekly", "bucket:", "bucket:a/b"):
            self.rejects(self.plan(orca_provider="claude", orca_windows={bad: ["alpha"]}), "plans.plan-b.orca_windows")
        self.rejects(self.plan(orca_provider="claude", orca_windows={"fableWeekly": ["nobody"]}),
                     "plans.plan-b.orca_windows.fableWeekly", "neither a lead nor a seat")
        self.rejects(self.plan(orca_provider="claude", orca_windows={"fableWeekly": "alpha"}), "plans.plan-b.orca_windows.fableWeekly")
        self.rejects(self.plan(orca_provider="claude", orca_windows=[]), "plans.plan-b.orca_windows")

    def test_probe_explicit_derived_and_unknown(self):
        self.assertEqual(load_obj(self.plan(vendor="google"))["plans"]["plan-b"]["probe"], "agy")
        self.assertEqual(load_obj(self.plan(vendor="openrouter"))["plans"]["plan-b"]["probe"], "openrouter")
        self.assertEqual(load_obj(self.plan(vendor="other", probe="agy"))["plans"]["plan-b"]["probe"], "agy")
        self.assertIsNone(load_obj(self.plan(vendor="other"))["plans"]["plan-b"]["probe"])  # still loads
        self.assertIsNone(load_obj(self.plan(vendor="google", quota="statusline"))["plans"]["plan-b"]["probe"])
        self.rejects(self.plan(probe="nope"), "plans.plan-b.probe")

    def test_key_env(self):
        p = self.plan(vendor="other", probe="openrouter", key_env="MY_KEY_2")
        self.assertEqual(load_obj(p)["plans"]["plan-b"]["key_env"], "MY_KEY_2")
        for bad in ("my_key", "1KEY", "A-B", ""):
            self.rejects(self.plan(probe="openrouter", key_env=bad), "plans.plan-b.key_env")
        self.rejects(self.plan(vendor="google", key_env="MY_KEY"), "plans.plan-b.key_env")

    def test_trailing_newline_never_passes_a_pattern(self):
        self.rejects(self.plan(orca_provider="codex\n"), "plans.plan-b.orca_provider")
        self.rejects(self.plan(orca_provider="claude", orca_windows={"fableWeekly\n": ["alpha"]}),
                     "plans.plan-b.orca_windows")
        self.rejects(self.plan(vendor="other", probe="openrouter", key_env="MY_KEY\n"), "plans.plan-b.key_env")

    def test_vendor_must_be_a_string(self):
        for bad in (["google"], {"a": 1}, 3, None):
            self.rejects(self.plan(vendor=bad, quota="probe"), "plans.plan-b.vendor")

    def test_example_uses_the_terminal_canvas_and_no_orca(self):
        c = cfg.load_config(str(HERE.parent / "balancewheel.example.json"))
        self.assertEqual(c["warnings"], [])
        self.assertEqual(c["canvas"], "terminal")
        self.assertNotIn("orca", c["tools"])
        pl = c["plans"]
        self.assertEqual({n: p["orca_provider"] for n, p in pl.items()}, {n: None for n in pl})
        self.assertEqual(pl["chatgpt-plan"]["quota"], "none")
        self.assertNotIn("kimi-plan", pl)
        self.assertEqual(pl["claude-plan"]["quota"], "statusline")
        self.assertEqual((pl["google-plan"]["quota"], pl["google-plan"]["probe"]), ("probe", "agy"))
        self.assertEqual(pl["openrouter"]["probe"], "openrouter")

    def test_schema_2_accepts_the_same_plan_keys(self):
        o = v2()
        o["plans"]["plan-b"].update(quota="orca", orca_provider="codex", orca_windows={"fableWeekly": ["alpha"]})
        o["plans"]["metered"].update(probe="openrouter", key_env="OR_KEY")
        c = load_obj(o)
        self.assertEqual(c["plans"]["plan-b"]["orca_windows"], {"fableWeekly": ["alpha"]})
        self.assertEqual(c["plans"]["metered"]["key_env"], "OR_KEY")


class Canvas(unittest.TestCase):
    def rejects(self, obj, *needles):
        with self.assertRaises(cfg.ConfigError) as e:
            load_obj(obj)
        for n in needles:
            self.assertIn(n, str(e.exception))

    def test_canvas_defaults_to_terminal_without_orca_config(self):
        self.assertEqual(load_obj(v3())["canvas"], "terminal")

    def test_schema_3_without_canvas_infers_orca_from_tools_or_provider(self):
        o = v3(); o["tools"] = {"orca": {"self_updating": True}}
        self.assertEqual(load_obj(o)["canvas"], "orca")
        o = v3(); o.setdefault("plans", {})["pz"] = {"billing": "plan", "quota": "orca", "orca_provider": "codex"}
        self.assertEqual(load_obj(o)["canvas"], "orca")

    def test_explicit_canvas_wins_over_the_inference(self):
        o = v3(); o["tools"] = {"orca": {"self_updating": True}}; o["canvas"] = "terminal"
        self.assertEqual(load_obj(o)["canvas"], "terminal")

    def test_canvas_bad_value_rejected(self):
        for bad in ("Terminal", "nodeterm", "", 1, None, ["orca"]):
            o = v3(); o["canvas"] = bad
            self.rejects(o, "canvas: must be one of ['ghostty', 'orca', 'terminal']")

    def test_canvas_ghostty_accepted(self):
        o = v3(); o["canvas"] = "ghostty"
        self.assertEqual(load_obj(o)["canvas"], "ghostty")


class SeatTierAndPanel(unittest.TestCase):
    SEAT = {"runtime": "codex", "model": "vendor/model-b", "roles": ["review"], "plan": "plan-b"}

    def load(self, extra, base=None):
        obj = base() if base else v3()
        extra = dict(extra)
        obj["seats"].update(extra.pop("seats", {}))
        obj.update(extra)
        return load_obj(obj)

    def load_v2(self, extra):
        return self.load(extra, base=v2)

    def test_tier_default_and_reserved(self):
        c = self.load({"seats": {"a": {**self.SEAT}, "b": {**self.SEAT, "tier": "reserved"}}})
        self.assertEqual(c["seats"]["a"]["tier"], "default")
        self.assertEqual(c["seats"]["b"]["tier"], "reserved")
        self.assertEqual(cfg.SEAT_TIERS, frozenset({"default", "reserved"}))

    def test_tier_bad(self):
        self.assertRaisesRegex(cfg.ConfigError, r"seats\.a\.tier", self.load, {"seats": {"a": {**self.SEAT, "tier": "deep"}}})

    def test_reserved_names(self):
        for n in ("verify", "list"):
            self.assertRaisesRegex(cfg.ConfigError, rf"seats\.{n}: name is reserved for bw seat {n}",
                                   self.load, {"seats": {n: self.SEAT}})

    def test_panel_defaults_and_minimum(self):
        want = {"cap_min": 12, "deep_cap_min": 30, "max_rounds": 2, "max_parallel": 4}
        self.assertEqual(self.load({})["panel"], want)
        self.assertEqual(self.load_v2({})["panel"], want)
        self.assertEqual(self.load({"panel": {"cap_min": 5}})["panel"], {**want, "cap_min": 5})
        self.assertRaisesRegex(cfg.ConfigError, r"panel\.cap_min: must be an integer of at least 1", self.load, {"panel": {"cap_min": 0}})
        self.assertRaisesRegex(cfg.ConfigError, r"panel\.x: unknown key", self.load, {"panel": {"x": 1}})

    def test_panel_needs_schema_3(self):
        self.assertRaisesRegex(cfg.ConfigError, r"panel: unknown key \(needs schema_version 3\)", self.load_v2, {"panel": {}})

    def test_example_fable_reserved(self):
        c = cfg.load_config(str(HERE.parent / "balancewheel.example.json"))
        self.assertEqual(c["seats"]["fable"]["tier"], "reserved")
        self.assertEqual(c["panel"]["cap_min"], 12)


class Triage(unittest.TestCase):
    def write(self, extra):
        base = {"schema_version": 3, "plans": {"p": {"billing": "plan", "quota": "statusline"}},
                "leads": {"l": {"runtime": "claude-code", "model": "m", "plan": "p"}},
                "seats": {"s": {"runtime": "codex", "model": "x", "roles": ["review"], "plan": "p"}},
                "profiles": {"a": {"lead_order": ["l"]}, "b": {"lead_order": ["l"]}}, "default_profile": "a"}
        base.update(extra)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(base, f)
        self.addCleanup(os.unlink, f.name)
        return f.name

    def load(self, triage):
        return cfg.load_config(self.write({} if triage is None else {"triage": triage}))["triage"]

    def test_absent_is_off_everywhere(self):
        t = self.load(None)
        self.assertEqual(t["mode"], {"a": "off", "b": "off"})
        self.assertIsNone(t["model"])

    def test_modes_merge_and_thresholds_fill_in(self):
        t = self.load({"mode": {"a": "acting"}, "model": "m", "thresholds": {"high_stakes": 0.1}})
        self.assertEqual(t["mode"], {"a": "acting", "b": "off"})
        self.assertEqual(t["thresholds"]["high_stakes"], 0.1)
        self.assertEqual(t["thresholds"]["strong_case"], 0.6)
        self.assertEqual(t["key_env"], "OPENROUTER_API_KEY")

    def test_inbox_close_on_exit(self):
        self.assertIs(cfg.load_config(self.write({"inbox": {"close_on_exit": False}}))["inbox"]["close_on_exit"], False)
        for bad in (1, "yes", None, 0):
            with self.assertRaises(cfg.ConfigError) as cm:
                cfg.load_config(self.write({"inbox": {"close_on_exit": bad}}))
            self.assertIn("inbox.close_on_exit: must be true or false", str(cm.exception))
        for bad in (None, [], "x"):
            with self.assertRaises(cfg.ConfigError) as cm:
                cfg.load_config(self.write({"inbox": bad}))
            self.assertIn("inbox: must be an object", str(cm.exception))
        with self.assertRaises(cfg.ConfigError) as cm:
            cfg.load_config(self.write({"inbox": {"nope": 1}}))
        self.assertIn("inbox.nope: unknown key; valid: ['close_on_exit', 'stale_hours']", str(cm.exception))

    def test_improve_panel_logs(self):
        self.assertEqual(cfg.load_config(self.write({"improve": {"panel_logs": ["/a/b.jsonl"]}}))["improve"],
                         {"panel_logs": ["/a/b.jsonl"]})
        for bad in ({"improve": {"panel_logs": "x"}}, {"improve": {"nope": 1}}):
            with self.assertRaises(cfg.ConfigError):
                cfg.load_config(self.write(bad))

    def test_inbox_stale_hours(self):
        self.assertEqual(cfg.load_config(self.write({}))["inbox"], {"stale_hours": 24, "close_on_exit": True})
        self.assertEqual(cfg.load_config(self.write({"inbox": {"stale_hours": 0}}))["inbox"],
                         {"stale_hours": 0, "close_on_exit": True})
        for bad in ({"inbox": {"stale_hours": -1}}, {"inbox": {"stale_hours": "24"}}, {"inbox": {"nope": 1}},
                    {"schema_version": 2, "inbox": {"stale_hours": 24}}):
            with self.assertRaises(cfg.ConfigError):
                cfg.load_config(self.write(bad))

    def test_task_worktrees_default(self):
        c = cfg.load_config(self.write({}))
        self.assertEqual(c["task_worktrees"]["disposable"], list(cfg.TASK_WORKTREE_DISPOSABLE))

    def test_example_config_disposable_matches_default(self):
        example = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "balancewheel.example.json")
        with open(example) as fh:
            raw = json.load(fh)
        self.assertEqual(raw["task_worktrees"]["disposable"], list(cfg.TASK_WORKTREE_DISPOSABLE))

    def test_task_worktrees_override(self):
        c = cfg.load_config(self.write({"task_worktrees": {"disposable": ["out/"]}}))
        self.assertEqual(c["task_worktrees"], {"disposable": ["out/"]})

    def test_task_worktrees_rejects(self):
        for bad in ({"task_worktrees": {"nope": 1}}, {"task_worktrees": {"disposable": "x"}},
                    {"task_worktrees": {"disposable": ["a", " "]}}, {"task_worktrees": []}):
            with self.assertRaises(cfg.ConfigError, msg=bad):
                cfg.load_config(self.write(bad))
        with self.assertRaises(cfg.ConfigError) as e:
            cfg.load_config(self.write({"schema_version": 2, "task_worktrees": {"disposable": ["out/"]}}))
        self.assertIn("needs schema_version 3", str(e.exception))

    def test_instructions(self):
        self.assertEqual(cfg.load_config(self.write({}))["instructions"], {})
        c = cfg.load_config(self.write({"instructions": {"source": "~/a.md", "targets": {"codex": False, "pi": "~/p.md"}}}))
        self.assertEqual(c["instructions"], {"source": "~/a.md", "targets": {"codex": False, "pi": "~/p.md"}})
        for bad in ({"instructions": []}, {"instructions": {"nope": 1}}, {"instructions": {"source": "a\nb"}},
                    {"instructions": {"targets": {"vim": "/x"}}}, {"instructions": {"targets": {"pi": True}}},
                    {"instructions": {"source": "CLAUDE.md"}}, {"instructions": {"targets": {"pi": "rel/p.md"}}}):
            with self.assertRaises(cfg.ConfigError, msg=bad):
                cfg.load_config(self.write(bad))

    def test_the_two_threshold_tables_agree(self):
        sys.path.insert(0, str(HERE.parent))
        from lead import triage as tr
        self.assertEqual(tr.DEFAULT_THRESHOLDS, cfg.TRIAGE_THRESHOLDS)

    def test_bad_input_is_refused(self):
        for bad, needle in (({"mode": {"a": "acting"}}, "triage.model"), ({"mode": {"z": "off"}}, "unknown profile"),
                            ({"mode": {"a": "on"}, "model": "m"}, "must be one of"), ({"nope": 1}, "unknown key"),
                            ({"thresholds": {"x": 1}}, "unknown key"), ({"thresholds": {"high_stakes": 2}}, "0 to 1"),
                            ({"thresholds": {"high_stakes": True}}, "0 to 1"), ({"key_env": ""}, "key_env")):
            with self.assertRaises(cfg.ConfigError) as c:
                self.load(bad)
            self.assertIn(needle, str(c.exception))


class ModelLimits(unittest.TestCase):
    US = {"makers": "us"}

    def cfg(self, **top):
        o = v3()
        for i, s in enumerate(o["seats"].values()):  # makers the table knows
            s["model"] = ("gpt-x", "openrouter/meta/model-c")[i]
        for name, m in (("lead-cc", "opus"), ("lead-bypass", "opus"), ("lead-cx", "gpt-x"), ("lead-agy", "gemini-x"),
                        ("lead-pi", "openrouter/meta/model-c")):
            o["leads"][name]["model"] = m
        o["guard"]["model"] = "google/judge"
        o.update(top)
        return o

    def rejects(self, o, *words):
        with self.assertRaises(cfg.ConfigError) as e:
            load_obj(o)
        self.assertNotIn("\n", str(e.exception))
        for w in words:
            self.assertIn(w, str(e.exception))

    def test_absent_is_the_default(self):
        for o in (v3(), v2()):
            self.assertEqual(load_obj(o)["model_limits"],
                             {"hosts": "not-china", "makers": "any", "allow": [], "deny": [], "vendor_cli": False, "explicit": False})
        got = load_obj(self.cfg(model_limits={"hosts": "us", "makers": "us"}))
        self.assertEqual((got["model_limits"]["hosts"], got["model_limits"]["explicit"]), ("us", True))

    def test_shape(self):
        for bad, word in (({"x": 1}, "model_limits.x"), ({"hosts": "eu"}, "model_limits.hosts"), ([], "must be an object"),
                          ({"makers": ["us"]}, "model_limits.makers"), ({"deny": "x"}, "model_limits.deny"),
                          ({"deny": ["openrouter/deepseek/*"]}, "without the leading openrouter/"),
                          ({"allow": ["x/*"]}, "exact model ids")):
            self.rejects(self.cfg(model_limits=bad), word)
        o = v2(); o["model_limits"] = {}
        self.rejects(o, "schema_version 3")

    def test_each_place_a_model_is_named(self):
        cn = "openrouter/qwen/q"
        for change, key in ((lambda o: o["seats"]["beta"].update(model=cn), "seats.beta.model"),
                            (lambda o: o["leads"]["lead-pi"].update(model=cn), "leads.lead-pi.model"),
                            (lambda o: o["guard"].update(model="qwen/q"), "guard.model"),
                            (lambda o: o["guard"].update(models={"pi": "qwen/q"}), "guard.models.pi"),
                            (lambda o: o.update(triage={"mode": {"quick": "shadow"}, "model": "qwen/q"}), "triage.model")):
            o = self.cfg(model_limits=self.US); change(o)
            self.rejects(o, key, "model_limits.makers")
            o = self.cfg(); change(o)
            load_obj(o)  # the default limits hosts, not makers
        o = self.cfg(model_limits=self.US)
        o["seats"]["beta"].update(model=cn, enabled=False)
        load_obj(o)

    def test_args(self):
        o = self.cfg(); o["seats"]["beta"]["args"] = ["--provider", "x"]
        self.rejects(o, "seats.beta.args", "--provider")
        o["model_limits"] = {"hosts": "any"}
        load_obj(o)
        o["model_limits"] = {"hosts": "any", "deny": ["x/*"]}
        self.rejects(o, "seats.beta.args")

    def test_a_lead_only_warns_until_the_user_sets_a_limit(self):
        o = self.cfg(); o["leads"]["lead-cc"]["args"] = ["--settings", "f"]
        self.assertTrue(any("leads.lead-cc.args" in w for w in load_obj(o)["warnings"]))
        o["model_limits"] = {}
        self.rejects(o, "leads.lead-cc.args")

    def test_a_profile_is_only_stricter(self):
        o = self.cfg(model_limits={"hosts": "us"}); o["profiles"]["careful"]["model_limits"] = {"hosts": "not-china"}
        self.rejects(o, "profiles.careful.model_limits.hosts", "looser")
        o["profiles"]["careful"]["model_limits"] = {"allow": ["a/b"]}
        self.rejects(o, "profiles.careful.model_limits.allow", "stricter")

    def test_a_profile_checks_what_it_can_run(self):
        def strict(change):
            o = self.cfg(); o["profiles"]["careful"]["model_limits"] = {"makers": "us"}; change(o)
            return o
        cn = {"runtime": "pi", "model": "openrouter/qwen/q", "roles": ["review"], "plan": "metered"}
        load_obj(strict(lambda o: o["seats"].update(free=cn)))  # no path from the profile to it
        self.rejects(strict(lambda o: o["seats"].update(res=dict(cn, tier="reserved"))), "profile careful", "seats.res")

        def via_fallback(o):
            o["seats"]["free"] = cn; o["seats"]["alpha"]["fallback"] = "free"
        self.rejects(strict(via_fallback), "profile careful", "seats.free")
        load_obj(strict(lambda o: o["leads"]["lead-pi"].update(model="openrouter/qwen/q")))  # quick's lead, not careful's

    def test_judge_reasoning(self):
        o = self.cfg(); o["guard"]["reasoning"] = "minimal"
        self.assertEqual(load_obj(o)["guard"]["reasoning"], "minimal")
        o["guard"]["reasoning"] = "high"
        self.rejects(o, "guard.reasoning")


class LocalSection(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)

    def rejects(self, obj, *needles):
        with self.assertRaises(cfg.ConfigError) as e:
            load_obj(obj)
        for n in needles:
            self.assertIn(n, str(e.exception))

    def test_defaults(self):
        c = load_obj(v3())
        self.assertIs(c["claude_pane"], True)
        self.assertEqual(c["local"], {"seats": [], "logs": [], "run_max_s": 2700, "families": {}})

    def test_full_section_resolves(self):
        o = v3(); o["claude_pane"] = False
        o["local"] = {"seats": [{"name": "my-seat", "model": "model-a", "match": "my-seat.sh", "icon": "\U0001f989", "color": "#2dd4bf"}],
                      "logs": ["~/x/m.jsonl"], "run_max_s": 60, "families": {"opus": "#aabbcc"}}
        c = load_obj(o)
        self.assertIs(c["claude_pane"], False)
        self.assertEqual(c["local"]["seats"][0], {"name": "my-seat", "model": "model-a", "match": "my-seat.sh",
                                                 "metric": "my-seat", "icon": "\U0001f989", "color": "#2dd4bf", "runtime": None})
        self.assertEqual(c["local"]["logs"], [os.path.expanduser("~/x/m.jsonl")])
        self.assertEqual(c["local"]["run_max_s"], 60)
        self.assertEqual(c["local"]["families"], {"opus": "#aabbcc"})

    def test_bad_input_is_refused(self):  # Review Focus 5
        bw_seat = next(iter(v3()["seats"]))
        for local, needle in (({"seats": [{"name": "a", "match": ""}]}, "local.seats[0].match"),
                              ({"seats": [{"name": "a", "match": "x" * 201}]}, "local.seats[0].match"),
                              ({"seats": [{"name": bw_seat, "match": "x"}]}, "is a bw seat"),
                              ({"seats": [{"name": "a", "match": "x"}, {"name": "a", "match": "y"}]}, "local.seats[1].name"),
                              ({"seats": [{"name": "a", "match": "x", "color": "red"}]}, "local.seats[0].color"),
                              ({"seats": [{"name": "a", "match": "x", "runtime": "nope"}]}, "local.seats[0].runtime"),
                              ({"seats": [{"name": "a", "match": "x", "extra": 1}]}, "local.seats[0].extra: unknown key"),
                              ({"run_max_s": 0}, "local.run_max_s"), ({"families": {"Bad Word": "#000000"}}, "local.families"),
                              ({"logs": [""]}, "local.logs"), ({"nope": 1}, "local.nope: unknown key")):
            o = v3(); o["local"] = local
            self.rejects(o, needle)
        o = v3(); o["claude_pane"] = "yes"; self.rejects(o, "claude_pane: must be true or false")

    def test_wrong_types_are_refused_cleanly(self):
        for local, needle in (({"seats": [{"name": 3, "match": "x"}]}, "local.seats[0].name"),
                              ({"seats": [{"match": "x"}]}, "local.seats[0].name"),
                              ({"seats": [{"name": "a"}]}, "local.seats[0].match"),
                              ({"seats": [{"name": "a", "match": "x\ny"}]}, "local.seats[0].match"),
                              ({"seats": [{"name": "a", "match": "x", "model": ["m"]}]}, "local.seats[0].model"),
                              ({"seats": [{"name": "a", "match": "x", "icon": "x" * 9}]}, "local.seats[0].icon"),
                              ({"seats": [{"name": "a", "match": "x", "metric": ""}]}, "local.seats[0].metric"),
                              ({"seats": [{"name": "a", "match": "x", "color": 5}]}, "local.seats[0].color"),
                              ({"seats": [{"name": "a", "match": "x", "runtime": ["codex"]}]}, "local.seats[0].runtime"),
                              ({"seats": "a"}, "local.seats"), ({"seats": ["a"]}, "local.seats[0]"),
                              ({"run_max_s": True}, "local.run_max_s"), ({"run_max_s": "60"}, "local.run_max_s"),
                              ({"families": {"opus": "red"}}, "local.families.opus"), ({"families": []}, "local.families"),
                              ({"logs": "x"}, "local.logs"), ("x", "local: must be an object")):
            o = v3(); o["local"] = local
            self.rejects(o, needle)

    def test_a_bad_family_key_is_not_printed(self):
        # A key that fails the word rule may be a pasted token: the error names the rule, never the key.
        o = v3(); o["local"] = {"families": {"sk-SECRET token": "#000000"}}
        with self.assertRaises(cfg.ConfigError) as e:
            load_obj(o)
        self.assertIn("local.families", str(e.exception))
        self.assertNotIn("SECRET", str(e.exception))

    def test_an_unknown_local_key_stays_on_one_line(self):
        for local in ({"bad\nline": 1}, {"seats": [{"name": "a", "match": "x", "bad\nline": 1}]}):
            o = v3(); o["local"] = local
            with self.assertRaises(cfg.ConfigError) as e:
                load_obj(o)
            self.assertNotIn("\n", str(e.exception))

    def test_needs_schema_3(self):
        o = v2(); o["local"] = {}
        self.rejects(o, "local: unknown key (needs schema_version 3)")

    def test_schema_2_still_resolves_the_defaults(self):
        c = load_obj(v2())
        self.assertIs(c["claude_pane"], True)
        self.assertEqual(c["local"], {"seats": [], "logs": [], "run_max_s": 2700, "families": {}})

    def test_extra_logs_merge_and_dedupe(self):  # Review Focus 5
        a = os.path.join(self.tmp, "a.jsonl"); b = os.path.join(self.tmp, "b.jsonl"); Path(a).touch(); Path(b).touch()
        link = os.path.join(self.tmp, "a-link.jsonl"); os.symlink(a, link)
        c = {"local": {"logs": [a, link]}, "improve": {"panel_logs": [b, a]}}
        self.assertEqual(cfg.extra_logs(c), [a, b])
        self.assertEqual(cfg.extra_logs(c, exclude=link), [b])
        self.assertEqual(cfg.extra_logs({"improve": {"panel_logs": [b]}}), [b])

    def test_extra_logs_drop_the_main_log(self):  # Review Focus 5
        main = os.path.join(self.tmp, "metrics.jsonl"); Path(main).touch()
        o = v3(); o["metrics_log"] = main; o["local"] = {"logs": [main]}
        c = load_obj(o)
        self.assertEqual(cfg.extra_logs(c, exclude=c["metrics_log"]), [])


if __name__ == "__main__":
    unittest.main()
