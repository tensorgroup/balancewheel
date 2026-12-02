import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lead import ccswitch, registry, runner, sandbox  # noqa: E402
from lead.projects import worktree_key  # noqa: E402
from lead.proc import Result  # noqa: E402
from metrics import store  # noqa: E402
from seats import caps as seat_caps  # noqa: E402

NOW = 1_800_000_000.0


def fake_run(argv, timeout, **kw):
    return Result(0, "1.2.3\n", "", False)


class RegistryCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.state = os.path.join(self.root, "state")
        self.proj = os.path.join(self.root, "app")
        self.log = os.path.join(self.root, "metrics.jsonl")
        os.makedirs(self.proj)
        self.config = {
            "plans": {"pc": {"billing": "plan", "quota": "statusline"},
                      "pp": {"billing": "plan", "quota": "probe"},
                      "ps": {"billing": "metered", "quota": "none"}},
            "leads": {"lc": {"runtime": "claude-code", "model": "m-claude", "plan": "pc", "autonomy": "bypass"},
                      "lp": {"runtime": "pi", "model": "m-pi", "plan": "pp", "autonomy": "bypass"}},
            "seats": {"s1": {"runtime": "codex", "model": "m-codex", "plan": "ps", "fallback": "s2"},
                      "s2": {"runtime": "pi", "model": "m-pi", "plan": "pp", "fallback": None}},
            "tools": {"claude": {"update": ["brew", "upgrade", "claude"]}, "pi": {"update": ["npm", "i", "pi"]},
                      "codex": {}},
            "profiles": {"p": {"lead_order": ["lc", "lp"],
                               "checkpoints": {"review": {"seats": ["s1", "s2"], "required": [], "min_seats": 1}}}},
            "default_profile": "p", "projects": {self.proj: "p"},
            "rotation": {"cap_expiry_hours": 5, "return_above_pct": 50, "probe_every_min": 15},
            "state_dir": self.state, "warnings": []}
        self.saved = {k: os.environ.get(k) for k in ("BW_ORCA_SUPPORT", "BW_CCSWITCH_DIR")}
        os.environ["BW_ORCA_SUPPORT"] = os.path.join(self.root, "no-orca")
        os.environ["BW_CCSWITCH_DIR"] = os.path.join(self.root, "no-cc-switch")
        p = mock.patch.object(sandbox, "backend", return_value="sandbox-exec")
        p.start(); self.addCleanup(p.stop)

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def build(self, **kw):
        return registry.build(self.config, self.state, NOW, run=fake_run, **kw)

    def test_terminal_canvas_runs_no_orca_command(self):
        self.config["canvas"] = "terminal"
        self.config["tools"]["orca"] = {"version": ["orca", "--version"]}
        seen = []

        def run(argv, timeout, **kw):
            seen.append(list(argv))
            return fake_run(argv, timeout, **kw)
        reg = registry.build(self.config, self.state, NOW, run=run)
        self.assertEqual([a for a in seen if a[0] == "orca"], [])
        self.assertNotIn("orca", [n["name"] for n in reg["tools"]])

    def by(self, reg, kind, name):
        return next(n for n in reg[kind] if n["name"] == name)

    def test_every_edge_kind_once_per_pair_and_none_dangling(self):
        reg = self.build()
        edges = [(e["from"], e["to"], e["kind"]) for e in reg["edges"]]
        self.assertEqual(len(edges), len(set(edges)))
        self.assertEqual({e[2] for e in edges}, {"project→profile", "profile→lead", "profile→seat", "lead→tool",
                                                 "seat→tool", "tool→plan", "plan→model"})
        ids = {n["id"] for k in ("tools", "plans", "models", "seats", "leads", "profiles", "projects") for n in reg[k]}
        for f, t, _ in edges:
            self.assertIn(f, ids); self.assertIn(t, ids)
        self.assertIn(("tool:pi", "plan:pp", "tool→plan"), edges)  # lp and s2 both reach it: one edge
        self.assertIn((f"project:{self.proj}", "profile:p", "project→profile"), edges)
        self.assertIn(("profile:p", "seat:s2", "profile→seat"), edges)
        self.assertIn(("plan:pp", "model:m-pi", "plan→model"), edges)

    def test_runtime_with_no_configured_tool_gets_a_derived_node(self):
        del self.config["tools"]["codex"]
        reg = self.build()
        self.assertFalse(self.by(reg, "tools", "codex")["configured"])
        self.assertTrue(self.by(reg, "tools", "pi")["configured"])
        self.assertTrue([e for e in reg["edges"] if e["from"] == "seat:s1" and e["kind"] == "seat→tool"])

    def test_no_tools_section_derives_tool_nodes_and_edge_chain(self):
        del self.config["tools"]
        reg = self.build()
        names = {t["name"] for t in reg["tools"]}
        self.assertEqual(names, {"claude", "pi", "codex"})
        t = self.by(reg, "tools", "claude")
        self.assertEqual((t["configured"], t["install"], t["version"], t["runtime"]), (False, "", "1.2.3", "claude-code"))
        edges = {(e["from"], e["to"], e["kind"]) for e in reg["edges"]}
        for e in (("lead:lc", "tool:claude", "lead→tool"), ("tool:claude", "plan:pc", "tool→plan"),
                  ("seat:s1", "tool:codex", "seat→tool"), ("plan:pc", "model:m-claude", "plan→model")):
            self.assertIn(e, edges)
        ids = {n["id"] for k in ("tools", "plans", "models", "seats", "leads", "profiles", "projects") for n in reg[k]}
        self.assertTrue(all(f in ids and t in ids for f, t, _ in edges))

    def test_not_required_lead_does_not_lower_tool_health(self):
        from lead.registry import _tool_health
        lead_by = {"a": {"verified": "verified"}, "b": {"verified": "not required"}}
        leads = {"a": {"runtime": "r"}, "b": {"runtime": "r"}}
        self.assertEqual(_tool_health("r", leads, lead_by), "verified")
        lead_by["b"]["verified"] = "pending"
        self.assertEqual(_tool_health("r", leads, lead_by), "pending")
        self.assertEqual(_tool_health("r", {"b": {"runtime": "r"}}, {"b": {"verified": "not required"}}), "unknown")

    def test_capped_plan_node_is_capped(self):
        os.makedirs(os.path.join(self.state, "caps"))
        with open(os.path.join(self.state, "caps", "pc.json"), "w") as f:
            json.dump({"resets_at": NOW + 3600, "window": "five_hour", "source": "manual"}, f)
        reg = self.build()
        self.assertEqual(self.by(reg, "plans", "pc")["health"], "capped")
        self.assertEqual(self.by(reg, "leads", "lc")["health"], "capped")
        self.assertNotEqual(self.by(reg, "plans", "pp")["health"], "capped")
        self.assertIsNotNone(self.by(reg, "plans", "pc")["cap"])

    def test_seat_enforcement_and_cap(self):
        reg = self.build()
        self.assertEqual(self.by(reg, "seats", "s1")["enforcement"], "bw")
        self.assertEqual(self.by(reg, "seats", "s1")["health"], "unknown")
        seat_caps.arm(self.state, "s1", NOW, 5)
        reg = self.build()
        self.assertEqual(self.by(reg, "seats", "s1")["health"], "capped")
        self.assertEqual(self.by(reg, "seats", "s2")["health"], "unknown")

    def test_missing_seats_json_is_unknown_and_present_is_read(self):
        reg = self.build()
        self.assertEqual(self.by(reg, "seats", "s1")["verified"], "unknown")
        self.assertEqual(self.by(reg, "seats", "s1")["health"], "unknown")
        os.makedirs(self.state, exist_ok=True)
        with open(os.path.join(self.state, "seats.json"), "w") as f:
            json.dump({"s1": {"verified": True}, "s2": {"verified": False}}, f)
        reg = self.build()
        self.assertEqual(self.by(reg, "seats", "s1")["verified"], "verified")
        self.assertEqual(self.by(reg, "seats", "s2")["verified"], "pending")
        with open(os.path.join(self.state, "seats.json"), "w") as f:
            f.write("[not an object")
        self.assertEqual(self.by(self.build(), "seats", "s1")["verified"], "unknown")

    def test_rebuild_after_delete_is_identical_apart_from_generated_at(self):
        a = self.build()
        registry.write(self.state, a)
        path = os.path.join(self.state, "registry.json")
        self.assertTrue(os.path.exists(path))
        os.unlink(path)
        b = self.build()
        for r in (a, b):
            r.pop("generated_at")
        self.assertEqual(a, b)

    def test_everything_external_absent_does_not_raise(self):
        cfg = {"plans": {}, "leads": {}, "seats": {}, "profiles": {}, "projects": {}, "state_dir": self.state}
        reg = registry.build(cfg, self.state, NOW, run=fake_run)
        for k in ("tools", "plans", "models", "seats", "leads", "profiles", "projects", "edges"):
            self.assertEqual(reg[k], [])
        reg = self.build()  # no cc-switch, no Orca, no start.json
        self.assertEqual(self.by(reg, "models", "m-pi")["price"], "unavailable")
        self.assertEqual(self.by(reg, "tools", "pi")["auth"], "unknown")

    def test_tool_fields(self):
        os.makedirs(self.state)
        with open(os.path.join(self.state, "start.json"), "w") as f:
            json.dump({"tools": {"pi": {"after": "9.9", "last_update_at": 123.0}}}, f)
        reg = self.build()
        pi = self.by(reg, "tools", "pi")
        self.assertEqual((pi["version"], pi["last_update_at"], pi["install"], pi["runtime"]), ("9.9", 123.0, "npm", "pi"))
        claude = self.by(reg, "tools", "claude")
        self.assertEqual((claude["version"], claude["install"], claude["last_update_at"]), ("1.2.3", "brew", None))
        self.assertEqual(self.by(reg, "tools", "codex")["install"], "")

    def test_prices_from_ccswitch(self):
        with mock.patch.object(ccswitch, "prices", return_value={"m-pi": {"input": "1", "output": "2"}}):
            reg = self.build()
        self.assertEqual(self.by(reg, "models", "m-pi")["price"], {"input": "1", "output": "2"})
        self.assertEqual(self.by(reg, "models", "m-codex")["price"], "unavailable")
        self.assertEqual(self.by(reg, "models", "m-pi")["tools"], ["pi"])
        self.assertEqual(self.by(reg, "models", "m-pi")["plans"], ["pp"])
        with mock.patch.object(ccswitch, "prices", side_effect=RuntimeError("boom")):
            self.assertEqual(self.by(self.build(), "models", "m-pi")["price"], "unavailable")

    def test_locks_held_without_disturbing_the_holder(self):
        reg = self.build()
        self.assertEqual(self.by(reg, "tools", "pi")["locks"], "free")
        from lead.locks import RuntimeLock
        lock = RuntimeLock(self.state, "pi")
        try:
            self.assertTrue(lock.try_shared())
            reg = self.build()
            self.assertEqual(self.by(reg, "tools", "pi")["locks"], "held")
            self.assertEqual(self.by(reg, "tools", "claude")["locks"], "free")
            self.assertTrue(lock.try_shared())  # the holder still holds it, undisturbed
        finally:
            lock.release()
        self.assertEqual(self.by(self.build(), "tools", "pi")["locks"], "free")

    def test_project_current_lead_and_pin(self):
        key = worktree_key(self.proj)
        p = self.by(self.build(), "projects", self.proj)
        self.assertEqual((p["profile"], p["current_lead"], p["pinned"]), ("p", None, "auto"))
        lk = runner.Lock(self.state, key)
        self.assertTrue(lk.acquire())
        lk.write({"lead": "lp", "started": NOW})
        runner.write_pin(self.state, key, "lc")
        try:
            p = self.by(self.build(), "projects", self.proj)
            self.assertEqual((p["current_lead"], p["pinned"]), ("lp", "lc"))
        finally:
            os.close(lk.fd)
        stale = self.by(self.build(), "projects", self.proj)  # a leftover file with nobody holding it
        self.assertIsNone(stale["current_lead"])

    def with_local(self, seats):
        return dict(self.config, local={"seats": seats, "logs": []}, metrics_log=self.log)

    def test_local_seats_join_seats_with_origin_and_last_seen(self):
        store.append(self.log, {"type": "usage", "seat": "my-metric", "t": NOW - 60})
        store.append(self.log, {"type": "run", "phase": "start", "seat": "my-metric", "t": NOW - 10})  # name differs: not counted
        store.append(self.log, {"type": "usage", "seat": "my-metric", "t": NOW - 40 * 86400})  # older than 30 days
        reg = registry.build(self.with_local([{"name": "my-seat", "match": "x", "metric": "my-metric"}]), self.state, NOW, run=fake_run)
        n = next(s for s in reg["seats"] if s["name"] == "my-seat")
        self.assertEqual((n["origin"], n["health"], n["last_seen"]), ("local", "unknown", NOW - 60))
        self.assertEqual((n["id"], n["enforcement"], n["plan"], n["fallback"], n["verified"]),
                         ("seat:my-seat", "local", None, None, "unknown"))
        self.assertTrue(all(s["origin"] == "bw" for s in reg["seats"] if s["name"] != "my-seat"))
        self.assertFalse([e for e in reg["edges"] if "seat:my-seat" in (e["from"], e["to"])])

    def test_local_seat_last_seen_reads_run_rows_and_extra_logs(self):
        extra = os.path.join(self.root, "extra.jsonl")
        store.append(extra, {"type": "run", "phase": "end", "seat": "a", "t": NOW - 5})
        store.append(self.log, {"type": "run", "phase": "start", "seat": "a", "t": NOW - 500})
        cfg = self.with_local([{"name": "a", "match": "x", "metric": "a"}, {"name": "b", "match": "y", "metric": "b"}])
        cfg["local"]["logs"] = [extra, os.path.join(self.root, "missing.jsonl")]
        seats = {s["name"]: s for s in registry.build(cfg, self.state, NOW, run=fake_run)["seats"]}
        self.assertEqual((seats["a"]["last_seen"], seats["b"]["last_seen"]), (NOW - 5, None))

    def test_health_values_are_in_the_set(self):
        self.config = self.with_local([{"name": "loc", "match": "x", "metric": "loc"}])
        reg = self.build()
        for k in ("tools", "plans", "models", "seats", "leads", "profiles", "projects"):
            for n in reg[k]:
                self.assertIn(n["health"], ("verified", "pending", "capped", "unknown"), (k, n))
                self.assertEqual(n["id"].split(":", 1)[0], k[:-1])

    def test_write_is_atomic_json(self):
        registry.write(self.state, self.build())
        with open(os.path.join(self.state, "registry.json")) as f:
            self.assertIn("generated_at", json.load(f))
        self.assertEqual([n for n in os.listdir(self.state) if n.endswith(".tmp")], [])

    def test_bw_registry_writes_and_prints(self):
        cfg = {"schema_version": 2, "plans": {"pa": {"billing": "plan", "quota": "statusline"}},
               "leads": {"la": {"runtime": "codex", "model": "m", "plan": "pa"}},
               "seats": {"s1": {"runtime": "codex", "model": "x", "plan": "pa"}},
               "profiles": {"p": {"lead_order": ["la"]}}, "default_profile": "p",
               "state_dir": self.state, "metrics_log": os.path.join(self.root, "m.jsonl")}
        cfg_path = os.path.join(self.root, "c.json")
        with open(cfg_path, "w") as f:
            json.dump(cfg, f)
        env = dict(os.environ, BALANCEWHEEL_CONFIG=cfg_path, BW_STATE_DIR=self.state)
        bw = str(Path(__file__).resolve().parent.parent / "bin" / "bw")
        r = subprocess.run([sys.executable, bw, "registry"], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("wrote", r.stdout)
        self.assertTrue(os.path.exists(os.path.join(self.state, "registry.json")))
        r = subprocess.run([sys.executable, bw, "registry", "--print"], env=env, capture_output=True, text=True)
        self.assertEqual(json.loads(r.stdout)["leads"][0]["name"], "la")



class VersionReads(RegistryCase):
    """bw start waits for the registry: each version command runs once per build, all at the same time."""

    def nono_backend(self):
        p = mock.patch.object(sandbox, "backend", return_value="nono")
        p.start(); self.addCleanup(p.stop)
        w = mock.patch("lead.containment.shutil.which", return_value="/bin/nono")
        w.start(); self.addCleanup(w.stop)

    def test_each_version_command_runs_once_per_build(self):
        self.nono_backend()
        seen = []
        lock = threading.Lock()

        def run(argv, timeout, **kw):
            with lock:
                seen.append(tuple(argv))
            return fake_run(argv, timeout, **kw)
        registry.build(self.config, self.state, NOW, run=run)
        versions = [a for a in seen if a[-1:] == ("--version",)]
        self.assertIn(("pi", "--version"), versions)
        self.assertIn(("nono", "--version"), versions)
        self.assertEqual(len(versions), len(set(versions)), versions)
        registry.build(self.config, self.state, NOW, run=run)  # a new build reads again: nothing kept on disk
        self.assertEqual(len([a for a in seen if a == ("pi", "--version")]), 2)

    def test_version_commands_run_at_the_same_time(self):
        expected = {("claude", "--version"), ("pi", "--version"), ("codex", "--version")}
        barrier = threading.Barrier(len(expected), timeout=5)
        broken = []

        def run(argv, timeout, **kw):
            if tuple(argv) in expected:
                try:
                    barrier.wait()
                except threading.BrokenBarrierError:
                    broken.append(tuple(argv))
            return fake_run(argv, timeout, **kw)
        reg = registry.build(self.config, self.state, NOW, run=run)
        self.assertEqual(broken, [])
        self.assertEqual(self.by(reg, "tools", "pi")["version"], "1.2.3")

    def counting(self, answer):
        seen = []
        lock = threading.Lock()

        def run(argv, timeout, **kw):
            with lock:
                seen.append((tuple(argv), timeout))
            return answer(tuple(argv), timeout, kw)
        return run, seen

    def test_a_failed_read_runs_once(self):
        def answer(argv, timeout, kw):
            return Result(127, "", "pi: not found", False) if argv == ("pi", "--version") else fake_run(argv, timeout)
        run, seen = self.counting(answer)
        reg = registry.build(self.config, self.state, NOW, run=run)
        self.assertEqual(self.by(reg, "tools", "pi")["version"], registry.UNREADABLE)
        self.assertEqual(len([a for a, _ in seen if a == ("pi", "--version")]), 1)

    def test_a_raising_read_runs_once_and_does_not_stop_the_build(self):
        def answer(argv, timeout, kw):
            if argv == ("pi", "--version"):
                raise OSError("boom")
            return fake_run(argv, timeout)
        run, seen = self.counting(answer)
        reg = registry.build(self.config, self.state, NOW, run=run)
        self.assertEqual(self.by(reg, "tools", "pi")["version"], registry.UNREADABLE)
        self.assertEqual(self.by(reg, "leads", "lp")["verified"], "pending")
        self.assertEqual(len([a for a, _ in seen if a == ("pi", "--version")]), 1)

    def test_a_read_that_timed_out_runs_again_for_a_longer_timeout(self):
        once = registry._ReadOnce(lambda argv, timeout: Result(124, "", "", True) if timeout < 30
                                  else Result(0, "2.0.1\n", "", False))
        self.assertTrue(once(["pi", "--version"], 10).timed_out)
        self.assertEqual(once(["pi", "--version"], 30).out, "2.0.1\n")
        self.assertEqual(once(["pi", "--version"], 10).out, "2.0.1\n")  # the longer read answers a shorter one

    def test_a_slow_version_keeps_a_verified_lead_verified(self):
        from lead import containment
        slow = {"n": 0}

        def run(argv, timeout, **kw):  # answers only a caller that waits 30 s, like a cold CLI
            if tuple(argv) == ("pi", "--version"):
                slow["n"] += 1
                return Result(0, "2.0.1\n", "", False) if timeout >= 30 else Result(124, "", "", True)
            return fake_run(argv, timeout)
        ad = registry.ADAPTERS["pi"]
        lead = self.config["leads"]["lp"]
        key = containment.verification_key("pi", ad.version_argv, "sandbox-exec", run=run,
                                           grants=registry.runtimes.verify_flags_for(ad, lead, self.state))
        containment.record_pass(self.state, "pi", key, "evidence")
        if registry._guarded(lead):
            gkey = containment.guard_key("pi", ad.version_argv, "sandbox-exec", ad.guard_hook_files(), run=run)
            containment.record_pass(self.state, "pi", gkey, "evidence", store="guard-verify.json")
        reg = registry.build(self.config, self.state, NOW, run=run)
        self.assertEqual(self.by(reg, "leads", "lp")["verified"], "verified")
        self.assertEqual(self.by(reg, "tools", "pi")["version"], "2.0.1")
        self.assertEqual(slow["n"], 2)  # one read for the key above, one in the build: no 10 s read first

    def test_a_tool_only_read_waits_10_s_not_30(self):
        self.config["leads"]["lp"]["autonomy"] = "native"
        run, seen = self.counting(lambda argv, timeout, kw: fake_run(argv, timeout))
        with mock.patch.object(registry, "_needs_key", return_value=False):
            registry.build(self.config, self.state, NOW, run=run)
        self.assertEqual({t for a, t in seen if a[-1:] == ("--version",)}, {registry.VERSION_TIMEOUT_S})

    def test_a_call_with_keyword_arguments_runs_each_time(self):
        calls = []
        once = registry._ReadOnce(lambda argv, timeout, **kw: calls.append(kw) or fake_run(argv, timeout))
        once(["git", "status"], 10, cwd="/x")
        once(["git", "status"], 10, cwd="/x")
        self.assertEqual(len(calls), 2)

    def test_nothing_runs_when_no_version_is_needed(self):
        self.nono_backend()
        self.config["leads"] = {"lc": {"runtime": "codex", "model": "m", "plan": "pc", "autonomy": "native"}}
        self.config["seats"] = {}
        self.config["tools"] = {"codex": {}}
        self.config["profiles"]["p"]["lead_order"] = ["lc"]
        self.config["profiles"]["p"]["checkpoints"] = {}
        os.makedirs(self.state, exist_ok=True)
        with open(os.path.join(self.state, "start.json"), "w") as f:
            json.dump({"tools": {"codex": {"after": "codex 1.0"}}}, f)
        run, seen = self.counting(lambda argv, timeout, kw: fake_run(argv, timeout))
        reg = registry.build(self.config, self.state, NOW, run=run)
        self.assertEqual([a for a, _ in seen if a[-1:] == ("--version",)], [])
        self.assertEqual(self.by(reg, "tools", "codex")["version"], "codex 1.0")

    def test_empty_saved_versions_still_warm_in_parallel(self):
        os.makedirs(self.state, exist_ok=True)
        with open(os.path.join(self.state, "start.json"), "w") as f:
            json.dump({"tools": {"claude": {"after": ""}, "pi": {"after": ""}, "codex": {"after": ""}}}, f)
        expected = {("claude", "--version"), ("pi", "--version"), ("codex", "--version")}
        barrier = threading.Barrier(len(expected), timeout=5)
        broken = []

        def run(argv, timeout, **kw):
            if tuple(argv) in expected:
                try:
                    barrier.wait()
                except threading.BrokenBarrierError:
                    broken.append(tuple(argv))
            return fake_run(argv, timeout, **kw)
        reg = registry.build(self.config, self.state, NOW, run=run)
        self.assertEqual(broken, [])
        self.assertEqual(self.by(reg, "tools", "pi")["version"], "1.2.3")


class PerLeadVerification(RegistryCase):
    def test_native_and_bypass_codex_leads_differ(self):
        self.config["leads"]["cn"] = {"runtime": "codex", "model": "c", "plan": "pc", "autonomy": "native",
                                      "autonomy_source": "config"}
        self.config["leads"]["cb"] = {"runtime": "codex", "model": "c", "plan": "pc", "autonomy": "bypass",
                                      "autonomy_source": "config"}
        leads = {l["name"]: l for l in self.build()["leads"]}
        self.assertEqual((leads["cn"]["contained_by"], leads["cn"]["verified"]), ("self", "not required"))
        self.assertEqual((leads["cb"]["contained_by"], leads["cb"]["verified"]), ("bw", "pending"))

if __name__ == "__main__":
    unittest.main()


class OneGuardedCheck(unittest.TestCase):
    def test_registry_uses_the_shared_check(self):  # deferred fix-now: no private copy
        from lead import paths
        self.assertIs(registry._guarded, paths.guarded)
