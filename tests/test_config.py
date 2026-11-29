import json, os, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "metrics"))
import config as cfg  # noqa: E402

FIXTURE = HERE / "fixtures" / "config.json"


def write(tmp, obj):
    p = Path(tmp) / "config.json"
    p.write_text(json.dumps(obj))
    return str(p)


def load_fixture():
    with open(FIXTURE) as f:
        return json.load(f)


class LoadConfig(unittest.TestCase):
    def test_fixture_loads_with_defaults_and_absolute_paths(self):
        c = cfg.load_config(str(FIXTURE))
        self.assertEqual(c["schema_version"], 1)
        self.assertTrue(os.path.isabs(c["state_dir"]))
        self.assertEqual(c["metrics_log"], os.path.join(c["state_dir"], "metrics.jsonl"))
        self.assertEqual(c["watches"]["bloat_total"], 30)
        self.assertEqual(c["watches"]["redundant_window_panels"], 10)
        self.assertTrue(c["seats"]["alpha"]["enabled"])
        self.assertEqual(c["seats"]["alpha"]["roles"], ["review"])
        self.assertEqual(c["seats"]["alpha"]["args"], [])

    def test_env_var_overrides_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = write(tmp, load_fixture())
            os.environ["BALANCEWHEEL_CONFIG"] = p
            try:
                self.assertEqual(cfg.config_path(), p)
            finally:
                del os.environ["BALANCEWHEEL_CONFIG"]

    def test_unknown_top_level_key_names_key_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            obj = load_fixture(); obj["metric_log"] = "x"
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(write(tmp, obj))
            self.assertIn("metric_log", str(e.exception))

    def test_unknown_seat_key_names_key_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            obj = load_fixture(); obj["seats"]["alpha"]["efort"] = "high"
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(write(tmp, obj))
            self.assertIn("seats.alpha.efort", str(e.exception))

    def test_unknown_runtime_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            obj = load_fixture(); obj["seats"]["alpha"]["runtime"] = "mystery"
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(write(tmp, obj))
            self.assertIn("seats.alpha.runtime", str(e.exception))

    def test_effort_rejected_for_agy_and_claude_code(self):
        for rt in ("agy", "claude-code"):
            with tempfile.TemporaryDirectory() as tmp:
                obj = load_fixture()
                obj["seats"]["alpha"].update({"runtime": rt, "effort": "high"})
                with self.assertRaises(cfg.ConfigError) as e:
                    cfg.load_config(write(tmp, obj))
                self.assertIn("seats.alpha.effort", str(e.exception))

    def test_effort_level_validated_per_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            obj = load_fixture()
            obj["seats"]["alpha"].update({"runtime": "pi", "effort": "max"})
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(write(tmp, obj))
            self.assertIn("xhigh", str(e.exception))

    def test_bad_seat_name_and_bad_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            obj = load_fixture(); obj["seats"]["Bad Name"] = obj["seats"]["alpha"]
            with self.assertRaises(cfg.ConfigError):
                cfg.load_config(write(tmp, obj))
        with tempfile.TemporaryDirectory() as tmp:
            obj = load_fixture(); obj["seats"]["alpha"]["roles"] = ["review", "qa"]
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(write(tmp, obj))
            self.assertIn("seats.alpha.roles", str(e.exception))

    def test_types_are_checked_not_coerced(self):
        for patch, key in (({"schema_version": True}, "schema_version"), ({"state_dir": None}, "state_dir"),
                           ({"watches": {"bloat_total": True}}, "watches.bloat_total"),
                           ({"watches": {"redundant_min_panels": 0}}, "redundant_min_panels")):
            with tempfile.TemporaryDirectory() as tmp:
                obj = load_fixture(); obj.update(patch)
                with self.assertRaises(cfg.ConfigError) as e:
                    cfg.load_config(write(tmp, obj))
                self.assertIn(key, str(e.exception))

    def test_json_syntax_error_reports_line_and_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"; p.write_text('{"seats": {,}}')
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(str(p))
            self.assertRegex(str(e.exception), r"line \d+ column \d+")

    def _raw_with(self, old, new):
        raw = FIXTURE.read_text()
        self.assertEqual(raw.count(old), 1)
        return raw.replace(old, new)

    def test_duplicate_top_level_key(self):
        # the fixture has no "tools" key, so "state_dir" stands in
        raw = self._raw_with('"state_dir": "/work/state/balancewheel"',
                             '"state_dir": "/work/a", "state_dir": "/work/state/balancewheel"')
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"; p.write_text(raw)
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(str(p))
            self.assertIn("state_dir", str(e.exception))
            self.assertIn("duplicate key", str(e.exception))

    def test_duplicate_nested_key(self):
        raw = self._raw_with('"runtime": "codex",', '"runtime": "codex", "runtime": "pi",')
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"; p.write_text(raw)
            with self.assertRaises(cfg.ConfigError) as e:
                cfg.load_config(str(p))
            self.assertIn("runtime", str(e.exception))
            self.assertIn("duplicate key", str(e.exception))

    def test_log_config_duplicate_exits_2(self):
        import subprocess
        log_py = str(HERE.parent / "metrics" / "log.py")

        def run_log(path):
            return subprocess.run([sys.executable, log_py, "config"], capture_output=True, text=True,
                                  env=dict(os.environ, BALANCEWHEEL_CONFIG=str(path)))
        raw = self._raw_with('"runtime": "codex",', '"runtime": "codex", "runtime": "pi",')
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.json"; good.write_text(FIXTURE.read_text())
            bad = Path(tmp) / "bad.json"; bad.write_text(raw)
            self.assertEqual(run_log(good).returncode, 0)
            r = run_log(bad)
            self.assertEqual(r.returncode, 2)
            self.assertIn("duplicate key", r.stderr)
            self.assertEqual(len(r.stderr.strip().splitlines()), 1)
            self.assertNotIn("Traceback", r.stderr)

    def test_example_config_is_valid(self):
        c = cfg.load_config(str(HERE.parent / "balancewheel.example.json"))
        self.assertGreaterEqual(len(c["seats"]), 3)


class FoundByRandomizedTests(unittest.TestCase):
    """Smallest inputs the randomized tests found. Each was a crash or a multi-line message."""

    def seat_config(self, tmp, **seat):
        obj = load_fixture()
        obj["seats"]["alpha"].update(seat)
        return write(tmp, obj)

    def test_list_runtime_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(cfg.ConfigError):
                cfg.load_config(self.seat_config(tmp, runtime=[]))

    def test_list_effort_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(cfg.ConfigError):
                cfg.load_config(self.seat_config(tmp, effort=[]))

    def test_unknown_key_with_a_newline_gives_a_one_line_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(cfg.ConfigError) as cm:
                cfg.load_config(self.seat_config(tmp, **{"mo\ndel": 1}))
        self.assertNotIn("\n", str(cm.exception))

    def test_bad_seat_name_with_a_newline_gives_a_one_line_message(self):
        obj = load_fixture()
        obj["seats"]["al\npha"] = obj["seats"].pop("alpha")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(cfg.ConfigError) as cm:
                cfg.load_config(write(tmp, obj))
        self.assertNotIn("\n", str(cm.exception))

    def test_cli_list_runtime_exits_2_with_one_line(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            p = self.seat_config(tmp, runtime=[])
            r = subprocess.run([sys.executable, str(HERE.parent / "metrics" / "log.py"), "config"],
                               env=dict(os.environ, BALANCEWHEEL_CONFIG=p), capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(len(r.stderr.strip().split("\n")), 1, r.stderr)
        self.assertTrue(r.stderr.startswith("config error:"), r.stderr)

    def test_every_enum_site_refuses_an_unhashable_value_in_one_line(self):
        """A list where a name or an enum value belongs is a one-line ConfigError at every site, never a TypeError."""
        sites = (
            ("seats.alpha.tier", lambda o: o["seats"]["alpha"].update(tier=[]), 2),
            ("seats.alpha.plan", lambda o: o["seats"]["alpha"].update(plan=[]), 2),
            ("seats.alpha.fallback", lambda o: o["seats"]["alpha"].update(fallback={}), 2),
            ("plans.p.billing", lambda o: o["plans"]["p"].update(billing=[]), 2),
            ("plans.p.quota", lambda o: o["plans"]["p"].update(quota=[]), 2),
            ("plans.p.probe", lambda o: o["plans"]["p"].update(probe=[]), 2),
            ("tools.t.runtime", lambda o: o["tools"]["t"].update(runtime=[]), 2),
            ("leads.l.runtime", lambda o: o["leads"]["l"].update(runtime=[]), 2),
            ("leads.l.plan", lambda o: o["leads"]["l"].update(plan=[]), 2),
            ("leads.l.autonomy", lambda o: o["leads"]["l"].update(autonomy=[]), 3),
            ("profiles.d.lead_order", lambda o: o["profiles"]["d"].update(lead_order=[[]]), 2),
            ("profiles.d.depth", lambda o: o["profiles"]["d"].update(depth=[]), 2),
            ("profiles.d.router", lambda o: o["profiles"]["d"].update(router={}), 2),
            ("profiles.d.checkpoints.plan.seats", lambda o: o["profiles"]["d"]["checkpoints"]["plan"].update(seats=[[]]), 2),
            ("guard.mode.d", lambda o: o.setdefault("guard", {}).update(mode={"d": []}), 3),
            ("guard.on_judge_failure", lambda o: o.setdefault("guard", {}).update(on_judge_failure=[]), 3),
            ("triage.mode.d", lambda o: o.setdefault("triage", {}).update(mode={"d": {}}, model="m"), 3),
            ("default_profile", lambda o: o.update(default_profile=[]), 2),
            ("projects./x", lambda o: o.update(projects={"/x": []}), 2),
            ("plans.p.orca_windows.bucket:b", lambda o: o["plans"]["p"].update(
                quota="orca", orca_provider="Acme", orca_windows={"bucket:b": [[]]}), 2),
        )
        base = {
            "schema_version": 2,
            "seats": {"alpha": {"runtime": "codex", "model": "m"}},
            "plans": {"p": {"billing": "plan"}},
            "tools": {"t": {}},
            "leads": {"l": {"runtime": "codex", "model": "m", "plan": "p"}},
            "profiles": {"d": {"lead_order": ["l"], "checkpoints": {"plan": {"seats": ["alpha"]}}}},
        }
        for version in (2, 3):  # the unmutated base is valid, so each refusal below is the mutation's own
            with tempfile.TemporaryDirectory() as tmp:
                cfg.load_config(write(tmp, dict(base, schema_version=version)))
        for name, mutate, version in sites:
            obj = json.loads(json.dumps(base))
            obj["schema_version"] = version
            mutate(obj)
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(cfg.ConfigError, msg=name) as cm:
                    cfg.load_config(write(tmp, obj))
            self.assertNotIn("\n", str(cm.exception), name)
            self.assertIn(name.split(".", 1)[0], str(cm.exception), name)

    def test_a_newline_in_any_key_stays_on_one_line(self):
        for where in ("plans", "tools", "leads", "profiles", "projects", "guard", "triage", "watches", "panel"):
            obj = {"schema_version": 3, "seats": {"alpha": {"runtime": "codex", "model": "m"}}, where: {"a\nb": 1}}
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    cfg.load_config(write(tmp, obj))
                except cfg.ConfigError as e:
                    self.assertNotIn("\n", str(e), where)



class LoadErrors(unittest.TestCase):
    """A file the loader cannot read is one config error line, never a traceback."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "config.json")

    def rejects(self, data, needle):
        Path(self.path).write_bytes(data)
        with self.assertRaises(cfg.ConfigError) as e:
            cfg.load_config(self.path)
        self.assertIn(needle, str(e.exception))
        self.assertNotIn("\n", str(e.exception))
        r = __import__("subprocess").run([sys.executable, str(HERE.parent / "metrics" / "log.py"), "config"],
                                         env=dict(os.environ, BALANCEWHEEL_CONFIG=self.path), capture_output=True,
                                         text=True, timeout=30)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(r.stderr.count("\n"), 1, r.stderr)
        self.assertTrue(r.stderr.startswith("config error:"), r.stderr)

    def test_bytes_that_are_not_utf8(self):
        self.rejects(b'{"seats": {"a\xff": {}}}', "not UTF-8 text")

    def test_json_nested_too_deep(self):
        self.rejects(b"[" * 200000 + b"]" * 200000, "nested too deep")

    def test_an_integer_with_too_many_digits(self):   # B4: a ValueError, not a JSONDecodeError, on 3.10+
        self.rejects(b'{"schema_version": ' + b"9" * 5000 + b"}", "more than 4300 digits")
        self.rejects(b'{"schema_version": -' + b"9" * 4301 + b"}", "more than 4300 digits")
        with self.assertRaises(cfg.ConfigError) as e:   # 4300 digits still parse; the value is then refused
            Path(self.path).write_bytes(b'{"schema_version": ' + b"9" * 4300 + b"}")
            cfg.load_config(self.path)
        self.assertNotIn("digits", str(e.exception))
        self.assertEqual(cfg.json_int("-" + "9" * 4300), -int("9" * 4300))

    def test_a_non_finite_budget(self):
        obj = json.loads((HERE / "fixtures" / "config_v2.json").read_text())
        for bad in ("Infinity", "-Infinity", "NaN"):
            with self.subTest(budget=bad):
                obj["plans"]["metered"]["budget_usd_month"] = "@"
                self.rejects(json.dumps(obj).replace('"@"', bad).encode(), "plans.metered.budget_usd_month")



class NoValueInMessages(unittest.TestCase):
    """A config error or warning names the key path and the rule, never the value: a token pasted into the wrong
    field must not reach an agent's output."""

    TOKEN = "sk-synthetic-not-a-real-token-0123456789"

    def v3(self):
        return json.loads((HERE / "fixtures" / "config_v3.json").read_text())

    def cases(self):
        t = self.TOKEN
        out = {}

        def case(name, f):
            o = self.v3()
            f(o)
            out[name] = o
        case("seat runtime", lambda o: o["seats"]["alpha"].update(runtime=t))
        case("seat tier", lambda o: o["seats"]["alpha"].update(tier=t))
        case("seat role", lambda o: o["seats"]["alpha"].update(roles=[t]))
        case("seat effort", lambda o: o["seats"]["alpha"].update(effort=t))
        case("seat plan", lambda o: o["seats"]["alpha"].update(plan=t))
        case("lead runtime", lambda o: o["leads"]["lead-cc"].update(runtime=t))
        case("lead plan", lambda o: o["leads"]["lead-cc"].update(plan=t))
        case("lead autonomy", lambda o: o["leads"]["lead-cc"].update(autonomy=t))
        case("lead args", lambda o: o["leads"]["lead-cc"].update(args=["--dangerously-skip-permissions=" + t]))
        case("lead order", lambda o: o["profiles"]["quick"].update(lead_order=[t]))
        case("checkpoint seat", lambda o: o["profiles"]["careful"]["checkpoints"]["review"].update(seats=[t]))
        case("checkpoint required", lambda o: o["profiles"]["careful"]["checkpoints"]["review"].update(required=[t]))
        case("default profile", lambda o: o.update(default_profile=t))
        case("project profile", lambda o: o.update(projects={"/work/x": t}))
        case("guard mode", lambda o: o["guard"].update(mode={"quick": t}))
        case("judge failure", lambda o: o["guard"].update(on_judge_failure=t))
        case("guard model", lambda o: (o["guard"].update(model=t),
                                       o["leads"]["lead-cc"].update(model=t, autonomy="guard")))
        case("triage mode", lambda o: o.update(triage={"mode": {"quick": t}}))
        case("schema version", lambda o: o.update(schema_version=t))
        case("orca window", lambda o: o["plans"]["plan-a"].update(orca_windows={"w": [t]}))
        return out

    def test_no_error_line_holds_the_value(self):
        for name, obj in self.cases().items():
            with self.subTest(case=name):
                with tempfile.TemporaryDirectory() as tmp:
                    with self.assertRaises(cfg.ConfigError) as e:
                        cfg.load_config(write(tmp, obj))
                self.assertNotIn(self.TOKEN, str(e.exception))
                self.assertNotIn("synthetic", str(e.exception))

    def test_the_cli_error_line_and_the_warnings_hold_no_value(self):
        log = str(HERE.parent / "metrics" / "log.py")
        run = __import__("subprocess").run
        with tempfile.TemporaryDirectory() as tmp:
            obj = self.v3()
            obj["leads"]["lead-cc"]["plan"] = self.TOKEN
            env = dict(os.environ, BALANCEWHEEL_CONFIG=write(tmp, obj))
            r = run([sys.executable, log, "config", "--warnings"], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertTrue(r.stderr.startswith("config error: leads.lead-cc.plan:"), r.stderr)
            self.assertNotIn(self.TOKEN, r.stdout + r.stderr)
            obj = self.v3()
            obj["tools"] = {"t": {"update": ["true"], self.TOKEN[:2] + "x": self.TOKEN}}
            obj["plans"]["plan-a"]["quota"] = "cli"
            env = dict(os.environ, BALANCEWHEEL_CONFIG=write(tmp, obj))
            r = run([sys.executable, log, "config", "--warnings"], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("warning:", r.stdout)
            self.assertNotIn(self.TOKEN, r.stdout + r.stderr)


class FrozenSnapshot(unittest.TestCase):
    """n15: `bw seat verify` gives its attack child the parent's loaded config as a frozen file."""

    def test_a_frozen_snapshot_loads_as_the_config_it_froze(self):
        import tempfile
        example = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "balancewheel.example.json")
        conf = cfg.load_config(example)
        conf["panel"]["cap_min"] = 7
        with tempfile.TemporaryDirectory() as d:
            snap = os.path.join(d, "config.json")
            cfg.freeze_config(conf, snap)
            self.assertEqual(os.stat(snap).st_mode & 0o777, 0o600)
            back = cfg.load_config(snap)
        self.assertEqual(back["path"], snap)
        self.assertEqual({k: v for k, v in back.items() if k != "path"}, {k: v for k, v in conf.items() if k != "path"})

    def test_a_frozen_marker_without_a_config_is_an_error(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            snap = os.path.join(d, "config.json")
            with open(snap, "w") as f:
                json.dump({cfg.FROZEN_KEY: 1, "config": []}, f)
            with self.assertRaises(cfg.ConfigError):
                cfg.load_config(snap)


if __name__ == "__main__":
    unittest.main()
