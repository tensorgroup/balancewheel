"""Tests for metrics/limits.py and metrics/model_origins.json."""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "metrics"))
import limits  # noqa: E402


def lim(**kw):
    return {**limits.DEFAULT, **kw}


class Table(unittest.TestCase):
    def test_shape(self):
        t = limits.origins()
        self.assertRegex(t["checked"], r"^\d{4}-\d\d-\d\d$")
        for kind in ("hosts", "makers"):
            self.assertEqual(set(t[kind]), {"cn", "us", "other"})
            every = [x for v in t[kind].values() for x in v]
            self.assertEqual(len(every), len(set(every)), "a name is in two lists")
            for v in t[kind].values():
                self.assertEqual(v, sorted(v))
                self.assertTrue(v and all(x == x.lower() and "/" not in x for x in v))
            self.assertLessEqual(set(t["notes"][kind]), set(every))

    def test_china_based_groups_listed_elsewhere(self):
        t = limits.origins()
        for host in ("alibaba", "antdigital", "minimax", "moonshotai", "seed", "siliconflow", "tencent", "z-ai"):
            self.assertIn(host, t["hosts"]["cn"])
            self.assertIn(host, t["notes"]["hosts"])


class Deny(unittest.TestCase):
    def test_variants_and_moving_aliases(self):
        for deny, rt, model in (("*:free", "pi", "openrouter/vendor/m:free"), ("vendor/m:free", "openrouter", "vendor/m:free"),
                                ("opus[1m]", "claude-code", "opus[1m]"), ("vendor/m", "openrouter", "vendor/m:free"),
                                ("vendor/*", "pi", "openrouter/~vendor/m-latest")):
            self.assertIn("model_limits.deny", limits.refusal(lim(deny=[deny]), rt, model) or "", (deny, model))
        self.assertIsNone(limits.refusal(lim(deny=["*:free"]), "openrouter", "vendor/m"))

    def test_a_preset_after_the_id_is_a_router(self):
        self.assertIn("router", limits.refusal(lim(makers="us"), "openrouter", "openai/gpt-x@preset/mine"))

    def test_shown(self):
        self.assertIn("hosts not-china, makers any (bw's default", limits.shown({}))
        self.assertIsNone(limits.shown({"model_limits": lim(hosts="any")}))
        self.assertEqual(limits.shown({"model_limits": {**lim(hosts="us", makers="us", deny=["x/*"]), "explicit": True}}),
                         "model limits: hosts us, makers us, deny x/*")


class VendorCli(unittest.TestCase):
    def test_each_vendor_in_its_own_cli(self):
        on = lim(hosts="any", vendor_cli=True)
        for rt, model, home in (("pi", "openrouter/anthropic/claude-x", "claude-code"), ("agy", "claude-x-medium", "claude-code"),
                                ("pi", "openrouter/~google/gemini-x", "agy"), ("pi", "openrouter/openai/gpt-x:high", "codex"),
                                ("agy", "gpt-oss-120b", "codex"), ("openrouter", "anthropic/claude-x", "claude-code")):
            self.assertIn(f"in {home} only", limits.refusal(on, rt, model) or "", (rt, model))
            self.assertIsNone(limits.refusal(lim(hosts="any"), rt, model))
        for rt, model in (("claude-code", "opus[1m]"), ("agy", "gemini-x"), ("codex", "gpt-x"), ("pi", "openrouter/meta/m"),
                          ("openrouter", "nvidia/n")):
            self.assertIsNone(limits.refusal(on, rt, model), (rt, model))

    def test_what_bw_cannot_check(self):
        on = lim(hosts="any", vendor_cli=True)
        self.assertIn("router", limits.refusal(on, "pi", "openrouter/openrouter/auto"))
        self.assertIn("openrouter/", limits.refusal(on, "pi", "openai-codex/gpt-x"))  # pi's own provider for a vendor
        self.assertEqual(limits.check(on, "pi", "openrouter/meta/m", ["--model", "x"])[0], "args")
        self.assertIn("own CLI only", limits.shown({"model_limits": {**on, "explicit": True}}))

    def test_names_that_pi_completes(self):  # pi 1.10.0 resolves each of these to a restricted model or a router
        on = lim(hosts="any", vendor_cli=True)
        for m in ("auto", "free", "router/free", "gemma-3", "oogle/gemma-3", "claude-x", "gpt-x", "nthropic/claude-x"):
            self.assertIsNotNone(limits.refusal(on, "pi", "openrouter/" + m), m)
        self.assertIsNone(limits.refusal(lim(vendor_cli=True, allow=["newlab/m"]), "pi", "openrouter/newlab/m"))
        self.assertIsNotNone(limits.refusal(lim(vendor_cli=True, allow=["auto"]), "pi", "openrouter/auto"))  # not a full id
        for m in ("claude-x", "opus"):
            self.assertIsNotNone(limits.unrouted(lim(), "pi", "openrouter/" + m))
        self.assertIsNone(limits.unrouted(lim(), "pi", "openrouter/newlab/claude-like"))

    def test_routers_as_the_judge(self):
        on = lim(hosts="any", vendor_cli=True)
        for m in ("openrouter/auto", "typesafe/jev-router", "nvidia/switchyard"):
            self.assertIn("router", limits.refusal(on, "openrouter", m) or "", m)
            self.assertIsNone(limits.refusal(lim(hosts="any"), "openrouter", m))
        self.assertIn("can be a router", limits.refusal(on, "openrouter", "somelab/mix"))  # a maker bw does not know
        self.assertIsNone(limits.refusal(on, "openrouter", "typesafe/jev-1.13"))
        self.assertIn("must start with openrouter/", limits.refusal(on, "pi", "meta/m"))

    def test_a_vendor_name_in_another_vendors_cli(self):
        on = lim(vendor_cli=True)
        for rt, m in (("codex", "claude-x"), ("claude-code", "gpt-x"), ("claude-code", "gemini-x"), ("agy", "opus"), ("agy", "o4-mini"), ("agy", "models/claude-x")):
            self.assertIn("vendor_cli", limits.refusal(on, rt, m) or "", (rt, m))

    def test_allow_does_not_skip_it(self):
        self.assertIsNotNone(limits.refusal(lim(makers="us", allow=["openai/gpt-x"], vendor_cli=True), "pi", "openrouter/openai/gpt-x"))


class Unrouted(unittest.TestCase):
    def test_claude_on_pi_gets_no_host_list(self):
        for m in ("openrouter/anthropic/claude-x:high", "openrouter/~anthropic/claude-latest"):
            self.assertIn("claude-code", limits.unrouted(lim(), "pi", m))
            self.assertIsNone(limits.unrouted(lim(hosts="any"), "pi", m))
        self.assertIsNone(limits.unrouted(lim(), "pi", "openrouter/meta/m"))
        self.assertIsNone(limits.unrouted(lim(), "openrouter", "anthropic/claude-x"))  # the judge: bw sends the list


class Names(unittest.TestCase):
    def test_canonical(self):
        for rt, model, want in (("pi", "openrouter/Vendor/M:high", "vendor/m"), ("openrouter", "vendor/m:free", "vendor/m"),
                                ("pi", "openrouter/openrouter/auto", "openrouter/auto"),
                                ("openrouter", "openrouter/auto", "openrouter/auto"), ("claude-code", "opus[1m]", "opus")):
            self.assertEqual(limits.canonical(rt, model), want)

    def test_maker(self):
        for rt, model, want in (("codex", "gpt-6", "openai"), ("claude-code", "opus", "anthropic"),
                                ("claude-code", "claude-x-1", "anthropic"), ("claude-code", "glm-9", None),
                                ("agy", "claude-x", "anthropic"), ("agy", "gemini-x", "google"), ("agy", "mystery", None),
                                ("codex", "other-1", None), ("codex", "qwen/q", "qwen"),
                                ("pi", "openrouter/~openai/gpt-latest", "openai"), ("pi", "opus", None)):
            self.assertEqual(limits.maker(rt, model), want, (rt, model))


class Refusal(unittest.TestCase):
    def no(self, l, rt, model, *words):
        got = limits.refusal(l, rt, model)
        self.assertIsNotNone(got, (rt, model))
        self.assertNotIn("\n", got)
        for w in words:
            self.assertIn(w, got)

    def ok(self, l, rt, model):
        self.assertIsNone(limits.refusal(l, rt, model))

    def test_default_has_a_host_rule_only(self):
        self.ok(lim(), "pi", "openrouter/deepseek/x")
        self.ok(lim(), "pi", "openrouter/openrouter/auto")
        self.no(lim(), "pi", "vendor/x", "openrouter/", "hosts")
        self.ok(lim(hosts="any"), "pi", "vendor/x")

    def test_makers(self):
        self.no(lim(makers="not-china"), "pi", "openrouter/qwen/q", "qwen", "China")
        self.ok(lim(makers="not-china"), "pi", "openrouter/mistralai/m")
        self.no(lim(makers="us"), "pi", "openrouter/mistralai/m", "mistralai")
        self.ok(lim(makers="us"), "codex", "gpt-6")
        self.no(lim(makers="us"), "openrouter", "newco/m", "newco", "allow")
        self.no(lim(hosts="any", makers="us"), "pi", "nvidia/deepseek-x", "openrouter/")

    def test_allow_and_deny(self):
        self.ok(lim(makers="us", allow=["newco/m"]), "pi", "openrouter/newco/m:high")
        self.no(lim(makers="us", allow=["newco/m"], deny=["newco/*"]), "pi", "openrouter/newco/m", "deny", "newco/*")
        self.no(lim(allow=["vendor/x"]), "pi", "vendor/x", "hosts")
        self.no(lim(deny=["anthropic/*"]), "claude-code", "opus", "deny")
        self.ok(lim(deny=["a.c/*"]), "openrouter", "abc/m")  # only * is special

    def test_router_ids(self):
        for l in (lim(makers="not-china"), lim(deny=["x/*"])):
            for m in ("openrouter/auto", "@preset/mine"):
                self.no(l, "openrouter", m, "router")
        self.no(lim(makers="us", allow=["openrouter/auto"]), "openrouter", "openrouter/auto", "router")


class Routing(unittest.TestCase):
    def test_closed_lists(self):
        t = limits.origins()["hosts"]
        self.assertIsNone(limits.routing(lim(hosts="any")))
        self.assertEqual(limits.routing(lim(hosts="us")), {"only": t["us"]})
        self.assertEqual(limits.routing(lim()), {"only": sorted(t["us"] + t["other"])})

    def test_provider_default_is_closed(self):
        self.assertEqual(limits.provider({}), {"zdr": True, **limits.routing(limits.DEFAULT)})
        self.assertEqual(limits.provider({"routing": None}), {"zdr": True})
        self.assertEqual(limits.provider({"routing": {"only": ["a"]}}), {"zdr": True, "only": ["a"]})


class Merge(unittest.TestCase):
    def test_merge(self):
        got = limits.merge(lim(deny=["a/*"], allow=["n/m"]), {"hosts": "us", "deny": ["b/*", "a/*"]})
        self.assertEqual(got, {"hosts": "us", "makers": "any", "allow": ["n/m"], "deny": ["a/*", "b/*"], "vendor_cli": False})
        self.assertTrue(limits.merge(lim(), {"vendor_cli": True})["vendor_cli"])
        self.assertTrue(limits.merge(lim(vendor_cli=True), {"hosts": "us"})["vendor_cli"])

    def test_strictest_hosts(self):
        cfg = {"model_limits": lim(hosts="any"), "profiles": {"a": {}, "b": {"model_limits": {"hosts": "not-china"}}}}
        self.assertEqual(limits.strictest(cfg)["hosts"], "not-china")
        self.assertEqual(limits.for_profile(cfg, "a")["hosts"], "any")
        self.assertEqual(limits.strictest({})["hosts"], "not-china")  # no key at all: the default


class Args(unittest.TestCase):
    def test_refused(self):
        for rt, args in (("pi", ["--model", "x"]), ("pi", ["--provider=x"]), ("pi", ["-mx"]), ("codex", ["-px"]),
                         ("codex", ["--oss"]), ("codex", ["-c", "model=x"]), ("codex", ["-cmodel_provider=x"]),
                         ("codex", ["--config=profile=x"]), ("codex", ["-c", ' "model"=x']),
                         ("codex", ["-c", "openai_base_url=x"]), ("claude-code", ["--settings", "f"]),
                         ("claude-code", ["--fallback-model=x"]), ("agy", ["-model=x"]), ("agy", ["--gemini_dir", "d"])):
            self.assertEqual(limits.refused_arg(rt, ["--ok"] + args), args[0] if args[0] not in ("-c",) else " ".join(args), (rt, args))

    def test_kept(self):
        for rt, args in (("codex", ["-c", "model_reasoning_effort=high"]), ("claude-code", ["--effort", "medium"]),
                         ("pi", ["--thinking", "low"]), ("codex", ["--search"])):
            self.assertIsNone(limits.refused_arg(rt, args))


if __name__ == "__main__":
    unittest.main()
